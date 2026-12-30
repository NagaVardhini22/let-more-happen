import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


# ---------------------------------------------------------------------------
# 1. Identity & Tenancy
# ---------------------------------------------------------------------------
class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("credits_allocated >= 0", name="ck_user_credits_allocated_nonneg"),
        CheckConstraint("credits_consumed >= 0", name="ck_user_credits_consumed_nonneg"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    app_role: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)  # OWNER | USER
    credits_allocated: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    credits_consumed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_operator: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class PlatformSetting(Base, TimestampMixin):
    __tablename__ = "platform_settings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    default_free_credits: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class CreditTransaction(Base, TimestampMixin):
    __tablename__ = "credit_transactions"
    __table_args__ = (
        Index("ix_credit_tx_user_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    tx_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # initial_grant | usage_deduction | usage_refund | admin_grant | admin_reset
    operation_type: Mapped[str] = mapped_column(String(64), nullable=False)
    credits_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    # reserved | completed | refunded | failed
    request_id: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class UserSession(Base, TimestampMixin):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Workspace(Base, TimestampMixin):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    workspace_type: Mapped[str] = mapped_column(String(32), default="creator", nullable=False)  # creator | agency
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    default_currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    financial_year_start_month: Mapped[int] = mapped_column(Integer, default=4, nullable=False)  # 4 = April (India)
    demo_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Membership(Base, TimestampMixin):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "workspace_id", name="uq_membership_user_workspace"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="owner", nullable=False)
    # owner | manager | editor | accountant | viewer | operator
    grants_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class CreatorProfile(Base, TimestampMixin):
    __tablename__ = "creator_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    handles_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    primary_platform: Mapped[str] = mapped_column(String(64), default="instagram", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="onboarding", nullable=False)  # onboarding | active | archived
    early_signal_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    refresh_cadence_hours: Mapped[int] = mapped_column(Integer, default=2, nullable=False)


# ---------------------------------------------------------------------------
# 2. Persona & Search Intent
# ---------------------------------------------------------------------------
class OnboardingAnswer(Base, TimestampMixin):
    __tablename__ = "onboarding_answers"
    __table_args__ = (
        UniqueConstraint("creator_profile_id", "step", name="uq_onboarding_profile_step"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    answer_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    provenance: Mapped[str] = mapped_column(String(64), default="creator_answer", nullable=False)


class PersonaVersion(Base, TimestampMixin):
    __tablename__ = "persona_versions"
    __table_args__ = (
        UniqueConstraint("creator_profile_id", "version", name="uq_persona_profile_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    observed_findings_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SearchQuery(Base, TimestampMixin):
    __tablename__ = "search_queries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    persona_version: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    bucket: Mapped[str] = mapped_column(String(32), default="core", nullable=False)  # core | adjacent | exploratory
    pillar_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cursor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


# ---------------------------------------------------------------------------
# 3. Integrations, Encrypted API Keys & Capability Contracts
# ---------------------------------------------------------------------------
class ProviderConnection(Base, TimestampMixin):
    __tablename__ = "provider_connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "provider", name="uq_workspace_provider"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str | None] = mapped_column(ForeignKey("creator_profiles.id", ondelete="SET NULL"), nullable=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    # jev | gemini | openai | youtube | instagram_owned | instagram_discovery | github | rss | hackernews | arxiv | x | reddit | tiktok | resend | s3
    category: Mapped[str] = mapped_column(String(32), default="discovery", nullable=False)  # ai | discovery | owned | email | storage
    state: Mapped[str] = mapped_column(String(32), default="not_configured", nullable=False)
    # not_configured | pending_approval | active | limited | rate_limited | expired | disabled | error
    encrypted_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    secret_key_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    masked_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # model IDs, RSS URLs, endpoints, budgets
    capabilities_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    daily_budget_limit: Mapped[int] = mapped_column(Integer, default=1000, nullable=False)
    daily_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# ---------------------------------------------------------------------------
# 4. Research Evidence & Content Items (144-hour strict window)
# ---------------------------------------------------------------------------
class ContentItem(Base, TimestampMixin):
    __tablename__ = "content_items"
    __table_args__ = (
        UniqueConstraint("workspace_id", "provider", "native_id", name="uq_content_ws_provider_native"),
        Index("ix_content_ws_profile_pub", "workspace_id", "creator_profile_id", "published_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    native_id: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    access_method: Mapped[str] = mapped_column(String(64), default="official_api", nullable=False)
    use_policy: Mapped[str] = mapped_column(String(64), default="standard", nullable=False)
    # standard | raw_reference_only | context_only | quarantined
    raw_metrics_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    metric_definitions_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    retention_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MetricObservation(Base):
    __tablename__ = "metric_observations"
    __table_args__ = (Index("ix_metric_obs_item_time", "content_item_id", "observed_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    content_item_id: Mapped[str] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric(18, 4), nullable=True)
    unit: Mapped[str] = mapped_column(String(32), default="count", nullable=False)
    scope: Mapped[str] = mapped_column(String(32), default="public", nullable=False)
    collection_method: Mapped[str] = mapped_column(String(64), default="official_api", nullable=False)
    definition_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)


# ---------------------------------------------------------------------------
# 5. Topics, Candidates, Decisions (Jev) & Independent Validations
# ---------------------------------------------------------------------------
class Candidate(Base, TimestampMixin):
    __tablename__ = "candidates"
    __table_args__ = (
        Index("ix_candidates_profile_state", "creator_profile_id", "state", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    persona_version: Mapped[int] = mapped_column(Integer, nullable=False)
    event_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    pillar_id: Mapped[str] = mapped_column(String(64), default="general", nullable=False)
    lane: Mapped[str] = mapped_column(String(32), default="proven_performance", nullable=False)
    # proven_performance | early_signal
    title: Mapped[str] = mapped_column(Text, nullable=False)
    why_now: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recommended_angle: Mapped[str] = mapped_column(Text, default="", nullable=False)
    pattern_hypothesis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    effort_estimate: Mapped[str] = mapped_column(String(64), default="45 min", nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    # pending | shortlisted | validated | rejected | expired | saved | dismissed
    evidence_ids_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    claims_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    features_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    earliest_evidence_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shortlist_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    validator_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    validator_reliability: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    validator_confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    hard_gates_passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rejection_reasons_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    limitations_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    is_saved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class DecisionRun(Base, TimestampMixin):
    __tablename__ = "decision_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True, nullable=False)
    engine_name: Mapped[str] = mapped_column(String(64), default="jev", nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dimensions_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    confidence_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    shortlist_score: Mapped[Decimal] = mapped_column(Numeric(6, 3), nullable=False)
    provider_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    usage_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class ValidationRecord(Base, TimestampMixin):
    __tablename__ = "validations"
    __table_args__ = (
        CheckConstraint("final_score >= 0 AND final_score <= 10", name="ck_validation_score_bounds"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True, nullable=False)
    validator_model: Mapped[str] = mapped_column(String(128), nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    hard_gates_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    dimensions_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    final_score: Mapped[Decimal] = mapped_column(Numeric(6, 3), nullable=False)
    reliability_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    qualified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reasons_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    limitations_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 6. Delivery: Snapshots, Briefs, Production & Feedback
# ---------------------------------------------------------------------------
class RecommendationSnapshot(Base, TimestampMixin):
    __tablename__ = "recommendation_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    persona_version: Mapped[int] = mapped_column(Integer, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    next_refresh_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_eligibility_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    state: Mapped[str] = mapped_column(String(32), default="active", nullable=False)  # active | superseded | degraded | fixture_only
    coverage_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    lease_fence_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class RecommendationItem(Base, TimestampMixin):
    __tablename__ = "recommendation_items"
    __table_args__ = (UniqueConstraint("snapshot_id", "rank", name="uq_snapshot_rank"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("recommendation_snapshots.id", ondelete="CASCADE"), index=True, nullable=False)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    brief_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class Brief(Base, TimestampMixin):
    __tablename__ = "briefs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    spoken_language: Mapped[str] = mapped_column(String(32), default="en", nullable=False)
    written_script: Mapped[str] = mapped_column(String(32), default="Latin", nullable=False)
    hook_options_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    selected_hook: Mapped[str] = mapped_column(Text, default="", nullable=False)
    outline_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    visual_ideas_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    cta: Mapped[str] = mapped_column(Text, default="", nullable=False)
    claims_to_verify_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    creator_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    model_used: Mapped[str] = mapped_column(String(128), default="deterministic_template", nullable=False)
    is_ready: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ProductionItem(Base, TimestampMixin):
    __tablename__ = "production_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    candidate_id: Mapped[str | None] = mapped_column(ForeignKey("candidates.id", ondelete="SET NULL"), nullable=True)
    brief_id: Mapped[str | None] = mapped_column(ForeignKey("briefs.id", ondelete="SET NULL"), nullable=True)
    deal_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="selected", nullable=False)
    # selected | researching | scripting | ready_to_record | editing | scheduled | published | paused | abandoned
    owner_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    planned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    published_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class UserFeedback(Base, TimestampMixin):
    __tablename__ = "user_feedback"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)  # save | dismiss | useful | report_evidence
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)


# ---------------------------------------------------------------------------
# 7. Learning, Published Posts & Manual Instagram Imports
# ---------------------------------------------------------------------------
class PublishedPost(Base, TimestampMixin):
    __tablename__ = "published_posts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(32), default="instagram", nullable=False)
    native_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    linked_candidate_id: Mapped[str | None] = mapped_column(ForeignKey("candidates.id", ondelete="SET NULL"), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    title_or_hook: Mapped[str] = mapped_column(Text, default="", nullable=False)
    pillar_id: Mapped[str] = mapped_column(String(64), default="general", nullable=False)
    content_format: Mapped[str] = mapped_column(String(32), default="reel", nullable=False)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    distribution_type: Mapped[str] = mapped_column(String(32), default="organic", nullable=False)
    # organic | sponsored | boosted | collab
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="manual_import", nullable=False)  # manual_import | oauth_sync | manual_entry
    provenance_label: Mapped[str] = mapped_column(String(64), default="caption_and_metrics_import", nullable=False)


class LearningProposal(Base, TimestampMixin):
    __tablename__ = "learning_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    changes_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    uncertainty_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)  # pending | approved | rejected
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 8. Brand Revenue CRM: Brands, Agencies, Contacts, Deals, Deliverables
# ---------------------------------------------------------------------------
class Brand(Base, TimestampMixin):
    __tablename__ = "brands"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    website: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Agency(Base, TimestampMixin):
    __tablename__ = "agencies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    gstin_or_tax_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    billing_address: Mapped[str] = mapped_column(Text, default="", nullable=False)
    state_or_country: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    typical_terms_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Contact(Base, TimestampMixin):
    __tablename__ = "contacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)  # brand | agency
    entity_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Deal(Base, TimestampMixin):
    __tablename__ = "deals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str] = mapped_column(ForeignKey("creator_profiles.id", ondelete="CASCADE"), index=True, nullable=False)
    brand_id: Mapped[str] = mapped_column(ForeignKey("brands.id", ondelete="RESTRICT"), index=True, nullable=False)
    payer_agency_id: Mapped[str | None] = mapped_column(ForeignKey("agencies.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    base_fee_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)  # integer minor units (paise/cents)
    pipeline_state: Mapped[str] = mapped_column(String(32), default="lead", nullable=False)
    # lead | negotiating | agreed | in_production | submitted | approved | live | completed | cancelled | disputed
    terms_anchor_type: Mapped[str] = mapped_column(String(32), default="invoice_issue", nullable=False)
    # invoice_issue | invoice_acceptance | brand_approval | post_live | explicit_date
    terms_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    tax_config_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    rights_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    campaign_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    campaign_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Deliverable(Base, TimestampMixin):
    __tablename__ = "deliverables"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), index=True, nullable=False)
    deliverable_type: Mapped[str] = mapped_column(String(64), default="reel", nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    approval_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    rights_expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="planned", nullable=False)
    # planned | in_progress | submitted | approved | live
    live_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    proof_note: Mapped[str] = mapped_column(Text, default="", nullable=False)


# ---------------------------------------------------------------------------
# 9. Brand Revenue Finance: Seller Profiles, Invoices, Ledger & Allocations
# ---------------------------------------------------------------------------
class SellerProfile(Base, TimestampMixin):
    __tablename__ = "seller_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    gstin_or_tax_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    address: Mapped[str] = mapped_column(Text, default="", nullable=False)
    state_or_country: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    encrypted_bank_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    invoice_prefix: Mapped[str] = mapped_column(String(32), default="CB", nullable=False)
    is_statutory_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Invoice(Base, TimestampMixin):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("workspace_id", "invoice_number", "financial_year", name="uq_invoice_ws_num_fy"),
        Index("ix_invoice_ws_status_due", "workspace_id", "financial_status", "due_date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="RESTRICT"), index=True, nullable=False)
    seller_profile_id: Mapped[str | None] = mapped_column(ForeignKey("seller_profiles.id", ondelete="SET NULL"), nullable=True)
    invoice_number: Mapped[str] = mapped_column(String(64), nullable=False)
    financial_year: Mapped[str] = mapped_column(String(16), nullable=False)  # e.g. 2026-27
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    financial_status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    # draft | issued | partially_settled | settled | overdue | disputed | void
    taxable_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    rounding_adjustment_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    gross_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    tax_components_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    lines_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    seller_snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    recipient_snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    terms_anchor_type: Mapped[str] = mapped_column(String(32), default="invoice_issue", nullable=False)
    anchor_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    terms_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    schedule_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class PaymentEvent(Base, TimestampMixin):
    __tablename__ = "payment_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), default="receipt", nullable=False)  # receipt | refund | reversal
    payer_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    receipt_date: Mapped[date] = mapped_column(Date, nullable=False)
    bank_reference: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reversed_event_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class PaymentAllocation(Base, TimestampMixin):
    __tablename__ = "payment_allocations"
    __table_args__ = (CheckConstraint("amount_minor >= 0", name="ck_alloc_nonnegative"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    payment_event_id: Mapped[str] = mapped_column(ForeignKey("payment_events.id", ondelete="RESTRICT"), index=True, nullable=False)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)


class InvoiceAdjustment(Base, TimestampMixin):
    """Covers credit_note (C), withholding_credit/TDS (T), and settlement_adjustment (A)."""
    __tablename__ = "invoice_adjustments"
    __table_args__ = (CheckConstraint("amount_minor >= 0", name="ck_adj_nonnegative"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # credit_note | withholding_credit | settlement_adjustment
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="accepted", nullable=False)  # pending | accepted | rejected
    reference: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 10. Reminders, Outbox, Jobs, Usage, Idempotency & Audit
# ---------------------------------------------------------------------------
class ReminderOccurrence(Base, TimestampMixin):
    __tablename__ = "reminder_occurrences"
    __table_args__ = (UniqueConstraint("unique_key", name="uq_reminder_unique_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True, nullable=False)
    unique_key: Mapped[str] = mapped_column(String(255), nullable=False)
    schedule_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    reminder_kind: Mapped[str] = mapped_column(String(32), default="internal", nullable=False)  # internal | external_draft | external_auto
    channel: Mapped[str] = mapped_column(String(32), default="email", nullable=False)
    recipient: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    subject: Mapped[str] = mapped_column(Text, default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    # draft | approved | sent | delivered | bounced | failed | delivery_unknown | paused | cancelled
    provider_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)


class ScheduledJob(Base, TimestampMixin):
    __tablename__ = "scheduled_jobs"
    __table_args__ = (Index("ix_jobs_state_due", "state", "due_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    queue: Mapped[str] = mapped_column(String(32), default="intelligence", nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    # pending | leased | running | succeeded | retry_wait | failed | cancelled | delivery_unknown
    fencing_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class OutboxEvent(Base, TimestampMixin):
    __tablename__ = "outbox_events"
    __table_args__ = (Index("ix_outbox_state_created", "state", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    event_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IdempotencyRecord(Base, TimestampMixin):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("workspace_id", "route", "idempotency_key", name="uq_idem_ws_route_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    route: Mapped[str] = mapped_column(String(200), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class UsageEvent(Base, TimestampMixin):
    __tablename__ = "usage_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    creator_profile_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    units: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    cost_micro_usd: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)


class AuditEvent(Base, TimestampMixin):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    redacted_diff_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class Notification(Base, TimestampMixin):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


# List of all tenant-scoped tables that receive PostgreSQL Row-Level Security (RLS)
TENANT_TABLES = [
    "creator_profiles",
    "onboarding_answers",
    "persona_versions",
    "search_queries",
    "provider_connections",
    "content_items",
    "metric_observations",
    "candidates",
    "decision_runs",
    "validations",
    "recommendation_snapshots",
    "recommendation_items",
    "briefs",
    "production_items",
    "user_feedback",
    "published_posts",
    "learning_proposals",
    "brands",
    "agencies",
    "contacts",
    "deals",
    "deliverables",
    "seller_profiles",
    "invoices",
    "payment_events",
    "payment_allocations",
    "invoice_adjustments",
    "reminder_occurrences",
    "scheduled_jobs",
    "outbox_events",
    "idempotency_records",
    "usage_events",
    "audit_events",
    "notifications",
]
