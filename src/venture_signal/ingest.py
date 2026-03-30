from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx

from venture_signal.config import get_settings
from venture_signal.db import get_connection
from venture_signal.dedup import filter_duplicates
from venture_signal.logger import get_logger

log = get_logger(__name__)

NEWSAPI_URL = "https://newsapi.org/v2/everything"

QUERY_TERMS = [
    "startup funding",
    "venture capital",
    "series A",
    "series B",
    "acquisition",
    "layoffs",
    "CEO",
]

BODY_MAX_CHARS = 2000

SQL_INSERT = """
INSERT INTO articles (title, body, url, source, published_at, minhash)
VALUES (%(title)s, %(body)s, %(url)s, %(source)s, %(published_at)s, %(minhash)s)
ON CONFLICT (url) DO NOTHING
"""


# ---------------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------------

def fetch_articles(api_key: str, hours: int = 72) -> list[dict]:
    """Call NewsAPI /v2/everything and return the raw articles list."""
    query = " OR ".join(f'"{t}"' for t in QUERY_TERMS)
    from_date = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()

    params = {
        "q": query,
        "from": from_date,
        "sortBy": "publishedAt",
        "language": "en",
        "pageSize": 100,
        "apiKey": api_key,
    }

    try:
        resp = httpx.get(NEWSAPI_URL, params=params, timeout=30)
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            log.warning("NewsAPI rate limit hit (429) — will retry next cycle")
        else:
            log.error("NewsAPI HTTP error %s: %s", exc.response.status_code, exc.response.text[:200])
        return []
    except httpx.RequestError as exc:
        log.error("Network error fetching NewsAPI: %s", exc)
        return []

    data = resp.json()
    articles = data.get("articles", [])
    log.info("NewsAPI returned %d articles", len(articles))
    return articles


# ---------------------------------------------------------------------------
# Normalise
# ---------------------------------------------------------------------------

def normalise(raw_articles: list[dict]) -> list[dict]:
    """Map NewsAPI fields to our articles table schema."""
    rows: list[dict] = []
    for a in raw_articles:
        title = (a.get("title") or "").strip()
        if not title or not a.get("url"):
            continue

        description = (a.get("description") or "").strip()
        content = (a.get("content") or "").strip()
        body = f"{description}\n\n{content}".strip()[:BODY_MAX_CHARS] or None

        published_at = None
        if raw_ts := a.get("publishedAt"):
            try:
                published_at = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            except ValueError:
                pass

        rows.append({
            "title": title,
            "body": body,
            "url": a["url"],
            "source": (a.get("source") or {}).get("name"),
            "published_at": published_at,
        })

    log.info("Normalised %d articles (skipped %d)", len(rows), len(raw_articles) - len(rows))
    return rows


# ---------------------------------------------------------------------------
# Write to DB
# ---------------------------------------------------------------------------

def insert_articles(rows: list[dict]) -> int:
    """Batch-insert articles. Returns count of newly inserted rows."""
    if not rows:
        return 0

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.executemany(SQL_INSERT, rows)
        conn.commit()
        inserted = conn.execute(
            "SELECT count(*) FROM articles WHERE created_at >= now() - interval '10 seconds'"
        ).fetchone()[0]
    finally:
        conn.close()

    log.info("Inserted %d new articles (%d duplicates skipped)", inserted, len(rows) - inserted)
    return inserted


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def run_once() -> None:
    """Single fetch-normalise-store cycle."""
    settings = get_settings()
    if not settings.news_api_key or settings.news_api_key.startswith("your-"):
        log.error("NEWS_API_KEY not configured — set it in .env")
        return

    raw = fetch_articles(settings.news_api_key)
    rows = normalise(raw)
    conn = get_connection()
    try:
        rows = filter_duplicates(conn, rows)
    finally:
        conn.close()
    insert_articles(rows)


def start_scheduler() -> None:
    """Run once immediately, then every 6 hours."""
    from apscheduler.schedulers.blocking import BlockingScheduler

    log.info("Running initial fetch …")
    run_once()

    scheduler = BlockingScheduler()
    scheduler.add_job(run_once, "interval", hours=6, next_run_time=None)
    log.info("Scheduler started — next run in 6 hours")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Scheduler stopped")


if __name__ == "__main__":
    start_scheduler()
