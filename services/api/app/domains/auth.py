from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import (
    SESSION_COOKIE_NAME,
    AuthContext,
    get_current_auth,
    record_audit,
    require_workspace_access,
)
from app.core.security import generate_token, hash_password, hash_token, verify_password
from app.db.models import CreditTransaction, CreatorProfile, Membership, ProviderConnection, User, UserSession, Workspace
from app.db.session import get_db, set_workspace_rls
from app.domains.credits import (
    get_default_free_credits,
    get_user_credit_summary,
    is_platform_owner,
    is_platform_owner_email,
)
from app.domains.provider_catalog import seed_default_providers

router = APIRouter(tags=["auth-tenancy"])


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=128)
    workspace_name: str = Field(default="Creator Brahma Studio", min_length=1, max_length=200)
    timezone: str = "Asia/Kolkata"
    default_currency: str = "INR"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class CreateWorkspaceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    workspace_type: str = "creator"
    timezone: str = "Asia/Kolkata"
    default_currency: str = "INR"
    financial_year_start_month: int = 4


class CreateProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    handles: dict = Field(default_factory=dict)
    primary_platform: str = "instagram"
    timezone: str = "Asia/Kolkata"


class UpdateProfileRequest(BaseModel):
    display_name: str | None = None
    handles: dict | None = None
    primary_platform: str | None = None
    timezone: str | None = None
    early_signal_enabled: bool | None = None
    refresh_cadence_hours: int | None = None


def _issue_session(db: Session, user: User, response: Response) -> tuple[str, UserSession]:
    settings = get_settings()
    raw_token = generate_token(32)
    csrf = generate_token(24)
    sess = UserSession(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        csrf_token=csrf,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=settings.session_ttl_hours),
    )
    db.add(sess)
    db.flush()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.public_origin.startswith("https://"),
        max_age=settings.session_ttl_hours * 3600,
    )
    return raw_token, sess


@router.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)):
    existing = db.scalar(select(User).where(User.email == payload.email.lower()))
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    email_lower = payload.email.lower().strip()
    owner_flag = is_platform_owner_email(email_lower)
    initial_credits = 0 if owner_flag else get_default_free_credits(db)

    user = User(
        email=email_lower,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        app_role="OWNER" if owner_flag else "USER",
        credits_allocated=initial_credits,
        credits_consumed=0,
    )
    db.add(user)
    db.flush()

    if not owner_flag:
        db.add(
            CreditTransaction(
                user_id=user.id,
                tx_type="initial_grant",
                operation_type="initial_allocation",
                credits_delta=initial_credits,
                balance_after=initial_credits,
                status="completed",
                metadata_json={"source": "registration"},
            )
        )

    ws = Workspace(
        name=payload.workspace_name.strip(),
        timezone=payload.timezone,
        default_currency=payload.default_currency,
    )
    db.add(ws)
    db.flush()

    membership = Membership(user_id=user.id, workspace_id=ws.id, role="owner")
    db.add(membership)
    db.flush()

    set_workspace_rls(db, ws.id)
    seed_default_providers(db, ws.id)

    profile = CreatorProfile(
        workspace_id=ws.id,
        display_name=user.full_name,
        primary_platform="instagram",
        timezone=payload.timezone,
        state="onboarding",
    )
    db.add(profile)
    record_audit(db, ws.id, user.id, "workspace.created", "workspace", ws.id, {"name": ws.name})

    raw_token, sess = _issue_session(db, user, response)
    db.commit()
    credits = get_user_credit_summary(user)
    return {
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "app_role": credits["app_role"],
            "is_owner": credits["is_owner"],
        },
        "credits": credits,
        "workspace": {"id": ws.id, "name": ws.name, "timezone": ws.timezone, "default_currency": ws.default_currency},
        "default_profile_id": profile.id,
        "csrf_token": sess.csrf_token,
        "token": raw_token,
    }


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.lower().strip()))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Your account has been disabled by the administrator.")

    # Ensure backend role matches exact owner email invariant
    expected_role = "OWNER" if is_platform_owner(user) else "USER"
    if user.app_role != expected_role:
        user.app_role = expected_role

    raw_token, sess = _issue_session(db, user, response)
    memberships = db.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    ws_ids = [m.workspace_id for m in memberships]
    workspaces = db.scalars(select(Workspace).where(Workspace.id.in_(ws_ids))).all() if ws_ids else []
    db.commit()
    credits = get_user_credit_summary(user)
    return {
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "app_role": credits["app_role"],
            "is_owner": credits["is_owner"],
        },
        "credits": credits,
        "workspaces": [
            {"id": w.id, "name": w.name, "timezone": w.timezone, "default_currency": w.default_currency, "demo_mode": w.demo_mode}
            for w in workspaces
        ],
        "csrf_token": sess.csrf_token,
        "token": raw_token,
    }


