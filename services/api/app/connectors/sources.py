from datetime import datetime, timedelta, timezone
import hashlib
import html
import re
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

import feedparser
import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.gates import FRESHNESS_WINDOW_HOURS, is_reference_eligible
from app.core.security import validate_public_url
from app.db.models import ContentItem, MetricObservation
from app.domains.settings import get_workspace_secret

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_GITHUB_NOISE_TAG_RE = re.compile(
    r"(?:^|[\s:/_-])(b\d{4,}|nightly|canary|dev|alpha|beta|rc\d*|snapshot)(?:$|[\s:/_-])",
    re.IGNORECASE,
)
_TECH_PERSONA_KEYWORDS = {
    "ai", "tech", "technology", "software", "hardware", "coding", "developer",
    "startup", "startups", "chip", "chips", "semiconductor", "llm", "agent",
    "agents", "gadget", "gadgets", "mobile", "phone", "cyber", "cloud", "data",
    "robot", "robotics", "engineering", "saas", "app", "apps", "gpu",
}
_POSITIONING_STOPWORDS = {
    "want", "get", "the", "latest", "news", "and", "that", "for", "with", "from",
    "about", "into", "your", "this", "what", "how", "why", "who", "are", "all",
    "should", "know", "known", "everyone", "people", "content", "creator", "video",
    "videos", "make", "making", "explain", "explaining", "stories", "through",
    "accessible", "curious", "audience", "india", "indian", "global", "daily",
    "evenone", "misconsuptions", "misconceptions", "updates", "improvements",
}


def _clean_text(raw: str | None, max_len: int = 1000) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    stripped = _HTML_TAG_RE.sub(" ", unescaped)
    cleaned = _WHITESPACE_RE.sub(" ", stripped).strip()
    return cleaned[:max_len]


def is_tech_oriented_persona(query_terms: list[str], positioning: str = "") -> bool:
    combined = f"{' '.join(query_terms)} {positioning}".lower()
    tokens = set(re.findall(r"[a-z0-9]+", combined))
    return bool(tokens & _TECH_PERSONA_KEYWORDS)


def extract_positioning_keywords(positioning: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9][a-zA-Z0-9+-]{2,}", positioning or "")
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        low = tok.lower()
        if low in _POSITIONING_STOPWORDS or low in seen:
            continue
        seen.add(low)
        out.append(tok)
    return out[:6]


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.strip().lower().encode("utf-8")).hexdigest()


def _upsert_content_item(
    db: Session,
    workspace_id: str,
    profile_id: str,
    provider: str,
    native_id: str,
    canonical_url: str,
    author: str,
    title: str,
    excerpt: str,
    published_at: datetime | None,
    raw_metrics: dict,
    metric_definitions: dict,
    use_policy: str = "standard",
    access_method: str = "official_api",
    retention_days: int | None = None,
) -> tuple[ContentItem | None, bool]:
    now = datetime.now(timezone.utc)
    eligible, reason = is_reference_eligible(published_at, now)
    if not eligible:
        return None, False

    existing = db.scalar(
        select(ContentItem).where(
            ContentItem.workspace_id == workspace_id,
            ContentItem.provider == provider,
            ContentItem.native_id == native_id,
        )
    )
    retention_until = (now + timedelta(days=retention_days)) if retention_days else None
    if existing:
        existing.fetched_at = now
        existing.raw_metrics_json = raw_metrics
        existing.is_available = True
        for k, v in raw_metrics.items():
            if isinstance(v, (int, float)):
                db.add(
                    MetricObservation(
                        workspace_id=workspace_id,
                        content_item_id=existing.id,
                        observed_at=now,
                        metric_name=k,
                        value=v,
                        collection_method=access_method,
                    )
                )
        return existing, False

    item = ContentItem(
        workspace_id=workspace_id,
        creator_profile_id=profile_id,
        provider=provider,
        native_id=native_id,
        canonical_url=canonical_url,
        author=author[:255],
        title=title,
        excerpt=excerpt[:1200],
        published_at=published_at,
        first_seen_at=now,
        fetched_at=now,
        content_hash=_hash_text(f"{title}|{canonical_url}"),
        access_method=access_method,
        use_policy=use_policy,
        raw_metrics_json=raw_metrics,
        metric_definitions_json=metric_definitions,
        retention_until=retention_until,
    )
    try:
        with db.begin_nested():
            db.add(item)
            db.flush()
    except IntegrityError:
        existing = db.scalar(
            select(ContentItem).where(
                ContentItem.workspace_id == workspace_id,
                ContentItem.provider == provider,
                ContentItem.native_id == native_id,
            )
        )
        if existing:
            existing.fetched_at = now
            existing.is_available = True
            return existing, False
        return None, False
    for k, v in raw_metrics.items():
        if isinstance(v, (int, float)):
            db.add(
                MetricObservation(
                    workspace_id=workspace_id,
                    content_item_id=item.id,
                    observed_at=now,
                    metric_name=k,
                    value=v,
                    collection_method=access_method,
                )
            )
    return item, True


