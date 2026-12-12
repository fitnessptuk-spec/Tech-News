"""AI agent detection and execution.

Two layers:
  * Active Agent   - the Omarchy default, read with `omarchy-default-agent`
                     (called WITHOUT arguments, which only prints it).
  * Agent Override - a manual choice stored in Tech News' own config.

Tech News only reads the Omarchy default. It never runs
`omarchy default agent <x>` / `omarchy-default-agent <x>` / `--select`, so it
cannot change the agent you use for normal work.

Isolation. Article text comes from RSS feeds and is untrusted, so a prompt
instruction is not relied on to keep an agent away from local files. Every CLI
agent gets two independent layers:

  1. its own tool switches, so the model is offered no tools (Claude Code:
     `--tools ""` and no MCP; OpenCode: a dedicated agent whose permissions
     deny everything; Codex: tools/apps/plugins disabled plus Codex's
     read-only sandbox, which also blocks writes and network for commands);
  2. a bubblewrap jail (sandbox.py), enforced by the kernel: an empty home
     with only that agent's own state mounted, no session sockets, a cleared
     environment. Without bubblewrap, CLI agents are not used at all.

An agent is only supported when both layers have been verified for it.
Gemini CLI is therefore not supported (see README).
"""
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import sandbox

HOME = Path.home()
OMARCHY_BIN = Path(os.environ.get("OMARCHY_PATH", "/usr/share/omarchy")) / "bin"


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    # Trusted install locations, in order. No PATH lookup: see sandbox.resolve_binary.
    candidates: tuple = ()
    local: bool = False
    # Omarchy ids that map onto this agent.
    omarchy_ids: tuple = field(default_factory=tuple)


AGENTS = (
    Agent("codex", "OpenAI Codex",
          ("/usr/bin/codex", "/usr/local/bin/codex"),
          omarchy_ids=("codex",)),
    Agent("claude", "Claude Code",
          ("/usr/bin/claude", "/usr/local/bin/claude",
           "~/.local/share/mise/installs/claude-code/latest/claude",
           "~/.local/bin/claude", "~/.claude/local/claude"),
          omarchy_ids=("claude",)),
    Agent("opencode", "OpenCode",
          ("/usr/bin/opencode", "/usr/local/bin/opencode", "~/.opencode/bin/opencode"),
          omarchy_ids=("opencode",)),
    Agent("ollama", "Ollama", ("/usr/bin/ollama", "/usr/local/bin/ollama"), local=True),
)
AGENTS_BY_ID = {a.id: a for a in AGENTS}

# Omarchy agents Tech News deliberately does not run (no verified tool isolation).
UNSUPPORTED_NOTES = {
    "agy": "Gemini/Antigravity is not supported: its tool isolation could not be verified",
    "gemini": "Gemini CLI is not supported: its tool isolation could not be verified",
}

CODEX_DISABLED_FEATURES = (
    "shell_tool", "unified_exec", "apps", "plugins", "remote_plugin",
    "browser_use", "browser_use_external", "in_app_browser", "computer_use",
    "image_generation", "view_image", "hooks", "tool_suggest", "sleep_tool",
)

# OpenCode project config written into the per-task directory: a dedicated
# primary agent whose permissions deny every tool, and no sharing or MCP.
OPENCODE_CONFIG = {
    "$schema": "https://opencode.ai/config.json",
    "autoupdate": False,
    "share": "disabled",
    "mcp": {},
    "permission": {"*": "deny"},
    "agent": {
        "technews": {
            "description": "Tech News digest: text in, JSON out, no tools",
            "mode": "primary",
            "permission": {"*": "deny"},
        }
    },
}


def agent_name(agent_id):
    agent = AGENTS_BY_ID.get(agent_id)
    return agent.name if agent else (agent_id or "—")


def from_omarchy_id(omarchy_id):
    for agent in AGENTS:
        if omarchy_id in agent.omarchy_ids:
            return agent.id
    return None


def binary_for(agent_id):
    agent = AGENTS_BY_ID.get(agent_id)
    return sandbox.resolve_binary(agent.candidates) if agent else None


def _omarchy_tool(name):
    path = OMARCHY_BIN / name
    if path.is_file() and os.access(path, os.X_OK):
        return str(path)
    fallback = Path("/usr/share/omarchy/bin") / name
    return str(fallback) if fallback.is_file() else None


