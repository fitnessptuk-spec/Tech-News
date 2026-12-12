import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from .config import DB_FILE, load_config

# ai_status: '' (not queued) | 'pending' | 'running' | 'done' | 'failed'
ARTICLE_MIGRATIONS = {
    "ai_status": "TEXT DEFAULT ''",
    "ai_agent": "TEXT DEFAULT ''",
    "ai_attempts": "INTEGER DEFAULT 0",
    # Normalized UTC "YYYY-MM-DD HH:MM:SS" (same shape as fetched_at), so it
    # sorts correctly; `published` keeps the feed's raw string.
    "published_at": "TEXT DEFAULT ''",
}

# Newest first: the feed's date, else when we first saw the article.
SORT_KEY = "COALESCE(NULLIF(published_at, ''), fetched_at)"
DB_TIME = "%Y-%m-%d %H:%M:%S"


def normalize_date(raw, now=None):
    """RFC 822 / ISO 8601 feed date -> UTC DB_TIME string, or '' if unknown."""
    raw = (raw or "").strip()[:100]
    if not raw:
        return ""
    parsed = None
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)
    now = now or datetime.now(timezone.utc)
    if parsed > now + timedelta(hours=1):  # future-dated items would pin the top
        parsed = now
    if parsed.year < 1990:
        return ""
    return parsed.strftime(DB_TIME)


def _open():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_FILE, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY,
            url TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            summary TEXT DEFAULT '',
            ai_summary TEXT DEFAULT '',
            source TEXT DEFAULT '',
            category TEXT DEFAULT 'TECH',
            published TEXT DEFAULT '',
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(articles)")}
    for name, ddl in ARTICLE_MIGRATIONS.items():
        if name not in columns:
            db.execute(f"ALTER TABLE articles ADD COLUMN {name} {ddl}")
    if "published_at" not in columns:
        rows = db.execute("SELECT id, published FROM articles WHERE published != ''").fetchall()
        db.executemany("UPDATE articles SET published_at=? WHERE id=?",
                       [(normalize_date(r["published"]), r["id"]) for r in rows])
    db.execute("DROP INDEX IF EXISTS idx_articles_published")
    db.execute(f"CREATE INDEX IF NOT EXISTS idx_articles_sort ON articles({SORT_KEY})")
    db.execute("CREATE INDEX IF NOT EXISTS idx_articles_ai_status ON articles(ai_status)")
    db.execute("""
        CREATE TABLE IF NOT EXISTS ai_tasks (
            id INTEGER PRIMARY KEY,
            agent TEXT NOT NULL,
            source TEXT DEFAULT '',
            category TEXT DEFAULT '',
            article_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'running',
            error TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            finished_at TEXT DEFAULT ''
        )
    """)
    db.commit()
    return db


@contextmanager
def connect():
    """Open, commit on success (roll back on error), and always close."""
    db = _open()
    try:
        with db:
            yield db
    finally:
        db.close()


def article_exists(url):
    with connect() as db:
        return db.execute("SELECT 1 FROM articles WHERE url=? LIMIT 1", (url,)).fetchone() is not None


def upsert_article(item, queue_ai=False):
    """Insert or refresh an article. New articles are queued for AI when asked."""
    item = {**item, "ai_status": "pending" if queue_ai else "",
            "published_at": normalize_date(item.get("published"))}
    with connect() as db:
        db.execute("""
            INSERT INTO articles(url,title,summary,ai_summary,source,category,published,published_at,ai_status)
            VALUES(:url,:title,:summary,'',:source,:category,:published,:published_at,:ai_status)
            ON CONFLICT(url) DO UPDATE SET
              title=excluded.title,
              summary=CASE WHEN excluded.summary='' THEN articles.summary ELSE excluded.summary END,
              source=excluded.source,
              category=excluded.category,
              published=CASE WHEN excluded.published='' THEN articles.published ELSE excluded.published END,
              published_at=CASE WHEN excluded.published_at='' THEN articles.published_at ELSE excluded.published_at END
        """, item)


def trim_articles():
    cfg = load_config()
    with connect() as db:
        db.execute(f"""
            DELETE FROM articles WHERE id NOT IN
            (SELECT id FROM articles ORDER BY {SORT_KEY} DESC LIMIT ?)
        """, (int(cfg.get("max_articles", 500)),))
        db.execute("DELETE FROM ai_tasks WHERE id NOT IN (SELECT id FROM ai_tasks ORDER BY id DESC LIMIT 200)")


def list_articles(category="ALL", limit=150):
    with connect() as db:
        if category == "ALL":
            rows = db.execute(
                f"SELECT * FROM articles ORDER BY {SORT_KEY} DESC LIMIT ?",
                (limit,)
            ).fetchall()
        else:
            rows = db.execute(
                f"SELECT * FROM articles WHERE category=? ORDER BY {SORT_KEY} DESC LIMIT ?",
                (category, limit)
            ).fetchall()
    return [dict(row) for row in rows]


# ------------------------------------------------------------ AI task queue

def pending_articles(limit):
    """Pending articles, newest first, grouped by category in the caller."""
    with connect() as db:
        db.execute("UPDATE articles SET ai_status='pending' WHERE ai_status='running'")
        rows = db.execute(f"""
            SELECT id, title, summary, category FROM articles
            WHERE ai_status='pending'
            ORDER BY category, {SORT_KEY} DESC LIMIT ?
        """, (limit,)).fetchall()
    return [dict(r) for r in rows]


def start_task(agent, source, category, article_ids):
    with connect() as db:
        cur = db.execute(
            "INSERT INTO ai_tasks(agent,source,category,article_count) VALUES(?,?,?,?)",
            (agent, source, category, len(article_ids)),
        )
        db.executemany("UPDATE articles SET ai_status='running' WHERE id=?",
                       [(i,) for i in article_ids])
        return cur.lastrowid


def finish_task(task_id, agent, summaries, article_ids, max_attempts, error=""):
    """Store summaries; articles the agent skipped go back to the queue."""
    with connect() as db:
        for article_id, text in summaries.items():
            db.execute(
                "UPDATE articles SET ai_summary=?, ai_status='done', ai_agent=? WHERE id=?",
                (text, agent, article_id),
            )
        missing = [i for i in article_ids if i not in summaries]
        for article_id in missing:
            db.execute("""
                UPDATE articles SET ai_attempts=ai_attempts+1,
                  ai_status=CASE WHEN ai_attempts+1>=? THEN 'failed' ELSE 'pending' END
                WHERE id=?
            """, (max_attempts, article_id))
        status = "failed" if error else ("partial" if missing else "done")
        db.execute(
            "UPDATE ai_tasks SET status=?, error=?, finished_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, error[:500], task_id),
        )


def queue_stats():
    with connect() as db:
        counts = {r["ai_status"]: r["n"] for r in db.execute(
            "SELECT ai_status, COUNT(*) n FROM articles GROUP BY ai_status")}
        last = db.execute("SELECT * FROM ai_tasks ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "pending": counts.get("pending", 0) + counts.get("running", 0),
        "done": counts.get("done", 0),
        "failed": counts.get("failed", 0),
        "last_task": dict(last) if last else None,
    }


def retry_failed():
    with connect() as db:
        db.execute("UPDATE articles SET ai_status='pending', ai_attempts=0 WHERE ai_status='failed'")