def collect_rss_feeds(db: Session, workspace_id: str, profile_id: str) -> dict:
    _, cfg, conn = get_workspace_secret(db, workspace_id, "rss")
    if not conn or conn.state != "active":
        return {"provider": "rss", "fetched": 0, "skipped": "inactive"}
    feeds = cfg.get("feeds", [])
    created = 0
    errors = []
    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        for feed in feeds:
            try:
                url = validate_public_url(feed["url"])
                resp = client.get(url)
                resp.raise_for_status()
                parsed = feedparser.parse(resp.text)
                for entry in parsed.entries[:15]:
                    pub_struct = entry.get("published_parsed") or entry.get("updated_parsed")
                    if not pub_struct:
                        continue
                    pub_dt = datetime(*pub_struct[:6], tzinfo=timezone.utc)
                    link = entry.get("link", "")
                    if not link:
                        continue
                    native_id = entry.get("id") or _hash_text(link)[:32]
                    _, is_new = _upsert_content_item(
                        db=db,
                        workspace_id=workspace_id,
                        profile_id=profile_id,
                        provider="rss",
                        native_id=native_id[:250],
                        canonical_url=link,
                        author=feed.get("name", parsed.feed.get("title", "RSS")),
                        title=_clean_text(entry.get("title", "Untitled"), 280),
                        excerpt=_clean_text(entry.get("summary", ""), 900),
                        published_at=pub_dt,
                        raw_metrics={},
                        metric_definitions={},
                        access_method="official_rss",
                    )
                    if is_new:
                        created += 1
            except Exception as exc:
                errors.append(f"{feed.get('name', feed.get('url'))}: {exc}")
    conn.last_attempt_at = datetime.now(timezone.utc)
    if not errors or created > 0:
        conn.last_success_at = datetime.now(timezone.utc)
        conn.last_error = "; ".join(errors[:2]) if errors else None
    else:
        conn.last_error = "; ".join(errors[:2])
    return {"provider": "rss", "created": created, "errors": errors}