def _read_tool(argv, timeout=5):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                stdin=subprocess.DEVNULL,
                                env={**os.environ, "PATH": f"{OMARCHY_BIN}:/usr/local/bin:/usr/bin"})
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


# ---------------------------------------------------------------- detection

def get_omarchy_default():
    """Return Omarchy's default agent id (e.g. "claude"), or "" when unset.

    Read-only: with no arguments the script only prints the saved default.
    """
    tool = _omarchy_tool("omarchy-default-agent")
    out = _read_tool([tool]) if tool else None
    lines = (out or "").strip().splitlines()
    value = lines[0].strip() if lines else ""
    if len(value) > 40 or not all(c.isalnum() or c in "-_." for c in value):
        return ""
    return value


def account_home(provider):
    """Config home of the active Omarchy account for claude/codex, or None for Main.

    Read-only helper; the account dispatchers on PATH are bypassed so the jail
    can mount exactly this directory.
    """
    tool = _omarchy_tool("omarchy-agent-account-home")
    out = _read_tool([tool, provider]) if tool else None
    value = (out or "").strip().splitlines()
    value = value[0].strip() if value else ""
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or not path.is_dir():
        return None
    return path


def ollama_base(endpoint):
    for suffix in ("/api/generate", "/api/chat"):
        if endpoint.endswith(suffix):
            return endpoint[: -len(suffix)]
    return endpoint.rstrip("/")


