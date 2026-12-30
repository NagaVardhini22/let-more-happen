from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import AuthContext, get_current_auth
from app.db.models import CreditTransaction, PlatformSetting, User

# Backend source of truth for the Application Owner / Super Admin (configured via OWNER_EMAIL env var)
DEFAULT_INITIAL_FREE_CREDITS = 5


def get_owner_email() -> str:
    return (get_settings().owner_email or "").strip().lower()


def is_platform_owner_email(email: str | None) -> bool:
    owner = get_owner_email()
    return bool(owner and email and email.strip().lower() == owner)


def is_platform_owner(user: User | None) -> bool:
    return bool(user and is_platform_owner_email(user.email))


def require_platform_owner(auth: AuthContext = Depends(get_current_auth)) -> AuthContext:
    if not is_platform_owner(auth.user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner privileges required",
        )
    return auth


def get_default_free_credits(db: Session) -> int:
    setting = db.get(PlatformSetting, "default")
    if not setting:
        setting = PlatformSetting(id="default", default_free_credits=DEFAULT_INITIAL_FREE_CREDITS)
        db.add(setting)
        db.flush()
    return max(0, int(setting.default_free_credits))


def get_user_credit_summary(user: User) -> dict:
    owner = is_platform_owner(user)
    if owner:
        return {
            "app_role": "OWNER",
            "is_owner": True,
            "unlimited": True,
            "credits_allocated": None,
            "credits_consumed": 0,
            "credits_remaining": None,
        }
    remaining = max(0, int(user.credits_allocated) - int(user.credits_consumed))
    return {
        "app_role": "USER",
        "is_owner": False,
        "unlimited": False,
        "credits_allocated": int(user.credits_allocated),
        "credits_consumed": int(user.credits_consumed),
        "credits_remaining": remaining,
    }


@dataclass
class CreditReservation:
    unlimited: bool
    user_id: str
    cost: int
    operation_type: str
    workspace_id: str | None = None
    tx_id: str | None = None
    deduplicated: bool = False


def reserve_ai_credit(
    db: Session,
    user: User,
    operation_type: str,
    workspace_id: str | None = None,
    cost: int = 1,
    request_id: str | None = None,
) -> CreditReservation:
    """
    Atomically reserve `cost` credits before invoking an AI operation.
    - Owner (configured via OWNER_EMAIL env var): always unlimited, zero credits deducted.
    - Public user: atomic conditional UPDATE prevents race conditions and negative balances.
    - Duplicate `request_id`: prevents double-charging on retries or double-clicks.
    """
    if cost <= 0:
        return CreditReservation(unlimited=True, user_id=user.id, cost=0, operation_type=operation_type, workspace_id=workspace_id)

    if is_platform_owner(user):
        return CreditReservation(unlimited=True, user_id=user.id, cost=0, operation_type=operation_type, workspace_id=workspace_id)

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has been disabled by the administrator.",
        )

    if request_id:
        existing_tx = db.scalar(
            select(CreditTransaction).where(
                CreditTransaction.request_id == request_id,
                CreditTransaction.user_id == user.id,
            )
        )
        if existing_tx and existing_tx.status in {"reserved", "completed"}:
            return CreditReservation(
                unlimited=False,
                user_id=user.id,
                cost=cost,
                operation_type=operation_type,
                workspace_id=workspace_id,
                tx_id=existing_tx.id,
                deduplicated=True,
            )

    # Atomic conditional UPDATE: only succeeds if user is active and has >= cost remaining
    stmt = (
        update(User)
        .where(
            User.id == user.id,
            User.is_active == True,
            (User.credits_allocated - User.credits_consumed) >= cost,
        )
        .values(credits_consumed=User.credits_consumed + cost)
    )
    res = db.execute(stmt)
    if res.rowcount == 0:
        db.rollback()
        allocated = int(user.credits_allocated)
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                f"You've used all {allocated} of your free trial credits. "
                "Thank you for exploring our platform! Contact us to request additional access."
            ),
        )

    db.refresh(user)
    remaining_after = max(0, int(user.credits_allocated) - int(user.credits_consumed))
    tx = CreditTransaction(
        user_id=user.id,
        workspace_id=workspace_id,
        tx_type="usage_deduction",
        operation_type=operation_type,
        credits_delta=-cost,
        balance_after=remaining_after,
        status="reserved",
        request_id=request_id,
        metadata_json={"reserved_at": datetime.now(timezone.utc).isoformat()},
    )
    db.add(tx)
    db.commit()
    return CreditReservation(
        unlimited=False,
        user_id=user.id,
        cost=cost,
        operation_type=operation_type,
        workspace_id=workspace_id,
        tx_id=tx.id,
    )


def finalize_ai_credit(db: Session, reservation: CreditReservation) -> None:
    if reservation.unlimited or not reservation.tx_id or reservation.deduplicated:
        return
    tx = db.get(CreditTransaction, reservation.tx_id)
    if tx and tx.status == "reserved":
        tx.status = "completed"
        db.commit()


def refund_ai_credit(db: Session, reservation: CreditReservation, reason: str = "operation_failed") -> None:
    """Refund a reserved credit if the AI operation fails so failed requests never cost a credit."""
    if reservation.unlimited or not reservation.tx_id or reservation.deduplicated:
        return
    tx = db.get(CreditTransaction, reservation.tx_id)
    if not tx or tx.status == "refunded":
        return

    tx.status = "refunded"
    db.execute(
        update(User)
        .where(User.id == reservation.user_id, User.credits_consumed >= reservation.cost)
        .values(credits_consumed=User.credits_consumed - reservation.cost)
    )
    user = db.get(User, reservation.user_id)
    bal_after = max(0, int(user.credits_allocated) - int(user.credits_consumed)) if user else 0
    db.add(
        CreditTransaction(
            user_id=reservation.user_id,
            workspace_id=reservation.workspace_id,
            tx_type="usage_refund",
            operation_type=reservation.operation_type,
            credits_delta=reservation.cost,
            balance_after=bal_after,
            status="completed",
            metadata_json={"refunded_tx_id": tx.id, "reason": reason[:200]},
        )
    )
    db.commit()
