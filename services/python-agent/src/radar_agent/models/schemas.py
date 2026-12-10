from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field

Severity = Literal["P0", "P1", "P2", "Noise"]
ActorRole = Literal["rd", "pm", "ops"]
EventStatus = Literal["OPEN", "IN_PROGRESS", "ACKNOWLEDGED", "RESOLVED", "DISMISSED"]
ChangeType = Literal[
    "pricing",
    "deprecation",
    "breaking_change",
    "release",
    "product_feature",
    "security",
    "noise",
]
Category = Literal["llm_vendor", "oss_framework", "ai_product"]
L1Decision = Literal[
    "PASSED",
    "FILTERED_SIMHASH",
    "FILTERED_TYPO",
    "FILTERED_BOILERPLATE",
    "FILTERED_WHITESPACE",
]


class DiffChunk(BaseModel):
    chunk_id: str
    source_id: str
    source_name: str
    vendor: str
    category: Category
    source_url: str
    chunk_type: Literal["markdown_block", "pricing_cell", "github_release", "github_pr"] = "markdown_block"
    section_path: str = "General"
    change_op: Literal["ADDED", "REMOVED", "MODIFIED"] = "MODIFIED"
    before_text: str = ""
    after_text: str = ""
    before_line_span: tuple[int, int] = (1, 1)
    after_line_span: tuple[int, int] = (1, 1)
    structured_diff: dict[str, Any] | None = None
    simhash_dist: int = 64
    l1_decision: L1Decision = "PASSED"
    l1_reason: str = ""
    detected_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TriageResult(BaseModel):
    severity: Severity
    change_type: ChangeType
    entities: list[str] = Field(default_factory=list)
    confidence: float = 0.9
    rationale: str = ""
    model_used: str = "heuristic-light-v1"
    cost_usd: float = 0.00018


class RDImpact(BaseModel):
    summary: str
    risk_level: Literal["HIGH", "MEDIUM", "LOW"]
    breaking: bool = False
    affected_components: list[str] = Field(default_factory=list)
    migration_steps: list[str] = Field(default_factory=list)
    action_window: str = "评估后排期"


class PMImpact(BaseModel):
    summary: str
    cost_impact: str = "中性 / 待评估"
    competitive_signal: str = ""
    product_opportunities: list[str] = Field(default_factory=list)
    recommended_action: str = ""


class OpsImpact(BaseModel):
    summary: str = "当前变动对终端用户运营影响较低，保持常规关注即可。"
    customer_impact: str = "低 / 无明显感知"
    pricing_packaging_hint: str = "暂无需调整对外套餐与定价"
    comms_draft_angle: str = ""
    urgency: Literal["IMMEDIATE", "MONITOR", "LOW"] = "LOW"


class TemporalPoint(BaseModel):
    date: str
    label: str
    metric_value: str | None = None
    event_id: str | None = None
    metric_type: str = "general"
    origin: str = "seed"


class TemporalContext(BaseModel):
    has_history: bool = False
    trend_summary: str = "首次观测到该实体此类变更，已写入时间线记忆库。"
    delta_highlight: str | None = None
    history_points: list[TemporalPoint] = Field(default_factory=list)


class ProvenanceAnchor(BaseModel):
    chunk_id: str
    source_id: str
    source_name: str
    source_url: str
    chunk_type: str = "markdown_block"
    section_path: str
    change_op: str
    before_excerpt: str
    after_excerpt: str
    before_line_span: tuple[int, int] = (1, 1)
    after_line_span: tuple[int, int] = (1, 1)
    structured_diff: dict[str, Any] | None = None


class CanonicalEvent(BaseModel):
    id: str
    workspace_id: str = "default"
    cluster_key: str
    title: str
    vendor: str
    category: Category
    severity: Severity
    change_type: ChangeType
    entities: list[str]
    summary: str
    rd_impact: RDImpact
    pm_impact: PMImpact
    ops_impact: OpsImpact = Field(default_factory=OpsImpact)
    temporal_context: TemporalContext
    provenance: list[ProvenanceAnchor]
    llm_cost_usd: float = 0.0
    triage_model: str = "gpt-4o-mini"
    attribution_model: str = "gpt-4o"
    delivery_status: str = "ARCHIVED_P2"
    status: EventStatus = "OPEN"
    assignee: str = ""
    assignee_role: str = ""
    action_deadline: str = ""
    resolution_note: str = ""
    first_seen_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    feedback_up: int = 0
    feedback_down: int = 0
    merged_source_count: int = 1


class WorkflowUpdateRequest(BaseModel):
    status: EventStatus | None = None
    assignee: str | None = None
    assignee_role: Literal["", "rd", "pm", "ops"] | None = None
    action_deadline: str | None = None
    resolution_note: str | None = None


