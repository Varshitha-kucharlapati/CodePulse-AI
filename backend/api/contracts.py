"""Wire contracts for the engineering analysis APIs."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class RepositoryResponse(BaseModel):
    id: UUID
    owner: str
    name: str
    default_branch: str | None
    github: dict | None
    sync: dict | None


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    role: str


class MemberResponse(BaseModel):
    user_id: UUID
    display_name: str
    role: str


class SourceFileResult(BaseModel):
    previous_path: str
    path: str
    renamed: bool
    test_file: bool
    added_lines: int | None
    deleted_lines: int | None
    churn: int | None
    history: dict | None
    changed_functions: list[dict] | None
    changed_exception_blocks: list[dict] | None
    previous: dict
    current: dict
    dependency_changes: dict | None = None


class SourceComparison(BaseModel):
    id: UUID
    created_at: datetime
    version: str
    base_sha: str
    head_sha: str
    status: Literal["complete", "partial"]
    limits: dict[str, int]
    issues: list[str]
    summary: dict[str, int] | None
    files: list[SourceFileResult]


class GraphNode(BaseModel):
    id: str
    kind: Literal["module", "function", "class"]
    module: str
    path: str | None = None
    test: bool | None = None


class GraphEdge(BaseModel):
    source: str
    target: str
    relation: str
    confidence: Literal["confirmed", "inferred"]


class ImpactModule(BaseModel):
    module: str
    distance: int
    criticality: float
    impact_score: float


class RevisionGraph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    unresolved: list[dict]
    gaps: list[dict]
    changed: list[str]
    affected: list[ImpactModule]
    associated_tests: list[ImpactModule]
    tests_by_module: dict[str, list[str]]
    circular_groups: list[list[str]]


class DependencyComparison(BaseModel):
    base_sha: str
    head_sha: str
    base: RevisionGraph
    head: RevisionGraph


class Attribution(BaseModel):
    feature: str
    kind: str
    value: float | int | str | None
    available_at: datetime | None
    contribution: float


class LocalExplanation(BaseModel):
    method: str
    scale: Literal["raw_probability", "raw_log_odds"]
    baseline: float
    raw_output: float
    raw_probability: float
    calibration: dict
    factors: list[Attribution]
    components: list[dict]
    major_factors: list[str]
    history: dict
    uncertainty: dict
    recommended_actions: list[str]


class ImportanceFeature(BaseModel):
    feature: str
    mean_absolute_contribution: float


class GlobalImportance(BaseModel):
    model_version: str
    method: str
    scale: str
    cohort: str
    sample_count: int
    features: list[ImportanceFeature]


class CIPrediction(BaseModel):
    status: Literal["ok"]
    evaluation_scope: Literal["experimental"]
    task: Literal["ci_build_failure"]
    model_version: str
    schema_version: str
    failure_probability: float = Field(ge=0, le=1)
    threshold: float = Field(ge=0, le=1)
    prediction: Literal["pass", "failure"]
    prediction_id: UUID
    commit_sha: str
    prediction_at: datetime
    repository_id: UUID
    explanation: LocalExplanation
    global_importance: GlobalImportance | None


class TestSelectionItem(BaseModel):
    test_id: str
    name: str
    mandatory: bool


class ScoredTest(TestSelectionItem):
    failure_probability: float | None
    features: dict[str, Any]
    affected_modules: list[str]
    selection_utility: float | None


class TestSelection(BaseModel):
    status: Literal["ready", "no_tests_fit", "mandatory_budget_infeasible"]
    method: str
    budget_ms: int
    estimated_selected_ms: int
    estimated_suite_ms: int
    mandatory_required_ms: int
    selected: list[ScoredTest]
    omitted_count: int
    unselected: list[TestSelectionItem]
    confirmed_critical_coverage: list[str]
    unconfirmed_critical_modules: list[str]
    uncertainty: list[str]
    wider_testing_recommended: bool
    estimated_wider_budget_ms: int | None
    base_sha: str
    head_sha: str
    as_of: datetime
    inventory_size: int
    model_status: str
    coverage_source: str


class Hypothesis(BaseModel):
    kind: str
    subject: str
    status: Literal["hypothesis"]
    evidence_score: int
    evidence: list[dict[str, str]]


class ReleaseEvidence(BaseModel):
    commit_sha: str
    category: Literal["low", "moderate", "high", "insufficient_evidence"]
    reasons: list[str]
    prediction: dict
    probability_band: str | None
    structure: dict | None
    structure_issue: str | None
    test_summary: dict
    builds: list[dict]
    coverage: dict | None
    historical_similar_failures: list[dict]
    root_cause_hypotheses: list[Hypothesis]
    confirmed_diagnoses: list[dict]
    diagnosis_status: str
    recommended_actions: list[str]


class ReleaseAssessment[PolicyType](BaseModel):
    assessment_at: datetime
    decision_mode: Literal["advisory"]
    policy_version: str
    policy: PolicyType
    threshold_validation: dict
    current: ReleaseEvidence
    previous: ReleaseEvidence
    comparison: dict[str, float | int | None]
