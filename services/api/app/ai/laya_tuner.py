from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.ai.gates import SHORTLIST_WEIGHTS

DIMENSIONS = tuple(SHORTLIST_WEIGHTS.keys())
DEFAULT_WEIGHTS = {k: float(v) for k, v in SHORTLIST_WEIGHTS.items()}


def default_laya_calibration() -> dict[str, Any]:
    return {
        "version": 1,
        "updates_count": 0,
        "samples_seen": 0,
        "weights": dict(DEFAULT_WEIGHTS),
        "dimension_biases": {k: 0.0 for k in DIMENSIONS},
        "pillar_boosts": {},
        "preferred_topics": [],
        "avoided_topics": [],
        "mean_abs_error": None,
        "last_tuned_at": None,
    }


def load_laya_calibration(observed_findings: dict | None) -> dict[str, Any]:
    base = default_laya_calibration()
    if not isinstance(observed_findings, dict):
        return base
    stored = observed_findings.get("laya_calibration")
    if not isinstance(stored, dict):
        return base
    merged = {**base, **stored}
    # Ensure all 7 dimensions always exist
    w = dict(DEFAULT_WEIGHTS)
    for k, v in (stored.get("weights") or {}).items():
        if k in w:
            w[k] = float(v)
    merged["weights"] = _normalize_weights(w)
    b = {k: 0.0 for k in DIMENSIONS}
    for k, v in (stored.get("dimension_biases") or {}).items():
        if k in b:
            b[k] = max(-0.18, min(0.18, float(v)))
    merged["dimension_biases"] = b
    return merged


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    clamped = {k: max(0.03, min(0.42, float(weights.get(k, DEFAULT_WEIGHTS[k])))) for k in DIMENSIONS}
    total = sum(clamped.values()) or 1.0
    return {k: round(v / total, 4) for k, v in clamped.items()}


def build_persona_rubric(persona: dict[str, Any], calibration: dict[str, Any]) -> dict[str, tuple[str, list[str]]]:
    """
    Dynamically tailor Laya's 7 rubric questions to each individual creator's
    approved niche, pillars, audience regions, exclusions, and learned preferences.
    Works for ANY niche (tech, skincare, fitness, finance, comedy, etc.).
    """
    positioning = str(persona.get("desired_positioning") or "creator storytelling").strip()
    pillars = [p.get("id", "").replace("_", " ") for p in (persona.get("pillars") or []) if isinstance(p, dict) and p.get("id")]
    pillars_str = ", ".join(pillars[:5]) if pillars else "the creator's core topics"
    regions = ", ".join((persona.get("audience") or {}).get("regions") or ["Global"])
    exclusions = ", ".join((persona.get("exclusions") or [])[:4])

    preferred = (calibration.get("preferred_topics") or [])[:4]
    avoided = (calibration.get("avoided_topics") or [])[:4]
    taste_hint = ""
    if preferred:
        taste_hint += f" Creator previously loved topics like: {'; '.join(preferred)}."
    if avoided:
        taste_hint += f" Creator previously dismissed topics like: {'; '.join(avoided)}."
    if exclusions:
        taste_hint += f" Strictly avoid: {exclusions}."

    return {
        "persona_fit": (
            f"Rate how directly this topic fits this creator's positioning ('{positioning}') and pillars ({pillars_str}). Penalize dry developer patch notes, obscure academic minutiae, or clickbait stock listicles.{taste_hint}",
            ["Completely off-niche or noise", "Weakly tangential or boring", "Moderately relevant", "Strong pillar fit", "Exact high-impact signature niche fit"],
        ),
        "observed_momentum": (
            f"Rate whether people in {regions} are actively talking about this right now (multiple sources, major announcement, big debate, or breaking shift).",
            ["No signal or routine chore", "Minimal traction", "Moderate discussion", "Strong trending momentum", "Major viral-worthy breaking story"],
        ),
        "audience_usefulness": (
            f"Rate how much a viewer in {regions} will care, learn something surprising, or bust a common misconception from this topic.",
            ["Not useful to viewers", "Shallow or overly niche", "Moderately useful", "High real-world impact", "Must-know insight viewers will save and share"],
        ),
        "newness": (
            "Rate how fresh and substantive this new development is right now versus recycled news or minor routine updates.",
            ["Old, recycled, or minor patch", "Small incremental update", "Fresh angle", "Substantive new development", "Major breaking release or turning point"],
        ),
        "storytelling": (
            f"Rate Instagram Reel / short-form video hook power and emotional stakes for '{positioning}'. Could a creator make viewers stop scrolling in 3 seconds?",
            ["Dry and unfilmable", "Weak hook", "Usable premise", "Strong hook and tension", "Stop-scrolling high-stakes creator story"],
        ),
        "evidence_strength": (
            "Rate primary evidence corroboration, concrete facts/numbers, and source credibility.",
            ["Unverified rumor", "Weak secondary claim", "Partial support", "Solid primary source", "Strong multi-source corroborated evidence"],
        ),
        "production_feasibility": (
            "Rate how clearly and engagingly a solo creator can explain this on camera in 45-75 seconds without losing non-expert viewers.",
            ["Too cryptic to explain", "Hard to make visual", "Achievable with effort", "Fits short-form workflow cleanly", "Super clear and punchy to film today"],
        ),
    }


