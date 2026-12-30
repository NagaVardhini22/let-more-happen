from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP


def to_minor_units(amount: Decimal | str | int, minor_decimals: int = 2) -> int:
    """Convert major currency amount to integer minor units using Decimal half-up rounding (never float)."""
    dec = Decimal(str(amount))
    scale = Decimal(10) ** minor_decimals
    return int((dec * scale).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_minor_units(minor: int, minor_decimals: int = 2) -> Decimal:
    scale = Decimal(10) ** minor_decimals
    return (Decimal(minor) / scale).quantize(Decimal("0.01"))


def calculate_invoice_totals(lines: list[dict], default_tax_rate_pct: Decimal = Decimal("0")) -> dict:
    """
    Calculate invoice totals in integer minor units using Decimal arithmetic.
    Each line: {description, quantity, unit_rate_minor, tax_rate_pct?}
    gross_invoice = B + G + rounding_adjustment
    """
    taxable_minor = 0
    tax_minor = 0
    computed_lines = []

    for line in lines:
        qty = Decimal(str(line.get("quantity", 1)))
        rate_minor = int(line.get("unit_rate_minor", 0))
        rate_pct = Decimal(str(line.get("tax_rate_pct", default_tax_rate_pct)))
        line_taxable = int((qty * Decimal(rate_minor)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        line_tax = int(
            (Decimal(line_taxable) * rate_pct / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
        taxable_minor += line_taxable
        tax_minor += line_tax
        computed_lines.append(
            {
                "description": line.get("description", "Creator Deliverable"),
                "service_code": line.get("service_code", ""),
                "quantity": float(qty),
                "unit_rate_minor": rate_minor,
                "tax_rate_pct": str(rate_pct),
                "taxable_minor": line_taxable,
                "tax_minor": line_tax,
                "line_gross_minor": line_taxable + line_tax,
            }
        )

    rounding_adj = 0
    gross_minor = taxable_minor + tax_minor + rounding_adj
    return {
        "lines": computed_lines,
        "taxable_minor": taxable_minor,
        "tax_minor": tax_minor,
        "rounding_adjustment_minor": rounding_adj,
        "gross_minor": gross_minor,
    }


def calculate_due_date(anchor_local_date: date | None, terms_days: int) -> date | None:
    """
    due_date = anchor_local_date + agreed_calendar_days (anchor day is day 0).
    Example: 2026-12-10 + 30 days = 2027-01-09; overdue starts 2027-01-10.
    """
    if anchor_local_date is None:
        return None
    if terms_days < 0:
        raise ValueError("terms_days must be non-negative")
    return anchor_local_date + timedelta(days=terms_days)


def is_overdue(due_date: date | None, today_local: date) -> bool:
    """Due until end of due_date; overdue starts at next local midnight (today_local > due_date)."""
    if due_date is None:
        return False
    return today_local > due_date


def aging_bucket(due_date: date | None, today_local: date) -> str:
    if due_date is None:
        return "awaiting_anchor"
    days_over = (today_local - due_date).days
    if days_over <= 0:
        return "current"
    if days_over <= 30:
        return "1-30"
    if days_over <= 60:
        return "31-60"
    if days_over <= 90:
        return "61-90"
    return "90+"


def compute_open_receivable(
    gross_minor: int,
    credit_notes_minor: int = 0,
    accepted_withholding_minor: int = 0,
    allocated_cash_minor: int = 0,
    accepted_adjustments_minor: int = 0,
) -> int:
    """
    open_receivable = gross_invoice - C - T - R - A
    Only ACCEPTED withholding credits (T) reduce open receivable; pending/unverified TDS does not.
    """
    return gross_minor - credit_notes_minor - accepted_withholding_minor - allocated_cash_minor - accepted_adjustments_minor


def make_reminder_unique_key(
    workspace_id: str,
    invoice_id: str,
    schedule_version: int,
    reminder_kind: str,
    channel: str,
    recipient: str,
    local_due_slot: str,
) -> str:
    return f"{workspace_id}:{invoice_id}:v{schedule_version}:{reminder_kind}:{channel}:{recipient.lower()}:{local_due_slot}"


def financial_year_label(dt: date, fy_start_month: int = 4) -> str:
    if fy_start_month == 1:
        return str(dt.year)
    if dt.month >= fy_start_month:
        return f"{dt.year}-{str(dt.year + 1)[-2:]}"
    return f"{dt.year - 1}-{str(dt.year)[-2:]}"
