from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import AuthContext
from app.db.models import CreditTransaction, PlatformSetting, User, UserSession
from app.db.session import get_db
from app.domains.credits import (
    get_default_free_credits,
    is_platform_owner,
    require_platform_owner,
)

router = APIRouter(prefix="/admin", tags=["owner-admin"])


class AdjustCreditsPayload(BaseModel):
    mode: str = Field(pattern="^(add|reset)$")  # add | reset
    amount: int = Field(ge=0, le=100000)
    note: str = ""


class UpdateUserStatusPayload(BaseModel):
    is_active: bool


class UpdateDefaultCreditsPayload(BaseModel):
    default_free_credits: int = Field(ge=0, le=10000)


@router.get("/overview")
def admin_overview(
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    users = db.scalars(select(User)).all()
    public_users = [u for u in users if not is_platform_owner(u)]
    active_public = [u for u in public_users if u.is_active]
    exhausted_public = [u for u in public_users if (u.credits_allocated - u.credits_consumed) <= 0]
    total_consumed = sum(int(u.credits_consumed) for u in public_users)
    default_credits = get_default_free_credits(db)
    db.commit()

    return {
        "total_registered_users": len(users),
        "total_public_users": len(public_users),
        "active_users": sum(1 for u in users if u.is_active),
        "active_public_users": len(active_public),
        "exhausted_users": len(exhausted_public),
        "total_credits_consumed": total_consumed,
        "default_free_credits": default_credits,
    }


@router.get("/users")
def admin_list_users(
    q: str = Query(default="", max_length=200),
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    stmt = select(User).order_by(User.created_at.desc())
    if q.strip():
        stmt = stmt.where(User.email.ilike(f"%{q.strip()}%"))
    users = db.scalars(stmt.limit(200)).all()
    return [
        {
            "id": u.id,
            "email": u.email,
            "full_name": u.full_name,
            "app_role": "OWNER" if is_platform_owner(u) else "USER",
            "is_owner": is_platform_owner(u),
            "is_active": u.is_active,
            "credits_allocated": None if is_platform_owner(u) else int(u.credits_allocated),
            "credits_consumed": 0 if is_platform_owner(u) else int(u.credits_consumed),
            "credits_remaining": None if is_platform_owner(u) else max(0, int(u.credits_allocated) - int(u.credits_consumed)),
            "created_at": u.created_at.isoformat(),
        }
        for u in users
    ]


@router.get("/users/{user_id}/history")
def admin_user_history(
    user_id: str,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    txs = db.scalars(
        select(CreditTransaction)
        .where(CreditTransaction.user_id == user_id)
        .order_by(CreditTransaction.created_at.desc())
        .limit(100)
    ).all()
    return {
        "user": {
            "id": target.id,
            "email": target.email,
            "full_name": target.full_name,
            "is_owner": is_platform_owner(target),
            "is_active": target.is_active,
            "credits_allocated": int(target.credits_allocated),
            "credits_consumed": int(target.credits_consumed),
            "credits_remaining": max(0, int(target.credits_allocated) - int(target.credits_consumed)),
        },
        "transactions": [
            {
                "id": t.id,
                "tx_type": t.tx_type,
                "operation_type": t.operation_type,
                "credits_delta": t.credits_delta,
                "balance_after": t.balance_after,
                "status": t.status,
                "request_id": t.request_id,
                "metadata": t.metadata_json,
                "created_at": t.created_at.isoformat(),
            }
            for t in txs
        ],
    }


@router.post("/users/{user_id}/credits")
def admin_adjust_credits(
    user_id: str,
    payload: AdjustCreditsPayload,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if is_platform_owner(target):
        raise HTTPException(status_code=400, detail="Owner account already has unlimited access")

    if payload.mode == "add":
        target.credits_allocated = int(target.credits_allocated) + int(payload.amount)
        delta = int(payload.amount)
        tx_type = "admin_grant"
    else:
        # Reset: set remaining credits cleanly to `payload.amount` while preserving historical consumed count
        old_rem = max(0, int(target.credits_allocated) - int(target.credits_consumed))
        target.credits_allocated = int(target.credits_consumed) + int(payload.amount)
        delta = int(payload.amount) - old_rem
        tx_type = "admin_reset"

    new_rem = max(0, int(target.credits_allocated) - int(target.credits_consumed))
    db.add(
        CreditTransaction(
            user_id=target.id,
            tx_type=tx_type,
            operation_type="admin_adjustment",
            credits_delta=delta,
            balance_after=new_rem,
            status="completed",
            metadata_json={"admin_email": auth.user.email, "mode": payload.mode, "amount": payload.amount, "note": payload.note},
        )
    )
    db.commit()
    return {
        "user_id": target.id,
        "credits_allocated": int(target.credits_allocated),
        "credits_consumed": int(target.credits_consumed),
        "credits_remaining": new_rem,
    }


@router.patch("/users/{user_id}/status")
def admin_update_user_status(
    user_id: str,
    payload: UpdateUserStatusPayload,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if is_platform_owner(target):
        raise HTTPException(status_code=400, detail="Cannot disable the owner account")

    target.is_active = payload.is_active
    if not payload.is_active:
        now = datetime.now(timezone.utc)
        sessions = db.scalars(
            select(UserSession).where(UserSession.user_id == target.id, UserSession.revoked_at.is_(None))
        ).all()
        for s in sessions:
            s.revoked_at = now
    db.commit()
    return {"user_id": target.id, "is_active": target.is_active}


@router.put("/settings/default-credits")
def admin_set_default_credits(
    payload: UpdateDefaultCreditsPayload,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    setting = db.get(PlatformSetting, "default")
    if not setting:
        setting = PlatformSetting(id="default", default_free_credits=payload.default_free_credits, updated_by=auth.user.id)
        db.add(setting)
    else:
        setting.default_free_credits = payload.default_free_credits
        setting.updated_by = auth.user.id
    db.commit()
    return {"default_free_credits": setting.default_free_credits}
