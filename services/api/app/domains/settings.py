from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import AuthContext, get_current_auth, record_audit, require_workspace_access
from app.core.security import decrypt_secret, encrypt_secret, mask_secret, validate_public_url
from app.db.models import AuditEvent, Notification, ProviderConnection, UsageEvent, Workspace
from app.db.session import get_db
from app.domains.credits import require_platform_owner
from app.domains.provider_catalog import PROVIDER_META_MAP, seed_default_providers

router = APIRouter(tags=["settings-providers"])


class UpdateProviderConfigRequest(BaseModel):
    api_key: str | None = Field(default=None, description="Plaintext secret; encrypted at rest and never returned.")
    clear_api_key: bool = False
    state: str | None = None
    config: dict | None = None
    capabilities: dict | None = None
    daily_budget_limit: int | None = None


class ToggleDemoModeRequest(BaseModel):
    demo_mode: bool


def get_workspace_secret(db: Session, workspace_id: str, provider: str) -> tuple[str, dict, ProviderConnection | None]:
    """Resolve decrypted API key (workspace DB first, env fallback second) + provider config."""
    conn = db.scalar(
        select(ProviderConnection).where(
            ProviderConnection.workspace_id == workspace_id,
            ProviderConnection.provider == provider,
        )
    )
    cfg = dict(conn.config_json) if conn and conn.config_json else {}
    settings = get_settings()
    if provider == "gemini":
        for key, fallback in (
            ("writer_model", settings.gemini_writer_model),
            ("validator_model", settings.gemini_validator_model),
        ):
            cur = str(cfg.get(key) or "").strip()
            if not cur or cur.startswith("gemini-2.5"):
                cfg[key] = fallback
    if conn and conn.encrypted_secret:
        return decrypt_secret(conn.encrypted_secret), cfg, conn
    env_map = {
        "jev": settings.typesafe_api_key,
        "gemini": settings.gemini_api_key,
        "youtube": settings.youtube_api_key,
        "github": settings.github_token,
        "resend": settings.resend_api_key,
        "s3": settings.s3_secret_access_key,
    }
    return env_map.get(provider, "").strip(), cfg, conn


