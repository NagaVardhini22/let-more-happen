import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1] / "services" / "api"
if API_DIR.exists():
    sys.path.insert(0, str(API_DIR))
else:
    sys.path.insert(0, "/app")

from app.ai.laya_tuner import (
    apply_calibrated_shortlist_score,
    build_persona_rubric,
    default_laya_calibration,
    tune_calibration_from_signal,
)


def test_per_persona_rubric_adapts_to_different_niches():
    tech_persona = {
        "desired_positioning": "Deep AI engineering stories",
        "pillars": [{"id": "ai_hardware", "weight": 0.5}, {"id": "ai_tools", "weight": 0.5}],
        "audience": {"regions": ["IN", "US"]},
        "exclusions": ["unverified rumors"],
    }
    skincare_persona = {
        "desired_positioning": "Evidence-based skincare routines for humid climates",
        "pillars": [{"id": "sunscreen_science", "weight": 0.5}, {"id": "barrier_repair", "weight": 0.5}],
        "audience": {"regions": ["IN"]},
        "exclusions": ["miracle cures"],
    }
    cal = default_laya_calibration()
    tech_rubric = build_persona_rubric(tech_persona, cal)
    skin_rubric = build_persona_rubric(skincare_persona, cal)

    assert "ai hardware" in tech_rubric["persona_fit"][0].lower()
    assert "sunscreen science" in skin_rubric["persona_fit"][0].lower()
    assert "miracle cures" in skin_rubric["persona_fit"][0].lower()
    assert tech_rubric["persona_fit"][0] != skin_rubric["persona_fit"][0]


def test_online_laya_self_tuning_improves_alignment_per_user():
    cal = default_laya_calibration()
    dims = {
        "persona_fit": 0.75,
        "observed_momentum": 0.5,
        "audience_usefulness": 0.75,
        "newness": 0.5,
        "storytelling": 0.75,
        "evidence_strength": 0.75,
        "production_feasibility": 0.5,
    }
    _, initial_score = apply_calibrated_shortlist_score(dims, cal, pillar_id="ai_tools")

    # Simulate user saving/filming high-value ai_tools topics
    for i in range(4):
        cal = tune_calibration_from_signal(
            cal,
            dimensions=dims,
            target_score_0_to_10=9.0,
            pillar_id="ai_tools",
            topic_title=f"Deep AI Tool Breakdown #{i}",
            preference="positive",
        )

    _, tuned_score = apply_calibrated_shortlist_score(dims, cal, pillar_id="ai_tools")
    assert tuned_score > initial_score
    assert cal["updates_count"] == 4
    assert "Deep AI Tool Breakdown #3" in cal["preferred_topics"]
    assert cal["pillar_boosts"]["ai_tools"] > 0

    # Dismissing off-target topics lowers their pillar boost & records avoided examples
    cal = tune_calibration_from_signal(
        cal,
        dimensions=dims,
        target_score_0_to_10=2.0,
        pillar_id="generic_hype",
        topic_title="Clickbait AI Rumor",
        preference="negative",
    )
    assert cal["pillar_boosts"]["generic_hype"] < 0
    assert "Clickbait AI Rumor" in cal["avoided_topics"]


def test_event_clustering_and_trending_pretriage_filters_noise():
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from app.connectors.sources import is_tech_oriented_persona
    from app.domains.content import _cluster_content_items, _compute_pretriage_priority, _persona_keyword_bank

    assert is_tech_oriented_persona(["ai business", "tech news"], "latest tech updates") is True
    assert is_tech_oriented_persona(["sunscreen science", "skincare"], "dermatology routines") is False

    now = datetime.now(timezone.utc)
    persona = {
        "desired_positioning": "Latest technology improvements and misconceptions everyone should know",
        "pillars": [{"id": "ai_business"}, {"id": "tech_news"}, {"id": "startups"}],
        "audience": {"regions": ["IN"]},
    }
    kw_bank = _persona_keyword_bank(persona)

    # Two independent outlets covering the same SK Hynix $10B AI chip fund -> should cluster together!
    a1 = SimpleNamespace(
        title="SK Hynix earmarks $10 billion for AI semiconductor fund in 2027 - ET Datacenters",
        excerpt="SK Hynix launches $10 billion semiconductor fund for HBM AI memory.",
        provider="google_news",
        author="ET Datacenters",
        published_at=now - timedelta(hours=4),
        raw_metrics_json={},
    )
    a2 = SimpleNamespace(
        title="SK Hynix Unveils $10 Billion AI And Semiconductor Fund - Yahoo Finance",
        excerpt="Memory giant SK Hynix announces $10 billion AI chip investment fund.",
        provider="google_news",
        author="Yahoo Finance",
        published_at=now - timedelta(hours=3),
        raw_metrics_json={},
    )
    # Noisy nightly GitHub build -> should score far lower!
    noise = SimpleNamespace(
        title="ggml-org/llama.cpp b13742: b13742",
        excerpt="SYCL timestep embedding padding fix for odd dimensions.",
        provider="github",
        author="ggml-org/llama.cpp",
        published_at=now - timedelta(hours=1),
        raw_metrics_json={},
    )

    clusters = _cluster_content_items([a1, a2, noise])
    assert len(clusters) == 2
    assert len(clusters[0]) == 2  # a1 and a2 clustered as one event

    prio_trending = _compute_pretriage_priority(clusters[0], kw_bank, now)
    prio_noise = _compute_pretriage_priority(clusters[1], kw_bank, now)
    assert prio_trending > prio_noise + 5.0
