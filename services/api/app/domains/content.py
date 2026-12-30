from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import io
import json
import re
import statistics

from fastapi import APIRouter, Depends, File, Header, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.engines import DecisionRequest, GeminiBriefWriter, GeminiValidatorAgent, JevDecisionEngine
from app.ai.laya_tuner import (
    build_persona_rubric,
    load_laya_calibration,
    tune_calibration_from_signal,
)
from app.ai.gates import (
    FRESHNESS_WINDOW_HOURS,
    RankableCandidate,
    check_text_exclusions,
    ensure_utc,
    is_candidate_qualified,
    is_reference_eligible,
    select_diverse_top,
)
from app.connectors.sources import run_all_active_collectors
from app.core.deps import AuthContext, get_current_auth, record_audit, require_workspace_access
from app.core.security import generate_token
from app.db.models import (
    Brief,
    Candidate,
    ContentItem,
    CreatorProfile,
    DecisionRun,
    LearningProposal,
    Notification,
    OnboardingAnswer,
    OutboxEvent,
    PersonaVersion,
    ProductionItem,
    ProviderConnection,
    PublishedPost,
    RecommendationItem,
    RecommendationSnapshot,
    ScheduledJob,
    SearchQuery,
    UserFeedback,
    ValidationRecord,
)
from app.db.session import get_db
from app.domains.credits import (
    finalize_ai_credit,
    get_user_credit_summary,
    refund_ai_credit,
    reserve_ai_credit,
)
from app.domains.settings import get_workspace_secret

router = APIRouter(tags=["content-intelligence"])


class OnboardingStepPayload(BaseModel):
    answer: dict
    provenance: str = "creator_answer"


class ApprovePersonaPayload(BaseModel):
    config: dict


class FeedbackPayload(BaseModel):
    action: str  # save | dismiss | useful | report_evidence
    reason: str = ""
    rating: int | None = None


class CreateBriefPayload(BaseModel):
    custom_angle: str | None = None
    duration_label: str = "60 seconds"
    platform: str = "Instagram Reel"


class UpdateBriefPayload(BaseModel):
    selected_hook: str | None = None
    outline: list[str] | None = None
    visual_ideas: list[str] | None = None
    cta: str | None = None
    creator_notes: str | None = None
    is_ready: bool | None = None


class ProductionCreatePayload(BaseModel):
    candidate_id: str | None = None
    brief_id: str | None = None
    deal_id: str | None = None
    title: str
    state: str = "selected"
    owner_name: str = ""
    priority: str = "medium"
    planned_date: str | None = None
    notes: str = ""


class ProductionUpdatePayload(BaseModel):
    state: str | None = None
    owner_name: str | None = None
    priority: str | None = None
    planned_date: str | None = None
    published_url: str | None = None
    notes: str | None = None


class PublishedPostCreatePayload(BaseModel):
    platform: str = "instagram"
    native_id: str = ""
    url: str = ""
    linked_candidate_id: str | None = None
    published_at: str | None = None
    title_or_hook: str
    pillar_id: str = "general"
    content_format: str = "reel"
    duration_seconds: int | None = None
    distribution_type: str = "organic"
    metrics: dict = Field(default_factory=dict)
    source: str = "manual_entry"


class InstagramImportCommitPayload(BaseModel):
    rows: list[dict]


def _get_profile(db: Session, workspace_id: str, profile_id: str) -> CreatorProfile:
    p = db.scalar(
        select(CreatorProfile).where(CreatorProfile.id == profile_id, CreatorProfile.workspace_id == workspace_id)
    )
    if not p:
        raise HTTPException(status_code=404, detail="Creator profile not found")
    return p


def _analyze_owned_posts(posts: list[PublishedPost]) -> dict:
    if not posts:
        return {
            "post_count": 0,
            "baseline_target": 20,
            "uncertainty": "No owned posts imported yet. Upload your Instagram CSV/JSON export to compute observed baselines and forecasts.",
            "pillars": {},
            "formats": {},
            "median_views": None,
            "median_saves": None,
            "median_shares": None,
            "forecast_note": "Import at least 10-20 posts for reliable baseline forecasting.",
        }
    views = [float(p.metrics_json["views"]) for p in posts if isinstance(p.metrics_json.get("views"), (int, float))]
    saves = [float(p.metrics_json["saves"]) for p in posts if isinstance(p.metrics_json.get("saves"), (int, float))]
    shares = [float(p.metrics_json["shares"]) for p in posts if isinstance(p.metrics_json.get("shares"), (int, float))]
    pillars: dict[str, int] = {}
    formats: dict[str, int] = {}
    for p in posts:
        pillars[p.pillar_id] = pillars.get(p.pillar_id, 0) + 1
        formats[p.content_format] = formats.get(p.content_format, 0) + 1

    med_views = round(statistics.median(views), 1) if views else None
    med_saves = round(statistics.median(saves), 1) if saves else None
    med_shares = round(statistics.median(shares), 1) if shares else None
    sample_n = len(posts)
    uncertainty = (
        "Sufficient baseline sample (>=20 comparable posts)."
        if sample_n >= 20
        else f"Shrunken prior: {sample_n}/20 comparable posts imported; confidence grows as more posts are logged."
    )
    return {
        "post_count": sample_n,
        "baseline_target": 20,
        "uncertainty": uncertainty,
        "pillars": pillars,
        "formats": formats,
        "median_views": med_views,
        "median_saves": med_saves,
        "median_shares": med_shares,
        "provenance": "caption_and_metrics_import (no raw video watch/transcript retention assumed unless supplied)",
        "forecast_note": (
            f"Based on {sample_n} imported organic/tracked posts, median expected baseline is "
            f"{med_views if med_views is not None else 'N/A'} views. Focus on top-performing pillars while keeping 10-20% controlled exploration."
        ),
    }