@router.get("/workspaces/{workspace_id}/settings/providers")
def list_providers(
    workspace_id: str,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    seed_default_providers(db, workspace_id)

    rows = db.scalars(
        select(ProviderConnection).where(ProviderConnection.workspace_id == workspace_id)
    ).all()
    by_provider = {r.provider: r for r in rows}

    result = []
    for provider_id, meta in PROVIDER_META_MAP.items():
        row = by_provider.get(provider_id)
        secret_val, _, _ = get_workspace_secret(db, workspace_id, provider_id)
        has_key = bool(secret_val)
        result.append(
            {
                "id": row.id if row else None,
                "provider": provider_id,
                "label": meta["label"],
                "category": meta["category"],
                "description": meta["description"],
                "docs_url": meta["docs_url"],
                "requires_key": meta["requires_key"],
                "key_env_name": meta["key_env_name"],
                "state": row.state if row else meta["default_state"],
                "has_key": has_key,
                "masked_secret": (row.masked_secret if row and row.masked_secret else (mask_secret(secret_val) if has_key else "")),
                "config": row.config_json if row else meta["default_config"],
                "capabilities": row.capabilities_json if row else meta["capabilities"],
                "last_success_at": row.last_success_at.isoformat() if row and row.last_success_at else None,
                "last_attempt_at": row.last_attempt_at.isoformat() if row and row.last_attempt_at else None,
                "last_error": row.last_error if row else None,
                "daily_budget_limit": row.daily_budget_limit if row else 1000,
                "daily_used": row.daily_used if row else 0,
            }
        )
    db.commit()
    return result


@router.put("/workspaces/{workspace_id}/settings/providers/{provider}")
def update_provider(
    workspace_id: str,
    provider: str,
    payload: UpdateProviderConfigRequest,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner"})
    if provider not in PROVIDER_META_MAP:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    seed_default_providers(db, workspace_id)

    conn = db.scalar(
        select(ProviderConnection).where(
            ProviderConnection.workspace_id == workspace_id,
            ProviderConnection.provider == provider,
        )
    )
    assert conn is not None

    if payload.clear_api_key:
        conn.encrypted_secret = None
        conn.secret_key_version = None
        conn.masked_secret = None
        if PROVIDER_META_MAP[provider]["requires_key"]:
            conn.state = "not_configured"
    elif payload.api_key is not None and payload.api_key.strip():
        clean_key = payload.api_key.strip()
        if clean_key.lower().startswith("key="):
            clean_key = clean_key[4:].strip()
        ct, kv = encrypt_secret(clean_key)
        conn.encrypted_secret = ct
        conn.secret_key_version = kv
        conn.masked_secret = mask_secret(clean_key)
        if conn.state in {"not_configured", "pending_approval", "error"}:
            conn.state = "active"
        conn.last_error = None

    if payload.config is not None:
        # Validate any RSS feed URLs against SSRF
        if provider == "rss" and "feeds" in payload.config:
            validated_feeds = []
            for f in payload.config["feeds"]:
                url = validate_public_url(f.get("url", ""))
                validated_feeds.append({"name": f.get("name", url), "url": url})
            payload.config["feeds"] = validated_feeds
        merged = dict(conn.config_json or {})
        merged.update(payload.config)
        conn.config_json = merged

    if payload.capabilities is not None:
        merged_caps = dict(conn.capabilities_json or {})
        merged_caps.update(payload.capabilities)
        conn.capabilities_json = merged_caps

    if payload.state is not None:
        conn.state = payload.state
    if payload.daily_budget_limit is not None and payload.daily_budget_limit > 0:
        conn.daily_budget_limit = payload.daily_budget_limit

    record_audit(
        db,
        workspace_id,
        auth.user.id,
        "provider.updated",
        "provider_connection",
        conn.id,
        {
            "provider": provider,
            "state": conn.state,
            "key_updated": bool(payload.api_key and payload.api_key.strip()),
            "key_cleared": payload.clear_api_key,
        },
    )
    db.commit()
    return {
        "provider": conn.provider,
        "state": conn.state,
        "masked_secret": conn.masked_secret or "",
        "config": conn.config_json,
        "capabilities": conn.capabilities_json,
        "daily_budget_limit": conn.daily_budget_limit,
    }


@router.post("/workspaces/{workspace_id}/settings/providers/{provider}/test")
def test_provider_connection(
    workspace_id: str,
    provider: str,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "manager"})
    if provider not in PROVIDER_META_MAP:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    seed_default_providers(db, workspace_id)

    secret_val, cfg, conn = get_workspace_secret(db, workspace_id, provider)
    assert conn is not None
    now = datetime.now(timezone.utc)
    conn.last_attempt_at = now

    ok = False
    detail = ""
    try:
        with httpx.Client(timeout=12.0) as client:
            if provider == "hackernews":
                r = client.get("https://hacker-news.firebaseio.com/v0/topstories.json")
                ok = r.status_code == 200 and isinstance(r.json(), list)
                detail = f"Connected to Hacker News API ({len(r.json())} top stories available)" if ok else f"HTTP {r.status_code}"
            elif provider == "arxiv":
                r = client.get("https://export.arxiv.org/api/query?search_query=cat:cs.AI&max_results=1")
                ok = r.status_code == 200 and "<feed" in r.text
                detail = "Connected to arXiv Atom API" if ok else f"HTTP {r.status_code}"
            elif provider == "rss":
                feeds = cfg.get("feeds", [])
                if not feeds:
                    raise ValueError("No RSS feeds configured")
                first_url = validate_public_url(feeds[0]["url"])
                r = client.get(first_url, follow_redirects=True)
                ok = r.status_code == 200
                detail = f"Verified RSS feed {feeds[0].get('name', first_url)}" if ok else f"HTTP {r.status_code}"
            elif provider == "github":
                headers = {"Accept": "application/vnd.github+json"}
                if secret_val:
                    headers["Authorization"] = f"Bearer {secret_val}"
                r = client.get("https://api.github.com/rate_limit", headers=headers)
                ok = r.status_code == 200
                rem = r.json().get("rate", {}).get("remaining") if ok else None
                detail = f"Connected to GitHub API (remaining quota: {rem})" if ok else f"HTTP {r.status_code}"
            elif provider == "youtube":
                if not secret_val:
                    raise ValueError("YouTube Data API key is not configured")
                r = client.get(
                    "https://www.googleapis.com/youtube/v3/search",
                    params={"part": "snippet", "q": "AI", "maxResults": 1, "type": "video", "key": secret_val},
                )
                ok = r.status_code == 200
                detail = "YouTube Data API v3 verified (raw-reference mode)" if ok else f"HTTP {r.status_code}: {r.text[:160]}"
            elif provider == "gemini":
                if not secret_val:
                    raise ValueError("Gemini API key is not configured")
                model_id = cfg.get("writer_model") or "gemini-2.5-flash"
                r = client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent",
                    headers={"x-goog-api-key": secret_val, "Content-Type": "application/json"},
                    json={"contents": [{"parts": [{"text": "Reply OK"}]}]},
                )
                ok = r.status_code == 200
                detail = f"Google Gemini API ({model_id}) verified on Free/Active tier!" if ok else f"HTTP {r.status_code}: {r.text[:200]}"
            elif provider == "jev":
                base_url = cfg.get("base_url", "http://laya:8000/v1/systemone").rstrip("/")
                is_laya = "laya:" in base_url or "127.0.0.1" in base_url or "localhost" in base_url
                if not secret_val and not is_laya:
                    raise ValueError("API key is not configured (or switch Endpoint to http://laya:8000/v1/systemone for free self-hosted Laya)")
                model_id = cfg.get("model_version") or ("multilingual" if is_laya else ("typesafe-ai/jev" if "vercel.sh" in base_url else "jev"))
                req_body: dict = {
                    "state": {"body": "Creator Brahma connection smoke test."} if is_laya else "Creator Brahma connection smoke test.",
                    "questions": {
                        "healthy": {
                            "type": "noul",
                            "instructions": "Is this a valid connection smoke test?",
                        }
                    },
                }
                if not is_laya:
                    req_body["model"] = model_id
                headers = {"Content-Type": "application/json"}
                if secret_val:
                    headers["Authorization"] = f"Bearer {secret_val}"
                r = client.post(base_url, headers=headers, json=req_body, timeout=45.0)
                ok = r.status_code == 200
                detail = (
                    f"Decision engine ({'Self-Hosted Laya' if is_laya else model_id}) live smoke test passed via {base_url}!"
                    if ok
                    else f"Decision engine error (HTTP {r.status_code}): {r.text[:220]}"
                )
            elif provider == "instagram_owned":
                ok = True
                detail = "Manual Instagram CSV/JSON import mode is active (no Meta App Review required)"
            elif provider == "resend":
                if not secret_val:
                    raise ValueError("Resend API key not configured (Draft mode still works)")
                r = client.get("https://api.resend.com/domains", headers={"Authorization": f"Bearer {secret_val}"})
                ok = r.status_code == 200
                detail = "Resend API key verified" if ok else f"HTTP {r.status_code}"
            else:
                ok = bool(secret_val)
                detail = "Credentials stored (commercial endpoint test pending approval)" if ok else "Not configured"
    except Exception as exc:
        ok = False
        detail = str(exc)

    if ok:
        conn.state = "active"
        conn.last_success_at = now
        conn.last_error = None
    else:
        conn.state = "error" if secret_val else PROVIDER_META_MAP[provider]["default_state"]
        conn.last_error = detail

    db.commit()
    return {"provider": provider, "ok": ok, "state": conn.state, "detail": detail}