class EventActivityRequest(BaseModel):
    action_type: Literal["comment", "claim", "status_change", "dispatch", "export_ticket"] = "comment"
    content: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class EventActivity(BaseModel):
    id: str
    event_id: str
    actor_name: str = "workbench-user"
    actor_role: str = "pm"
    action_type: str = "comment"
    content: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class RoleChannel(BaseModel):
    id: str
    workspace_id: str = "default"
    role: ActorRole
    name: str
    description: str = ""
    watched_vendors: list[str] = Field(default_factory=list)
    watched_entities: list[str] = Field(default_factory=list)
    change_types: list[str] = Field(default_factory=list)
    min_severity: Literal["P0", "P1", "P2"] = "P1"
    webhook_url: str = ""
    digest_time: str = "09:30"
    enabled: bool = True


class FeedbackRequest(BaseModel):
    vote: Literal["up", "down"]
    reason_tag: str = "accurate"
    comment: str = ""
    reviewer: str = "workbench-user"


class EvalSample(BaseModel):
    sample_id: str
    source_id: str
    source_name: str
    vendor: str
    category: Category
    source_url: str
    chunk_type: Literal["markdown_block", "pricing_cell", "github_release", "github_pr"]
    section_path: str
    change_op: Literal["ADDED", "REMOVED", "MODIFIED"]
    before_text: str
    after_text: str
    structured_diff: dict[str, Any] | None = None
    expected_is_signal: bool
    expected_l1_filtered: bool
    expected_severity: Severity
    expected_change_type: ChangeType
    expected_cluster_id: str | None = None
    notes: str = ""
    dataset_split: str = "synthetic_golden"


class EvalReport(BaseModel):
    run_tag: str
    generated_at: str
    eval_mode: str = "heuristic_fallback"
    is_live_llm: bool = False
    dataset_size: int
    noise_sample_count: int
    signal_sample_count: int
    l1_filtered_total: int
    l1_noise_filtered: int
    l1_false_negatives: int
    l1_denoise_rate: float
    l1_overall_drop_rate: float
    precision: float
    recall: float
    f1_score: float
    severity_accuracy: float
    cluster_dedup_rate: float
    expected_unique_clusters: int
    predicted_unique_clusters: int
    total_llm_cost_usd: float
    avg_cost_per_valid_signal_usd: float
    cost_savings_vs_no_l1_pct: float
    confusion_matrix: dict[str, int]
    tier_metrics: dict[str, dict[str, float]] = Field(default_factory=dict)
    grounding_pass_rate: float = 1.0
    hallucination_fail_count: int = 0
    hallucination_cases: list[dict[str, Any]] = Field(default_factory=list)
    dataset_breakdown: dict[str, dict[str, Any]] = Field(default_factory=dict)
    failure_cases: list[dict[str, Any]] = Field(default_factory=list)
    l1_enabled: bool = True
    force_strong_triage: bool = False
    p50_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    avg_latency_ms: float = 0.0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    light_llm_calls: int = 0
    strong_llm_calls: int = 0
    live_llm_errors: int = 0
    live_error_samples: list[dict[str, Any]] = Field(default_factory=list)


class L1Policy(BaseModel):
    simhash_threshold: int = 3
    min_substantive_tokens: int = 4
    extra_noise_patterns: list[str] = Field(default_factory=list)
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    source: str = "default"


class StageTrace(BaseModel):
    l1_decision: L1Decision
    l1_reason: str
    simhash_dist: int
    stage_reached: Literal["L1_DROPPED", "L2_DROPPED_NOISE", "L2_MERGED_CLUSTER", "L2_ATTRIBUTED_NEW"]
    triage_severity: Severity | None = None
    triage_confidence: float | None = None
    cluster_matched_event_id: str | None = None
    temporal_hit: bool = False
    latency_ms: float = 0.0


class DeliveryRecord(BaseModel):
    id: str
    event_id: str
    channel: str
    status: str
    response_body: str = ""
    sent_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ChunkIngestRequest(BaseModel):
    chunk_id: str | None = None
    source_id: str = "custom-sandbox"
    source_name: str = "Custom Sandbox Source"
    vendor: str = "OpenAI"
    category: Category = "llm_vendor"
    source_url: str = "https://platform.openai.com/docs/changelog"
    chunk_type: Literal["markdown_block", "pricing_cell", "github_release", "github_pr"] = "markdown_block"
    section_path: str = "API Updates"
    change_op: Literal["ADDED", "REMOVED", "MODIFIED"] = "MODIFIED"
    before_text: str = ""
    after_text: str = ""
    structured_diff: dict[str, Any] | None = None
