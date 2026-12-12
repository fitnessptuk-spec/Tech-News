"""Run with: HOME=$(mktemp -d) python -m unittest discover -s tests"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

if not os.environ.get("HOME", "").startswith(tempfile.gettempdir()):
    os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from technews import agents, ai, config, sandbox, storage  # noqa: E402


class ResolveAgent(unittest.TestCase):
    def resolve(self, ai_cfg, omarchy="", installed=()):
        with mock.patch.object(agents, "get_omarchy_default", return_value=omarchy), \
             mock.patch.object(agents, "is_installed", side_effect=lambda a: a in installed):
            return agents.resolve_agent(config.normalize_ai(ai_cfg))

    def test_follows_omarchy(self):
        r = self.resolve({}, omarchy="codex", installed=("codex", "claude"))
        self.assertEqual((r.agent_id, r.source), ("codex", "omarchy"))

    def test_gemini_is_not_run(self):
        r = self.resolve({}, omarchy="agy", installed=("ollama",))
        self.assertEqual((r.agent_id, r.source), ("ollama", "fallback"))
        self.assertIn("not supported", r.note)
        self.assertNotIn("gemini", agents.AGENTS_BY_ID)

    def test_manual_override_wins(self):
        r = self.resolve({"selection_mode": "manual", "manual_agent": "claude"},
                         omarchy="codex", installed=("codex", "claude"))
        self.assertEqual((r.agent_id, r.source), ("claude", "manual"))

    def test_unsupported_default_falls_back(self):
        r = self.resolve({}, omarchy="pi", installed=("ollama",))
        self.assertEqual((r.agent_id, r.source), ("ollama", "fallback"))
        self.assertIn("not supported", r.note)

    def test_no_fallback_when_disabled(self):
        r = self.resolve({"fallback_to_ollama": False}, omarchy="", installed=("ollama",))
        self.assertEqual(r.agent_id, "")

    def test_default_agent_called_without_arguments(self):
        with mock.patch.object(agents, "_omarchy_tool", return_value="/usr/bin/omarchy-default-agent"), \
             mock.patch.object(agents.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="claude\n")
            self.assertEqual(agents.get_omarchy_default(), "claude")
            self.assertEqual(run.call_args.args[0], ["/usr/bin/omarchy-default-agent"])

    def test_default_agent_output_is_validated(self):
        with mock.patch.object(agents, "_omarchy_tool", return_value="/x"), \
             mock.patch.object(agents.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="rm -rf /; <b>\n")
            self.assertEqual(agents.get_omarchy_default(), "")


class Isolation(unittest.TestCase):
    """Feed text is untrusted: agents must get no tools and run in the jail."""

    def test_claude_has_no_tools_mcp_or_user_settings(self):
        with mock.patch.object(agents, "account_home", return_value=None):
            argv, rw, env = agents.claude_invocation("/usr/bin/claude")
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", argv)
        self.assertNotIn("--mcp-config", argv)
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "project")
        self.assertEqual({p.name for p in rw}, {".claude", ".claude.json"})

    def test_claude_uses_active_account_home(self):
        home = Path(tempfile.mkdtemp())
        with mock.patch.object(agents, "account_home", return_value=home):
            _argv, rw, env = agents.claude_invocation("/usr/bin/claude")
        self.assertEqual((rw, env), ([home], {"CLAUDE_CONFIG_DIR": str(home)}))

    def test_codex_tools_off_and_read_only_sandbox(self):
        with mock.patch.object(agents, "account_home", return_value=None):
            argv, rw, env = agents.codex_invocation("/usr/bin/codex")
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral"):
            self.assertIn(flag, argv)
        disabled = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
        self.assertTrue({"shell_tool", "apps", "plugins", "browser_use", "computer_use"} <= disabled)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", argv)
        self.assertNotIn("--approve-for-me", argv)

    def test_opencode_and_gemini_are_never_run(self):
        self.assertNotIn("opencode", agents.AGENTS_BY_ID)
        self.assertNotIn("gemini", agents.AGENTS_BY_ID)
        self.assertFalse(agents.is_installed("opencode"))
        with self.assertRaises(agents.AgentError):
            agents.run_agent("opencode", "x", config.normalize_ai({}))

    def test_opencode_default_and_manual_fall_back(self):
        with mock.patch.object(agents, "get_omarchy_default", return_value="opencode"), \
             mock.patch.object(agents, "is_installed", side_effect=lambda a: a == "ollama"):
            r = agents.resolve_agent(config.normalize_ai({}))
            self.assertEqual((r.agent_id, r.source), ("ollama", "fallback"))
            self.assertIn("OpenCode is not supported", r.note)
            r = agents.resolve_agent(config.normalize_ai({"selection_mode": "manual",
                                                          "manual_agent": "opencode"}))
            self.assertEqual(r.agent_id, "ollama")

    def test_jail_mounts_only_an_etc_allowlist(self):
        with mock.patch.object(sandbox, "bwrap_path", return_value="/usr/bin/bwrap"):
            cmd = sandbox.build_command(["/usr/bin/codex"], "/tmp/w")
        etc_sources = [cmd[i + 1] for i, a in enumerate(cmd)
                       if a in ("--bind", "--ro-bind", "--ro-bind-try") and cmd[i + 1].startswith("/etc")]
        self.assertNotIn("/etc", etc_sources)
        self.assertTrue(set(etc_sources) <= set(sandbox.ETC_ALLOWLIST))
        for policy_dir in ("/etc/opencode", "/etc/claude-code", "/etc/codex"):
            self.assertFalse(any(src.startswith(policy_dir) for src in etc_sources))
        self.assertIn("/etc/ssl", etc_sources)

    def test_jail_hides_home_and_clears_environment(self):
        with mock.patch.object(sandbox, "bwrap_path", return_value="/usr/bin/bwrap"):
            cmd = sandbox.build_command(["/usr/bin/claude", "-p"], "/tmp/w",
                                        rw_paths=[sandbox.HOME / ".claude"])
        joined = " ".join(cmd)
        self.assertIn(f"--tmpfs {sandbox.HOME}", joined)
        self.assertIn("--tmpfs /run", joined)
        self.assertIn("--clearenv", cmd)
        self.assertIn("--unshare-all", cmd)
        self.assertIn("--die-with-parent", cmd)
        self.assertIn("--new-session", cmd)
        self.assertEqual(cmd[cmd.index("--") + 1:], ["/usr/bin/claude", "-p"])
        env_keys = {cmd[i + 1] for i, a in enumerate(cmd) if a == "--setenv"}
        self.assertFalse(env_keys & {"SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY"})

    def test_cli_agents_fail_closed_without_bwrap(self):
        with mock.patch.object(sandbox, "bwrap_path", return_value=None), \
             mock.patch.object(agents, "binary_for", return_value="/usr/bin/claude"):
            self.assertFalse(agents.is_installed("claude"))
            self.assertTrue(agents.is_installed("ollama"))
            with self.assertRaises(agents.AgentError):
                agents.run_agent("claude", "x", config.normalize_ai({}))

    def test_binary_resolution_ignores_path_wrappers(self):
        trap = Path(tempfile.mkdtemp())
        (trap / "opencode").write_text("#!/bin/sh\necho wrong tool\n")
        (trap / "opencode").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{trap}:/usr/bin"}):
            found = sandbox.resolve_binary(("/nonexistent/opencode",))
        self.assertIsNone(found)


class ParseSummaries(unittest.TestCase):
    def test_fenced_json_with_chatter(self):
        raw = 'Sure!\n```json\n{"summaries":[{"id":1,"summary":"A <img src=x> b"},{"id":9,"summary":"x"}]}\n```'
        self.assertEqual(ai.parse_summaries(raw, {1, 2}), {1: "A b"})

    def test_bare_list(self):
        self.assertEqual(ai.parse_summaries('[{"id":"2","summary":"ok"}]', {2}), {2: "ok"})

    def test_garbage(self):
        self.assertEqual(ai.parse_summaries("no json here", {1}), {})


class Queue(unittest.TestCase):
    def setUp(self):
        storage.DB_FILE.parent.mkdir(parents=True, exist_ok=True)
        if storage.DB_FILE.exists():
            storage.DB_FILE.unlink()

    def add(self, n, category="AI", queue=True):
        for i in range(n):
            storage.upsert_article({"url": f"https://e.com/{category}/{i}", "title": f"T{i}",
                                    "summary": "s", "source": "S", "category": category,
                                    "published": ""}, queue_ai=queue)

    def test_batches_by_category(self):
        self.add(5, "AI")
        self.add(2, "LINUX")
        batches = ai.make_batches(storage.pending_articles(100), 3)
        self.assertEqual([(c, len(b)) for c, b in batches], [("AI", 3), ("AI", 2), ("LINUX", 2)])

    def test_process_queue_one_task_per_batch(self):
        self.add(4, "AI")
        cfg = config.load_config()
        cfg["ai"].update(enabled=True, batch_size=10, max_tasks_per_run=2)
        config.save_config(cfg)

        def fake_run(agent_id, prompt, ai_cfg):
            items = json.loads(prompt.split("ITEMS:\n", 1)[1])
            return json.dumps({"summaries": [{"id": it["id"], "summary": "sum"} for it in items[:3]]})

        res = agents.Resolution("claude", "omarchy", "claude")
        with mock.patch.object(agents, "resolve_agent", return_value=res), \
             mock.patch.object(agents, "run_agent", side_effect=fake_run) as run:
            stats = ai.process_queue(log=lambda *_: None)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(stats["summarized"], 3)
        q = storage.queue_stats()
        self.assertEqual((q["done"], q["pending"]), (3, 1))
        self.assertEqual(q["last_task"]["status"], "partial")

    def test_existing_articles_are_not_requeued(self):
        self.add(1, queue=False)
        self.add(1, queue=True)  # same URL: stays un-queued
        self.assertEqual(storage.queue_stats()["pending"], 0)

    def test_migrates_old_schema(self):
        db = sqlite3.connect(storage.DB_FILE)
        db.execute("CREATE TABLE articles (id INTEGER PRIMARY KEY, url TEXT UNIQUE, title TEXT,"
                   " summary TEXT, ai_summary TEXT, source TEXT, category TEXT, published TEXT,"
                   " fetched_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        db.commit()
        db.close()
        self.assertEqual(storage.queue_stats()["pending"], 0)


class Dates(unittest.TestCase):
    def setUp(self):
        storage.DB_FILE.parent.mkdir(parents=True, exist_ok=True)
        if storage.DB_FILE.exists():
            storage.DB_FILE.unlink()

    def test_normalize_formats(self):
        n = storage.normalize_date
        self.assertEqual(n("Wed, 25 Nov 2026 16:00:00 +0000"), "2026-11-25 16:00:00")
        self.assertEqual(n("Fri, 11 Dec 2026 09:30:00 +0100"), "2026-12-11 08:30:00")
        self.assertEqual(n("2026-12-10T12:00:00Z"), "2026-12-10 12:00:00")
        self.assertEqual(n("garbage"), "")
        self.assertEqual(n(""), "")

    def test_future_date_is_clamped(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(storage.normalize_date("2030-01-01T00:00:00Z", now=now), "2026-12-12 12:00:00")

    def test_sorted_newest_first_across_formats(self):
        for url, published in [("a", "Wed, 25 Nov 2026 16:00:00 +0000"),
                               ("b", "Fri, 11 Dec 2026 09:30:00 +0000"),
                               ("c", "2026-12-01T08:00:00Z"),
                               ("d", "Thu, 10 Dec 2026 23:00:00 GMT")]:
            storage.upsert_article({"url": f"https://e.com/{url}", "title": url, "summary": "",
                                    "source": "S", "category": "AI", "published": published})
        self.assertEqual([a["title"] for a in storage.list_articles()], ["b", "d", "c", "a"])

    def test_backfills_old_rows(self):
        db = sqlite3.connect(storage.DB_FILE)
        db.execute("CREATE TABLE articles (id INTEGER PRIMARY KEY, url TEXT UNIQUE, title TEXT,"
                   " summary TEXT, ai_summary TEXT, source TEXT, category TEXT, published TEXT,"
                   " fetched_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        db.execute("INSERT INTO articles(url,title,published) VALUES('u','t','Wed, 25 Nov 2026 16:00:00 +0000')")
        db.commit()
        db.close()
        self.assertEqual(storage.list_articles()[0]["published_at"], "2026-11-25 16:00:00")


class ConfigMigration(unittest.TestCase):
    def test_v1_ollama_config(self):
        a = config.normalize_ai({"enabled": True, "provider": "ollama", "model": "llama3",
                                 "endpoint": "http://127.0.0.1:11434/api/generate"})
        self.assertEqual((a["selection_mode"], a["manual_agent"], a["ollama_model"]),
                         ("manual", "ollama", "llama3"))
        self.assertNotIn("provider", a)


if __name__ == "__main__":
    unittest.main()
