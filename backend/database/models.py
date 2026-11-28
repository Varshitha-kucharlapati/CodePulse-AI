from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column, relationship

SHA = String(64)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class Record:
    id: Mapped[UUID] = mapped_column(
        primary_key=True, default=uuid4, server_default=func.gen_random_uuid()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TenantRecord(Record):
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))

    @declared_attr.directive
    def __table_args__(cls):
        return (Index(None, "organization_id", "id"),)


class RepoRecord(TenantRecord):
    repository_id: Mapped[UUID]

    @declared_attr
    def repository(cls) -> Mapped[Repository]:
        return relationship(lazy="raise", viewonly=True)


def tenant_fk(column, target):
    return ForeignKeyConstraint(
        ["organization_id", column], [f"{target}.organization_id", f"{target}.id"]
    )


def repo_fk(column, target):
    return ForeignKeyConstraint(
        ["organization_id", "repository_id", column],
        [f"{target}.organization_id", f"{target}.repository_id", f"{target}.id"],
    )


def repo_args(*args):
    return (
        tenant_fk("repository_id", "repositories"),
        Index(None, "organization_id", "id"),
        *args,
    )


def repo_identity():
    return UniqueConstraint("organization_id", "repository_id", "id")


def repo_index(*columns):
    return Index(None, "organization_id", "repository_id", *columns)


def commit_fk(column):
    return ForeignKeyConstraint(
        ["organization_id", "repository_id", column],
        ["commits.organization_id", "commits.repository_id", "commits.sha"],
    )


class User(Record, Base):
    __tablename__ = "users"
    __table_args__ = (Index("uq_users_email_lower", func.lower(text("email")), unique=True),)

    email: Mapped[str] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(200))
    github_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)


class Organization(Record, Base):
    __tablename__ = "organizations"

    slug: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="organization", lazy="raise"
    )


class OrganizationMembership(TenantRecord, Base):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id"),
        Index(None, "user_id", "organization_id"),
        CheckConstraint(
            "role IN ('owner', 'admin', 'member', 'viewer', 'developer', "
            "'qa_engineer', 'engineering_manager', 'administrator')",
            name="role",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(24))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    organization: Mapped[Organization] = relationship(back_populates="memberships", lazy="raise")
    user: Mapped[User] = relationship(lazy="raise")


class GitHubInstallation(TenantRecord, Base):
    __tablename__ = "github_installations"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("github_installation_id > 0", name="installation_id"),
    )

    github_installation_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    account_login: Mapped[str] = mapped_column(String(255))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Repository(TenantRecord, Base):
    __tablename__ = "repositories"
    __table_args__ = (
        tenant_fk("installation_id", "github_installations"),
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "github_repository_id"),
        Index(None, "organization_id", "installation_id"),
        CheckConstraint("github_repository_id > 0", name="github_id"),
    )

    installation_id: Mapped[UUID | None] = mapped_column()
    github_repository_id: Mapped[int] = mapped_column(BigInteger)
    owner: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    default_branch: Mapped[str | None] = mapped_column(Text)
    github_metadata: Mapped[dict | None] = mapped_column(JSONB)
    github_sync: Mapped[dict | None] = mapped_column(JSONB)
    installation: Mapped[GitHubInstallation | None] = relationship(lazy="raise", viewonly=True)


class Commit(RepoRecord, Base):
    __tablename__ = "commits"
    __table_args__ = repo_args(
        UniqueConstraint("organization_id", "repository_id", "sha"),
        CheckConstraint("sha ~ '^([0-9a-f]{40}|[0-9a-f]{64})$'", name="sha"),
        repo_index("committed_at", "id"),
    )

    sha: Mapped[str] = mapped_column(SHA)
    message: Mapped[str] = mapped_column(Text)
    author_name: Mapped[str | None] = mapped_column(String(255))
    authored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    github_files_complete: Mapped[bool | None]


class Branch(RepoRecord, Base):
    __tablename__ = "branches"
    __table_args__ = repo_args(
        UniqueConstraint("organization_id", "repository_id", "name"),
        commit_fk("head_commit_sha"),
        repo_index("head_commit_sha"),
    )

    name: Mapped[str] = mapped_column(Text)
    head_commit_sha: Mapped[str | None] = mapped_column(SHA)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    head_commit: Mapped[Commit | None] = relationship(lazy="raise", viewonly=True)


