import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Allow running pytest from repo root or /app inside container
API_DIR = Path(__file__).resolve().parents[1] / "services" / "api"
if API_DIR.exists():
    sys.path.insert(0, str(API_DIR))
else:
    sys.path.insert(0, "/app")

OWNER_EMAIL = "owner@example.com"
os.environ["OWNER_EMAIL"] = OWNER_EMAIL

from app.core.config import get_settings

get_settings.cache_clear()

from app.db.models import User
from app.db.session import Base, get_db
from app.domains.credits import (
    finalize_ai_credit,
    refund_ai_credit,
    reserve_ai_credit,
)
from app.main import app


@pytest.fixture()
def client_and_db(tmp_path):
    db_file = tmp_path / "test_access_credits.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app, base_url="https://testserver", raise_server_exceptions=False), TestingSessionLocal
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _register(client: TestClient, email: str, password: str = "StrongPass123!", name: str = "Test User"):
    return client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": name,
            "workspace_name": f"{name} Studio",
        },
    )


def _login(client: TestClient, email: str, password: str = "StrongPass123!"):
    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )


def _approve_persona(client: TestClient, ws_id: str, profile_id: str):
    r = client.post(
        f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/persona/approve",
        json={
            "config": {
                "desired_positioning": "Explain AI clearly",
                "audience": {"regions": ["IN"], "languages": ["en"], "level": "curious_beginner"},
                "output": {"spoken_language": "en", "written_style": "English", "script": "Latin", "duration_seconds": [45, 75]},
                "pillars": [{"id": "ai_tools", "weight": 0.5}, {"id": "ai_hardware", "weight": 0.5}],
                "voice": {"tone": ["direct"], "avoid": ["hype"]},
                "exclusions": [],
            }
        },
    )
    assert r.status_code == 200, r.text


def test_owner_gets_unlimited_access_and_zero_deductions(client_and_db):
    client, SessionLocal = client_and_db
    r = _register(client, OWNER_EMAIL, name="Platform Owner")
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["user"]["app_role"] == "OWNER"
    assert data["user"]["is_owner"] is True
    assert data["credits"]["unlimited"] is True
    assert data["credits"]["credits_consumed"] == 0

    ws_id = data["workspace"]["id"]
    profs = client.get(f"/api/v1/workspaces/{ws_id}/profiles").json()
    profile_id = profs[0]["id"]
    _approve_persona(client, ws_id, profile_id)

    # Owner can access Settings & API Keys and Admin Dashboard
    assert client.get(f"/api/v1/workspaces/{ws_id}/settings/providers").status_code == 200
    assert client.get("/api/v1/admin/overview").status_code == 200

    # Simulate multiple AI refreshes — owner credits never decrease
    fake_result = {"status": "completed", "collected_items": 5, "qualified_count": 2, "degraded_reasons": []}
    with patch("app.domains.content.execute_research_refresh", return_value=fake_result):
        for i in range(7):
            res = client.post(
                f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/refresh",
                headers={"X-Idempotency-Key": f"owner-refresh-{i}"},
            )
            assert res.status_code == 200, res.text
            assert res.json()["credits"]["unlimited"] is True
            assert res.json()["credits"]["credits_consumed"] == 0

    with SessionLocal() as db:
        owner = db.query(User).filter(User.email == OWNER_EMAIL).one()
        assert owner.credits_consumed == 0