def ollama_running(endpoint, timeout=1.5):
    try:
        with urllib.request.urlopen(ollama_base(endpoint) + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except (OSError, urllib.error.URLError, ValueError):
        return False


def is_installed(agent_id):
    """Installed AND runnable under Tech News' isolation rules."""
    agent = AGENTS_BY_ID.get(agent_id)
    if not agent or not binary_for(agent_id):
        return False
    return agent.local or sandbox.available()


def detect_agents(ai_config=None):
    """List known agents with their availability, for the settings UI."""
    endpoint = (ai_config or {}).get("ollama_endpoint", "http://127.0.0.1:11434/api/generate")
    jail = sandbox.available()
    rows = []
    for agent in AGENTS:
        present = bool(binary_for(agent.id))
        if not present:
            status = "missing"
        elif agent.local:
            status = "running" if ollama_running(endpoint) else "stopped"
        else:
            status = "installed" if jail else "no-sandbox"
        rows.append({"id": agent.id, "name": agent.name, "local": agent.local,
                     "installed": present and (agent.local or jail), "status": status})
    return rows


@dataclass
class Resolution:
    agent_id: str          # agent to run, "" when none is usable
    source: str            # "omarchy", "manual", "fallback", "none"
    omarchy_default: str   # raw Omarchy value ("" if unset)
    note: str = ""


def resolve_agent(ai):
    """Pick the agent for the next AI task. Called right before each task."""
    omarchy_raw = get_omarchy_default()
    fallback = "ollama" if ai.get("fallback_to_ollama") and is_installed("ollama") else ""

    if ai.get("selection_mode") == "manual":
        wanted = ai.get("manual_agent", "")
        if wanted in AGENTS_BY_ID and is_installed(wanted):
            return Resolution(wanted, "manual", omarchy_raw)
        note = f"manual agent '{wanted or '—'}' is not available"
    else:
        mapped = from_omarchy_id(omarchy_raw)
        if mapped and is_installed(mapped):
            return Resolution(mapped, "omarchy", omarchy_raw)
        if not omarchy_raw:
            note = "Omarchy has no default agent set"
        elif omarchy_raw in UNSUPPORTED_NOTES:
            note = UNSUPPORTED_NOTES[omarchy_raw]
        elif not mapped:
            note = f"Omarchy default '{omarchy_raw}' is not supported by Tech News"
        else:
            note = f"Omarchy default '{omarchy_raw}' is not available"
    if not sandbox.available():
        note += " (bubblewrap is missing, so CLI agents are disabled)"

    if fallback:
        return Resolution(fallback, "fallback", omarchy_raw, note)
    return Resolution("", "none", omarchy_raw, note)


# ---------------------------------------------------------------- execution

class AgentError(RuntimeError):
    pass


def _jailed(argv, prompt, timeout, workdir, rw=(), ro=(), env=None, stdin_prompt=True):
    sandbox.ensure_dirs([p for p in rw if not str(p).endswith(".json")])
    try:
        cmd = sandbox.build_command(argv, workdir, rw_paths=rw, ro_paths=ro, env=env)
    except RuntimeError as exc:
        raise AgentError(str(exc)) from exc
    try:
        result = subprocess.run(
            cmd,
            input=prompt if stdin_prompt else None,
            stdin=None if stdin_prompt else subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise AgentError(f"timed out after {timeout}s") from exc
    except OSError as exc:
        raise AgentError(str(exc)) from exc
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip()[-300:]
        raise AgentError(f"exit {result.returncode}: {tail}")
    return result.stdout


def _run_ollama(prompt, ai, timeout):
    payload = json.dumps({
        "model": ai.get("ollama_model", "qwen2.5:3b"),
        "prompt": prompt,
        "stream": False,
        "format": "json",
    }).encode()
    req = urllib.request.Request(
        ai.get("ollama_endpoint", "http://127.0.0.1:11434/api/generate"),
        data=payload, headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read(2_000_000)
        return json.loads(raw.decode("utf-8")).get("response", "")
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise AgentError(f"ollama: {exc}") from exc


def claude_invocation(binary):
    # --tools "": no built-in tools; --strict-mcp-config: no MCP servers;
    # --setting-sources project: only the empty task dir's settings, so no
    # user hooks, plugins or permission rules (auth is not a setting).
    argv = [binary, "-p", "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
            "--setting-sources", "project", "--no-session-persistence", "--output-format", "text"]
    home = account_home("claude")
    if home:
        return argv, [home], {"CLAUDE_CONFIG_DIR": str(home)}
    return argv, [HOME / ".claude", HOME / ".claude.json"], {}


def codex_invocation(binary):
    home = account_home("codex") or HOME / ".codex"
    argv = [binary, "exec", "--skip-git-repo-check", "--ephemeral",
            "--ignore-user-config", "--ignore-rules",
            "--sandbox", "read-only", "--color", "never"]
    for feature in CODEX_DISABLED_FEATURES:
        argv += ["--disable", feature]
    argv += ["-c", 'web_search="disabled"',
             "-C", sandbox.JAIL_WORKDIR, "-o", f"{sandbox.JAIL_WORKDIR}/last.txt", "-"]
    return argv, [home], {"CODEX_HOME": str(home)}


def opencode_invocation(binary, prompt):
    argv = [binary, "run", "--standalone", "--archived", "--agent", "technews",
            "--title", "Tech News digest", prompt]
    rw = [HOME / ".local/share/opencode", HOME / ".local/state/opencode", HOME / ".cache/opencode"]
    ro = [HOME / ".config/opencode"]
    return argv, rw, ro


def run_agent(agent_id, prompt, ai):
    """Run one non-interactive task: no tools, inside the jail."""
    timeout = int(ai.get("task_timeout_seconds", 300))
    if agent_id == "ollama":
        return _run_ollama(prompt, ai, timeout)

    binary = binary_for(agent_id)
    if not binary:
        raise AgentError(f"{agent_name(agent_id)} is not installed")
    if not sandbox.available():
        raise AgentError("bubblewrap is not installed; refusing to run a CLI agent unsandboxed")

    with tempfile.TemporaryDirectory(prefix="tech-news-ai-") as workdir:
        if agent_id == "claude":
            argv, rw, env = claude_invocation(binary)
            return _jailed(argv, prompt, timeout, workdir, rw=rw, env=env)
        if agent_id == "codex":
            argv, rw, env = codex_invocation(binary)
            _jailed(argv, prompt, timeout, workdir, rw=rw, env=env)
            out = Path(workdir) / "last.txt"
            return out.read_text()[:500_000] if out.exists() else ""
        if agent_id == "opencode":
            (Path(workdir) / "opencode.json").write_text(json.dumps(OPENCODE_CONFIG))
            argv, rw, ro = opencode_invocation(binary, prompt)
            return _jailed(argv, prompt, timeout, workdir, rw=rw, ro=ro, stdin_prompt=False)
    raise AgentError(f"unsupported agent {agent_id}")
