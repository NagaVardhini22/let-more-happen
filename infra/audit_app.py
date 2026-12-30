"""Read-only end-to-end diagnostic audit for Creator Brahma on the VPS."""
import json
import httpx
from sqlalchemy import select, text

from app.ai.engines import DecisionRequest, GeminiBriefWriter, GeminiValidatorAgent, JevDecisionEngine
from app.db.models import CreatorProfile, PersonaVersion, ProviderConnection, Workspace
from app.db.session import SessionLocal, set_workspace_rls
from app.domains.settings import get_workspace_secret


def main() -> None:
    report: dict = {"checks": {}}
    with SessionLocal() as db:
        # 1. DB & RLS check
        db.execute(text("SELECT 1"))
        rls_count = db.execute(
            text("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relrowsecurity=true AND c.relforcerowsecurity=true")
        ).scalar()
        report["checks"]["postgres_rls_tables"] = rls_count

        ws = db.scalar(select(Workspace).limit(1))
        if not ws:
            report["checks"]["workspace"] = "no_workspace_yet"
            print(json.dumps(report, indent=2))
            return

        set_workspace_rls(db, ws.id)
        prof = db.scalar(select(CreatorProfile).where(CreatorProfile.workspace_id == ws.id).limit(1))
        persona = (
            db.scalar(select(PersonaVersion).where(PersonaVersion.creator_profile_id == prof.id, PersonaVersion.is_active == True))
            if prof
            else None
        )
        report["checks"]["workspace"] = {"id": ws.id, "name": ws.name, "demo_mode": ws.demo_mode}
        report["checks"]["persona_approved"] = bool(persona)

        # 2. Test Laya with exact 7-dimension JevDecisionEngine rubric
        jev_key, jev_cfg, _ = get_workspace_secret(db, ws.id, "jev")
        try:
            eng = JevDecisionEngine(
                api_key=jev_key,
                base_url=jev_cfg.get("base_url", "http://laya:8000/v1/systemone"),
                model_version=jev_cfg.get("model_version", "multilingual"),
            )
            dres = eng.evaluate(
                DecisionRequest(
                    candidate_id="audit-1",
                    persona_version=1,
                    title="New 4B open-weight AI model runs locally on smartphones",
                    summary="Released today with benchmarks showing 2x faster on-device inference.",
                    persona_summary="AI and hardware educator explaining tech in accessible stories.",
                    allowed_features={"hn_points": 420},
                )
            )
            report["checks"]["laya_7dim_rubric"] = {
                "ok": True,
                "model": dres.decision_model,
                "shortlist_score": str(dres.shortlist_score),
                "dimensions": dres.normalized_dimensions,
            }
        except Exception as exc:
            report["checks"]["laya_7dim_rubric"] = {"ok": False, "error": str(exc)}

        # 3. Test Gemini SDK (Validator + Brief Writer structured JSON output!)
        gem_key, gem_cfg, _ = get_workspace_secret(db, ws.id, "gemini")
        if gem_key:
            w_model = gem_cfg.get("writer_model") or "gemini-3.5-flash-lite"
            v_model = gem_cfg.get("validator_model") or "gemini-3.5-flash-lite"
            try:
                val = GeminiValidatorAgent(api_key=gem_key, model=v_model)
                vres = val.validate(
                    title="New 4B open-weight AI model runs locally on smartphones",
                    evidence_items=[
                        {
                            "provider": "hackernews",
                            "title": "New 4B open-weight AI model runs locally on smartphones",
                            "excerpt": "Official release post with reproducible mobile benchmarks.",
                            "canonical_url": "https://example.com/release",
                            "published_at": "2026-12-24T05:00:00Z",
                        }
                    ],
                    persona={"desired_positioning": "Explain AI and hardware through accessible stories", "output": {"spoken_language": "te-IN", "written_style": "Tinglish", "script": "Latin"}},
                )
                report["checks"]["gemini_validator_sdk"] = {
                    "ok": True,
                    "model": v_model,
                    "final_score": str(vres["final_score"]),
                    "reliability": str(vres["reliability"]),
                    "confidence": str(vres["confidence"]),
                }
            except Exception as exc:
                report["checks"]["gemini_validator_sdk"] = {"ok": False, "model": v_model, "error": str(exc)[:300]}

            try:
                writer = GeminiBriefWriter(api_key=gem_key, model=w_model)
                bres = writer.write_brief(
                    title="New 4B open-weight AI model runs locally on smartphones",
                    angle="Compare battery & privacy trade-offs for Indian smartphone users",
                    evidence_items=[{"title": "New 4B open-weight AI model", "canonical_url": "https://example.com/release", "excerpt": "2x faster mobile inference."}],
                    persona={"output": {"spoken_language": "te-IN", "written_style": "Tinglish", "script": "Latin", "duration_seconds": [45, 75]}, "voice": {"tone": ["curious", "direct"], "avoid": ["hype"]}},
                )
                report["checks"]["gemini_writer_sdk"] = {
                    "ok": True,
                    "model": w_model,
                    "selected_hook": bres["selected_hook"],
                    "outline_steps": len(bres["outline"]),
                }
            except Exception as exc:
                report["checks"]["gemini_writer_sdk"] = {"ok": False, "model": w_model, "error": str(exc)[:300]}
        else:
            report["checks"]["gemini_validator_sdk"] = {"ok": False, "error": "no_gemini_key_saved"}

        # 4. Test YouTube & zero-key feeds connectivity
        yt_key, _, _ = get_workspace_secret(db, ws.id, "youtube")
        if yt_key:
            r = httpx.get("https://www.googleapis.com/youtube/v3/search", params={"part": "snippet", "q": "AI", "maxResults": 1, "type": "video", "key": yt_key}, timeout=10)
            report["checks"]["youtube_api"] = {"ok": r.status_code == 200, "status": r.status_code}
        for name, url in [
            ("hackernews", "https://hacker-news.firebaseio.com/v0/topstories.json"),
            ("arxiv", "https://export.arxiv.org/api/query?search_query=cat:cs.AI&max_results=1"),
            ("github", "https://api.github.com/rate_limit"),
        ]:
            try:
                r = httpx.get(url, timeout=10)
                report["checks"][name] = {"ok": r.status_code == 200, "status": r.status_code}
            except Exception as exc:
                report["checks"][name] = {"ok": False, "error": str(exc)}

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
