from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from backend.database.models import (
    AuditLog,
    ExplainabilityResult,
    Organization,
    OrganizationMembership,
    RiskPrediction,
    TestRecommendation,
    User,
)
from backend.database.repositories import OrganizationRepository


class OrganizationProvisioningService:
    """Use a privileged engine from a trusted administrative process."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def create(self, *, slug: str, name: str, owner_id: UUID) -> Organization:
        with Session(self.engine, expire_on_commit=False) as session, session.begin():
            organization = Organization(slug=slug, name=name)
            session.add(organization)
            session.flush()
            session.add(
                OrganizationMembership(
                    organization_id=organization.id, user_id=owner_id, role="owner"
                )
            )
            return organization

    def register_user(self, *, email: str, display_name: str) -> User:
        with Session(self.engine, expire_on_commit=False) as session, session.begin():
            user = User(email=email, display_name=display_name)
            session.add(user)
            return user


class AuditService:
    def __init__(self, session: Session):
        self.repository = OrganizationRepository(session, AuditLog)
        self.actor_id = session.info["actor_id"]

    def record(
        self, action: str, resource_type: str, resource_id: UUID, *, details: dict
    ) -> AuditLog:
        return self.repository.add(
            AuditLog(
                actor_id=self.actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                details=details,
            )
        )


@dataclass(frozen=True)
class Recommendation:
    test_case_id: UUID
    rank: int
    reason: str | None = None


@dataclass(frozen=True)
class Explanation:
    method: str
    version: str
    result: dict


class PredictionService:
    """Persist a prediction, its outputs and its audit event in one transaction."""

    def __init__(self, session: Session):
        self.session = session
        self.predictions = OrganizationRepository(session, RiskPrediction)
        self.recommendations = OrganizationRepository(session, TestRecommendation)
        self.explanations = OrganizationRepository(session, ExplainabilityResult)
        self.audit = AuditService(session)

    def record(
        self,
        *,
        repository_id: UUID,
        commit_sha: str,
        model_version_id: UUID,
        feature_snapshot_id: UUID,
        risk_score: float,
        inference_ms: float | None = None,
        decision_threshold: float | None = None,
        inference_source: str | None = None,
        recommendations: tuple[Recommendation, ...] = (),
        explanations: tuple[Explanation, ...] = (),
    ) -> RiskPrediction:
        with self.session.begin_nested():
            prediction = self.predictions.add(
                RiskPrediction(
                    repository_id=repository_id,
                    commit_sha=commit_sha,
                    model_version_id=model_version_id,
                    feature_snapshot_id=feature_snapshot_id,
                    risk_score=risk_score,
                    inference_ms=inference_ms,
                    decision_threshold=decision_threshold,
                    inference_source=inference_source,
                    created_at=datetime.now(UTC),
                )
            )
            for recommendation in recommendations:
                self.recommendations.add(
                    TestRecommendation(
                        repository_id=repository_id,
                        prediction_id=prediction.id,
                        test_case_id=recommendation.test_case_id,
                        rank=recommendation.rank,
                        reason=recommendation.reason,
                    )
                )
            for explanation in explanations:
                self.explanations.add(
                    ExplainabilityResult(
                        repository_id=repository_id,
                        prediction_id=prediction.id,
                        method=explanation.method,
                        version=explanation.version,
                        result=explanation.result,
                    )
                )
            self.audit.record(
                "prediction.created",
                "risk_prediction",
                prediction.id,
                details={"commit_sha": commit_sha, "model_version_id": str(model_version_id)},
            )
            return prediction