# ---------------------------------------------------------------------------
# Persona Onboarding & Versioning
# ---------------------------------------------------------------------------
@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/onboarding")
def get_onboarding(
    workspace_id: str,
    profile_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    _get_profile(db, workspace_id, profile_id)
    answers = db.scalars(
        select(OnboardingAnswer)
        .where(OnboardingAnswer.creator_profile_id == profile_id)
        .order_by(OnboardingAnswer.step)
    ).all()
    posts = db.scalars(select(PublishedPost).where(PublishedPost.creator_profile_id == profile_id)).all()
    return {
        "steps": {str(a.step): {"answer": a.answer_json, "provenance": a.provenance} for a in answers},
        "observed_account_findings": _analyze_owned_posts(posts),
    }


@router.put("/workspaces/{workspace_id}/profiles/{profile_id}/onboarding/{step}")
def save_onboarding_step(
    workspace_id: str,
    profile_id: str,
    step: int,
    payload: OnboardingStepPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    _get_profile(db, workspace_id, profile_id)
    if not (1 <= step <= 10):
        raise HTTPException(status_code=400, detail="Step must be between 1 and 10")
    existing = db.scalar(
        select(OnboardingAnswer).where(
            OnboardingAnswer.creator_profile_id == profile_id,
            OnboardingAnswer.step == step,
        )
    )
    if existing:
        existing.answer_json = payload.answer
        existing.provenance = payload.provenance
    else:
        db.add(
            OnboardingAnswer(
                workspace_id=workspace_id,
                creator_profile_id=profile_id,
                step=step,
                answer_json=payload.answer,
                provenance=payload.provenance,
            )
        )
    db.commit()
    return {"step": step, "saved": True}


@router.post("/workspaces/{workspace_id}/profiles/{profile_id}/persona/approve")
def approve_persona(
    workspace_id: str,
    profile_id: str,
    payload: ApprovePersonaPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager"})
    profile = _get_profile(db, workspace_id, profile_id)

    prev = db.scalars(
        select(PersonaVersion)
        .where(PersonaVersion.creator_profile_id == profile_id)
        .order_by(PersonaVersion.version.desc())
    ).all()
    next_ver = (prev[0].version + 1) if prev else 1
    for p in prev:
        p.is_active = False

    posts = db.scalars(select(PublishedPost).where(PublishedPost.creator_profile_id == profile_id)).all()
    now = datetime.now(timezone.utc)
    cfg = dict(payload.config)
    cfg["schema_version"] = 1
    cfg["creator_profile_id"] = profile_id
    cfg["persona_version"] = next_ver
    cfg["approved_at"] = now.isoformat()

    observed = _analyze_owned_posts(posts)
    prior_cal = load_laya_calibration(prev[0].observed_findings_json if prev else None)
    observed["laya_calibration"] = prior_cal

    pv = PersonaVersion(
        workspace_id=workspace_id,
        creator_profile_id=profile_id,
        version=next_ver,
        config_json=cfg,
        observed_findings_json=observed,
        approved_at=now,
        approved_by=auth.user.id,
        is_active=True,
    )
    db.add(pv)
    db.flush()
    profile.state = "active"

    # Regenerate search queries (70% core, 20% adjacent, 10% exploratory)
    old_qs = db.scalars(select(SearchQuery).where(SearchQuery.creator_profile_id == profile_id, SearchQuery.is_active == True)).all()
    for oq in old_qs:
        oq.is_active = False
    pillars = cfg.get("pillars", [{"id": "ai_tools", "weight": 0.5}, {"id": "ai_hardware", "weight": 0.5}])
    for idx, pil in enumerate(pillars):
        pid = pil.get("id", f"pillar_{idx}")
        label = pid.replace("_", " ")
        db.add(
            SearchQuery(
                workspace_id=workspace_id,
                creator_profile_id=profile_id,
                persona_version=next_ver,
                provider="all_active",
                query_text=label,
                bucket="core" if idx < 3 else "adjacent",
                pillar_id=pid,
                language="en",
                reason=f"Core pillar query for {pid}",
                due_at=now,
            )
        )

    db.add(
        OutboxEvent(
            workspace_id=workspace_id,
            event_key=f"persona.approved:{profile_id}:v{next_ver}",
            event_type="persona.approved",
            payload_json={"profile_id": profile_id, "persona_version": next_ver},
        )
    )
    record_audit(db, workspace_id, auth.user.id, "persona.approved", "persona_version", pv.id, {"version": next_ver})
    db.commit()
    return {"id": pv.id, "version": pv.version, "config": pv.config_json, "observed_findings": pv.observed_findings_json}


@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/persona/versions")
def list_persona_versions(
    workspace_id: str,
    profile_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    _get_profile(db, workspace_id, profile_id)
    versions = db.scalars(
        select(PersonaVersion)
        .where(PersonaVersion.creator_profile_id == profile_id)
        .order_by(PersonaVersion.version.desc())
    ).all()
    return [
        {
            "id": v.id,
            "version": v.version,
            "is_active": v.is_active,
            "approved_at": v.approved_at.isoformat() if v.approved_at else None,
            "config": v.config_json,
            "observed_findings": v.observed_findings_json,
        }
        for v in versions
    ]


# ---------------------------------------------------------------------------
# Manual Instagram CSV/JSON Import & Analysis
# ---------------------------------------------------------------------------
@router.get("/imports/instagram-template")
def download_instagram_template():
    csv_body = (
        "published_at,title_or_hook,pillar_id,content_format,duration_seconds,distribution_type,views,likes,comments,shares,saves,url\n"
        "2026-12-10T10:00:00Z,Why smaller AI chips matter for phones,ai_hardware,reel,58,organic,84200,5120,184,940,1620,https://instagram.com/reel/example1\n"
        "2026-12-14T11:30:00Z,3 free local AI tools for students,ai_tools,reel,64,organic,112500,7400,310,1450,2890,https://instagram.com/reel/example2\n"
    )
    return Response(
        content=csv_body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="creator_brahma_instagram_template.csv"'},
    )


@router.post("/workspaces/{workspace_id}/profiles/{profile_id}/imports/instagram/preview")
async def preview_instagram_import(
    workspace_id: str,
    profile_id: str,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    _get_profile(db, workspace_id, profile_id)
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File exceeds 5 MB limit")

    text = raw.decode("utf-8-sig", errors="replace")
    parsed_rows: list[dict] = []
    errors: list[str] = []

    if (file.filename or "").lower().endswith(".json"):
        data = json.loads(text)
        if not isinstance(data, list):
            raise HTTPException(status_code=400, detail="JSON import must be an array of post objects")
        parsed_rows = data
    else:
        reader = csv.DictReader(io.StringIO(text))
        for idx, row in enumerate(reader, start=2):
            title = (row.get("title_or_hook") or row.get("caption") or row.get("Title") or "").strip()
            if not title:
                errors.append(f"Row {idx}: missing title_or_hook/caption")
                continue
            metrics = {}
            for mkey in ("views", "plays", "reach", "likes", "comments", "shares", "saves"):
                val = row.get(mkey) or row.get(mkey.capitalize())
                if val is not None and str(val).strip() != "":
                    try:
                        metrics[mkey] = float(str(val).replace(",", "").strip())
                    except ValueError:
                        errors.append(f"Row {idx}: invalid numeric {mkey}={val}")
            parsed_rows.append(
                {
                    "published_at": (row.get("published_at") or row.get("date") or datetime.now(timezone.utc).isoformat()).strip(),
                    "title_or_hook": title,
                    "pillar_id": (row.get("pillar_id") or "general").strip(),
                    "content_format": (row.get("content_format") or "reel").strip().lower(),
                    "duration_seconds": int(row["duration_seconds"]) if row.get("duration_seconds", "").strip().isdigit() else None,
                    "distribution_type": (row.get("distribution_type") or "organic").strip().lower(),
                    "url": (row.get("url") or "").strip(),
                    "metrics": metrics,
                }
            )

    return {
        "filename": file.filename,
        "valid_count": len(parsed_rows),
        "errors": errors[:25],
        "preview": parsed_rows[:50],
    }


@router.post("/workspaces/{workspace_id}/profiles/{profile_id}/imports/instagram/commit")
def commit_instagram_import(
    workspace_id: str,
    profile_id: str,
    payload: InstagramImportCommitPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    _get_profile(db, workspace_id, profile_id)
    inserted = 0
    for r in payload.rows:
        pub_raw = r.get("published_at")
        try:
            pub_dt = datetime.fromisoformat(str(pub_raw).replace("Z", "+00:00")) if pub_raw else datetime.now(timezone.utc)
        except ValueError:
            pub_dt = datetime.now(timezone.utc)
        native_id = r.get("native_id") or hashlib.sha256(f"{r.get('title_or_hook','')}|{pub_dt.isoformat()}".encode()).hexdigest()[:24]
        exists = db.scalar(
            select(PublishedPost).where(
                PublishedPost.creator_profile_id == profile_id,
                PublishedPost.native_id == native_id,
            )
        )
        if exists:
            continue
        db.add(
            PublishedPost(
                workspace_id=workspace_id,
                creator_profile_id=profile_id,
                platform="instagram",
                native_id=native_id,
                url=r.get("url", ""),
                published_at=pub_dt,
                title_or_hook=r.get("title_or_hook", "Imported Post"),
                pillar_id=r.get("pillar_id", "general"),
                content_format=r.get("content_format", "reel"),
                duration_seconds=r.get("duration_seconds"),
                distribution_type=r.get("distribution_type", "organic"),
                metrics_json=r.get("metrics", {}),
                source="manual_import",
                provenance_label="instagram_csv_manual_import",
            )
        )
        inserted += 1
    db.flush()
    all_posts = db.scalars(select(PublishedPost).where(PublishedPost.creator_profile_id == profile_id)).all()
    analysis = _analyze_owned_posts(all_posts)
    record_audit(db, workspace_id, auth.user.id, "instagram.import_committed", "creator_profile", profile_id, {"inserted": inserted})
    db.commit()
    return {"inserted": inserted, "total_posts": len(all_posts), "analysis": analysis}


# ---------------------------------------------------------------------------
# Event Clustering, Noise Filtering & Trending Pre-Triage Helpers
# ---------------------------------------------------------------------------
_CLUSTER_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "after",
    "about", "your", "their", "have", "will", "what", "when", "where", "how",
    "why", "are", "was", "were", "can", "could", "would", "should", "says",
    "said", "new", "more", "most", "top", "best", "year", "years", "2026", "2027",
    "news", "report", "update", "just", "here", "than", "now", "not", "all",
}
_NOISE_TITLE_RE = re.compile(
    r"(?:\b(b\d{4,}|nightly|rc\d+|canary)\b|\b\d+\s+ai\s+stock\b|\bstock\s+that\s+could\b|\bstool\s+test\b|\bgta\s*6\b|\bvirtua\s+fighter\b)",
    re.IGNORECASE,
)


def _strip_publisher_suffix(title: str) -> str:
    # Google News appends " - Publisher Name" or " | Publisher Name"
    cleaned = re.split(r"\s+[-|—]\s+[^-|—]{2,45}$", (title or "").strip())[0]
    return cleaned.strip() or (title or "").strip()


def _title_tokens(title: str) -> set[str]:
    base = _strip_publisher_suffix(title).lower()
    raw = re.findall(r"[a-z0-9][a-z0-9+.-]{1,}", base)
    return {t for t in raw if len(t) >= 3 and t not in _CLUSTER_STOPWORDS}


def _cluster_content_items(items: list[ContentItem]) -> list[list[ContentItem]]:
    """
    Group fresh 144h ContentItems covering the SAME real-world event across independent outlets
    (BUILD_PLAN Section 4 & 5: semantic/entity event deduplication + multi-source corroboration).
    """
    clusters: list[tuple[set[str], list[ContentItem]]] = []
    for item in items:
        toks = _title_tokens(item.title)
        matched_idx: int | None = None
        if len(toks) >= 2:
            for idx, (ctoks, citems) in enumerate(clusters):
                if not ctoks:
                    continue
                inter = toks & ctoks
                if len(inter) < 2:
                    continue
                union = toks | ctoks
                jaccard = len(inter) / max(len(union), 1)
                overlap_min = len(inter) / max(min(len(toks), len(ctoks)), 1)
                if jaccard >= 0.42 or (len(inter) >= 3 and overlap_min >= 0.6):
                    matched_idx = idx
                    break
        if matched_idx is not None:
            ctoks, citems = clusters[matched_idx]
            citems.append(item)
            clusters[matched_idx] = (ctoks | toks, citems)
        else:
            clusters.append((toks, [item]))
    return [citems for _, citems in clusters]


def _persona_keyword_bank(persona: dict) -> set[str]:
    parts: list[str] = [str(persona.get("desired_positioning") or "")]
    for p in persona.get("pillars") or []:
        if isinstance(p, dict) and p.get("id"):
            parts.append(str(p["id"]).replace("_", " "))
    for reg in (persona.get("audience") or {}).get("regions") or []:
        if str(reg).upper() == "IN":
            parts.append("india indian bengaluru hyderabad mumbai delhi")
        elif str(reg).upper() == "US":
            parts.append("us america silicon valley")
    tokens = set(re.findall(r"[a-z0-9]{2,}", " ".join(parts).lower()))
    # Expand common creator domain synonyms so matching works across niches
    if tokens & {"ai", "tech", "technology", "startups", "startup", "hardware", "coding"}:
        tokens |= {
            "ai", "openai", "anthropic", "claude", "gemini", "google", "nvidia",
            "apple", "meta", "microsoft", "deepseek", "llm", "agent", "agents",
            "chip", "chips", "semiconductor", "gpu", "startup", "startups",
            "funding", "billion", "million", "launch", "launched", "robot",
            "robotics", "smartphone", "iphone", "android", "cloud", "model",
            "tech", "technology", "software", "cyber", "quantum", "data",
        }
    return tokens - _CLUSTER_STOPWORDS


def _compute_pretriage_priority(
    cluster_items: list[ContentItem],
    persona_keywords: set[str],
    now: datetime,
) -> float:
    """
    Fast deterministic pre-triage priority over ALL 144h fresh clusters (before Laya/Validator)
    so Laya and Gemini evaluate the HIGHEST-SIGNAL, most trending, most persona-relevant stories
    first instead of random low-value items. Uses ONLY permitted signals.
    """
    lead = cluster_items[0]
    combined_text = " ".join(f"{it.title} {it.excerpt[:300]}" for it in cluster_items[:3]).lower()
    text_tokens = set(re.findall(r"[a-z0-9]{2,}", combined_text))

    # 1. Persona relevance (strongest filter so off-niche noise sinks to bottom)
    hits = len(text_tokens & persona_keywords)
    relevance_score = min(hits * 0.9, 4.5)

    # 2. Multi-source independent corroboration (real trending signal!)
    distinct_authors = {
        (it.author or it.provider or "").strip().lower()
        for it in cluster_items
        if (it.author or it.provider)
    }
    corroboration_boost = min(max(len(distinct_authors) - 1, 0) * 2.2, 4.4)

    # 3. Source-local permitted momentum (HN upvotes/comments or Google Trends volume)
    momentum_boost = 0.0
    for it in cluster_items:
        m = it.raw_metrics_json or {}
        if it.provider == "hackernews":
            pts = int(m.get("hn_points") or 0)
            cmts = int(m.get("hn_comments") or 0)
            if pts >= 250 or cmts >= 150:
                momentum_boost = max(momentum_boost, 2.4)
            elif pts >= 100 or cmts >= 60:
                momentum_boost = max(momentum_boost, 1.4)
        elif it.provider == "google_trends":
            searches = int(m.get("trend_searches") or 0)
            momentum_boost = max(momentum_boost, 2.5 if searches >= 20000 else 1.5)

    # 4. Recency within 144h (strongly favor last 24-48h "today" breaking stories)
    pub = ensure_utc(lead.published_at) or now
    age_hours = max((now - pub).total_seconds() / 3600.0, 0.0)
    if age_hours <= 24:
        recency_boost = 2.0
    elif age_hours <= 48:
        recency_boost = 1.4
    elif age_hours <= 72:
        recency_boost = 0.8
    else:
        recency_boost = 0.2

    # 5. Source editorial quality weight (favor consumer/creator news & official blogs over dry raw commits/papers)
    provider_weights = {
        "google_news": 1.4,
        "google_trends": 1.3,
        "rss": 1.3,
        "hackernews": 0.9,
        "github": 0.1,
        "arxiv": -0.4,
    }
    provider_boost = max(provider_weights.get(it.provider, 0.5) for it in cluster_items)

    # 6. Anti-noise penalty for nightly builds, stock-pick clickbait, or zero-relevance items
    penalty = 0.0
    if _NOISE_TITLE_RE.search(lead.title or ""):
        penalty += 5.0
    if hits == 0:
        penalty += 3.5

    return round(relevance_score + corroboration_boost + momentum_boost + recency_boost + provider_boost - penalty, 3)


# ---------------------------------------------------------------------------
# Live Research, 144h Gates, Jev + Independent Validator + Atomic Snapshot
# ---------------------------------------------------------------------------
def execute_research_refresh(db: Session, workspace_id: str, profile_id: str) -> dict:
    """
    Runs the full pipeline synchronously (or via Celery worker):
    1. Load approved persona
    2. Collect fresh 144h items from persona-driven Google News, Google Trends & active providers
    3. Cluster same-event stories across independent sources + enforce 144h hard gate & exclusions
    4. Pre-triage by persona fit + multi-source trending momentum, score top uncached with Laya/Jev
    5. Independently validate top shortlisted candidates in parallel with Gemini (NEVER sees Laya score)
    6. Generate Instagram-grade briefs and atomically publish up to 10 topics with ONLY score > 5.0/10
    """
    now = datetime.now(timezone.utc)
    profile = _get_profile(db, workspace_id, profile_id)
    persona_row = db.scalar(
        select(PersonaVersion)
        .where(PersonaVersion.creator_profile_id == profile_id, PersonaVersion.is_active == True)
        .order_by(PersonaVersion.version.desc())
    )
    if not persona_row:
        return {"status": "blocked", "reason": "interview_incomplete"}

    persona = persona_row.config_json
    exclusions = persona.get("exclusions", [])
    pillars = [p.get("id", "general") for p in persona.get("pillars", [])] or ["general"]
    regions = persona.get("audience", {}).get("regions", ["IN"])
    positioning = str(persona.get("desired_positioning") or "")
    query_terms = [p.replace("_", " ") for p in pillars]

    # Step 1: Collect live evidence from persona-driven Google News, Google Trends + active connectors
    collection_report = run_all_active_collectors(db, workspace_id, profile_id, query_terms, regions, positioning)

    # Step 2: Load current 144h eligible items (up to 250 for thorough clustering & trending detection)
    cutoff = now - timedelta(hours=FRESHNESS_WINDOW_HOURS)
    items = db.scalars(
        select(ContentItem)
        .where(
            ContentItem.workspace_id == workspace_id,
            ContentItem.creator_profile_id == profile_id,
            ContentItem.is_available == True,
            ContentItem.is_synthetic == False,
            ContentItem.published_at >= cutoff,
        )
        .order_by(ContentItem.published_at.desc())
        .limit(250)
    ).all()

    jev_key, jev_cfg, _ = get_workspace_secret(db, workspace_id, "jev")
    jev_base_url = jev_cfg.get("base_url", "http://laya:8000/v1/systemone")
    jev_is_self_hosted = "laya:" in jev_base_url or "127.0.0.1" in jev_base_url or "localhost" in jev_base_url
    jev_ready = bool(jev_key) or jev_is_self_hosted
    gemini_key, gemini_cfg, _ = get_workspace_secret(db, workspace_id, "gemini")

    degraded_reasons: list[str] = []
    if not jev_ready:
        degraded_reasons.append("Decision Engine not configured in Settings -> API Keys (use http://laya:8000/v1/systemone for free self-hosted Laya or add Jev key)")
    if not gemini_key:
        degraded_reasons.append("Gemini API key (GEMINI_API_KEY) not configured in Settings -> API Keys")

    # Deterministic hard gates BEFORE clustering: 144h freshness, YouTube raw-reference isolation, exclusions
    gated_items: list[ContentItem] = []
    for item in items:
        ok, _ = is_reference_eligible(item.published_at, now, item.is_available, True)
        if not ok:
            continue
        if item.use_policy == "raw_reference_only":
            # Policy enforcement: YouTube raw references never feed derived scoring or AI payloads
            continue
        if check_text_exclusions(f"{item.title} {item.excerpt}", exclusions):
            continue
        gated_items.append(item)

    # Cluster same-event items across independent outlets and pre-rank by trending + persona fit
    persona_kw_bank = _persona_keyword_bank(persona)
    item_clusters = _cluster_content_items(gated_items)
    scored_clusters = sorted(
        [( _compute_pretriage_priority(cl, persona_kw_bank, now), cl) for cl in item_clusters],
        key=lambda pair: pair[0],
        reverse=True,
    )

    # Build/update candidates for top 45 pre-triaged clusters
    eligible_candidates: list[tuple[float, Candidate, list[ContentItem]]] = []
    for prio, cl_items in scored_clusters[:45]:
        # Pick the clearest representative item (prefer google_news / rss over raw github/arxiv)
        cl_items_sorted = sorted(
            cl_items,
            key=lambda it: (
                0 if it.provider in {"google_news", "rss", "google_trends"} else 1,
                -(ensure_utc(it.published_at) or now).timestamp(),
            ),
        )
        lead = cl_items_sorted[0]
        norm_title = _strip_publisher_suffix(lead.title)
        sig_tokens = sorted(_title_tokens(lead.title))[:6]
        event_key = hashlib.sha256(("|".join(sig_tokens) or lead.content_hash).encode()).hexdigest()[:24]

        existing_cand = db.scalar(
            select(Candidate).where(
                Candidate.creator_profile_id == profile_id,
                Candidate.event_key == event_key,
                Candidate.persona_version == persona_row.version,
            )
        )
        # Skip candidates the creator explicitly dismissed or that already failed strict validation
        if existing_cand and existing_cand.state in {"dismissed", "rejected"}:
            continue

        matched_pillar = pillars[0]
        lowered = " ".join(f"{it.title} {it.excerpt[:250]}" for it in cl_items_sorted[:3]).lower()
        best_p_hits = 0
        for pil in pillars:
            words = [w for w in pil.replace("_", " ").split() if len(w) > 2]
            p_hits = sum(1 for w in words if w in lowered)
            if p_hits > best_p_hits:
                best_p_hits = p_hits
                matched_pillar = pil

        ev_ids = [it.id for it in cl_items_sorted[:4]]
        # Earliest expiry among qualifying fresh evidence (BUILD_PLAN Section 4)
        expiries = [
            ensure_utc(it.published_at) + timedelta(hours=FRESHNESS_WINDOW_HOURS)
            for it in cl_items_sorted[:4]
            if it.published_at
        ]
        expires_at = min(expiries) if expiries else now
        distinct_sources = len({(it.author or it.provider or "").strip().lower() for it in cl_items_sorted[:4]})
        merged_features: dict = dict(lead.raw_metrics_json or {})
        merged_features["corroborating_sources"] = distinct_sources
        merged_features["primary_provider"] = lead.provider

        if not existing_cand:
            existing_cand = Candidate(
                workspace_id=workspace_id,
                creator_profile_id=profile_id,
                persona_version=persona_row.version,
                event_key=event_key,
                pillar_id=matched_pillar,
                lane="proven_performance" if (lead.raw_metrics_json or distinct_sources >= 2) else "early_signal",
                title=norm_title,
                why_now=f"Breaking across {distinct_sources} source(s) within the last 144 hours.",
                recommended_angle=f"Break down the real story and bust misconceptions behind {norm_title}.",
                evidence_ids_json=ev_ids,
                features_json=merged_features,
                input_hash=hashlib.sha256(f"{event_key}|v{persona_row.version}|{len(ev_ids)}".encode()).hexdigest(),
                earliest_evidence_expires_at=expires_at,
                state="pending",
            )
            db.add(existing_cand)
            db.flush()
        else:
            # Attach any newly discovered corroborating sources to the existing cluster
            merged_ids = list(dict.fromkeys(list(existing_cand.evidence_ids_json or []) + ev_ids))[:4]
            if len(merged_ids) > len(existing_cand.evidence_ids_json or []):
                existing_cand.evidence_ids_json = merged_ids
                existing_cand.features_json = merged_features
                existing_cand.earliest_evidence_expires_at = expires_at
        eligible_candidates.append((prio, existing_cand, cl_items_sorted[:4]))

    # Step 3: Run Per-Persona Fine-Tuned Laya/Jev + Independent Parallel Gemini Validator
    qualified_pool: list[tuple[Candidate, dict]] = []
    if jev_ready and gemini_key and eligible_candidates:
        jev = JevDecisionEngine(
            api_key=jev_key,
            base_url=jev_base_url,
            model_version=jev_cfg.get("model_version", ""),
        )
        validator = GeminiValidatorAgent(api_key=gemini_key, model=gemini_cfg.get("validator_model", "gemini-3.5-flash-lite"))
        writer = GeminiBriefWriter(api_key=gemini_key, model=gemini_cfg.get("writer_model", "gemini-3.5-flash-lite"))

        # Preserve already-validated still-eligible candidates (reuses prior valid results per BUILD_PLAN Section 5!)
        # And select top pre-triaged uncached/unvalidated candidates for fresh Laya + Validator scoring
        laya_cal = load_laya_calibration(persona_row.observed_findings_json)
        persona_rubric = build_persona_rubric(persona, laya_cal)

        # Build candidate evaluation pool: top 18 pre-triaged clusters (filtering out obvious noise unless nothing else)
        high_signal_cands = [t for t in eligible_candidates if t[0] >= 1.5]
        eval_pool = high_signal_cands[:18] if len(high_signal_cands) >= 6 else eligible_candidates[:14]

        scored_batch: list[tuple[Candidate, list[dict], dict[str, float] | None, str]] = []
        laya_calls_made = 0
        max_new_laya_calls = 7  # Balanced for 2-vCPU Laya (~65s cold, ~12s warm via cached reuse)

        for _prio, cand, ev_rows in eval_pool:
            ev_dicts = [
                {
                    "provider": e.provider,
                    "author": e.author,
                    "title": e.title,
                    "excerpt": e.excerpt,
                    "canonical_url": e.canonical_url,
                    "published_at": e.published_at.isoformat() if e.published_at else None,
                }
                for e in ev_rows
            ]
            primary_author = ev_rows[0].author if ev_rows else ""
            cand_dims: dict[str, float] | None = None
            if cand.shortlist_score is None:
                if laya_calls_made >= max_new_laya_calls:
                    continue
                try:
                    summary_blob = " | ".join(
                        f"[{e['provider']}] {e['excerpt'][:260]}" for e in ev_dicts[:2]
                    )
                    dres = jev.evaluate(
                        DecisionRequest(
                            candidate_id=cand.id,
                            persona_version=persona_row.version,
                            title=cand.title,
                            summary=summary_blob,
                            persona_summary=json.dumps(persona, ensure_ascii=False)[:1000],
                            allowed_features=cand.features_json,
                            idempotency_key=cand.input_hash[:32],
                            pillar_id=cand.pillar_id,
                            persona_rubric=persona_rubric,
                            calibration=laya_cal,
                        )
                    )
                    cand.shortlist_score = dres.shortlist_score
                    cand.state = "shortlisted"
                    cand_dims = dres.normalized_dimensions
                    laya_calls_made += 1
                    db.add(
                        DecisionRun(
                            workspace_id=workspace_id,
                            candidate_id=cand.id,
                            engine_name=dres.decision_model,
                            model_version=dres.decision_model,
                            input_hash=cand.input_hash,
                            dimensions_json=dres.normalized_dimensions,
                            confidence_json=dres.per_dimension_confidence,
                            shortlist_score=dres.shortlist_score,
                            provider_request_id=dres.provider_request_id,
                            usage_json=dres.usage,
                        )
                    )
                except Exception as exc:
                    degraded_reasons.append(f"Decision engine error: {exc}")
                    break
            scored_batch.append((cand, ev_dicts, cand_dims, primary_author))

        # Also ensure previously validated (still within 144h, >5.0) candidates stay eligible even if not in eval_pool
        eval_ids = {c.id for _, c, _ in eval_pool}
        for _prio, cand, ev_rows in eligible_candidates:
            if cand.id in eval_ids:
                continue
            if (
                cand.state == "validated"
                and cand.hard_gates_passed
                and cand.validator_score is not None
                and cand.validator_score > Decimal("5.0")
                and (cand.validator_reliability or Decimal("0")) >= Decimal("7.0")
                and (cand.validator_confidence or Decimal("0")) >= Decimal("0.70")
            ):
                ev_dicts = [
                    {
                        "provider": e.provider,
                        "author": e.author,
                        "title": e.title,
                        "excerpt": e.excerpt,
                        "canonical_url": e.canonical_url,
                        "published_at": e.published_at.isoformat() if e.published_at else None,
                    }
                    for e in ev_rows
                ]
                qualified_pool.append((cand, {"ev_dicts": ev_dicts, "primary_author": ev_rows[0].author if ev_rows else ""}))

        # Rank combined Laya-scored pool highest shortlist_score first
        scored_batch.sort(key=lambda item: float(item[0].shortlist_score or 0), reverse=True)

        # 3b. Independent Gemini Validator on top 8 unvalidated shortlisted candidates IN PARALLEL
        #     (NEVER receives Laya/Jev score! Stays strictly within Gemini 15 RPM free-tier limit.)
        to_validate = [
            (cand, ev_dicts, cand_dims, primary_author)
            for cand, ev_dicts, cand_dims, primary_author in scored_batch
            if cand.validator_score is None
        ][:8]
        val_results: dict[str, tuple[dict | None, str | None]] = {}
        if to_validate:
            def _run_val(pair: tuple[Candidate, list[dict], dict[str, float] | None, str]) -> tuple[str, dict | None, str | None]:
                c_obj, evs, _, _ = pair
                try:
                    return c_obj.id, validator.validate(c_obj.title, evs, persona), None
                except Exception as exc:
                    return c_obj.id, None, str(exc)

            with ThreadPoolExecutor(max_workers=min(6, len(to_validate))) as pool:
                for cid_val, vres_obj, verr in pool.map(_run_val, to_validate):
                    val_results[cid_val] = (vres_obj, verr)

        laya_updated = False
        for cand, ev_dicts, cand_dims, primary_author in scored_batch:
            if cand.validator_score is None and cand.id in val_results:
                vres, verr = val_results[cand.id]
                if verr or vres is None:
                    degraded_reasons.append(f"Validator error: {verr}")
                    continue
                # Hard gate: reject boring/unfilmable dry noise (story_potential < 4.5 or persona_fit < 4.5)
                dims = vres.get("dimensions") or {}
                hard_ok = (
                    float(dims.get("story_potential", 0)) >= 4.5
                    and float(dims.get("persona_fit", 0)) >= 4.5
                )
                qual, rej_reasons = is_candidate_qualified(
                    hard_gates_passed=hard_ok,
                    final_score=vres["final_score"],
                    reliability=vres["reliability"],
                    confidence=vres["confidence"],
                )
                if not hard_ok:
                    rej_reasons.append("low_creator_story_or_persona_fit")
                cand.validator_score = vres["final_score"]
                cand.validator_reliability = vres["reliability"]
                cand.validator_confidence = vres["confidence"]
                cand.hard_gates_passed = hard_ok
                cand.why_now = vres["why_now"]
                cand.recommended_angle = vres["recommended_angle"]
                cand.pattern_hypothesis = vres["pattern_hypothesis"]
                cand.limitations_json = vres["limitations"]
                cand.rejection_reasons_json = rej_reasons
                cand.state = "validated" if qual else "rejected"
                db.add(
                    ValidationRecord(
                        workspace_id=workspace_id,
                        candidate_id=cand.id,
                        validator_model=vres["validator_model"],
                        hard_gates_json={
                            "freshness_144h": True,
                            "exclusions": True,
                            "creator_worthiness": hard_ok,
                        },
                        dimensions_json=vres["dimensions"],
                        final_score=vres["final_score"],
                        reliability_score=vres["reliability"],
                        confidence_score=vres["confidence"],
                        qualified=qual,
                        reasons_json=vres["reasons"],
                        limitations_json=vres["limitations"],
                        expires_at=cand.earliest_evidence_expires_at,
                    )
                )
                if cand_dims is None:
                    prev_dr = db.scalar(
                        select(DecisionRun)
                        .where(DecisionRun.candidate_id == cand.id)
                        .order_by(DecisionRun.created_at.desc())
                    )
                    cand_dims = prev_dr.dimensions_json if prev_dr else None
                laya_cal = tune_calibration_from_signal(
                    laya_cal,
                    dimensions=cand_dims,
                    target_score_0_to_10=float(vres["final_score"]),
                    pillar_id=cand.pillar_id,
                    topic_title=cand.title if qual else None,
                    preference="positive" if (qual and float(vres["final_score"]) >= 7.5) else None,
                )
                laya_updated = True

            if (
                cand.state == "validated"
                and cand.hard_gates_passed
                and cand.validator_score is not None
                and cand.validator_score > Decimal("5.0")
                and (cand.validator_reliability or Decimal("0")) >= Decimal("7.0")
                and (cand.validator_confidence or Decimal("0")) >= Decimal("0.70")
            ):
                qualified_pool.append((cand, {"ev_dicts": ev_dicts, "primary_author": primary_author}))

        if laya_updated:
            obs_copy = dict(persona_row.observed_findings_json or {})
            obs_copy["laya_calibration"] = laya_cal
            persona_row.observed_findings_json = obs_copy

        # 3c. Select up to 10 diverse qualified candidates & write Instagram-grade original briefs
        rankables = [
            RankableCandidate(
                id=c.id,
                event_key=c.event_key,
                pillar_id=c.pillar_id,
                primary_author=meta.get("primary_author", ""),
                score=c.validator_score or Decimal("0"),
            )
            for c, meta in qualified_pool
        ]
        selected_rankables, relaxed = select_diverse_top(rankables, limit=10)
        selected_ids = [r.id for r in selected_rankables]
        cand_map = {c.id: (c, meta) for c, meta in qualified_pool}

        # Atomically supersede prior active non-synthetic snapshots
        prior_snaps = db.scalars(
            select(RecommendationSnapshot).where(
                RecommendationSnapshot.creator_profile_id == profile_id,
                RecommendationSnapshot.state == "active",
                RecommendationSnapshot.is_synthetic == False,
            )
        ).all()
        for ps in prior_snaps:
            ps.state = "superseded"

        snap = RecommendationSnapshot(
            workspace_id=workspace_id,
            creator_profile_id=profile_id,
            persona_version=persona_row.version,
            generated_at=now,
            next_refresh_at=now + timedelta(hours=profile.refresh_cadence_hours),
            state="active" if not degraded_reasons else "degraded",
            coverage_json={
                "collection": collection_report,
                "degraded_reasons": degraded_reasons,
                "diversity_relaxed": relaxed,
                "collected_144h_items": len(items),
                "clustered_events": len(item_clusters),
            },
            lease_fence_token=generate_token(12),
            is_synthetic=False,
        )
        db.add(snap)
        db.flush()

        # Pre-generate Instagram-grade briefs for the Top 5 picks (stays under Gemini 15 RPM limit
        # together with validator calls; picks #6-#10 generate on-demand when clicked).
        # Cap new brief calls in one refresh cycle to stay strictly within RPM budget.
        rpm_budget_left = max(3, 13 - len(to_validate))
        existing_briefs: dict[str, Brief] = {}
        brief_tasks: list[tuple[str, str, str, list[dict]]] = []
        for cid in selected_ids:
            c, meta = cand_map[cid]
            ex_b = db.scalar(select(Brief).where(Brief.candidate_id == c.id).order_by(Brief.revision.desc()))
            if ex_b:
                existing_briefs[cid] = ex_b
            elif len(brief_tasks) < rpm_budget_left:
                brief_tasks.append((cid, c.title, c.recommended_angle, meta["ev_dicts"]))

        generated_briefs: dict[str, tuple[dict | None, str | None]] = {}
        if brief_tasks:
            def _run_brief(task: tuple[str, str, str, list[dict]]) -> tuple[str, dict | None, str | None]:
                cid_b, b_title, b_angle, b_evs = task
                try:
                    return cid_b, writer.write_brief(b_title, b_angle, b_evs, persona), None
                except Exception as exc:
                    return cid_b, None, str(exc)

            with ThreadPoolExecutor(max_workers=min(3, len(brief_tasks))) as pool:
                for cid_b, bres_obj, berr in pool.map(_run_brief, brief_tasks):
                    generated_briefs[cid_b] = (bres_obj, berr)

        for rank_idx, cid in enumerate(selected_ids, start=1):
            c, meta = cand_map[cid]
            brief = existing_briefs.get(cid)
            if not brief and cid in generated_briefs:
                bres, berr = generated_briefs[cid]
                if berr or not bres:
                    degraded_reasons.append(f"Brief writer error: {berr}")
                else:
                    brief = Brief(
                        workspace_id=workspace_id,
                        candidate_id=c.id,
                        revision=1,
                        spoken_language=bres["spoken_language"],
                        written_script=bres["written_script"],
                        hook_options_json=bres["hook_options"],
                        selected_hook=bres["selected_hook"],
                        outline_json=bres["outline"],
                        visual_ideas_json=bres["visual_ideas"],
                        cta=bres["cta"],
                        claims_to_verify_json=bres["claims_to_verify"],
                        creator_notes=json.dumps(
                            {
                                "deep_summary": bres.get("deep_summary", []),
                                "misconceptions_to_avoid": bres.get("misconceptions_to_avoid", []),
                                "spoken_script": bres.get("spoken_script", ""),
                                "duration_label": "60 seconds",
                                "platform": "Instagram Reel",
                            },
                            ensure_ascii=False,
                        ),
                        model_used=bres["model_used"],
                    )
                    db.add(brief)
                    db.flush()
            db.add(
                RecommendationItem(
                    workspace_id=workspace_id,
                    snapshot_id=snap.id,
                    candidate_id=c.id,
                    rank=rank_idx,
                    brief_id=brief.id if brief else None,
                )
            )
        db.commit()
        return {
            "status": "completed",
            "snapshot_id": snap.id,
            "qualified_count": len(selected_ids),
            "collected_items": len(items),
            "degraded_reasons": degraded_reasons,
        }

    # If AI keys are not yet configured, still commit the freshly collected live evidence cleanly!
    db.commit()
    return {
        "status": "degraded_missing_ai_keys",
        "collected_items": len(items),
        "collection_report": collection_report,
        "degraded_reasons": degraded_reasons,
    }


@router.post("/workspaces/{workspace_id}/profiles/{profile_id}/refresh")
def trigger_refresh(
    workspace_id: str,
    profile_id: str,
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    _get_profile(db, workspace_id, profile_id)

    # Check Persona approval BEFORE charging any credit
    persona_row = db.scalar(
        select(PersonaVersion)
        .where(PersonaVersion.creator_profile_id == profile_id, PersonaVersion.is_active == True)
        .order_by(PersonaVersion.version.desc())
    )
    if not persona_row:
        return {"status": "blocked", "reason": "interview_incomplete", "credits": get_user_credit_summary(auth.user)}

    reservation = reserve_ai_credit(
        db,
        auth.user,
        operation_type="ai_research_refresh",
        workspace_id=workspace_id,
        cost=1,
        request_id=x_idempotency_key,
    )
    # Re-apply transaction-local RLS after credit reservation commit
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    try:
        result = execute_research_refresh(db, workspace_id, profile_id)
        if result.get("status") != "completed" or (
            result.get("qualified_count", 0) == 0 and result.get("degraded_reasons")
        ):
            refund_ai_credit(db, reservation, reason=str(result.get("degraded_reasons") or result.get("status")))
        else:
            finalize_ai_credit(db, reservation)
    except HTTPException:
        refund_ai_credit(db, reservation, reason="http_error")
        raise
    except Exception as exc:
        refund_ai_credit(db, reservation, reason=str(exc))
        raise HTTPException(
            status_code=502,
            detail="Live research refresh failed temporarily. Your credit has been automatically refunded — please try again.",
        )
    db.refresh(auth.user)
    result["credits"] = get_user_credit_summary(auth.user)
    return result


@router.post("/workspaces/{workspace_id}/profiles/{profile_id}/demo-seed")
def seed_isolated_demo_snapshot(
    workspace_id: str,
    profile_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    """Creates strictly isolated synthetic fixture cards (never mixed into live data)."""
    ctx = require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager"})
    _get_profile(db, workspace_id, profile_id)
    assert ctx.workspace is not None
    ctx.workspace.demo_mode = True
    now = datetime.now(timezone.utc)

    demo_items = [
        (
            "Why a smaller AI chip can change on-device assistants",
            "ai_hardware",
            "Explain the trade-off using a phone battery story",
            "Mee phone lo AI run avvalante cloud enduku? Chinna NPU chip story idi!",
            Decimal("8.420"),
            Decimal("8.8"),
            Decimal("0.88"),
        ),
        (
            "Open-weight 4B reasoning models running locally on laptops",
            "ai_tools",
            "Demo an offline coding/study workflow with zero subscription cost",
            "Internet lekunda mee laptop lo free AI assistant run cheyadam ela?",
            Decimal("7.950"),
            Decimal("8.4"),
            Decimal("0.84"),
        ),
        (
            "India GPU cloud pricing shifts for solo AI builders",
            "ai_business",
            "Compare real monthly infra costs for an indie creator building an AI tool",
            "Solo AI builder ki India lo GPU rent cheyadam entha cost avuthundi?",
            Decimal("7.310"),
            Decimal("8.0"),
            Decimal("0.79"),
        ),
    ]

    # Supersede old demo snapshots
    for old in db.scalars(
        select(RecommendationSnapshot).where(
            RecommendationSnapshot.creator_profile_id == profile_id,
            RecommendationSnapshot.is_synthetic == True,
        )
    ).all():
        old.state = "superseded"

    snap = RecommendationSnapshot(
        workspace_id=workspace_id,
        creator_profile_id=profile_id,
        persona_version=1,
        generated_at=now,
        next_refresh_at=now + timedelta(hours=2),
        state="fixture_only",
        coverage_json={"mode": "isolated_demo_fixture", "note": "Synthetic fixture data — never mixed with live snapshots."},
        is_synthetic=True,
    )
    db.add(snap)
    db.flush()

    for idx, (title, pillar, angle, hook, score, rel, conf) in enumerate(demo_items, start=1):
        ev = ContentItem(
            workspace_id=workspace_id,
            creator_profile_id=profile_id,
            provider="licensed_demo_source",
            native_id=f"demo-{idx}-{int(now.timestamp())}",
            canonical_url=f"https://example.com/demo-evidence-{idx}",
            author="Demo Research Feed",
            title=title,
            excerpt="Synthetic fixture excerpt for demonstrating Creator Brahma's editorial validation UI.",
            published_at=now - timedelta(hours=6 * idx),
            content_hash=hashlib.sha256(f"demo-{idx}-{now.timestamp()}".encode()).hexdigest(),
            raw_metrics_json={"views": 150000 - (idx * 25000)},
            is_synthetic=True,
        )
        db.add(ev)
        db.flush()
        cand = Candidate(
            workspace_id=workspace_id,
            creator_profile_id=profile_id,
            persona_version=1,
            event_key=f"demo-event-{idx}",
            pillar_id=pillar,
            lane="proven_performance",
            title=title,
            why_now="Synthetic fixture: published within the rolling 144-hour window.",
            recommended_angle=angle,
            pattern_hypothesis="Story-driven cost/battery trade-off hook (hypothesis, not observed causation).",
            evidence_ids_json=[ev.id],
            input_hash=f"demo-hash-{idx}",
            earliest_evidence_expires_at=now + timedelta(hours=130),
            shortlist_score=score,
            validator_score=score,
            validator_reliability=rel,
            validator_confidence=conf,
            hard_gates_passed=True,
            limitations_json=["Fixture data only — connect Jev & Gemini keys in Settings for live recommendations."],
            state="validated",
            is_synthetic=True,
        )
        db.add(cand)
        db.flush()
        brief = Brief(
            workspace_id=workspace_id,
            candidate_id=cand.id,
            revision=1,
            spoken_language="te-IN",
            written_script="Latin",
            hook_options_json=[hook, f"Alternative hook for: {title}"],
            selected_hook=hook,
            outline_json=[
                "0-10s: Hook with the relatable everyday problem",
                "10-35s: Core mechanism explained visually in plain Tinglish",
                "35-55s: Real-world impact for Indian tech viewers",
                "55-65s: Honest limitation + practical CTA",
            ],
            visual_ideas_json=["Split-screen comparison graphic", "Close-up hardware/app demo shot"],
            cta="Save this video and comment which AI tool you want tested next.",
            claims_to_verify_json=["Verify exact benchmark specs from the primary release post before recording."],
            model_used="fixture_only",
        )
        db.add(brief)
        db.flush()
        db.add(
            RecommendationItem(
                workspace_id=workspace_id,
                snapshot_id=snap.id,
                candidate_id=cand.id,
                rank=idx,
                brief_id=brief.id,
            )
        )
    db.commit()
    return {"ok": True, "snapshot_id": snap.id, "fixture_count": len(demo_items)}


@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/today")
def get_today_snapshot(
    workspace_id: str,
    profile_id: str,
    include_demo: bool = False,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    ctx = require_workspace_access(workspace_id, db, auth)
    profile = _get_profile(db, workspace_id, profile_id)
    now = datetime.now(timezone.utc)

    active_persona = db.scalar(
        select(PersonaVersion).where(PersonaVersion.creator_profile_id == profile_id, PersonaVersion.is_active == True)
    )
    providers = db.scalars(select(ProviderConnection).where(ProviderConnection.workspace_id == workspace_id)).all()
    coverage = {
        "active": [p.provider for p in providers if p.state == "active"],
        "not_configured": [p.provider for p in providers if p.state == "not_configured"],
        "pending_approval": [p.provider for p in providers if p.state == "pending_approval"],
        "error": [p.provider for p in providers if p.state == "error"],
    }

    # Prefer live snapshot; only show fixture_only snapshot if workspace.demo_mode is enabled and requested
    snap = db.scalar(
        select(RecommendationSnapshot)
        .where(
            RecommendationSnapshot.creator_profile_id == profile_id,
            RecommendationSnapshot.is_synthetic == False,
            RecommendationSnapshot.state.in_(["active", "degraded"]),
        )
        .order_by(RecommendationSnapshot.generated_at.desc())
    )
    if not snap and (include_demo or (ctx.workspace and ctx.workspace.demo_mode)):
        snap = db.scalar(
            select(RecommendationSnapshot)
            .where(
                RecommendationSnapshot.creator_profile_id == profile_id,
                RecommendationSnapshot.is_synthetic == True,
                RecommendationSnapshot.state == "fixture_only",
            )
            .order_by(RecommendationSnapshot.generated_at.desc())
        )

    if not snap:
        return {
            "state": "interview_incomplete" if not active_persona else "no_snapshot_yet",
            "profile": {"id": profile.id, "display_name": profile.display_name, "timezone": profile.timezone},
            "coverage": coverage,
            "items": [],
            "message": (
                "Complete your 10-step Persona Interview to start live research."
                if not active_persona
                else "No live validated snapshot yet. Add your Jev & Gemini API keys in Settings -> API Keys and click Refresh, or enable Demo Mode to preview."
            ),
        }

    rec_items = db.scalars(
        select(RecommendationItem)
        .where(RecommendationItem.snapshot_id == snap.id)
        .order_by(RecommendationItem.rank)
    ).all()

    # Read-time strict 144h & >5.0 qualification re-check (never show expired or <=5.0 topics in Today)
    valid_cards = []
    filtered_expired = 0
    for ri in rec_items:
        cand = db.get(Candidate, ri.candidate_id)
        if not cand or cand.state == "dismissed":
            continue
        if not cand.validator_score or cand.validator_score <= Decimal("5.0") or not cand.hard_gates_passed:
            continue
        ev_rows = db.scalars(select(ContentItem).where(ContentItem.id.in_(cand.evidence_ids_json))).all()
        fresh_evs = [e for e in ev_rows if is_reference_eligible(e.published_at, now, e.is_available, True)[0]]
        if not fresh_evs and not snap.is_synthetic:
            filtered_expired += 1
            continue
        brief = db.get(Brief, ri.brief_id) if ri.brief_id else None
        valid_cards.append(
            {
                "rank": len(valid_cards) + 1,
                "candidate_id": cand.id,
                "title": cand.title,
                "pillar_id": cand.pillar_id,
                "lane": cand.lane,
                "why_now": cand.why_now,
                "recommended_angle": cand.recommended_angle,
                "pattern_hypothesis": cand.pattern_hypothesis,
                "effort_estimate": cand.effort_estimate,
                "score": float(cand.validator_score),
                "score_display": f"{cand.validator_score:.2f}",
                "score_kind": "application_editorial_score_not_viral_probability",
                "reliability": float(cand.validator_reliability or 0),
                "confidence": float(cand.validator_confidence or 0),
                "is_saved": cand.is_saved,
                "is_synthetic": cand.is_synthetic,
                "limitations": cand.limitations_json,
                "hook_preview": brief.selected_hook if brief else "",
                "brief_id": brief.id if brief else None,
                "evidence_count": len(fresh_evs) if fresh_evs else len(ev_rows),
                "evidence": [
                    {
                        "id": e.id,
                        "provider": e.provider,
                        "author": e.author,
                        "title": e.title,
                        "canonical_url": e.canonical_url,
                        "published_at": e.published_at.isoformat() if e.published_at else None,
                        "fetched_at": e.fetched_at.isoformat() if e.fetched_at else None,
                        "raw_metrics": e.raw_metrics_json,
                        "use_policy": e.use_policy,
                    }
                    for e in (fresh_evs or ev_rows)
                ],
            }
        )

    return {
        "snapshot_id": snap.id,
        "state": snap.state,
        "is_synthetic": snap.is_synthetic,
        "generated_at": snap.generated_at.isoformat(),
        "next_refresh_at": snap.next_refresh_at.isoformat() if snap.next_refresh_at else None,
        "timezone": profile.timezone,
        "qualifying_count": len(valid_cards),
        "filtered_expired_at_read": filtered_expired,
        "coverage": coverage,
        "items": valid_cards,
        "shortage_note": (
            f"{len(valid_cards)} topics passed validation (>5.0/10 & 144h gates). No old or weak items were padded."
            if len(valid_cards) < 10
            else None
        ),
    }


@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/evidence")
def list_collected_evidence(
    workspace_id: str,
    profile_id: str,
    provider: str | None = None,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    _get_profile(db, workspace_id, profile_id)
    now = datetime.now(timezone.utc)
    q = select(ContentItem).where(ContentItem.creator_profile_id == profile_id, ContentItem.is_synthetic == False)
    if provider:
        q = q.where(ContentItem.provider == provider)
    rows = db.scalars(q.order_by(ContentItem.published_at.desc()).limit(100)).all()
    return [
        {
            "id": r.id,
            "provider": r.provider,
            "author": r.author,
            "title": r.title,
            "excerpt": r.excerpt,
            "canonical_url": r.canonical_url,
            "published_at": r.published_at.isoformat() if r.published_at else None,
            "fetched_at": r.fetched_at.isoformat(),
            "use_policy": r.use_policy,
            "raw_metrics": r.raw_metrics_json,
            "eligible_144h": is_reference_eligible(r.published_at, now, r.is_available, True)[0],
        }
        for r in rows
    ]


@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/landscape")
def get_creator_landscape(
    workspace_id: str,
    profile_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    _get_profile(db, workspace_id, profile_id)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=FRESHNESS_WINDOW_HOURS)
    items = db.scalars(
        select(ContentItem).where(
            ContentItem.creator_profile_id == profile_id,
            ContentItem.is_synthetic == False,
            ContentItem.published_at >= cutoff,
        )
    ).all()
    accounts: dict[tuple[str, str], dict] = {}
    for it in items:
        key = (it.provider, it.author or "unknown")
        entry = accounts.setdefault(key, {"provider": it.provider, "account": key[1], "item_count": 0, "latest_title": it.title})
        entry["item_count"] += 1
    return {
        "window_hours": FRESHNESS_WINDOW_HOURS,
        "distinct_observed_accounts": len(accounts),
        "scope_disclaimer": f"{len(accounts)} distinct observed accounts in these connected sources and this 144-hour range (not a global census).",
        "accounts": sorted(accounts.values(), key=lambda x: x["item_count"], reverse=True)[:40],
    }


@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/saved")
def list_saved_topics(
    workspace_id: str,
    profile_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    _get_profile(db, workspace_id, profile_id)
    now = datetime.now(timezone.utc)
    cands = db.scalars(
        select(Candidate)
        .where(Candidate.creator_profile_id == profile_id, Candidate.is_saved == True)
        .order_by(Candidate.updated_at.desc())
    ).all()
    return [
        {
            "id": c.id,
            "title": c.title,
            "pillar_id": c.pillar_id,
            "score": float(c.validator_score or 0),
            "expired": bool(c.earliest_evidence_expires_at and ensure_utc(c.earliest_evidence_expires_at) < now),
            "saved_at": c.updated_at.isoformat(),
        }
        for c in cands
    ]


@router.post("/workspaces/{workspace_id}/candidates/{candidate_id}/feedback")
def submit_candidate_feedback(
    workspace_id: str,
    candidate_id: str,
    payload: FeedbackPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    cand = db.scalar(select(Candidate).where(Candidate.id == candidate_id, Candidate.workspace_id == workspace_id))
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    if payload.action == "save":
        cand.is_saved = True
    elif payload.action == "unsave":
        cand.is_saved = False
    elif payload.action == "dismiss":
        cand.state = "dismissed"
    db.add(
        UserFeedback(
            workspace_id=workspace_id,
            candidate_id=cand.id,
            user_id=auth.user.id,
            action=payload.action,
            reason=payload.reason,
            rating=payload.rating,
        )
    )
    # Online per-persona Laya self-tuning from direct user save/dismiss signal
    if payload.action in {"save", "dismiss"}:
        persona_row = db.scalar(
            select(PersonaVersion)
            .where(PersonaVersion.creator_profile_id == cand.creator_profile_id, PersonaVersion.is_active == True)
            .order_by(PersonaVersion.version.desc())
        )
        if persona_row:
            prev_dr = db.scalar(
                select(DecisionRun)
                .where(DecisionRun.candidate_id == cand.id)
                .order_by(DecisionRun.created_at.desc())
            )
            cal = load_laya_calibration(persona_row.observed_findings_json)
            cal = tune_calibration_from_signal(
                cal,
                dimensions=prev_dr.dimensions_json if prev_dr else None,
                target_score_0_to_10=9.0 if payload.action == "save" else 2.0,
                pillar_id=cand.pillar_id,
                topic_title=cand.title,
                preference="positive" if payload.action == "save" else "negative",
                learning_rate=0.08,
            )
            obs_copy = dict(persona_row.observed_findings_json or {})
            obs_copy["laya_calibration"] = cal
            persona_row.observed_findings_json = obs_copy

    db.commit()
    return {"ok": True, "candidate_id": cand.id, "is_saved": cand.is_saved, "state": cand.state}


@router.post("/workspaces/{workspace_id}/candidates/{candidate_id}/briefs", status_code=201)
def generate_custom_brief(
    workspace_id: str,
    candidate_id: str,
    payload: CreateBriefPayload,
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    """Generate a deep summary, misconception check, and word-for-word spoken script for any duration/platform."""
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    cand = db.scalar(select(Candidate).where(Candidate.id == candidate_id, Candidate.workspace_id == workspace_id))
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    gemini_key, gemini_cfg, _ = get_workspace_secret(db, workspace_id, "gemini")
    if not gemini_key:
        raise HTTPException(status_code=400, detail="AI service is not configured")

    reservation = reserve_ai_credit(
        db,
        auth.user,
        operation_type="ai_brief_generation",
        workspace_id=workspace_id,
        cost=1,
        request_id=x_idempotency_key,
    )
    # Re-apply RLS after credit reservation commit
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    try:
        persona_row = db.scalar(
            select(PersonaVersion)
            .where(PersonaVersion.creator_profile_id == cand.creator_profile_id, PersonaVersion.is_active == True)
            .order_by(PersonaVersion.version.desc())
        )
        persona = persona_row.config_json if persona_row else {}
        ev_rows = db.scalars(select(ContentItem).where(ContentItem.id.in_(cand.evidence_ids_json))).all()
        ev_dicts = [
            {
                "provider": e.provider,
                "author": e.author,
                "title": e.title,
                "excerpt": e.excerpt,
                "canonical_url": e.canonical_url,
            }
            for e in ev_rows
        ]
        writer = GeminiBriefWriter(api_key=gemini_key, model=gemini_cfg.get("writer_model", "gemini-3.5-flash-lite"))
        bres = writer.write_brief(
            title=cand.title,
            angle=payload.custom_angle or cand.recommended_angle,
            evidence_items=ev_dicts,
            persona=persona,
            duration_label=payload.duration_label,
            platform=payload.platform,
        )
        prev = db.scalars(select(Brief).where(Brief.candidate_id == cand.id).order_by(Brief.revision.desc())).all()
        next_rev = (prev[0].revision + 1) if prev else 1
        meta = {
            "deep_summary": bres.get("deep_summary", []),
            "misconceptions_to_avoid": bres.get("misconceptions_to_avoid", []),
            "spoken_script": bres.get("spoken_script", ""),
            "duration_label": payload.duration_label,
            "platform": payload.platform,
        }
        b = Brief(
            workspace_id=workspace_id,
            candidate_id=cand.id,
            revision=next_rev,
            spoken_language=bres["spoken_language"],
            written_script=bres["written_script"],
            hook_options_json=bres["hook_options"],
            selected_hook=bres["selected_hook"],
            outline_json=bres["outline"],
            visual_ideas_json=bres["visual_ideas"],
            cta=bres["cta"],
            claims_to_verify_json=bres["claims_to_verify"],
            creator_notes=json.dumps(meta, ensure_ascii=False),
            model_used=bres["model_used"],
        )
        db.add(b)
        db.flush()
        finalize_ai_credit(db, reservation)
        db.commit()
    except HTTPException:
        refund_ai_credit(db, reservation, reason="http_error")
        raise
    except Exception as exc:
        refund_ai_credit(db, reservation, reason=str(exc))
        raise HTTPException(
            status_code=502,
            detail="AI script generation failed temporarily. Your credit has been automatically refunded — please try again.",
        )
    db.refresh(auth.user)
    return {
        "id": b.id,
        "candidate_id": b.candidate_id,
        "revision": b.revision,
        "spoken_language": b.spoken_language,
        "written_script": b.written_script,
        "hook_options": b.hook_options_json,
        "selected_hook": b.selected_hook,
        "outline": b.outline_json,
        "visual_ideas": b.visual_ideas_json,
        "cta": b.cta,
        "claims_to_verify": b.claims_to_verify_json,
        "model_used": b.model_used,
        "credits": get_user_credit_summary(auth.user),
        **meta,
    }


@router.get("/workspaces/{workspace_id}/briefs/{brief_id}")
def get_brief(
    workspace_id: str,
    brief_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    b = db.scalar(select(Brief).where(Brief.id == brief_id, Brief.workspace_id == workspace_id))
    if not b:
        raise HTTPException(status_code=404, detail="Brief not found")
    extra: dict = {}
    try:
        parsed = json.loads(b.creator_notes) if b.creator_notes else {}
        if isinstance(parsed, dict):
            extra = parsed
    except Exception:
        pass
    return {
        "id": b.id,
        "candidate_id": b.candidate_id,
        "revision": b.revision,
        "spoken_language": b.spoken_language,
        "written_script": b.written_script,
        "hook_options": b.hook_options_json,
        "selected_hook": b.selected_hook,
        "outline": b.outline_json,
        "visual_ideas": b.visual_ideas_json,
        "cta": b.cta,
        "claims_to_verify": b.claims_to_verify_json,
        "creator_notes": b.creator_notes,
        "model_used": b.model_used,
        "is_ready": b.is_ready,
        "deep_summary": extra.get("deep_summary", []),
        "misconceptions_to_avoid": extra.get("misconceptions_to_avoid", []),
        "spoken_script": extra.get("spoken_script", ""),
        "duration_label": extra.get("duration_label", "60 seconds"),
        "platform": extra.get("platform", "Instagram Reel"),
    }


@router.patch("/workspaces/{workspace_id}/briefs/{brief_id}")
def update_brief(
    workspace_id: str,
    brief_id: str,
    payload: UpdateBriefPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    b = db.scalar(select(Brief).where(Brief.id == brief_id, Brief.workspace_id == workspace_id))
    if not b:
        raise HTTPException(status_code=404, detail="Brief not found")
    if payload.selected_hook is not None:
        b.selected_hook = payload.selected_hook
    if payload.outline is not None:
        b.outline_json = payload.outline
    if payload.visual_ideas is not None:
        b.visual_ideas_json = payload.visual_ideas
    if payload.cta is not None:
        b.cta = payload.cta
    if payload.creator_notes is not None:
        b.creator_notes = payload.creator_notes
    if payload.is_ready is not None:
        b.is_ready = payload.is_ready
    db.commit()
    return {"ok": True, "id": b.id}


# ---------------------------------------------------------------------------
# Production Board, Published Posts & Performance Learning
# ---------------------------------------------------------------------------
@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/production")
def list_production(
    workspace_id: str,
    profile_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    rows = db.scalars(
        select(ProductionItem)
        .where(ProductionItem.creator_profile_id == profile_id, ProductionItem.workspace_id == workspace_id)
        .order_by(ProductionItem.updated_at.desc())
    ).all()
    return [
        {
            "id": r.id,
            "candidate_id": r.candidate_id,
            "brief_id": r.brief_id,
            "deal_id": r.deal_id,
            "title": r.title,
            "state": r.state,
            "owner_name": r.owner_name,
            "priority": r.priority,
            "planned_date": r.planned_date.isoformat() if r.planned_date else None,
            "published_url": r.published_url,
            "notes": r.notes,
        }
        for r in rows
    ]


@router.post("/workspaces/{workspace_id}/profiles/{profile_id}/production", status_code=201)
def create_production_item(
    workspace_id: str,
    profile_id: str,
    payload: ProductionCreatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    _get_profile(db, workspace_id, profile_id)
    planned = date.fromisoformat(payload.planned_date) if payload.planned_date else None
    item = ProductionItem(
        workspace_id=workspace_id,
        creator_profile_id=profile_id,
        candidate_id=payload.candidate_id,
        brief_id=payload.brief_id,
        deal_id=payload.deal_id,
        title=payload.title,
        state=payload.state,
        owner_name=payload.owner_name,
        priority=payload.priority,
        planned_date=planned,
        notes=payload.notes,
    )
    db.add(item)
    # Scheduling or moving a recommended topic into production is a strong positive signal for per-persona Laya tuning
    if payload.candidate_id:
        cand = db.scalar(
            select(Candidate).where(Candidate.id == payload.candidate_id, Candidate.workspace_id == workspace_id)
        )
        persona_row = db.scalar(
            select(PersonaVersion)
            .where(PersonaVersion.creator_profile_id == profile_id, PersonaVersion.is_active == True)
            .order_by(PersonaVersion.version.desc())
        )
        if cand and persona_row:
            prev_dr = db.scalar(
                select(DecisionRun)
                .where(DecisionRun.candidate_id == cand.id)
                .order_by(DecisionRun.created_at.desc())
            )
            cal = load_laya_calibration(persona_row.observed_findings_json)
            cal = tune_calibration_from_signal(
                cal,
                dimensions=prev_dr.dimensions_json if prev_dr else None,
                target_score_0_to_10=9.5,
                pillar_id=cand.pillar_id,
                topic_title=cand.title,
                preference="positive",
                learning_rate=0.09,
            )
            obs_copy = dict(persona_row.observed_findings_json or {})
            obs_copy["laya_calibration"] = cal
            persona_row.observed_findings_json = obs_copy
    db.commit()
    return {
        "id": item.id,
        "title": item.title,
        "state": item.state,
        "planned_date": item.planned_date.isoformat() if item.planned_date else None,
    }


@router.patch("/workspaces/{workspace_id}/production/{item_id}")
def update_production_item(
    workspace_id: str,
    item_id: str,
    payload: ProductionUpdatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    item = db.scalar(select(ProductionItem).where(ProductionItem.id == item_id, ProductionItem.workspace_id == workspace_id))
    if not item:
        raise HTTPException(status_code=404, detail="Production item not found")
    if payload.state is not None:
        item.state = payload.state
    if payload.owner_name is not None:
        item.owner_name = payload.owner_name
    if payload.priority is not None:
        item.priority = payload.priority
    if payload.planned_date is not None:
        item.planned_date = date.fromisoformat(payload.planned_date) if payload.planned_date else None
    if payload.published_url is not None:
        item.published_url = payload.published_url
    if payload.notes is not None:
        item.notes = payload.notes
    db.commit()
    return {
        "ok": True,
        "id": item.id,
        "state": item.state,
        "planned_date": item.planned_date.isoformat() if item.planned_date else None,
    }


@router.get("/workspaces/{workspace_id}/profiles/{profile_id}/performance")
def get_performance_overview(
    workspace_id: str,
    profile_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    _get_profile(db, workspace_id, profile_id)
    posts = db.scalars(
        select(PublishedPost)
        .where(PublishedPost.creator_profile_id == profile_id)
        .order_by(PublishedPost.published_at.desc())
    ).all()
    proposals = db.scalars(
        select(LearningProposal)
        .where(LearningProposal.creator_profile_id == profile_id)
        .order_by(LearningProposal.created_at.desc())
    ).all()
    return {
        "analysis": _analyze_owned_posts(posts),
        "posts": [
            {
                "id": p.id,
                "platform": p.platform,
                "title_or_hook": p.title_or_hook,
                "pillar_id": p.pillar_id,
                "content_format": p.content_format,
                "distribution_type": p.distribution_type,
                "published_at": p.published_at.isoformat(),
                "url": p.url,
                "metrics": p.metrics_json,
                "source": p.source,
            }
            for p in posts
        ],
        "learning_proposals": [
            {
                "id": lp.id,
                "summary": lp.summary,
                "changes": lp.changes_json,
                "sample_size": lp.sample_size,
                "uncertainty_note": lp.uncertainty_note,
                "state": lp.state,
            }
            for lp in proposals
        ],
    }


@router.post("/workspaces/{workspace_id}/profiles/{profile_id}/posts", status_code=201)
def create_published_post(
    workspace_id: str,
    profile_id: str,
    payload: PublishedPostCreatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager", "editor"})
    _get_profile(db, workspace_id, profile_id)
    pub_dt = (
        datetime.fromisoformat(payload.published_at.replace("Z", "+00:00"))
        if payload.published_at
        else datetime.now(timezone.utc)
    )
    post = PublishedPost(
        workspace_id=workspace_id,
        creator_profile_id=profile_id,
        platform=payload.platform,
        native_id=payload.native_id or generate_token(8),
        url=payload.url,
        linked_candidate_id=payload.linked_candidate_id,
        published_at=pub_dt,
        title_or_hook=payload.title_or_hook,
        pillar_id=payload.pillar_id,
        content_format=payload.content_format,
        duration_seconds=payload.duration_seconds,
        distribution_type=payload.distribution_type,
        metrics_json=payload.metrics,
        source=payload.source,
    )
    db.add(post)
    db.commit()
    return {"id": post.id, "title_or_hook": post.title_or_hook}