def test_public_user_5_credits_consumption_exhaustion_and_persistence(client_and_db):
    client, SessionLocal = client_and_db
    r = _register(client, "public1@example.com", name="Public Creator")
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["user"]["app_role"] == "USER"
    assert data["user"]["is_owner"] is False
    assert data["credits"]["unlimited"] is False
    assert data["credits"]["credits_allocated"] == 5
    assert data["credits"]["credits_consumed"] == 0
    assert data["credits"]["credits_remaining"] == 5

    ws_id = data["workspace"]["id"]
    profs = client.get(f"/api/v1/workspaces/{ws_id}/profiles").json()
    profile_id = profs[0]["id"]
    _approve_persona(client, ws_id, profile_id)

    # Non-AI reads do not deduct credits
    assert client.get(f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/today").status_code == 200
    assert client.get("/api/v1/auth/session").json()["credits"]["credits_remaining"] == 5

    # Failed AI request does NOT consume a credit (auto-refunded)
    with patch("app.domains.content.execute_research_refresh", side_effect=RuntimeError("Upstream AI timeout")):
        fail_res = client.post(
            f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/refresh",
            headers={"X-Idempotency-Key": "fail-req-1"},
        )
        assert fail_res.status_code in {500, 502}
    assert client.get("/api/v1/auth/session").json()["credits"]["credits_remaining"] == 5

    # Duplicate X-Idempotency-Key does not double-deduct
    fake_result = {"status": "completed", "collected_items": 3, "qualified_count": 1, "degraded_reasons": []}
    with patch("app.domains.content.execute_research_refresh", return_value=fake_result):
        r1 = client.post(
            f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/refresh",
            headers={"X-Idempotency-Key": "dup-key-1"},
        )
        assert r1.status_code == 200
        assert r1.json()["credits"]["credits_remaining"] == 4

        r1_dup = client.post(
            f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/refresh",
            headers={"X-Idempotency-Key": "dup-key-1"},
        )
        assert r1_dup.status_code == 200
        assert r1_dup.json()["credits"]["credits_remaining"] == 4

        # Consume remaining 4 credits (total 5)
        for i in range(4):
            rx = client.post(
                f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/refresh",
                headers={"X-Idempotency-Key": f"use-credit-{i}"},
            )
            assert rx.status_code == 200
            assert rx.json()["credits"]["credits_remaining"] == 3 - i

        # 6th AI call MUST fail with 402 Payment Required & exact trial-exhausted message
        r_exhausted = client.post(
            f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/refresh",
            headers={"X-Idempotency-Key": "over-limit-1"},
        )
        assert r_exhausted.status_code == 402
        assert "used all 5 of your free trial credits" in r_exhausted.json()["detail"]

    # Logging out and logging back in does NOT reset credits, and user can still view saved records
    client.post("/api/v1/auth/logout")
    relogin = _login(client, "public1@example.com")
    assert relogin.status_code == 200
    assert relogin.json()["credits"]["credits_remaining"] == 0
    assert client.get(f"/api/v1/workspaces/{ws_id}/profiles/{profile_id}/today").status_code == 200

    # Negative balance is impossible even under repeated atomic reserve attempts
    with SessionLocal() as db:
        u = db.query(User).filter(User.email == "public1@example.com").one()
        assert u.credits_consumed == 5
        with pytest.raises(Exception) as exc_info:
            reserve_ai_credit(db, u, "ai_brief_generation", ws_id, cost=1, request_id="extra-1")
        assert getattr(exc_info.value, "status_code", None) == 402


def test_public_user_blocked_from_settings_and_admin_endpoints(client_and_db):
    client, _ = client_and_db
    r = _register(client, "attacker@example.com", name="Curious Visitor")
    assert r.status_code == 201
    ws_id = r.json()["workspace"]["id"]

    # Settings & API keys endpoints completely forbidden (403)
    assert client.get(f"/api/v1/workspaces/{ws_id}/settings/providers").status_code == 403
    assert client.put(
        f"/api/v1/workspaces/{ws_id}/settings/providers/gemini",
        json={"secret": "AIzaFake", "config": {}},
    ).status_code == 403
    assert client.post(f"/api/v1/workspaces/{ws_id}/settings/providers/gemini/test").status_code == 403
    assert client.patch(
        f"/api/v1/workspaces/{ws_id}/settings/demo-mode",
        json={"demo_mode": False},
    ).status_code == 403
    assert client.get(f"/api/v1/workspaces/{ws_id}/settings/audit").status_code == 403

    # Admin endpoints completely forbidden (403)
    assert client.get("/api/v1/admin/overview").status_code == 403
    assert client.get("/api/v1/admin/users").status_code == 403
    assert client.put(
        "/api/v1/admin/settings/default-credits",
        json={"default_free_credits": 999},
    ).status_code == 403


def test_owner_admin_controls_and_default_credits_update(client_and_db):
    client, SessionLocal = client_and_db

    # Register public user first
    pub = _register(client, "creator.trial@example.com", name="Trial Creator").json()
    pub_id = pub["user"]["id"]
    client.post("/api/v1/auth/logout")

    # Register owner
    owner_res = _register(client, OWNER_EMAIL, name="Platform Owner")
    assert owner_res.status_code == 201

    # Overview & search
    ov = client.get("/api/v1/admin/overview").json()
    assert ov["total_registered_users"] == 2
    assert ov["total_public_users"] == 1
    assert ov["default_free_credits"] == 5

    found = client.get("/api/v1/admin/users?q=creator.trial").json()
    assert len(found) == 1
    assert found[0]["email"] == "creator.trial@example.com"
    assert found[0]["credits_remaining"] == 5

    # Add 3 credits -> 8 total
    add_res = client.post(
        f"/api/v1/admin/users/{pub_id}/credits",
        json={"mode": "add", "amount": 3, "note": "LinkedIn beta bonus"},
    )
    assert add_res.status_code == 200
    assert add_res.json()["credits_remaining"] == 8

    # Reset credits -> 5 remaining
    reset_res = client.post(
        f"/api/v1/admin/users/{pub_id}/credits",
        json={"mode": "reset", "amount": 5, "note": "Standard reset"},
    )
    assert reset_res.status_code == 200
    assert reset_res.json()["credits_remaining"] == 5

    # History shows initial_grant + admin_grant + admin_reset
    hist = client.get(f"/api/v1/admin/users/{pub_id}/history").json()
    tx_types = [t["tx_type"] for t in hist["transactions"]]
    assert "initial_grant" in tx_types
    assert "admin_grant" in tx_types
    assert "admin_reset" in tx_types

    # Update default free credits to 3 -> new public user receives exactly 3
    upd = client.put("/api/v1/admin/settings/default-credits", json={"default_free_credits": 3})
    assert upd.status_code == 200
    assert upd.json()["default_free_credits"] == 3

    # Disable public user -> cannot log in
    dis = client.patch(f"/api/v1/admin/users/{pub_id}/status", json={"is_active": False})
    assert dis.status_code == 200
    assert dis.json()["is_active"] is False

    # Owner cannot disable self
    owner_id = owner_res.json()["user"]["id"]
    self_dis = client.patch(f"/api/v1/admin/users/{owner_id}/status", json={"is_active": False})
    assert self_dis.status_code == 400

    # Logout owner, verify disabled user is blocked from login
    client.post("/api/v1/auth/logout")
    blocked_login = _login(client, "creator.trial@example.com")
    assert blocked_login.status_code == 403

    # Register new public user -> gets updated default of 3 credits
    new_pub = _register(client, "new.linkedin@example.com", name="New LinkedIn User")
    assert new_pub.status_code == 201
    assert new_pub.json()["credits"]["credits_allocated"] == 3
    assert new_pub.json()["credits"]["credits_remaining"] == 3