def collect_hackernews(db: Session, workspace_id: str, profile_id: str) -> dict:
    _, cfg, conn = get_workspace_secret(db, workspace_id, "hackernews")
    if not conn or conn.state != "active":
        return {"provider": "hackernews", "created": 0, "skipped": "inactive"}
    max_items = min(int(cfg.get("max_items_per_sync", 25)), 40)
    created = 0
    with httpx.Client(timeout=15.0) as client:
        top_ids = client.get("https://hacker-news.firebaseio.com/v0/topstories.json").json()[:max_items]
        for item_id in top_ids:
            try:
                data = client.get(f"https://hacker-news.firebaseio.com/v0/item/{item_id}.json").json()
                if not data or data.get("type") != "story" or not data.get("time"):
                    continue
                pub_dt = datetime.fromtimestamp(int(data["time"]), tz=timezone.utc)
                score = int(data.get("score") or 0)
                comments = int(data.get("descendants") or 0)
                if score < 35 and comments < 15:
                    continue
                url = data.get("url") or f"https://news.ycombinator.com/item?id={item_id}"
                _, is_new = _upsert_content_item(
                    db=db,
                    workspace_id=workspace_id,
                    profile_id=profile_id,
                    provider="hackernews",
                    native_id=str(item_id),
                    canonical_url=url,
                    author=data.get("by", "hn_user"),
                    title=_clean_text(data.get("title", ""), 280),
                    excerpt=f"Trending Hacker News discussion ({score} upvotes, {comments} comments). Primary link: {url}",
                    published_at=pub_dt,
                    raw_metrics={"hn_points": score, "hn_comments": comments},
                    metric_definitions={"hn_points": "Hacker News story upvotes", "hn_comments": "Total comment count"},
                    access_method="official_api",
                )
                if is_new:
                    created += 1
            except Exception:
                continue
    conn.last_attempt_at = datetime.now(timezone.utc)
    conn.last_success_at = datetime.now(timezone.utc)
    return {"provider": "hackernews", "created": created}


