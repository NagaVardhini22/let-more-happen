from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import AuthContext, get_current_auth, record_audit, require_workspace_access
from app.core.security import encrypt_secret
from app.db.models import (
    Agency,
    Brand,
    Contact,
    Deal,
    Deliverable,
    Invoice,
    InvoiceAdjustment,
    PaymentAllocation,
    PaymentEvent,
    ProductionItem,
    ReminderOccurrence,
    SellerProfile,
)
from app.db.session import get_db
from app.domains.finance_math import (
    aging_bucket,
    calculate_due_date,
    calculate_invoice_totals,
    compute_open_receivable,
    financial_year_label,
    is_overdue,
    make_reminder_unique_key,
)

router = APIRouter(tags=["brand-revenue"])

REVENUE_WRITE_ROLES = {"owner", "manager", "accountant"}
REVENUE_READ_ROLES = {"owner", "manager", "accountant", "viewer"}


class BrandPayload(BaseModel):
    name: str
    website: str = ""
    category: str = ""
    notes: str = ""


class AgencyPayload(BaseModel):
    legal_name: str
    gstin_or_tax_id: str = ""
    billing_address: str = ""
    state_or_country: str = ""
    typical_terms_days: int = 30
    notes: str = ""


class ContactPayload(BaseModel):
    entity_type: str  # brand | agency
    entity_id: str
    name: str
    role: str = ""
    email: str = ""
    phone: str = ""
    is_verified: bool = False


class DealCreatePayload(BaseModel):
    creator_profile_id: str
    brand_id: str
    payer_agency_id: str | None = None
    name: str
    currency: str = "INR"
    base_fee_minor: int = Field(ge=0)
    pipeline_state: str = "lead"
    terms_anchor_type: str = "invoice_issue"
    terms_days: int = 30
    tax_config: dict = Field(default_factory=dict)
    rights: dict = Field(default_factory=dict)
    campaign_start: date | None = None
    campaign_end: date | None = None
    notes: str = ""


class DealUpdatePayload(BaseModel):
    name: str | None = None
    pipeline_state: str | None = None
    base_fee_minor: int | None = None
    terms_anchor_type: str | None = None
    terms_days: int | None = None
    notes: str | None = None


class DeliverablePayload(BaseModel):
    deal_id: str
    deliverable_type: str = "reel"
    quantity: int = 1
    due_date: date | None = None
    approval_deadline: date | None = None
    rights_expiry_date: date | None = None
    status: str = "planned"
    live_url: str = ""
    proof_note: str = ""


class SellerProfilePayload(BaseModel):
    legal_name: str
    gstin_or_tax_id: str = ""
    address: str = ""
    state_or_country: str = ""
    bank_details_plaintext: str = ""
    invoice_prefix: str = "CB"
    is_statutory_verified: bool = False


class InvoiceCreatePayload(BaseModel):
    deal_id: str
    seller_profile_id: str | None = None
    invoice_number: str
    currency: str = "INR"
    lines: list[dict]
    default_tax_rate_pct: str = "0"
    terms_anchor_type: str = "invoice_issue"
    anchor_date: date | None = None
    terms_days: int = 30
    timezone: str = "Asia/Kolkata"


class TermsUpdatePayload(BaseModel):
    anchor_date: date | None = None
    terms_days: int
    override_reason: str = Field(min_length=3)


class PaymentCreatePayload(BaseModel):
    payer_name: str
    currency: str = "INR"
    amount_minor: int = Field(gt=0)
    receipt_date: date
    bank_reference: str = ""
    notes: str = ""
    allocations: list[dict] = Field(default_factory=list)  # [{invoice_id, amount_minor}]


class AdjustmentCreatePayload(BaseModel):
    invoice_id: str
    kind: str  # credit_note | withholding_credit | settlement_adjustment
    amount_minor: int = Field(gt=0)
    status: str = "accepted"  # pending | accepted
    reference: str = ""
    reason: str = ""