@router.get("/auth/session")
def get_session(auth: AuthContext = Depends(get_current_auth), db: Session = Depends(get_db)):
    memberships = db.scalars(select(Membership).where(Membership.user_id == auth.user.id)).all()
    role_map = {m.workspace_id: m.role for m in memberships}
    ws_ids = list(role_map.keys())
    workspaces = db.scalars(select(Workspace).where(Workspace.id.in_(ws_ids))).all() if ws_ids else []
    credits = get_user_credit_summary(auth.user)
    return {
        "user": {
            "id": auth.user.id,
            "email": auth.user.email,
            "full_name": auth.user.full_name,
            "app_role": credits["app_role"],
            "is_owner": credits["is_owner"],
        },
        "credits": credits,
        "csrf_token": auth.session.csrf_token,
        "workspaces": [
            {
                "id": w.id,
                "name": w.name,
                "role": role_map.get(w.id, "viewer"),
                "timezone": w.timezone,
                "default_currency": w.default_currency,
                "demo_mode": w.demo_mode,
            }
            for w in workspaces
        ],
    }


@router.post("/auth/logout")
def logout(response: Response, auth: AuthContext = Depends(get_current_auth), db: Session = Depends(get_db)):
    auth.session.revoked_at = datetime.now(timezone.utc)
    db.commit()
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


@router.get("/workspaces")
def list_workspaces(auth: AuthContext = Depends(get_current_auth), db: Session = Depends(get_db)):
    memberships = db.scalars(select(Membership).where(Membership.user_id == auth.user.id)).all()
    role_map = {m.workspace_id: m.role for m in memberships}
    workspaces = db.scalars(select(Workspace).where(Workspace.id.in_(list(role_map.keys())))).all() if role_map else []
    return [
        {
            "id": w.id,
            "name": w.name,
            "workspace_type": w.workspace_type,
            "timezone": w.timezone,
            "default_currency": w.default_currency,
            "financial_year_start_month": w.financial_year_start_month,
            "demo_mode": w.demo_mode,
            "role": role_map[w.id],
        }
        for w in workspaces
    ]


@router.post("/workspaces", status_code=201)
def create_workspace(
    payload: CreateWorkspaceRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    ws = Workspace(
        name=payload.name.strip(),
        workspace_type=payload.workspace_type,
        timezone=payload.timezone,
        default_currency=payload.default_currency,
        financial_year_start_month=payload.financial_year_start_month,
    )
    db.add(ws)
    db.flush()
    db.add(Membership(user_id=auth.user.id, workspace_id=ws.id, role="owner"))
    db.flush()
    set_workspace_rls(db, ws.id)
    seed_default_providers(db, ws.id)
    record_audit(db, ws.id, auth.user.id, "workspace.created", "workspace", ws.id, {"name": ws.name})
    db.commit()
    return {"id": ws.id, "name": ws.name, "role": "owner", "timezone": ws.timezone, "default_currency": ws.default_currency}


@router.get("/workspaces/{workspace_id}/profiles")
def list_profiles(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    profiles = db.scalars(
        select(CreatorProfile).where(CreatorProfile.workspace_id == workspace_id).order_by(CreatorProfile.created_at)
    ).all()
    return [
        {
            "id": p.id,
            "workspace_id": p.workspace_id,
            "display_name": p.display_name,
            "handles": p.handles_json,
            "primary_platform": p.primary_platform,
            "timezone": p.timezone,
            "state": p.state,
            "early_signal_enabled": p.early_signal_enabled,
            "refresh_cadence_hours": p.refresh_cadence_hours,
        }
        for p in profiles
    ]


@router.post("/workspaces/{workspace_id}/profiles", status_code=201)
def create_profile(
    workspace_id: str,
    payload: CreateProfileRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager"})
    p = CreatorProfile(
        workspace_id=workspace_id,
        display_name=payload.display_name.strip(),
        handles_json=payload.handles,
        primary_platform=payload.primary_platform,
        timezone=payload.timezone,
        state="onboarding",
    )
    db.add(p)
    db.flush()
    record_audit(db, workspace_id, auth.user.id, "profile.created", "creator_profile", p.id, {"display_name": p.display_name})
    db.commit()
    return {
        "id": p.id,
        "workspace_id": p.workspace_id,
        "display_name": p.display_name,
        "handles": p.handles_json,
        "primary_platform": p.primary_platform,
        "timezone": p.timezone,
        "state": p.state,
    }


@router.patch("/workspaces/{workspace_id}/profiles/{profile_id}")
def update_profile(
    workspace_id: str,
    profile_id: str,
    payload: UpdateProfileRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager"})
    p = db.scalar(
        select(CreatorProfile).where(CreatorProfile.id == profile_id, CreatorProfile.workspace_id == workspace_id)
    )
    if not p:
        raise HTTPException(status_code=404, detail="Creator profile not found")
    if payload.display_name is not None:
        p.display_name = payload.display_name.strip()
    if payload.handles is not None:
        p.handles_json = payload.handles
    if payload.primary_platform is not None:
        p.primary_platform = payload.primary_platform
    if payload.timezone is not None:
        p.timezone = payload.timezone
    if payload.early_signal_enabled is not None:
        p.early_signal_enabled = payload.early_signal_enabled
    if payload.refresh_cadence_hours is not None and payload.refresh_cadence_hours in {1, 2, 4, 6}:
        p.refresh_cadence_hours = payload.refresh_cadence_hours
    db.commit()
    return {
        "id": p.id,
        "display_name": p.display_name,
        "handles": p.handles_json,
        "primary_platform": p.primary_platform,
        "timezone": p.timezone,
        "state": p.state,
        "early_signal_enabled": p.early_signal_enabled,
        "refresh_cadence_hours": p.refresh_cadence_hours,
    }
