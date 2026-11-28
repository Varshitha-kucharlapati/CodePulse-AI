from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from backend.api.dependencies import Database, active_model
from backend.auth.routes import Actor
from backend.database.models import ModelDeployment
from backend.database.session import organization_session
from backend.mlops.deployment import change_deployment
from backend.mlops.monitoring import dashboard

router = APIRouter(prefix="/organizations/{organization_id}/mlops", tags=["MLOps"])


class Deployment(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    model_version_id: UUID | None
    generation: int
    approved_by: UUID
    action: Literal["promote", "rollback"]
    reason: str
    created_at: datetime


class Approval(BaseModel):
    model_version_id: UUID | None
    expected_generation: int = Field(ge=0)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]


class PredictionStatistics(BaseModel):
    count: int
    mean_probability: float | None
    distribution: list[int]
    latency_samples: int
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    sources: dict[str, int]


class FeatureDrift(BaseModel):
    feature: str
    sample_count: int
    status: str
    psi: float | None
    observed: list[int] | None
    reference: list[int] | None
    edges: list[float]


class Performance(BaseModel):
    status: str
    eligible_predictions: int
    verified_outcomes: int
    awaiting_or_unmatched: int
    metrics: dict | None


class Monitoring(BaseModel):
    start: datetime
    as_of: datetime
    model_id: UUID | None
    model_version: str | None
    schema_version: str | None
    capped: bool
    prediction_statistics: PredictionStatistics
    feature_drift: list[FeatureDrift]
    verified_performance: Performance


@router.get("/monitoring", response_model=Monitoring)
def monitor(
    organization_id: UUID,
    actor: Actor,
    database: Database,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
    model_id: UUID | None = None,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        result = dashboard(session, days, model_id)
        if result is None:
            raise HTTPException(404, {"code": "model_version_not_found"})
        return result


@router.get("/deployments", response_model=list[Deployment])
def deployments(
    organization_id: UUID,
    actor: Actor,
    database: Database,
    before: Annotated[int | None, Query(gt=0)] = None,
):
    with organization_session(database, organization_id, actor.user_id) as session:
        query = select(ModelDeployment).where(ModelDeployment.organization_id == organization_id)
        if before is not None:
            query = query.where(ModelDeployment.generation < before)
        return list(session.scalars(query.order_by(ModelDeployment.generation.desc()).limit(50)))


@router.post("/deployments/{action}", response_model=Deployment, status_code=201)
def approve(
    organization_id: UUID,
    action: Literal["promote", "rollback"],
    payload: Approval,
    actor: Actor,
    database: Database,
    fallback: Annotated[object, Depends(active_model)],
):
    with organization_session(database, organization_id, actor.user_id) as session:
        return change_deployment(
            session,
            action=action,
            target=payload.model_version_id,
            generation=payload.expected_generation,
            reason=payload.reason,
            fallback=fallback,
        )