class ReminderDraftPayload(BaseModel):
    invoice_id: str
    recipient: str
    reminder_kind: str = "external_draft"
    local_due_slot: str = "due_0"


def _invoice_balance(db: Session, inv: Invoice) -> dict:
    allocs = db.scalars(select(PaymentAllocation).where(PaymentAllocation.invoice_id == inv.id)).all()
    adjs = db.scalars(select(InvoiceAdjustment).where(InvoiceAdjustment.invoice_id == inv.id)).all()

    allocated_cash = sum(a.amount_minor for a in allocs)
    credit_notes = sum(a.amount_minor for a in adjs if a.kind == "credit_note" and a.status == "accepted")
    accepted_tds = sum(a.amount_minor for a in adjs if a.kind == "withholding_credit" and a.status == "accepted")
    pending_tds = sum(a.amount_minor for a in adjs if a.kind == "withholding_credit" and a.status == "pending")
    accepted_adj = sum(a.amount_minor for a in adjs if a.kind == "settlement_adjustment" and a.status == "accepted")

    open_rec = compute_open_receivable(
        gross_minor=inv.gross_minor,
        credit_notes_minor=credit_notes,
        accepted_withholding_minor=accepted_tds,
        allocated_cash_minor=allocated_cash,
        accepted_adjustments_minor=accepted_adj,
    )
    today_d = date.today()
    return {
        "allocated_cash_minor": allocated_cash,
        "credit_notes_minor": credit_notes,
        "accepted_withholding_minor": accepted_tds,
        "pending_withholding_minor": pending_tds,
        "accepted_adjustments_minor": accepted_adj,
        "open_receivable_minor": open_rec,
        "aging_bucket": aging_bucket(inv.due_date, today_d) if open_rec > 0 else "settled",
        "is_overdue": open_rec > 0 and is_overdue(inv.due_date, today_d),
    }


def _sync_invoice_status(db: Session, inv: Invoice) -> dict:
    bal = _invoice_balance(db, inv)
    if inv.financial_status not in {"draft", "void", "disputed"}:
        if bal["open_receivable_minor"] <= 0:
            inv.financial_status = "settled"
            # Stop future unsent reminders on full settlement
            unsent = db.scalars(
                select(ReminderOccurrence).where(
                    ReminderOccurrence.invoice_id == inv.id,
                    ReminderOccurrence.state.in_(["draft", "approved"]),
                )
            ).all()
            for r in unsent:
                r.state = "cancelled"
        elif bal["allocated_cash_minor"] > 0 or bal["accepted_withholding_minor"] > 0 or bal["credit_notes_minor"] > 0:
            inv.financial_status = "overdue" if bal["is_overdue"] else "partially_settled"
        else:
            inv.financial_status = "overdue" if bal["is_overdue"] else "issued"
    return bal


# ---------------------------------------------------------------------------
# Brands, Agencies, Contacts
# ---------------------------------------------------------------------------
@router.get("/workspaces/{workspace_id}/relationships")
def list_relationships(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_READ_ROLES)
    brands = db.scalars(select(Brand).where(Brand.workspace_id == workspace_id).order_by(Brand.name)).all()
    agencies = db.scalars(select(Agency).where(Agency.workspace_id == workspace_id).order_by(Agency.legal_name)).all()
    contacts = db.scalars(select(Contact).where(Contact.workspace_id == workspace_id).order_by(Contact.name)).all()
    return {
        "brands": [{"id": b.id, "name": b.name, "website": b.website, "category": b.category, "notes": b.notes} for b in brands],
        "agencies": [
            {
                "id": a.id,
                "legal_name": a.legal_name,
                "gstin_or_tax_id": a.gstin_or_tax_id,
                "billing_address": a.billing_address,
                "state_or_country": a.state_or_country,
                "typical_terms_days": a.typical_terms_days,
                "notes": a.notes,
            }
            for a in agencies
        ],
        "contacts": [
            {
                "id": c.id,
                "entity_type": c.entity_type,
                "entity_id": c.entity_id,
                "name": c.name,
                "role": c.role,
                "email": c.email,
                "phone": c.phone,
                "is_verified": c.is_verified,
            }
            for c in contacts
        ],
    }


