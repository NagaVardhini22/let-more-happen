from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

FRESHNESS_WINDOW_HOURS = 144

SHORTLIST_WEIGHTS: dict[str, Decimal] = {
    "persona_fit": Decimal("0.25"),
    "observed_momentum": Decimal("0.20"),
    "audience_usefulness": Decimal("0.15"),
    "newness": Decimal("0.15"),
    "storytelling": Decimal("0.10"),
    "evidence_strength": Decimal("0.10"),
    "production_feasibility": Decimal("0.05"),
}

VALIDATOR_WEIGHTS: dict[str, Decimal] = {
    "factual_reliability": Decimal("0.25"),
    "persona_fit": Decimal("0.20"),
    "current_relevance": Decimal("0.20"),
    "originality": Decimal("0.15"),
    "story_potential": Decimal("0.10"),
    "practicality": Decimal("0.10"),
}

MIN_PASSING_SCORE = Decimal("5.0")
MIN_RELIABILITY = Decimal("7.0")
MIN_VALIDATOR_CONFIDENCE = Decimal("0.70")


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_reference_eligible(
    published_at: datetime | None,
    now_utc: datetime,
    source_available: bool = True,
    permission_valid: bool = True,
) -> tuple[bool, str | None]:
    """
    Strict 144-hour rolling discovery window:
    eligible_reference := now_utc - 144h <= published_at <= now_utc AND source_available AND permission_valid
    """
    if not source_available:
        return False, "source_unavailable"
    if not permission_valid:
        return False, "permission_invalid"
    pub = ensure_utc(published_at)
    now = ensure_utc(now_utc)
    assert now is not None
    if pub is None:
        return False, "unknown_published_date"
    if pub > now:
        return False, "future_published_date"
    cutoff = now - timedelta(hours=FRESHNESS_WINDOW_HOURS)
    if pub < cutoff:
        return False, "expired_beyond_144h"
    return True, None


def compute_shortlist_score(factors: dict[str, Decimal | float]) -> Decimal:
    """shortlist_score = 10 * sum(weight_i * factor_i), factors normalized 0..1."""
    total = Decimal("0")
    for key, weight in SHORTLIST_WEIGHTS.items():
        val = Decimal(str(factors.get(key, 0)))
        if val < Decimal("0") or val > Decimal("1"):
            raise ValueError(f"Shortlist factor {key} out of [0, 1] bounds: {val}")
        total += weight * val
    return (total * Decimal("10")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def map_jev_score_level(level_0_to_4: int | float) -> Decimal:
    """Map Jev 5-level Score position (0..4) into [0..1] via score / 4."""
    val = Decimal(str(level_0_to_4))
    if val < Decimal("0") or val > Decimal("4"):
        raise ValueError(f"Jev score level must be in [0, 4], got {val}")
    return (val / Decimal("4")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def compute_validator_score(dimensions: dict[str, Decimal | float]) -> Decimal:
    """final_score = sum(weight_i * validator_dimension_i), dimensions 0..10. Unrounded precision kept."""
    total = Decimal("0")
    for key, weight in VALIDATOR_WEIGHTS.items():
        val = Decimal(str(dimensions.get(key, 0)))
        if val < Decimal("0") or val > Decimal("10"):
            raise ValueError(f"Validator dimension {key} out of [0, 10] bounds: {val}")
        total += weight * val
    return total.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def is_candidate_qualified(
    hard_gates_passed: bool,
    final_score: Decimal,
    reliability: Decimal,
    confidence: Decimal,
) -> tuple[bool, list[str]]:
    """
    Non-negotiable qualification rule:
    qualified = hard_gates_passed and final_score > Decimal('5.0') and reliability >= 7 and confidence >= 0.70
    Equality at 5.000 fails.
    """
    reasons: list[str] = []
    if not hard_gates_passed:
        reasons.append("hard_gates_failed")
    if final_score <= MIN_PASSING_SCORE:
        reasons.append(f"score_not_above_5.0 ({final_score})")
    if reliability < MIN_RELIABILITY:
        reasons.append(f"factual_reliability_below_7 ({reliability})")
    if confidence < MIN_VALIDATOR_CONFIDENCE:
        reasons.append(f"validator_confidence_below_0.70 ({confidence})")
    return len(reasons) == 0, reasons


@dataclass
class RankableCandidate:
    id: str
    event_key: str
    pillar_id: str
    primary_author: str
    score: Decimal


def select_diverse_top(
    candidates: list[RankableCandidate],
    limit: int = 10,
    max_per_event: int = 1,
    max_per_pillar: int = 3,
    max_per_author: int = 3,
) -> tuple[list[RankableCandidate], bool]:
    """
    Select up to `limit` unique qualified candidates respecting soft diversity caps.
    If soft caps cause a shortage, relax soft caps visibly before returning fewer.
    Never invents or pads candidates.
    """
    ordered = sorted(candidates, key=lambda c: c.score, reverse=True)
    selected: list[RankableCandidate] = []
    used_ids: set[str] = set()
    event_counts: dict[str, int] = {}
    pillar_counts: dict[str, int] = {}
    author_counts: dict[str, int] = {}

    for c in ordered:
        if len(selected) >= limit:
            break
        if event_counts.get(c.event_key, 0) >= max_per_event:
            continue
        if pillar_counts.get(c.pillar_id, 0) >= max_per_pillar:
            continue
        if c.primary_author and author_counts.get(c.primary_author, 0) >= max_per_author:
            continue
        selected.append(c)
        used_ids.add(c.id)
        event_counts[c.event_key] = event_counts.get(c.event_key, 0) + 1
        pillar_counts[c.pillar_id] = pillar_counts.get(c.pillar_id, 0) + 1
        if c.primary_author:
            author_counts[c.primary_author] = author_counts.get(c.primary_author, 0) + 1

    relaxed = False
    if len(selected) < limit and len(selected) < len(ordered):
        for c in ordered:
            if len(selected) >= limit:
                break
            if c.id in used_ids:
                continue
            if event_counts.get(c.event_key, 0) >= 2:
                continue
            selected.append(c)
            used_ids.add(c.id)
            event_counts[c.event_key] = event_counts.get(c.event_key, 0) + 1
            relaxed = True

    return selected, relaxed


def check_text_exclusions(text: str, exclusions: list[str]) -> list[str]:
    lowered = text.lower()
    hits = []
    for ex in exclusions:
        term = ex.strip().lower()
        if term and term in lowered:
            hits.append(ex)
    return hits