def collect_arxiv(db: Session, workspace_id: str, profile_id: str) -> dict:
    _, cfg, conn = get_workspace_secret(db, workspace_id, "arxiv")
    if not conn or conn.state != "active":
        return {"provider": "arxiv", "created": 0, "skipped": "inactive"}
    cats = cfg.get("categories", ["cs.AI", "cs.LG"])
    query = "+OR+".join(f"cat:{c}" for c in cats)
    max_res = min(int(cfg.get("max_results", 15)), 30)
    created = 0
    with httpx.Client(timeout=15.0) as client:
        r = client.get(
            f"https://export.arxiv.org/api/query?search_query={query}&sortBy=submittedDate&sortOrder=descending&max_results={max_res}"
        )
        r.raise_for_status()
        root = ET.fromstring(r.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("atom:entry", ns):
            eid = (entry.findtext("atom:id", "", ns) or "").strip()
            title = " ".join((entry.findtext("atom:title", "", ns) or "").split())
            summary = " ".join((entry.findtext("atom:summary", "", ns) or "").split())
            pub_str = (entry.findtext("atom:published", "", ns) or "").strip()
            author_el = entry.find("atom:author/atom:name", ns)
            author = author_el.text.strip() if author_el is not None and author_el.text else "arXiv Author"
            if not pub_str or not eid:
                continue
            pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
            _, is_new = _upsert_content_item(
                db=db,
                workspace_id=workspace_id,
                profile_id=profile_id,
                provider="arxiv",
                native_id=eid.split("/")[-1],
                canonical_url=eid,
                author=author,
                title=title,
                excerpt=summary[:800],
                published_at=pub_dt,
                raw_metrics={},
                metric_definitions={},
                access_method="official_api",
            )
            if is_new:
                created += 1
    conn.last_attempt_at = datetime.now(timezone.utc)
    conn.last_success_at = datetime.now(timezone.utc)
    return {"provider": "arxiv", "created": created}


def collect_github_releases(db: Session, workspace_id: str, profile_id: str) -> dict:
    token, cfg, conn = get_workspace_secret(db, workspace_id, "github")
    if not conn or conn.state != "active":
        return {"provider": "github", "created": 0, "skipped": "inactive"}
    repos = cfg.get("repos", [])
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    created = 0
    with httpx.Client(timeout=15.0, headers=headers) as client:
        for repo in repos[:10]:
            try:
                r = client.get(f"https://api.github.com/repos/{repo}/releases?per_page=3")
                if r.status_code != 200:
                    continue
                for rel in r.json():
                    pub_str = rel.get("published_at")
                    if not pub_str:
                        continue
                    if rel.get("prerelease") or rel.get("draft"):
                        continue
                    tag_name = str(rel.get("tag_name") or "").strip()
                    rel_name = str(rel.get("name") or "").strip()
                    rel_body = _clean_text(rel.get("body") or "", 900)
                    # Skip noisy automated nightly build tags like llama.cpp b13742
                    if _GITHUB_NOISE_TAG_RE.search(f"{tag_name} {rel_name}") or len(rel_body) < 120:
                        continue
                    pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                    _, is_new = _upsert_content_item(
                        db=db,
                        workspace_id=workspace_id,
                        profile_id=profile_id,
                        provider="github",
                        native_id=f"{repo}:{rel.get('id')}",
                        canonical_url=rel.get("html_url", f"https://github.com/{repo}/releases"),
                        author=repo,
                        title=f"{repo} {tag_name}: {rel_name or 'Major Release'}",
                        excerpt=rel_body,
                        published_at=pub_dt,
                        raw_metrics={},
                        metric_definitions={},
                        access_method="official_api",
                    )
                    if is_new:
                        created += 1
            except Exception:
                continue
    conn.last_attempt_at = datetime.now(timezone.utc)
    conn.last_success_at = datetime.now(timezone.utc)
    return {"provider": "github", "created": created}


def collect_youtube_raw_references(db: Session, workspace_id: str, profile_id: str, query_terms: list[str]) -> dict:
    """
    YouTube Data API v3 in strict raw_reference_only mode per BUILD_PLAN Section 3:
    - Searches within 144h using publishedAfter
    - Fetches unmodified raw statistics via videos.list
    - Sets use_policy='raw_reference_only' and 30-day retention_until
    - Excluded from derived trend scoring and AI payloads unless policy allowance is explicitly granted.
    """
    api_key, cfg, conn = get_workspace_secret(db, workspace_id, "youtube")
    if not conn or conn.state != "active" or not api_key:
        return {"provider": "youtube", "created": 0, "skipped": "not_configured"}
    published_after = (datetime.now(timezone.utc) - timedelta(hours=FRESHNESS_WINDOW_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    max_results = min(int(cfg.get("max_results", 10)), 15)
    retention_days = int(cfg.get("retention_days", 30))
    q = " | ".join(query_terms[:3]) if query_terms else "AI hardware tools"
    created = 0
    with httpx.Client(timeout=15.0) as client:
        sr = client.get(
            "https://www.googleapis.com/youtube/v3/search",
            params={
                "part": "snippet",
                "q": q,
                "type": "video",
                "order": "date",
                "publishedAfter": published_after,
                "maxResults": max_results,
                "key": api_key,
            },
        )
        sr.raise_for_status()
        items = sr.json().get("items", [])
        video_ids = [i["id"]["videoId"] for i in items if i.get("id", {}).get("videoId")]
        stats_map: dict[str, dict] = {}
        if video_ids:
            vr = client.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "statistics,snippet", "id": ",".join(video_ids), "key": api_key},
            )
            if vr.status_code == 200:
                for v in vr.json().get("items", []):
                    stats_map[v["id"]] = v.get("statistics", {})

        for item in items:
            vid = item.get("id", {}).get("videoId")
            snippet = item.get("snippet", {})
            pub_str = snippet.get("publishedAt")
            if not vid or not pub_str:
                continue
            pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
            st = stats_map.get(vid, {})
            raw_metrics = {}
            if "viewCount" in st:
                raw_metrics["youtube_views_raw"] = int(st["viewCount"])
            if "likeCount" in st:
                raw_metrics["youtube_likes_raw"] = int(st["likeCount"])
            if "commentCount" in st:
                raw_metrics["youtube_comments_raw"] = int(st["commentCount"])
            _, is_new = _upsert_content_item(
                db=db,
                workspace_id=workspace_id,
                profile_id=profile_id,
                provider="youtube",
                native_id=vid,
                canonical_url=f"https://www.youtube.com/watch?v={vid}",
                author=snippet.get("channelTitle", "YouTube Channel"),
                title=snippet.get("title", ""),
                excerpt=snippet.get("description", "")[:500],
                published_at=pub_dt,
                raw_metrics=raw_metrics,
                metric_definitions={"youtube_views_raw": "Unmodified YouTube Data API viewCount (reference only)"},
                use_policy="raw_reference_only",
                access_method="youtube_data_api_v3",
                retention_days=retention_days,
            )
            if is_new:
                created += 1
    conn.last_attempt_at = datetime.now(timezone.utc)
    conn.last_success_at = datetime.now(timezone.utc)
    return {"provider": "youtube", "created": created, "policy": "raw_reference_only"}


def collect_google_trends_rss(
    db: Session,
    workspace_id: str,
    profile_id: str,
    regions: list[str] | None = None,
) -> dict:
    """
    Zero-key official Google Trends Daily Trending RSS for the creator's target region(s).
    Captures what audiences are actively searching right now (last 48-72h).
    """
    reg = (regions[0] if regions else "IN").upper()
    if reg == "GLOBAL":
        reg = "US"
    created = 0
    errors: list[str] = []
    try:
        url = f"https://trends.google.com/trending/rss?geo={reg}"
        with httpx.Client(timeout=12.0, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
        parsed = feedparser.parse(resp.text)
        for entry in parsed.entries[:18]:
            pub_struct = entry.get("published_parsed") or entry.get("updated_parsed")
            if not pub_struct:
                continue
            pub_dt = datetime(*pub_struct[:6], tzinfo=timezone.utc)
            trend_title = _clean_text(entry.get("title", ""), 200)
            if not trend_title:
                continue
            traffic_raw = str(entry.get("ht_approx_traffic") or "").replace("+", "").replace(",", "").strip()
            approx_traffic = int(traffic_raw) if traffic_raw.isdigit() else 0
            news_title = _clean_text(entry.get("ht_news_item_title") or "", 260)
            news_snippet = _clean_text(entry.get("ht_news_item_snippet") or entry.get("summary") or "", 700)
            news_url = entry.get("ht_news_item_url") or entry.get("link") or ""
            news_source = _clean_text(entry.get("ht_news_item_source") or f"Google Trends ({reg})", 120)
            if not news_url:
                continue
            full_title = news_title or f"Trending in {reg}: {trend_title}"
            excerpt = f"[Trending search in {reg}: {trend_title} ({traffic_raw or 'rising'} searches)] {news_snippet}".strip()
            native_id = _hash_text(f"gtrends|{reg}|{full_title}")[:32]
            _, is_new = _upsert_content_item(
                db=db,
                workspace_id=workspace_id,
                profile_id=profile_id,
                provider="google_trends",
                native_id=native_id,
                canonical_url=news_url,
                author=news_source,
                title=full_title,
                excerpt=excerpt,
                published_at=pub_dt,
                raw_metrics={"trend_searches": approx_traffic} if approx_traffic else {},
                metric_definitions={"trend_searches": f"Google Trends approximate daily search volume ({reg})"} if approx_traffic else {},
                access_method="google_trends_rss",
            )
            if is_new:
                created += 1
    except Exception as exc:
        errors.append(str(exc))
    return {"provider": "google_trends", "region": reg, "created": created, "errors": errors}


def collect_persona_google_news(
    db: Session,
    workspace_id: str,
    profile_id: str,
    query_terms: list[str],
    regions: list[str] | None = None,
    positioning: str = "",
) -> dict:
    """
    Dynamic persona-driven Google News RSS discovery for ANY niche (Tech, Skincare, Finance, Fitness, etc.).
    Follows BUILD_PLAN Section 2 Query Planner:
    - Core pillar trending queries in creator's region + global breakthroughs
    - Positioning/adjacent angle queries (e.g., breakthroughs, launches, misconceptions)
    - Clean plain-text excerpts (no raw HTML clutter) strictly within 144h window.
    """
    reg = (regions[0] if regions else "IN").upper()
    if reg == "GLOBAL":
        reg = "US"
    base_terms = [t.strip() for t in query_terms if t.strip()][:4] or ["technology AI"]
    pos_kws = extract_positioning_keywords(positioning)

    query_specs: list[tuple[str, str, str, int]] = []
    for term in base_terms:
        query_specs.append((f"{term} (launch OR breakthrough OR trending OR new OR announced) when:4d", reg, term, 8))
    if reg != "US":
        for term in base_terms[:2]:
            query_specs.append((f"{term} (breaking OR launched OR viral OR controversy OR major) when:4d", "US", f"{term} global", 6))
    if pos_kws:
        pos_q = " ".join(pos_kws[:3])
        query_specs.append((f"{pos_q} (myth OR reality OR breakthrough OR update) when:4d", reg, pos_q, 6))

    created = 0
    errors = []
    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        for raw_q, q_reg, label, max_entries in query_specs[:8]:
            try:
                q = quote_plus(raw_q)
                url = f"https://news.google.com/rss/search?q={q}&hl=en-{q_reg}&gl={q_reg}&ceid={q_reg}:en"
                resp = client.get(url)
                resp.raise_for_status()
                parsed = feedparser.parse(resp.text)
                for entry in parsed.entries[:max_entries]:
                    pub_struct = entry.get("published_parsed") or entry.get("updated_parsed")
                    if not pub_struct:
                        continue
                    pub_dt = datetime(*pub_struct[:6], tzinfo=timezone.utc)
                    link = entry.get("link", "")
                    if not link:
                        continue
                    source_title = ""
                    if hasattr(entry, "source") and isinstance(entry.source, dict):
                        source_title = entry.source.get("title", "")
                    clean_title = _clean_text(entry.get("title", "Untitled"), 280)
                    clean_summary = _clean_text(entry.get("summary", ""), 750)
                    native_id = entry.get("id") or _hash_text(link)[:32]
                    _, is_new = _upsert_content_item(
                        db=db,
                        workspace_id=workspace_id,
                        profile_id=profile_id,
                        provider="google_news",
                        native_id=native_id[:250],
                        canonical_url=link,
                        author=source_title or f"Google News ({label})",
                        title=clean_title,
                        excerpt=f"[{label}] {clean_summary}",
                        published_at=pub_dt,
                        raw_metrics={},
                        metric_definitions={},
                        access_method="google_news_rss",
                    )
                    if is_new:
                        created += 1
            except Exception as exc:
                errors.append(f"{label}: {exc}")
    return {"provider": "google_news", "created": created, "terms": base_terms, "errors": errors}


def run_all_active_collectors(
    db: Session,
    workspace_id: str,
    profile_id: str,
    query_terms: list[str],
    regions: list[str] | None = None,
    positioning: str = "",
) -> list[dict]:
    results = []
    # 1. Dynamic persona-driven Google News (works for ANY niche: tech, skincare, finance, etc.)
    try:
        results.append(collect_persona_google_news(db, workspace_id, profile_id, query_terms, regions, positioning))
    except Exception as exc:
        results.append({"provider": "google_news", "error": str(exc)})

    # 2. Official Google Trends Daily RSS for creator's region (real-time audience search spikes)
    try:
        results.append(collect_google_trends_rss(db, workspace_id, profile_id, regions))
    except Exception as exc:
        results.append({"provider": "google_trends", "error": str(exc)})

    # 3. Tech/AI-oriented feeds ONLY when creator persona is tech/AI/startup-related
    if is_tech_oriented_persona(query_terms, positioning):
        for fn in (collect_rss_feeds, collect_hackernews, collect_github_releases, collect_arxiv):
            try:
                results.append(fn(db, workspace_id, profile_id))
            except Exception as exc:
                results.append({"provider": fn.__name__, "error": str(exc)})
    else:
        results.append({"provider": "tech_feeds", "skipped": "non_tech_persona"})

    # 4. YouTube raw-reference mode (if configured)
    try:
        results.append(collect_youtube_raw_references(db, workspace_id, profile_id, query_terms))
    except Exception as exc:
        results.append({"provider": "youtube", "error": str(exc)})
    db.flush()
    return results