def apply_calibrated_shortlist_score(
    raw_dimensions: dict[str, float],
    calibration: dict[str, Any],
    pillar_id: str | None = None,
) -> tuple[dict[str, float], Decimal]:
    """
    Apply per-persona learned dimension biases, calibrated weights, and pillar affinity
    on top of Laya's raw 0..1 dimension scores to produce a personalized 0..10 shortlist score.
    """
    biases = calibration.get("dimension_biases") or {}
    weights = calibration.get("weights") or DEFAULT_WEIGHTS
    pillar_boosts = calibration.get("pillar_boosts") or {}

    adjusted_dims: dict[str, float] = {}
    weighted_sum = 0.0
    for dim in DIMENSIONS:
        raw_val = float(raw_dimensions.get(dim, 0.5))
        bias = float(biases.get(dim, 0.0))
        adj = max(0.0, min(1.0, raw_val + bias))
        adjusted_dims[dim] = round(adj, 4)
        weighted_sum += float(weights.get(dim, DEFAULT_WEIGHTS[dim])) * adj

    score_10 = weighted_sum * 10.0
    if pillar_id and pillar_id in pillar_boosts:
        score_10 += float(pillar_boosts[pillar_id])
    score_10 = max(0.0, min(10.0, score_10))
    return adjusted_dims, Decimal(f"{score_10:.3f}").quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def tune_calibration_from_signal(
    calibration: dict[str, Any],
    dimensions: dict[str, float] | None,
    target_score_0_to_10: float,
    pillar_id: str | None = None,
    topic_title: str | None = None,
    preference: str | None = None,  # "positive" | "negative" | None
    learning_rate: float = 0.06,
) -> dict[str, Any]:
    """
    Online per-persona fine-tuning step for Laya.
    - Learns from independent Gemini Validator scores (high-precision teacher distillation)
      AND directly from user actions (save, schedule, move to production, dismiss).
    - Bounded, regularized gradient update prevents runaway drift while continuously
      sharpening Laya for each creator's unique niche and taste.
    """
    cal = load_laya_calibration({"laya_calibration": calibration})
    target_norm = max(0.0, min(1.0, float(target_score_0_to_10) / 10.0))

    if dimensions:
        weights = dict(cal["weights"])
        biases = dict(cal["dimension_biases"])

        # Current predicted 0..1 score under this profile's calibration
        pred = sum(
            weights[d] * max(0.0, min(1.0, float(dimensions.get(d, 0.5)) + biases[d]))
            for d in DIMENSIONS
        )
        err = target_norm - pred  # positive => Laya underscored; negative => Laya overscored

        # Update dimension weights & biases with gentle L2 pull toward defaults
        for d in DIMENSIONS:
            val = max(0.0, min(1.0, float(dimensions.get(d, 0.5))))
            # Bias correction moves in direction of error proportional to dimension weight
            new_bias = biases[d] + learning_rate * err * (0.5 + weights[d]) - 0.01 * biases[d]
            biases[d] = round(max(-0.18, min(0.18, new_bias)), 4)

            # Weight adaptation rewards dimensions that aligned with the target signal
            alignment = (val - 0.5) * (target_norm - 0.5)
            new_w = weights[d] + (learning_rate * 0.35) * alignment - 0.015 * (weights[d] - DEFAULT_WEIGHTS[d])
            weights[d] = new_w

        cal["weights"] = _normalize_weights(weights)
        cal["dimension_biases"] = biases

        abs_err = abs(target_score_0_to_10 - pred * 10.0)
        prev_mae = cal.get("mean_abs_error")
        cal["mean_abs_error"] = round(abs_err if prev_mae is None else (0.8 * float(prev_mae) + 0.2 * abs_err), 3)

    if pillar_id:
        boosts = dict(cal.get("pillar_boosts") or {})
        cur = float(boosts.get(pillar_id, 0.0))
        if preference == "positive":
            cur = min(0.6, cur + 0.12)
        elif preference == "negative":
            cur = max(-0.6, cur - 0.15)
        else:
            # Gentle alignment toward validator quality of this pillar
            cur = max(-0.6, min(0.6, cur + 0.04 * (target_norm - 0.55)))
        boosts[pillar_id] = round(cur, 3)
        cal["pillar_boosts"] = boosts

    if topic_title:
        clean_title = topic_title.strip()[:90]
        if preference == "positive":
            prefs = [t for t in (cal.get("preferred_topics") or []) if t != clean_title]
            cal["preferred_topics"] = ([clean_title] + prefs)[:6]
        elif preference == "negative":
            avoids = [t for t in (cal.get("avoided_topics") or []) if t != clean_title]
            cal["avoided_topics"] = ([clean_title] + avoids)[:6]

    cal["updates_count"] = int(cal.get("updates_count", 0)) + 1
    cal["samples_seen"] = int(cal.get("samples_seen", 0)) + 1
    cal["last_tuned_at"] = datetime.now(timezone.utc).isoformat()
    return cal