@router.post("/workspaces/{workspace_id}/brands", status_code=201)
def create_brand(
    workspace_id: str,
    payload: BrandPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    b = Brand(workspace_id=workspace_id, **payload.model_dump())
    db.add(b)
    db.commit()
    return {"id": b.id, "name": b.name}


@router.post("/workspaces/{workspace_id}/agencies", status_code=201)
def create_agency(
    workspace_id: str,
    payload: AgencyPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    a = Agency(workspace_id=workspace_id, **payload.model_dump())
    db.add(a)
    db.commit()
    return {"id": a.id, "legal_name": a.legal_name}


@router.post("/workspaces/{workspace_id}/contacts", status_code=201)
def create_contact(
    workspace_id: str,
    payload: ContactPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    c = Contact(workspace_id=workspace_id, **payload.model_dump())
    db.add(c)
    db.commit()
    return {"id": c.id, "name": c.name}


# ---------------------------------------------------------------------------
# Deals & Deliverables
# ---------------------------------------------------------------------------
@router.get("/workspaces/{workspace_id}/deals")
def list_deals(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_READ_ROLES)
    deals = db.scalars(select(Deal).where(Deal.workspace_id == workspace_id).order_by(Deal.created_at.desc())).all()
    brand_map = {b.id: b.name for b in db.scalars(select(Brand).where(Brand.workspace_id == workspace_id)).all()}
    agency_map = {a.id: a.legal_name for a in db.scalars(select(Agency).where(Agency.workspace_id == workspace_id)).all()}
    delivs = db.scalars(select(Deliverable).where(Deliverable.workspace_id == workspace_id)).all()
    delivs_by_deal: dict[str, list[dict]] = {}
    for d in delivs:
        delivs_by_deal.setdefault(d.deal_id, []).append(
            {
                "id": d.id,
                "deliverable_type": d.deliverable_type,
                "quantity": d.quantity,
                "due_date": d.due_date.isoformat() if d.due_date else None,
                "rights_expiry_date": d.rights_expiry_date.isoformat() if d.rights_expiry_date else None,
                "status": d.status,
                "live_url": d.live_url,
            }
        )
    return [
        {
            "id": d.id,
            "creator_profile_id": d.creator_profile_id,
            "brand_id": d.brand_id,
            "brand_name": brand_map.get(d.brand_id, "Unknown"),
            "payer_agency_id": d.payer_agency_id,
            "payer_agency_name": agency_map.get(d.payer_agency_id, "") if d.payer_agency_id else "",
            "name": d.name,
            "currency": d.currency,
            "base_fee_minor": d.base_fee_minor,
            "pipeline_state": d.pipeline_state,
            "terms_anchor_type": d.terms_anchor_type,
            "terms_days": d.terms_days,
            "deliverables": delivs_by_deal.get(d.id, []),
            "notes": d.notes,
        }
        for d in deals
    ]


@router.post("/workspaces/{workspace_id}/deals", status_code=201)
def create_deal(
    workspace_id: str,
    payload: DealCreatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    d = Deal(
        workspace_id=workspace_id,
        creator_profile_id=payload.creator_profile_id,
        brand_id=payload.brand_id,
        payer_agency_id=payload.payer_agency_id,
        name=payload.name,
        currency=payload.currency,
        base_fee_minor=payload.base_fee_minor,
        pipeline_state=payload.pipeline_state,
        terms_anchor_type=payload.terms_anchor_type,
        terms_days=payload.terms_days,
        tax_config_json=payload.tax_config,
        rights_json=payload.rights,
        campaign_start=payload.campaign_start,
        campaign_end=payload.campaign_end,
        notes=payload.notes,
    )
    db.add(d)
    db.flush()
    record_audit(db, workspace_id, auth.user.id, "deal.created", "deal", d.id, {"name": d.name, "base_fee_minor": d.base_fee_minor})
    db.commit()
    return {"id": d.id, "name": d.name, "pipeline_state": d.pipeline_state}


@router.patch("/workspaces/{workspace_id}/deals/{deal_id}")
def update_deal(
    workspace_id: str,
    deal_id: str,
    payload: DealUpdatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    d = db.scalar(select(Deal).where(Deal.id == deal_id, Deal.workspace_id == workspace_id))
    if not d:
        raise HTTPException(status_code=404, detail="Deal not found")
    for k, v in payload.model_dump(exclude_none=True).items():
        setattr(d, k, v)
    d.version += 1
    db.commit()
    return {"id": d.id, "pipeline_state": d.pipeline_state, "version": d.version}


@router.post("/workspaces/{workspace_id}/deliverables", status_code=201)
def create_deliverable(
    workspace_id: str,
    payload: DeliverablePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    dl = Deliverable(workspace_id=workspace_id, **payload.model_dump())
    db.add(dl)
    db.commit()
    return {"id": dl.id, "status": dl.status}


# ---------------------------------------------------------------------------
# Seller Profiles, Invoices, Terms, Payments & Adjustments
# ---------------------------------------------------------------------------
@router.get("/workspaces/{workspace_id}/seller-profiles")
def list_seller_profiles(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "accountant"})
    rows = db.scalars(select(SellerProfile).where(SellerProfile.workspace_id == workspace_id)).all()
    return [
        {
            "id": s.id,
            "legal_name": s.legal_name,
            "gstin_or_tax_id": s.gstin_or_tax_id,
            "address": s.address,
            "state_or_country": s.state_or_country,
            "invoice_prefix": s.invoice_prefix,
            "is_statutory_verified": s.is_statutory_verified,
            "has_bank_details": bool(s.encrypted_bank_details),
        }
        for s in rows
    ]


@router.post("/workspaces/{workspace_id}/seller-profiles", status_code=201)
def create_seller_profile(
    workspace_id: str,
    payload: SellerProfilePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "accountant"})
    enc_bank = encrypt_secret(payload.bank_details_plaintext)[0] if payload.bank_details_plaintext.strip() else None
    sp = SellerProfile(
        workspace_id=workspace_id,
        legal_name=payload.legal_name,
        gstin_or_tax_id=payload.gstin_or_tax_id,
        address=payload.address,
        state_or_country=payload.state_or_country,
        encrypted_bank_details=enc_bank,
        invoice_prefix=payload.invoice_prefix,
        is_statutory_verified=payload.is_statutory_verified,
    )
    db.add(sp)
    db.commit()
    return {"id": sp.id, "legal_name": sp.legal_name}


@router.get("/workspaces/{workspace_id}/invoices")
def list_invoices(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_READ_ROLES)
    invs = db.scalars(select(Invoice).where(Invoice.workspace_id == workspace_id).order_by(Invoice.created_at.desc())).all()
    res = []
    for inv in invs:
        bal = _sync_invoice_status(db, inv)
        res.append(
            {
                "id": inv.id,
                "deal_id": inv.deal_id,
                "invoice_number": inv.invoice_number,
                "financial_year": inv.financial_year,
                "currency": inv.currency,
                "financial_status": inv.financial_status,
                "taxable_minor": inv.taxable_minor,
                "tax_minor": inv.tax_minor,
                "gross_minor": inv.gross_minor,
                "terms_anchor_type": inv.terms_anchor_type,
                "anchor_date": inv.anchor_date.isoformat() if inv.anchor_date else None,
                "terms_days": inv.terms_days,
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "schedule_version": inv.schedule_version,
                "issued_at": inv.issued_at.isoformat() if inv.issued_at else None,
                "lines": inv.lines_json,
                **bal,
            }
        )
    db.commit()
    return res


@router.post("/workspaces/{workspace_id}/invoices", status_code=201)
def create_invoice_draft(
    workspace_id: str,
    payload: InvoiceCreatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    ctx = require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    deal = db.scalar(select(Deal).where(Deal.id == payload.deal_id, Deal.workspace_id == workspace_id))
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    totals = calculate_invoice_totals(payload.lines, Decimal(payload.default_tax_rate_pct))
    due_d = calculate_due_date(payload.anchor_date, payload.terms_days)
    fy = financial_year_label(
        payload.anchor_date or date.today(),
        ctx.workspace.financial_year_start_month if ctx.workspace else 4,
    )
    inv = Invoice(
        workspace_id=workspace_id,
        deal_id=deal.id,
        seller_profile_id=payload.seller_profile_id,
        invoice_number=payload.invoice_number.strip(),
        financial_year=fy,
        currency=payload.currency,
        financial_status="draft",
        taxable_minor=totals["taxable_minor"],
        tax_minor=totals["tax_minor"],
        rounding_adjustment_minor=totals["rounding_adjustment_minor"],
        gross_minor=totals["gross_minor"],
        lines_json=totals["lines"],
        terms_anchor_type=payload.terms_anchor_type,
        anchor_date=payload.anchor_date,
        terms_days=payload.terms_days,
        due_date=due_d,
        timezone=payload.timezone,
    )
    db.add(inv)
    db.flush()
    record_audit(db, workspace_id, auth.user.id, "invoice.draft_created", "invoice", inv.id, {"gross_minor": inv.gross_minor})
    db.commit()
    return {
        "id": inv.id,
        "invoice_number": inv.invoice_number,
        "financial_status": inv.financial_status,
        "gross_minor": inv.gross_minor,
        "due_date": inv.due_date.isoformat() if inv.due_date else None,
    }


@router.post("/workspaces/{workspace_id}/invoices/{invoice_id}/issue")
def issue_invoice(
    workspace_id: str,
    invoice_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.workspace_id == workspace_id))
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if inv.financial_status != "draft":
        raise HTTPException(status_code=400, detail="Only draft invoices can be issued")
    now = datetime.now(timezone.utc)
    inv.issued_at = now
    if inv.terms_anchor_type == "invoice_issue" and inv.anchor_date is None:
        inv.anchor_date = now.date()
        inv.due_date = calculate_due_date(inv.anchor_date, inv.terms_days)
    inv.financial_status = "issued"
    record_audit(db, workspace_id, auth.user.id, "invoice.issued", "invoice", inv.id, {"due_date": str(inv.due_date)})
    db.commit()
    return {"id": inv.id, "financial_status": inv.financial_status, "due_date": inv.due_date.isoformat() if inv.due_date else None}


@router.patch("/workspaces/{workspace_id}/invoices/{invoice_id}/terms")
def update_invoice_terms(
    workspace_id: str,
    invoice_id: str,
    payload: TermsUpdatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.workspace_id == workspace_id))
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    inv.anchor_date = payload.anchor_date
    inv.terms_days = payload.terms_days
    inv.due_date = calculate_due_date(payload.anchor_date, payload.terms_days)
    inv.override_reason = payload.override_reason
    inv.schedule_version += 1
    # Cancel old unsent reminders on due-date edit
    old_rems = db.scalars(
        select(ReminderOccurrence).where(
            ReminderOccurrence.invoice_id == inv.id,
            ReminderOccurrence.state.in_(["draft", "approved"]),
        )
    ).all()
    for r in old_rems:
        r.state = "cancelled"
    record_audit(
        db,
        workspace_id,
        auth.user.id,
        "invoice.terms_overridden",
        "invoice",
        inv.id,
        {"due_date": str(inv.due_date), "schedule_version": inv.schedule_version, "reason": payload.override_reason},
    )
    db.commit()
    return {"id": inv.id, "due_date": inv.due_date.isoformat() if inv.due_date else None, "schedule_version": inv.schedule_version}


@router.post("/workspaces/{workspace_id}/payments", status_code=201)
def record_payment_and_allocate(
    workspace_id: str,
    payload: PaymentCreatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    total_alloc = sum(int(a["amount_minor"]) for a in payload.allocations)
    if total_alloc > payload.amount_minor:
        raise HTTPException(status_code=400, detail="Total allocation exceeds receipt amount")

    pe = PaymentEvent(
        workspace_id=workspace_id,
        event_type="receipt",
        payer_name=payload.payer_name,
        currency=payload.currency,
        amount_minor=payload.amount_minor,
        receipt_date=payload.receipt_date,
        bank_reference=payload.bank_reference,
        notes=payload.notes,
    )
    db.add(pe)
    db.flush()

    updated_invoices = []
    for a in payload.allocations:
        inv = db.scalar(select(Invoice).where(Invoice.id == a["invoice_id"], Invoice.workspace_id == workspace_id))
        if not inv:
            raise HTTPException(status_code=404, detail=f"Invoice {a['invoice_id']} not found")
        if inv.currency != payload.currency:
            raise HTTPException(status_code=400, detail="Currency mismatch between payment and invoice")
        db.add(
            PaymentAllocation(
                workspace_id=workspace_id,
                payment_event_id=pe.id,
                invoice_id=inv.id,
                amount_minor=int(a["amount_minor"]),
            )
        )
        db.flush()
        bal = _sync_invoice_status(db, inv)
        updated_invoices.append({"invoice_id": inv.id, "financial_status": inv.financial_status, "open_receivable_minor": bal["open_receivable_minor"]})

    record_audit(db, workspace_id, auth.user.id, "payment.recorded", "payment_event", pe.id, {"amount_minor": pe.amount_minor, "bank_reference": pe.bank_reference})
    db.commit()
    return {"payment_id": pe.id, "unallocated_minor": payload.amount_minor - total_alloc, "invoices": updated_invoices}


@router.post("/workspaces/{workspace_id}/adjustments", status_code=201)
def create_invoice_adjustment(
    workspace_id: str,
    payload: AdjustmentCreatePayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    inv = db.scalar(select(Invoice).where(Invoice.id == payload.invoice_id, Invoice.workspace_id == workspace_id))
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    adj = InvoiceAdjustment(
        workspace_id=workspace_id,
        invoice_id=inv.id,
        kind=payload.kind,
        amount_minor=payload.amount_minor,
        status=payload.status,
        reference=payload.reference,
        reason=payload.reason,
        accepted_at=datetime.now(timezone.utc) if payload.status == "accepted" else None,
    )
    db.add(adj)
    db.flush()
    bal = _sync_invoice_status(db, inv)
    record_audit(db, workspace_id, auth.user.id, f"invoice.{payload.kind}", "invoice", inv.id, {"amount_minor": payload.amount_minor, "status": payload.status})
    db.commit()
    return {"id": adj.id, "invoice_status": inv.financial_status, "open_receivable_minor": bal["open_receivable_minor"]}


# ---------------------------------------------------------------------------
# Collections, Reminders & Revenue Reports / Forecasting
# ---------------------------------------------------------------------------
@router.post("/workspaces/{workspace_id}/reminders/draft", status_code=201)
def create_reminder_draft(
    workspace_id: str,
    payload: ReminderDraftPayload,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_WRITE_ROLES)
    inv = db.scalar(select(Invoice).where(Invoice.id == payload.invoice_id, Invoice.workspace_id == workspace_id))
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    bal = _sync_invoice_status(db, inv)
    if bal["open_receivable_minor"] <= 0:
        raise HTTPException(status_code=400, detail="Invoice is already settled; no reminder needed")

    ukey = make_reminder_unique_key(
        workspace_id, inv.id, inv.schedule_version, payload.reminder_kind, "email", payload.recipient, payload.local_due_slot
    )
    existing = db.scalar(select(ReminderOccurrence).where(ReminderOccurrence.unique_key == ukey))
    if existing:
        return {"id": existing.id, "state": existing.state, "subject": existing.subject, "body": existing.body, "deduplicated": True}

    open_major = Decimal(bal["open_receivable_minor"]) / Decimal(100)
    subject = f"Payment Reminder: Invoice {inv.invoice_number} ({inv.currency} {open_major:,.2f} open)"
    body = (
        f"Hello,\n\nThis is a factual reminder regarding Invoice {inv.invoice_number}.\n"
        f"Open Receivable Balance: {inv.currency} {open_major:,.2f}\n"
        f"Agreed Due Date: {inv.due_date.isoformat() if inv.due_date else 'Awaiting payment anchor'}\n\n"
        "Please share the payment reference once remitted.\n"
    )
    rem = ReminderOccurrence(
        workspace_id=workspace_id,
        invoice_id=inv.id,
        unique_key=ukey,
        schedule_version=inv.schedule_version,
        reminder_kind=payload.reminder_kind,
        channel="email",
        recipient=payload.recipient,
        due_at=datetime.now(timezone.utc),
        subject=subject,
        body=body,
        state="draft",
    )
    db.add(rem)
    db.commit()
    return {"id": rem.id, "state": rem.state, "subject": rem.subject, "body": rem.body, "deduplicated": False}


@router.get("/workspaces/{workspace_id}/collections")
def get_collections(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_READ_ROLES)
    invs = db.scalars(
        select(Invoice).where(Invoice.workspace_id == workspace_id, Invoice.financial_status != "void")
    ).all()
    aging_summary = {"current": 0, "1-30": 0, "31-60": 0, "61-90": 0, "90+": 0, "awaiting_anchor": 0}
    open_items = []
    for inv in invs:
        bal = _sync_invoice_status(db, inv)
        if bal["open_receivable_minor"] > 0 and inv.financial_status != "draft":
            bkt = bal["aging_bucket"]
            if bkt in aging_summary:
                aging_summary[bkt] += bal["open_receivable_minor"]
            open_items.append(
                {
                    "invoice_id": inv.id,
                    "invoice_number": inv.invoice_number,
                    "currency": inv.currency,
                    "due_date": inv.due_date.isoformat() if inv.due_date else None,
                    "financial_status": inv.financial_status,
                    **bal,
                }
            )
    reminders = db.scalars(
        select(ReminderOccurrence)
        .where(ReminderOccurrence.workspace_id == workspace_id)
        .order_by(ReminderOccurrence.created_at.desc())
        .limit(50)
    ).all()
    db.commit()
    return {
        "aging_summary_minor": aging_summary,
        "open_receivables": open_items,
        "reminders": [
            {
                "id": r.id,
                "invoice_id": r.invoice_id,
                "recipient": r.recipient,
                "subject": r.subject,
                "body": r.body,
                "state": r.state,
                "schedule_version": r.schedule_version,
            }
            for r in reminders
        ],
    }


@router.get("/workspaces/{workspace_id}/reports/revenue")
def get_revenue_report(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    """
    Keeps Contracted Value, Invoiced Value (excl. tax), Tax Collected, Cash Received,
    Accepted Withholding, Open Receivables, and Overdue Balance strictly separate per currency.
    """
    require_workspace_access(workspace_id, db, auth, allowed_roles=REVENUE_READ_ROLES)
    deals = db.scalars(select(Deal).where(Deal.workspace_id == workspace_id, Deal.pipeline_state != "cancelled")).all()
    invs = db.scalars(select(Invoice).where(Invoice.workspace_id == workspace_id, Invoice.financial_status != "void")).all()
    payments = db.scalars(select(PaymentEvent).where(PaymentEvent.workspace_id == workspace_id, PaymentEvent.event_type == "receipt")).all()

    by_currency: dict[str, dict] = {}

    def bucket(cur: str) -> dict:
        return by_currency.setdefault(
            cur,
            {
                "currency": cur,
                "contracted_value_minor": 0,
                "invoiced_taxable_minor": 0,
                "tax_billed_minor": 0,
                "cash_received_minor": 0,
                "accepted_withholding_minor": 0,
                "open_receivables_minor": 0,
                "overdue_minor": 0,
                "deal_count": 0,
                "invoice_count": 0,
            },
        )

    for d in deals:
        b = bucket(d.currency)
        b["contracted_value_minor"] += d.base_fee_minor
        b["deal_count"] += 1

    for inv in invs:
        if inv.financial_status == "draft":
            continue
        bal = _sync_invoice_status(db, inv)
        b = bucket(inv.currency)
        b["invoiced_taxable_minor"] += inv.taxable_minor
        b["tax_billed_minor"] += inv.tax_minor
        b["accepted_withholding_minor"] += bal["accepted_withholding_minor"]
        b["open_receivables_minor"] += max(bal["open_receivable_minor"], 0)
        if bal["is_overdue"]:
            b["overdue_minor"] += max(bal["open_receivable_minor"], 0)
        b["invoice_count"] += 1

    for p in payments:
        b = bucket(p.currency)
        b["cash_received_minor"] += p.amount_minor

    # Simple transparent weighted pipeline forecast
    stage_weights = {"lead": 0.15, "negotiating": 0.40, "agreed": 0.85, "in_production": 0.90, "submitted": 0.95, "approved": 0.98, "live": 1.0}
    forecast_by_currency: dict[str, dict] = {}
    for d in deals:
        if d.pipeline_state in stage_weights:
            f = forecast_by_currency.setdefault(d.currency, {"currency": d.currency, "weighted_pipeline_minor": 0, "active_deals": 0})
            f["weighted_pipeline_minor"] += int(d.base_fee_minor * stage_weights[d.pipeline_state])
            f["active_deals"] += 1

    db.commit()
    return {
        "basis_disclaimer": "Management reporting only (not statutory tax recognition advice). Contracted, invoiced service value, tax, withholding, and cash are reported separately by currency.",
        "by_currency": list(by_currency.values()),
        "forecast": {
            "by_currency": list(forecast_by_currency.values()),
            "seasonality_note": "Limited-history caveat: with less than 12 full months of imported deals, seasonal patterns are labeled speculative.",
        },
    }


@router.get("/workspaces/{workspace_id}/calendar")
def get_workspace_calendar(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    events = []
    for p in db.scalars(select(ProductionItem).where(ProductionItem.workspace_id == workspace_id)).all():
        if p.planned_date:
            events.append({"date": p.planned_date.isoformat(), "type": "production", "title": p.title, "state": p.state, "id": p.id})
    for dl in db.scalars(select(Deliverable).where(Deliverable.workspace_id == workspace_id)).all():
        if dl.due_date:
            events.append({"date": dl.due_date.isoformat(), "type": "deliverable", "title": f"Deliverable: {dl.deliverable_type} x{dl.quantity}", "state": dl.status, "id": dl.id})
        if dl.rights_expiry_date:
            events.append({"date": dl.rights_expiry_date.isoformat(), "type": "rights_expiry", "title": f"Usage rights expire ({dl.deliverable_type})", "state": dl.status, "id": dl.id})
    for inv in db.scalars(select(Invoice).where(Invoice.workspace_id == workspace_id, Invoice.financial_status != "void")).all():
        if inv.due_date:
            events.append({"date": inv.due_date.isoformat(), "type": "invoice_due", "title": f"Invoice {inv.invoice_number} due", "state": inv.financial_status, "id": inv.id})
    events.sort(key=lambda e: e["date"])
    return events
