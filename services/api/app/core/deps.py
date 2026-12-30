from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_token
from app.db.models import AuditEvent, Membership, User, UserSession, Workspace
from app.db.session import get_db, set_workspace_rls

SESSION_COOKIE_NAME = "cb_session"


@dataclass
class AuthContext:
    user: User
    session: UserSession
    workspace: Workspace | None = None
    membership: Membership | None = None


def get_current_auth(
    db: Session = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    authorization: str | None = Header(default=None),
) -> AuthContext:
    raw_token = session_cookie
    if not raw_token and authorization and authorization.startswith("Bearer "):
        raw_token = authorization[7:].strip()
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    token_h = hash_token(raw_token)
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == token_h))
    now = datetime.now(timezone.utc)
    if not sess or sess.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked session")
    exp = sess.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired")

    user = db.get(User, sess.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User inactive")
    return AuthContext(user=user, session=sess)


def require_workspace_access(
    workspace_id: str,
    db: Session,
    auth: AuthContext,
    allowed_roles: set[str] | None = None,
) -> AuthContext:
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == auth.user.id,
            Membership.workspace_id == workspace_id,
        )
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or inaccessible")
    if allowed_roles and membership.role not in allowed_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role permissions")
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    # Enforce transaction-local PostgreSQL RLS
    set_workspace_rls(db, workspace.id)
    return AuthContext(user=auth.user, session=auth.session, workspace=workspace, membership=membership)


def record_audit(
    db: Session,
    workspace_id: str,
    actor_user_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str,
    diff: dict | None = None,
) -> None:
    db.add(
        AuditEvent(
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            redacted_diff_json=diff or {},
        )
    )
