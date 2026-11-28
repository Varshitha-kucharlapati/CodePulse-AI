from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic import command
from conftest import migrate
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import selectinload

from backend.database.models import (
    AuditLog,
    Base,
    Branch,
    CIBuild,
    CodeChange,
    Commit,
    DependencyRelationship,
    ExplainabilityResult,
    FeatureSnapshot,
    GitHubInstallation,
    ModelVersion,
    OrganizationMembership,
    Repository,
    RiskPrediction,
    SoftwareFailure,
    SourceFile,
    TestCase,
    TestExecution,
    TestRecommendation,
    User,
)
from backend.database.repositories import OrganizationRepository
from backend.database.services import (
    Explanation,
    OrganizationProvisioningService,
    PredictionService,
    Recommendation,
)
from backend.database.session import organization_session

pytestmark = pytest.mark.postgres
SHA = "a" * 40
OTHER_SHA = "b" * 40
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_migrations_round_trip(migrated):
    assert set(inspect(migrated).get_table_names()) == {*Base.metadata.tables, "alembic_version"}
    with migrated.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0009"
    migrate(migrated, command.check)
    migrate(migrated, command.downgrade, "0001")
    with migrated.connect() as conn:
        assert (
            conn.scalar(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'commits'::regclass"))
            is False
        )
    migrate(migrated, command.downgrade, "base")
    assert set(inspect(migrated).get_table_names()) == {"alembic_version"}
    migrate(migrated, command.upgrade, "head")
    migrate(migrated, command.upgrade, "head")
    migrate(migrated, command.check)


@pytest.fixture
def tenants(migrated):
    provisioning = OrganizationProvisioningService(migrated)
    suffix = uuid4().hex
    user = provisioning.register_user(email=f"{suffix}@example.test", display_name="Owner")
    other_user = provisioning.register_user(
        email=f"{suffix}-other@example.test", display_name="Other owner"
    )
    first = provisioning.create(slug=f"{suffix}-a", name="A", owner_id=user.id)
    second = provisioning.create(slug=f"{suffix}-b", name="B", owner_id=other_user.id)
    return first.id, user.id, second.id, other_user.id


def add(session, row):
    return OrganizationRepository(session, type(row)).add(row)


def seed_repository(session, github_id):
    installation = add(
        session, GitHubInstallation(github_installation_id=github_id, account_login="octo")
    )
    return add(
        session,
        Repository(
            installation_id=installation.id,
            github_repository_id=github_id,
            owner="octo",
            name="repo",
        ),
    )


def seed_prediction_inputs(session, github_id):
    repo = seed_repository(session, github_id)
    for sha in (SHA, OTHER_SHA):
        add(
            session,
            Commit(
                repository_id=repo.id, sha=sha, message="change", authored_at=NOW, committed_at=NOW
            ),
        )
    snapshot = add(
        session,
        FeatureSnapshot(
            repository_id=repo.id,
            commit_sha=SHA,
            schema_version="1",
            captured_at=NOW,
            features={"changes": 3},
        ),
    )
    model = add(
        session, ModelVersion(model_name="risk", version="1.0.0", artifact_uri="models/risk")
    )
    test = add(
        session,
        TestCase(repository_id=repo.id, framework="pytest", external_key="test_id", name="test_id"),
    )
    return repo.id, snapshot.id, model.id, test.id


def test_rls_denies_cross_tenant_reads_writes_and_context_leaks(migrated, tenants):
    first, actor, second, other_actor = tenants
    first_id = uuid4().int % (2**62) + 1
    with organization_session(migrated, first, actor) as session:
        repo = seed_repository(session, first_id)
        assert session.scalars(select(User.id)).all() == [actor]
        assert OrganizationRepository(session, Repository).list(limit=1)[0].id == repo.id
        assert OrganizationRepository(session, Repository).list(after=repo.id) == []

    with organization_session(migrated, second, other_actor) as session:
        assert OrganizationRepository(session, Repository).get(repo.id) is None
        assert session.scalar(text("SELECT count(*) FROM repositories")) == 0
        with pytest.raises(IntegrityError), session.begin_nested():
            add(
                session,
                Repository(
                    installation_id=repo.installation_id,
                    github_repository_id=first_id + 1,
                    owner="octo",
                    name="other",
                ),
            )

    with pytest.raises(PermissionError), organization_session(migrated, second, actor):
        pass
    with pytest.raises(DBAPIError, match="row-level security"):
        with organization_session(migrated, second, other_actor) as session:
            session.execute(
                text(
                    "INSERT INTO github_installations "
                    "(organization_id, github_installation_id, account_login) "
                    "VALUES (:org, :github, 'octo')"
                ),
                {"org": first, "github": first_id + 2},
            )

    with migrated.begin() as connection:
        connection.execute(text("SET LOCAL ROLE codepulse_runtime"))
        assert connection.scalar(text("SELECT count(*) FROM repositories")) == 0
        assert connection.scalar(text("SELECT count(*) FROM users")) == 0


def test_viewer_can_read_but_cannot_write(migrated, tenants):
    first, actor, _, viewer = tenants
    with migrated.begin() as connection:
        connection.execute(
            OrganizationMembership.__table__.insert(),
            {"organization_id": first, "user_id": viewer, "role": "viewer"},
        )
    github_id = uuid4().int % (2**62) + 1
    with organization_session(migrated, first, actor) as session:
        repo = seed_repository(session, github_id)
    with organization_session(migrated, first, viewer) as session:
        assert OrganizationRepository(session, Repository).get(repo.id) is not None
        with pytest.raises(DBAPIError, match="row-level security"), session.begin_nested():
            seed_repository(session, github_id + 1)


def test_prediction_provenance_outputs_and_audit(migrated, tenants):
    first, actor, second, other_actor = tenants
    github_id = uuid4().int % (2**62) + 1
    with organization_session(migrated, first, actor) as session:
        repo, snapshot, model, test = seed_prediction_inputs(session, github_id)
    with organization_session(migrated, second, other_actor) as session:
        _, _, foreign_model, foreign_test = seed_prediction_inputs(session, github_id + 1)

    with organization_session(migrated, first, actor) as session:
        service = PredictionService(session)
        fields = {
            "repository_id": repo,
            "commit_sha": SHA,
            "model_version_id": model,
            "feature_snapshot_id": snapshot,
            "risk_score": 0.8,
        }
        with pytest.raises(IntegrityError):
            service.record(**(fields | {"commit_sha": OTHER_SHA}))
        with pytest.raises(IntegrityError):
            service.record(**(fields | {"model_version_id": foreign_model}))
        with pytest.raises(IntegrityError):
            service.record(**fields, recommendations=(Recommendation(foreign_test, 1),))
        assert service.predictions.list() == []

        prediction = service.record(
            **fields,
            recommendations=(Recommendation(test, 1, "changed file"),),
            explanations=(Explanation("shap", "1", {"changes": 0.2}),),
        )

    with organization_session(migrated, first, actor) as session:
        persisted = session.scalar(
            select(RiskPrediction)
            .where(RiskPrediction.id == prediction.id)
            .options(
                selectinload(RiskPrediction.model_version),
                selectinload(RiskPrediction.feature_snapshot),
            )
        )
        assert persisted.commit_sha == SHA
        assert persisted.feature_snapshot.id == snapshot
        assert persisted.model_version.version == "1.0.0"
        assert session.scalar(select(TestRecommendation.test_case_id)) == test
        assert session.scalar(select(ExplainabilityResult.result)) == {"changes": 0.2}
        audit = session.scalar(select(AuditLog))
        assert audit.actor_id == actor
        assert audit.details == {"commit_sha": SHA, "model_version_id": str(model)}

        with pytest.raises(DBAPIError, match="permission denied"), session.begin_nested():
            session.execute(text("UPDATE risk_predictions SET risk_score = 0"))
        with pytest.raises(DBAPIError, match="permission denied"), session.begin_nested():
            session.execute(text("DELETE FROM audit_logs"))


def test_repository_graph_and_ci_reject_mismatched_references(migrated, tenants):
    first, actor, _, _ = tenants
    github_id = uuid4().int % (2**62) + 1
    with organization_session(migrated, first, actor) as session:
        repo_id, _, _, case_id = seed_prediction_inputs(session, github_id)
        other_repo = seed_repository(session, github_id + 1)
        source = add(session, SourceFile(repository_id=repo_id, path="app/main.py"))
        dependency = add(session, SourceFile(repository_id=repo_id, path="app/db.py"))
        external = add(session, SourceFile(repository_id=other_repo.id, path="external.py"))
        add(session, Branch(repository_id=repo_id, name="main", head_commit_sha=SHA))
        add(
            session,
            CodeChange(
                repository_id=repo_id,
                commit_sha=SHA,
                source_file_id=source.id,
                kind="added",
            ),
        )
        add(
            session,
            DependencyRelationship(
                repository_id=repo_id,
                commit_sha=SHA,
                dependent_file_id=source.id,
                dependency_file_id=dependency.id,
                kind="import",
            ),
        )
        with pytest.raises(IntegrityError), session.begin_nested():
            add(
                session,
                DependencyRelationship(
                    repository_id=repo_id,
                    commit_sha=SHA,
                    dependent_file_id=source.id,
                    dependency_file_id=external.id,
                    kind="import",
                ),
            )

        build = add(
            session,
            CIBuild(
                repository_id=repo_id,
                commit_sha=SHA,
                provider="github",
                external_run_id="101",
                status="failed",
            ),
        )
        second_build = add(
            session,
            CIBuild(
                repository_id=repo_id,
                commit_sha=SHA,
                provider="github",
                external_run_id="102",
                status="failed",
            ),
        )
        execution = add(
            session,
            TestExecution(
                repository_id=repo_id,
                build_id=build.id,
                test_case_id=case_id,
                outcome="failed",
            ),
        )
        failure = {
            "repository_id": repo_id,
            "test_execution_id": execution.id,
            "kind": "assertion",
            "fingerprint": "failure-1",
            "message": "assertion failed",
            "occurred_at": NOW,
        }
        with pytest.raises(IntegrityError), session.begin_nested():
            add(session, SoftwareFailure(build_id=second_build.id, **failure))
        record = add(session, SoftwareFailure(build_id=build.id, **failure))
        failure_id, execution_id, build_id = record.id, execution.id, build.id
    with organization_session(migrated, first, actor) as session:
        record = session.scalar(
            select(SoftwareFailure)
            .where(SoftwareFailure.id == failure_id)
            .options(
                selectinload(SoftwareFailure.test_execution),
                selectinload(SoftwareFailure.build),
            )
        )
        assert record.test_execution.id == execution_id
        assert record.build.id == build_id
        assert record.created_at.tzinfo is not None
        build = record.build
        previous_update = build.updated_at
        build.status = "completed"
        session.flush()
        session.refresh(build)
        assert build.updated_at > previous_update