class PullRequest(RepoRecord, Base):
    __tablename__ = "pull_requests"
    __table_args__ = repo_args(
        UniqueConstraint("organization_id", "repository_id", "number"),
        commit_fk("base_commit_sha"),
        commit_fk("head_commit_sha"),
        repo_index("base_commit_sha"),
        repo_index("head_commit_sha"),
        repo_index("state", "opened_at"),
        CheckConstraint("number > 0", name="number"),
        CheckConstraint("state IN ('open', 'closed', 'merged')", name="state"),
    )

    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16))
    base_ref: Mapped[str] = mapped_column(Text)
    head_ref: Mapped[str] = mapped_column(Text)
    base_commit_sha: Mapped[str | None] = mapped_column(SHA)
    head_commit_sha: Mapped[str | None] = mapped_column(SHA)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    github_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    github_files: Mapped[dict | None] = mapped_column(JSONB)


class SourceFile(RepoRecord, Base):
    __tablename__ = "source_files"
    __table_args__ = repo_args(
        repo_identity(),
        UniqueConstraint("organization_id", "repository_id", "path"),
        CheckConstraint("length(path) > 0 AND left(path, 1) <> '/'", name="relative_path"),
    )

    path: Mapped[str] = mapped_column(Text)


class CodeChange(RepoRecord, Base):
    __tablename__ = "code_changes"
    __table_args__ = repo_args(
        commit_fk("commit_sha"),
        repo_fk("source_file_id", "source_files"),
        repo_fk("previous_file_id", "source_files"),
        UniqueConstraint("organization_id", "repository_id", "commit_sha", "source_file_id"),
        repo_index("source_file_id"),
        repo_index("previous_file_id"),
        CheckConstraint(
            "kind IN ('added', 'modified', 'deleted', 'renamed', 'copied')", name="kind"
        ),
        CheckConstraint("additions >= 0 AND deletions >= 0", name="line_counts"),
        CheckConstraint(
            "(previous_file_id IS NOT NULL) = (kind IN ('renamed', 'copied'))"
            " AND previous_file_id IS DISTINCT FROM source_file_id",
            name="previous_file",
        ),
    )

    commit_sha: Mapped[str] = mapped_column(SHA)
    source_file_id: Mapped[UUID]
    previous_file_id: Mapped[UUID | None]
    kind: Mapped[str] = mapped_column(String(16))
    additions: Mapped[int] = mapped_column(server_default=text("0"))
    deletions: Mapped[int] = mapped_column(server_default=text("0"))
    patch: Mapped[str | None] = mapped_column(Text)
    patch_state: Mapped[str | None] = mapped_column(String(20))


class DependencyRelationship(RepoRecord, Base):
    __tablename__ = "dependency_relationships"
    __table_args__ = repo_args(
        commit_fk("commit_sha"),
        repo_fk("dependent_file_id", "source_files"),
        repo_fk("dependency_file_id", "source_files"),
        UniqueConstraint(
            "organization_id",
            "repository_id",
            "commit_sha",
            "dependent_file_id",
            "dependency_file_id",
            "kind",
        ),
        repo_index("dependent_file_id"),
        repo_index("dependency_file_id"),
        CheckConstraint("dependent_file_id <> dependency_file_id", name="distinct_files"),
    )

    commit_sha: Mapped[str] = mapped_column(SHA)
    dependent_file_id: Mapped[UUID]
    dependency_file_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(64))


class CIBuild(RepoRecord, Base):
    __tablename__ = "ci_builds"
    __table_args__ = repo_args(
        repo_identity(),
        commit_fk("commit_sha"),
        UniqueConstraint(
            "organization_id", "repository_id", "provider", "external_run_id", "attempt"
        ),
        repo_index("commit_sha", "created_at"),
        CheckConstraint("attempt > 0", name="attempt"),
        CheckConstraint("finished_at >= started_at", name="time_order"),
    )

    commit_sha: Mapped[str | None] = mapped_column(SHA)
    provider: Mapped[str] = mapped_column(String(64))
    external_run_id: Mapped[str] = mapped_column(String(200))
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    status: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    github_run: Mapped[dict | None] = mapped_column(JSONB)
    conclusion: Mapped[str | None] = mapped_column(String(32))
    test_import_state: Mapped[str | None] = mapped_column(String(32))
    commit: Mapped[Commit | None] = relationship(lazy="raise", viewonly=True)


class TestCase(RepoRecord, Base):
    __tablename__ = "test_cases"
    __test__ = False
    __table_args__ = repo_args(
        repo_identity(),
        repo_fk("source_file_id", "source_files"),
        UniqueConstraint("organization_id", "repository_id", "framework", "external_key"),
        repo_index("source_file_id"),
    )

    source_file_id: Mapped[UUID | None]
    framework: Mapped[str] = mapped_column(String(64))
    external_key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)


