import argparse
import fcntl
import re
import sys
import urllib.request
from datetime import datetime, timezone
import feedparser

from .config import load_config, LOCK_FILE
from .feeds import FEEDS
from .storage import upsert_article, trim_articles, article_exists
from .ai import process_queue

MAX_FEED_BYTES = 5_000_000


def clean(value):
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", value).strip()


def fetch_feeds(queue_ai, per_feed):
    added = queued = 0
    for category, source, url in FEEDS:
        feed_queued = 0
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "TechNewsOmarchy/2.0 (+RSS reader)"}
            )
            with urllib.request.urlopen(request, timeout=18) as response:
                raw = response.read(MAX_FEED_BYTES)
            parsed = feedparser.parse(raw)
            for entry in parsed.entries[:40]:
                link = entry.get("link", "").strip()
                title = clean(entry.get("title", ""))
                if not link.startswith(("https://", "http://")) or not title:
                    continue
                summary = clean(entry.get("summary", entry.get("description", "")))
                published = entry.get("published", entry.get("updated", ""))
                # Feeds list newest first; only the newest few new items get AI,
                # so a first run or a busy feed cannot drain subscription limits.
                is_new = not article_exists(link)
                enqueue = queue_ai and is_new and feed_queued < per_feed
                upsert_article({
                    "url": link[:2000],
                    "title": title[:500],
                    "summary": summary[:4000],
                    "source": source,
                    "category": category,
                    "published": published[:100],
                }, queue_ai=enqueue)
                added += 1
                feed_queued += int(enqueue)
                queued += int(enqueue)
            print(f"[OK] {source}: {len(parsed.entries)} entries")
        except Exception as exc:
            print(f"[WARN] {source}: {exc}", file=sys.stderr)
    trim_articles()
    return added, queued


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch Tech News feeds and run the AI queue")
    parser.add_argument("--no-ai", action="store_true", help="fetch only, skip the AI queue")
    parser.add_argument("--ai-only", action="store_true", help="only process the AI queue")
    args = parser.parse_args(argv)

    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK_FILE, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another refresh is running; skipping.")
            return 0
        ai_cfg = load_config()["ai"]
        ai_enabled = ai_cfg["enabled"] and not args.no_ai
        if not args.ai_only:
            added, queued = fetch_feeds(queue_ai=ai_enabled, per_feed=ai_cfg["queue_per_feed"])
            print(f"Fetch finished. Processed {added} entries, queued {queued} for AI "
                  f"at {datetime.now(timezone.utc).isoformat()}")
        if ai_enabled:
            stats = process_queue()
            print(f"AI queue: {stats['tasks']} task(s), {stats['summarized']} summaries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
