from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import sys
from pathlib import Path

# Allow running pytest from repo root
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

import pytest

from app.ai.gates import (
    RankableCandidate,
    compute_shortlist_score,
    compute_validator_score,
    is_candidate_qualified,
    is_reference_eligible,
    map_jev_score_level,
    select_diverse_top,
)
from app.core.security import decrypt_secret, encrypt_secret, mask_secret, sanitize_csv_cell, validate_public_url
from app.domains.finance_math import (
    aging_bucket,
    calculate_due_date,
    calculate_invoice_totals,
    compute_open_receivable,
    is_overdue,
    make_reminder_unique_key,
    to_minor_units,
)


def test_144_hour_strict_freshness_boundaries():
    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)

    ok_edge, _ = is_reference_eligible(now - timedelta(hours=143, minutes=59), now)
    assert ok_edge is True

    expired, reason = is_reference_eligible(now - timedelta(hours=144, minutes=1), now)
    assert expired is False
    assert reason == "expired_beyond_144h"

    future, reason_f = is_reference_eligible(now + timedelta(minutes=5), now)
    assert future is False
    assert reason_f == "future_published_date"

    unknown, reason_u = is_reference_eligible(None, now)
    assert unknown is False
    assert reason_u == "unknown_published_date"


def test_validator_strict_gt_5_and_gates():
    # Exact 5.000 fails
    q5, reasons = is_candidate_qualified(True, Decimal("5.000"), Decimal("8.0"), Decimal("0.80"))
    assert q5 is False
    assert any("5.0" in r for r in reasons)

    # 4.990 fails
    q499, _ = is_candidate_qualified(True, Decimal("4.990"), Decimal("8.0"), Decimal("0.80"))
    assert q499 is False

    # 5.001 passes when all gates pass
    q5001, _ = is_candidate_qualified(True, Decimal("5.001"), Decimal("7.0"), Decimal("0.70"))
    assert q5001 is True

    # Low reliability fails even with high score
    q_low_rel, _ = is_candidate_qualified(True, Decimal("8.500"), Decimal("6.9"), Decimal("0.85"))
    assert q_low_rel is False

    # Low confidence fails
    q_low_conf, _ = is_candidate_qualified(True, Decimal("8.500"), Decimal("8.5"), Decimal("0.69"))
    assert q_low_conf is False


def test_jev_score_mapping_and_shortlist_math():
    assert map_jev_score_level(0) == Decimal("0.0000")
    assert map_jev_score_level(2) == Decimal("0.5000")
    assert map_jev_score_level(4) == Decimal("1.0000")

    score = compute_shortlist_score(
        {
            "persona_fit": 1.0,
            "observed_momentum": 0.75,
            "audience_usefulness": 0.75,
            "newness": 1.0,
            "storytelling": 0.5,
            "evidence_strength": 1.0,
            "production_feasibility": 1.0,
        }
    )
    assert score == Decimal("8.625")


def test_diversity_and_shortage_never_pads():
    seven = [
        RankableCandidate(id=f"c{i}", event_key=f"ev{i}", pillar_id=f"p{i % 3}", primary_author=f"a{i}", score=Decimal(f"{6 + i * 0.2:.2f}"))
        for i in range(7)
    ]
    selected, _ = select_diverse_top(seven, limit=10)
    assert len(selected) == 7


def test_net_30_due_date_and_overdue_rollover():
    # BUILD_PLAN Section 8 exact fixture: issued 10 Dec 2026 Net 30 -> due 9 Jan 2027; overdue starts 10 Jan 2027
    due = calculate_due_date(date(2026, 12, 10), 30)
    assert due == date(2027, 1, 9)
    assert is_overdue(due, date(2027, 1, 9)) is False
    assert is_overdue(due, date(2027, 1, 10)) is True
    assert aging_bucket(due, date(2027, 1, 10)) == "1-30"
    assert aging_bucket(None, date(2027, 1, 10)) == "awaiting_anchor"


def test_invoice_tax_and_receivable_reconciliation():
    # BUILD_PLAN Section 8 exact fixture: B=100,000, GST=18,000, gross=118,000, cash=108,000, accepted TDS=10,000 -> open=0
    base_minor = to_minor_units("100000")
    totals = calculate_invoice_totals(
        [{"description": "Brand Reel", "quantity": 1, "unit_rate_minor": base_minor}],
        default_tax_rate_pct=Decimal("18"),
    )
    assert totals["taxable_minor"] == 10_000_000
    assert totals["tax_minor"] == 1_800_000
    assert totals["gross_minor"] == 11_800_000

    open_after_accepted = compute_open_receivable(
        gross_minor=totals["gross_minor"],
        accepted_withholding_minor=to_minor_units("10000"),
        allocated_cash_minor=to_minor_units("108000"),
    )
    assert open_after_accepted == 0

    # Unverified withholding is NOT passed as accepted -> open balance stays 10,000 INR
    open_unverified_tds = compute_open_receivable(
        gross_minor=totals["gross_minor"],
        accepted_withholding_minor=0,
        allocated_cash_minor=to_minor_units("108000"),
    )
    assert open_unverified_tds == to_minor_units("10000")


def test_reminder_unique_key_idempotency():
    k1 = make_reminder_unique_key("ws1", "inv1", 1, "external_draft", "email", "Finance@Agency.com", "due_0")
    k2 = make_reminder_unique_key("ws1", "inv1", 1, "external_draft", "email", "finance@agency.com", "due_0")
    assert k1 == k2


def test_security_encryption_ssrf_and_csv_sanitization():
    ct, ver = encrypt_secret("ts_live_secret_987654321")
    assert "987654321" not in ct
    assert decrypt_secret(ct) == "ts_live_secret_987654321"
    assert mask_secret("ts_live_secret_987654321") == "ts_••••4321"

    with pytest.raises(ValueError):
        validate_public_url("http://127.0.0.1:8000/admin")
    with pytest.raises(ValueError):
        validate_public_url("http://169.254.169.254/latest/meta-data/")

    assert sanitize_csv_cell("=CMD|' /C calc'!A0").startswith("'")