class TestExecution(RepoRecord, Base):
    __tablename__ = "test_executions"
    __test__ = False
    __table_args__ = repo_args(
        repo_fk("build_id", "ci_builds"),
        repo_fk("test_case_id", "test_cases"),
        UniqueConstraint("organization_id", "repository_id", "build_id", "id"),
        UniqueConstraint("organization_id", "repository_id", "build_id", "test_case_id", "attempt"),
        repo_index("test_case_id", "created_at"),
        CheckConstraint("attempt > 0 AND duration_ms >= 0", name="attempt_duration"),
        CheckConstraint("outcome IN ('passed', 'failed', 'error', 'skipped')", name="outcome"),
    )

    build_id: Mapped[UUID]
    test_case_id: Mapped[UUID]
    attempt: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    outcome: Mapped[str] = mapped_column(String(16))
    duration_ms: Mapped[int | None]
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    build: Mapped[CIBuild] = relationship(lazy="raise", viewonly=True)
    test_case: Mapped[TestCase] = relationship(lazy="raise", viewonly=True)


class SoftwareFailure(RepoRecord, Base):
    __tablename__ = "software_failures"
    __table_args__ = repo_args(
        repo_fk("build_id", "ci_builds"),
        ForeignKeyConstraint(
            ["organization_id", "repository_id", "build_id", "test_execution_id"],
            [
                "test_executions.organization_id",
                "test_executions.repository_id",
                "test_executions.build_id",
                "test_executions.id",
            ],
        ),
        repo_index("build_id", "test_execution_id"),
        repo_index("fingerprint", "occurred_at"),
    )

    build_id: Mapped[UUID]
    test_execution_id: Mapped[UUID | None]
    kind: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(128))
    message: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    build: Mapped[CIBuild] = relationship(lazy="raise", viewonly=True)
    test_execution: Mapped[TestExecution | None] = relationship(lazy="raise", viewonly=True)


class FeatureSnapshot(RepoRecord, Base):
    __tablename__ = "feature_snapshots"
    __table_args__ = repo_args(
        commit_fk("commit_sha"),
        UniqueConstraint("organization_id", "repository_id", "commit_sha", "id"),
        repo_index("commit_sha", "schema_version", "captured_at"),
        CheckConstraint("jsonb_typeof(features) = 'object'", name="features_object"),
    )

    commit_sha: Mapped[str] = mapped_column(SHA)
    schema_version: Mapped[str] = mapped_column(String(64))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    features: Mapped[dict] = mapped_column(JSONB)
    commit: Mapped[Commit] = relationship(lazy="raise", viewonly=True)


class ModelVersion(TenantRecord, Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "model_name", "version"),
    )

    model_name: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(100))
    artifact_uri: Mapped[str] = mapped_column(Text)
    artifact_digest: Mapped[str | None] = mapped_column(String(128))
    registry_info: Mapped[dict | None] = mapped_column(JSONB)


class ModelDeployment(TenantRecord, Base):
    __tablename__ = "model_deployments"
    __table_args__ = (
        UniqueConstraint("organization_id", "generation"),
        tenant_fk("model_version_id", "model_versions"),
        CheckConstraint("action IN ('promote', 'rollback')", name="action"),
        CheckConstraint("action = 'rollback' OR model_version_id IS NOT NULL", name="target"),
    )

    generation: Mapped[int]
    model_version_id: Mapped[UUID | None]
    approved_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(500))


class RiskPrediction(RepoRecord, Base):
    __tablename__ = "risk_predictions"
    __table_args__ = repo_args(
        repo_identity(),
        commit_fk("commit_sha"),
        tenant_fk("model_version_id", "model_versions"),
        ForeignKeyConstraint(
            ["organization_id", "repository_id", "commit_sha", "feature_snapshot_id"],
            [
                "feature_snapshots.organization_id",
                "feature_snapshots.repository_id",
                "feature_snapshots.commit_sha",
                "feature_snapshots.id",
            ],
        ),
        repo_index("commit_sha", "created_at"),
        repo_index("commit_sha", "feature_snapshot_id"),
        Index(None, "organization_id", "model_version_id", "created_at"),
        CheckConstraint("risk_score >= 0 AND risk_score <= 1", name="risk_score"),
        CheckConstraint("inference_ms >= 0", name="inference_ms"),
        CheckConstraint("decision_threshold BETWEEN 0 AND 1", name="decision_threshold"),
        CheckConstraint("inference_source IN ('api', 'github')", name="inference_source"),
        Index(None, "organization_id", "created_at", "id"),
    )

    commit_sha: Mapped[str] = mapped_column(SHA)
    model_version_id: Mapped[UUID]
    feature_snapshot_id: Mapped[UUID]
    risk_score: Mapped[float] = mapped_column(Float)
    inference_ms: Mapped[float | None] = mapped_column(Float)
    decision_threshold: Mapped[float | None] = mapped_column(Float)
    inference_source: Mapped[str | None] = mapped_column(String(16))
    commit: Mapped[Commit] = relationship(lazy="raise", viewonly=True)
    model_version: Mapped[ModelVersion] = relationship(lazy="raise", viewonly=True)
    feature_snapshot: Mapped[FeatureSnapshot] = relationship(lazy="raise", viewonly=True)


