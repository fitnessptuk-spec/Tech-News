import json
import os
from pathlib import Path

# Overridable for tests and screenshots.
CONFIG_DIR = Path(os.environ.get("TECH_NEWS_CONFIG_DIR") or Path.home() / ".config" / "tech-news")
DATA_DIR = Path(os.environ.get("TECH_NEWS_DATA_DIR") or Path.home() / ".local" / "share" / "tech-news")
CONFIG_FILE = CONFIG_DIR / "config.json"
DB_FILE = DATA_DIR / "news.sqlite3"
LOCK_FILE = DATA_DIR / "fetch.lock"

SELECTION_MODES = ("follow_omarchy", "manual")

DEFAULT_AI = {
    "enabled": False,
    # "follow_omarchy": read `omarchy-default-agent` before every AI task.
    # "manual": always use `manual_agent`.
    "selection_mode": "follow_omarchy",
    "manual_agent": "",
    # Local Ollama is used when the chosen agent is missing or not supported.
    "fallback_to_ollama": True,
    "ollama_endpoint": "http://127.0.0.1:11434/api/generate",
    "ollama_model": "qwen2.5:3b",
    # AI Task Queue: articles per agent task, tasks per refresh, timeout per task.
    "batch_size": 12,
    "max_tasks_per_run": 3,
    "queue_per_feed": 5,
    "task_timeout_seconds": 300,
    "max_attempts": 3,
    "language": "polski",
}

DEFAULT = {
    "refresh_minutes": 30,
    "max_articles": 500,
    "ai": DEFAULT_AI,
}


def _migrate_ai(ai):
    """Map the 1.x keys (provider/endpoint/model) onto the 2.x layout."""
    ai = dict(ai)
    if "endpoint" in ai and "ollama_endpoint" not in ai:
        ai["ollama_endpoint"] = ai["endpoint"]
    if "model" in ai and "ollama_model" not in ai:
        ai["ollama_model"] = ai["model"]
    if ai.get("provider") == "ollama" and "selection_mode" not in ai:
        ai["selection_mode"] = "manual"
        ai["manual_agent"] = "ollama"
    for old in ("provider", "endpoint", "model"):
        ai.pop(old, None)
    return ai


def _clamp_int(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def normalize_ai(ai):
    ai = {**DEFAULT_AI, **_migrate_ai(ai or {})}
    ai["enabled"] = bool(ai["enabled"])
    ai["fallback_to_ollama"] = bool(ai["fallback_to_ollama"])
    if ai["selection_mode"] not in SELECTION_MODES:
        ai["selection_mode"] = DEFAULT_AI["selection_mode"]
    ai["manual_agent"] = str(ai.get("manual_agent") or "")[:40]
    ai["batch_size"] = _clamp_int(ai["batch_size"], 12, 1, 40)
    ai["max_tasks_per_run"] = _clamp_int(ai["max_tasks_per_run"], 3, 1, 20)
    ai["queue_per_feed"] = _clamp_int(ai["queue_per_feed"], 5, 0, 40)
    ai["task_timeout_seconds"] = _clamp_int(ai["task_timeout_seconds"], 300, 30, 1800)
    ai["max_attempts"] = _clamp_int(ai["max_attempts"], 3, 1, 10)
    ai["ollama_model"] = str(ai["ollama_model"])[:120]
    ai["ollama_endpoint"] = str(ai["ollama_endpoint"])[:300]
    ai["language"] = str(ai["language"])[:40] or "polski"
    return ai


def load_config():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        save_config(DEFAULT)
    try:
        data = json.loads(CONFIG_FILE.read_text())
        if not isinstance(data, dict):
            data = {}
    except (OSError, json.JSONDecodeError):
        data = {}
    merged = {**DEFAULT, **data}
    merged["ai"] = normalize_ai(data.get("ai", {}) if isinstance(data.get("ai"), dict) else {})
    return merged


def save_config(data):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(CONFIG_FILE)
