"""Add Google News Global & India Tech RSS feeds to workspace and trigger a live refresh."""
import json
from sqlalchemy import select
from app.db.models import CreatorProfile, ProviderConnection, Workspace
from app.db.session import SessionLocal, set_workspace_rls
from app.domains.content import execute_research_refresh
from app.domains.provider_catalog import DEFAULT_RSS_FEEDS


def main() -> None:
    with SessionLocal() as db:
        ws = db.scalar(select(Workspace).limit(1))
        if not ws:
            print("No workspace found")
            return
        set_workspace_rls(db, ws.id)
        rss = db.scalar(select(ProviderConnection).where(ProviderConnection.workspace_id == ws.id, ProviderConnection.provider == "rss"))
        if rss:
            rss.config_json = {"feeds": DEFAULT_RSS_FEEDS}
            rss.state = "active"
            db.flush()
        prof = db.scalar(select(CreatorProfile).where(CreatorProfile.workspace_id == ws.id).limit(1))
        if not prof:
            print("No profile found")
            return
        res = execute_research_refresh(db, ws.id, prof.id)
        print(json.dumps(res, indent=2, default=str))


if __name__ == "__main__":
    main()