class TestRecommendation(RepoRecord, Base):
    __tablename__ = "test_recommendations"
    __test__ = False
    __table_args__ = repo_args(
        repo_fk("prediction_id", "risk_predictions"),
        repo_fk("test_case_id", "test_cases"),
        UniqueConstraint("organization_id", "repository_id", "prediction_id", "test_case_id"),
        UniqueConstraint("organization_id", "repository_id", "prediction_id", "rank"),
        repo_index("test_case_id"),
        CheckConstraint("rank > 0", name="rank"),
    )

    prediction_id: Mapped[UUID]
    test_case_id: Mapped[UUID]
    rank: Mapped[int]
    reason: Mapped[str | None] = mapped_column(Text)
    prediction: Mapped[RiskPrediction] = relationship(lazy="raise", viewonly=True)
    test_case: Mapped[TestCase] = relationship(lazy="raise", viewonly=True)


class ExplainabilityResult(RepoRecord, Base):
    __tablename__ = "explainability_results"
    __table_args__ = repo_args(
        repo_fk("prediction_id", "risk_predictions"),
        UniqueConstraint("organization_id", "repository_id", "prediction_id", "method", "version"),
        CheckConstraint("jsonb_typeof(result) = 'object'", name="result_object"),
    )

    prediction_id: Mapped[UUID]
    method: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSONB)
    prediction: Mapped[RiskPrediction] = relationship(lazy="raise", viewonly=True)


class Notification(TenantRecord, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "recipient_id"],
            ["organization_memberships.organization_id", "organization_memberships.user_id"],
        ),
        Index(None, "organization_id", "recipient_id", "read_at", "created_at"),
        Index(None, "organization_id", "id"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
    )

    # The database trigger maintains this timestamp under the restricted write grant.
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    recipient_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSONB)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(TenantRecord, Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index(None, "organization_id", "created_at", "id"),
        Index(None, "organization_id", "id"),
        Index(None, "actor_id"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_object"),
    )

    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(100))
    resource_type: Mapped[str] = mapped_column(String(100))
    resource_id: Mapped[UUID | None]
    details: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class SourceAnalysis(RepoRecord, Base):
    __tablename__ = "source_analyses"
    __table_args__ = repo_args(
        UniqueConstraint(
            "organization_id", "repository_id", "base_sha", "head_sha", "engine_version"
        ),
        CheckConstraint("base_sha ~ '^([0-9a-f]{40}|[0-9a-f]{64})$'", name="base_sha"),
        CheckConstraint("head_sha ~ '^([0-9a-f]{40}|[0-9a-f]{64})$'", name="head_sha"),
        CheckConstraint("jsonb_typeof(result) = 'object'", name="result_object"),
    )

    base_sha: Mapped[str] = mapped_column(SHA)
    head_sha: Mapped[str] = mapped_column(SHA)
    engine_version: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSONB)


class BackgroundJob(TenantRecord, Base):
    __tablename__ = "background_jobs"
    __table_args__ = (
        tenant_fk("repository_id", "repositories"),
        ForeignKeyConstraint(
            ["organization_id", "requested_by"],
            ["organization_memberships.organization_id", "organization_memberships.user_id"],
        ),
        CheckConstraint("kind IN ('repository_sync', 'model_training')", name="kind"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        Index(
            "ix_background_jobs_queue",
            "created_at",
            "id",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index(
            "uq_background_jobs_active_key",
            "organization_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index(None, "organization_id", "id"),
    )

    # The database trigger owns the timestamp; worker grants exclude this column.
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    requested_by: Mapped[UUID]
    repository_id: Mapped[UUID | None]
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'queued'"))
    dedupe_key: Mapped[str] = mapped_column(String(120))
    payload: Mapped[dict] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(100))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GitHubDelivery(RepoRecord, Base):
    __tablename__ = "github_deliveries"
    __table_args__ = repo_args(
        UniqueConstraint("organization_id", "repository_id", "event_key"),
        UniqueConstraint("organization_id", "repository_id", "delivery_uuid"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        CheckConstraint("event IN ('push', 'pull_request')", name="event"),
        Index("ix_github_deliveries_queue", "available_at", "id"),
    )

    delivery_uuid: Mapped[UUID]
    event_key: Mapped[str] = mapped_column(String(64))
    installation_number: Mapped[int] = mapped_column(BigInteger)
    event: Mapped[str] = mapped_column(String(16))
    head_sha: Mapped[str] = mapped_column(SHA)
    base_sha: Mapped[str | None] = mapped_column(SHA)
    pull_number: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), server_default=text("'queued'"))
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    error_code: Mapped[str | None] = mapped_column(String(100))
    result: Mapped[dict | None] = mapped_column(JSONB)
    publication: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