@router.patch("/workspaces/{workspace_id}/settings/demo-mode")
def toggle_demo_mode(
    workspace_id: str,
    payload: ToggleDemoModeRequest,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    ctx = require_workspace_access(workspace_id, db, auth, allowed_roles={"owner"})
    assert ctx.workspace is not None
    ctx.workspace.demo_mode = payload.demo_mode
    record_audit(db, workspace_id, auth.user.id, "workspace.demo_mode", "workspace", workspace_id, {"demo_mode": payload.demo_mode})
    db.commit()
    return {"workspace_id": workspace_id, "demo_mode": ctx.workspace.demo_mode}


@router.get("/workspaces/{workspace_id}/settings/usage")
def get_usage(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    events = db.scalars(
        select(UsageEvent).where(UsageEvent.workspace_id == workspace_id).order_by(UsageEvent.created_at.desc()).limit(100)
    ).all()
    by_provider: dict[str, dict] = {}
    for e in events:
        entry = by_provider.setdefault(e.provider, {"provider": e.provider, "units": 0, "cost_usd": 0.0, "events": 0})
        entry["units"] += e.units
        entry["cost_usd"] += e.cost_micro_usd / 1_000_000
        entry["events"] += 1
    return {
        "summary": list(by_provider.values()),
        "recent": [
            {
                "id": e.id,
                "provider": e.provider,
                "operation": e.operation,
                "units": e.units,
                "cost_usd": round(e.cost_micro_usd / 1_000_000, 6),
                "created_at": e.created_at.isoformat(),
            }
            for e in events[:30]
        ],
    }


@router.get("/workspaces/{workspace_id}/settings/audit")
def get_audit_log(
    workspace_id: str,
    auth: AuthContext = Depends(require_platform_owner),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth, allowed_roles={"owner", "accountant", "manager"})
    rows = db.scalars(
        select(AuditEvent).where(AuditEvent.workspace_id == workspace_id).order_by(AuditEvent.created_at.desc()).limit(100)
    ).all()
    return [
        {
            "id": r.id,
            "actor_user_id": r.actor_user_id,
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "diff": r.redacted_diff_json,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/workspaces/{workspace_id}/notifications")
def list_notifications(
    workspace_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    rows = db.scalars(
        select(Notification).where(Notification.workspace_id == workspace_id).order_by(Notification.created_at.desc()).limit(50)
    ).all()
    return [
        {
            "id": n.id,
            "kind": n.kind,
            "title": n.title,
            "body": n.body,
            "entity_type": n.entity_type,
            "entity_id": n.entity_id,
            "action_required": n.action_required,
            "is_read": n.is_read,
            "created_at": n.created_at.isoformat(),
        }
        for n in rows
    ]


@router.post("/workspaces/{workspace_id}/notifications/{notification_id}/read")
def mark_notification_read(
    workspace_id: str,
    notification_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    require_workspace_access(workspace_id, db, auth)
    n = db.scalar(
        select(Notification).where(Notification.id == notification_id, Notification.workspace_id == workspace_id)
    )
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found")
    n.is_read = True
    db.commit()
    return {"ok": True}
