"""AI agent detection and execution.

Two layers:
  * Active Agent   - the Omarchy default, read with `omarchy-default-agent`
                     (called WITHOUT arguments, which only prints it).
  * Agent Override - a manual choice stored in Tech News' own config.

Tech News only reads the Omarchy default. It never runs
`omarchy default agent <x>` / `omarchy-default-agent <x>` / `--select`, so it
cannot change the agent you use for normal work.
"""
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

HOME = Path.home()

# systemd user services start with a minimal PATH; add the places Omarchy puts
# agent dispatchers (subscription/account switching) and CLIs.
EXTRA_PATH = [
    HOME / ".local/state/omarchy/agent-accounts/bin",
    Path(os.environ.get("OMARCHY_PATH", "/usr/share/omarchy")) / "bin",
    HOME / ".local/bin",
    HOME / ".local/share/mise/shims",
    HOME / ".bun/bin",
    HOME / ".npm-global/bin",
    Path("/usr/local/bin"),
    Path("/usr/bin"),
]


def search_path():
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    for extra in EXTRA_PATH:
        if str(extra) not in parts:
            parts.append(str(extra))
    return os.pathsep.join(parts)


def agent_env():
    env = dict(os.environ)
    env["PATH"] = search_path()
    env.setdefault("NO_COLOR", "1")
    return env


def which(binary):
    return shutil.which(binary, path=search_path())


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    binaries: tuple
    local: bool = False
    # Omarchy ids that map onto this agent.
    omarchy_ids: tuple = ()


AGENTS = (
    Agent("codex", "OpenAI Codex", ("codex",), omarchy_ids=("codex",)),
    Agent("claude", "Claude Code", ("claude",), omarchy_ids=("claude",)),
    Agent("opencode", "OpenCode", ("opencode",), omarchy_ids=("opencode",)),
    Agent("gemini", "Gemini CLI", ("gemini",), omarchy_ids=("agy", "gemini")),
    Agent("ollama", "Ollama", ("ollama",), local=True),
)
AGENTS_BY_ID = {a.id: a for a in AGENTS}


def agent_name(agent_id):
    agent = AGENTS_BY_ID.get(agent_id)
    return agent.name if agent else (agent_id or "—")


def from_omarchy_id(omarchy_id):
    for agent in AGENTS:
        if omarchy_id in agent.omarchy_ids:
            return agent.id
    return None


# ---------------------------------------------------------------- detection

def get_omarchy_default():
    """Return Omarchy's default agent id (e.g. "claude"), or "" when unset.

    Read-only: with no arguments the script only prints the saved default.
    """
    binary = which("omarchy-default-agent")
    if not binary:
        return ""
    try:
        result = subprocess.run(
            [binary], capture_output=True, text=True, timeout=5,
            env=agent_env(), stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    value = result.stdout.strip().splitlines()
    value = value[0].strip() if value else ""
    # Bound and sanity-check what we got.
    if len(value) > 40 or not all(c.isalnum() or c in "-_." for c in value):
        return ""
    return value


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
    agent = AGENTS_BY_ID.get(agent_id)
    return bool(agent and any(which(b) for b in agent.binaries))


def detect_agents(ai_config=None):
    """List known agents with their availability, for the settings UI."""
    endpoint = (ai_config or {}).get("ollama_endpoint", "http://127.0.0.1:11434/api/generate")
    rows = []
    for agent in AGENTS:
        installed = is_installed(agent.id)
        status = "installed" if installed else "missing"
        if agent.local and installed:
            status = "running" if ollama_running(endpoint) else "stopped"
        rows.append({"id": agent.id, "name": agent.name, "local": agent.local,
                     "installed": installed, "status": status})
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
        note = f"manual agent '{wanted or '—'}' is not installed"
    else:
        mapped = from_omarchy_id(omarchy_raw)
        if mapped and is_installed(mapped):
            return Resolution(mapped, "omarchy", omarchy_raw)
        if not omarchy_raw:
            note = "Omarchy has no default agent set"
        elif not mapped:
            note = f"Omarchy default '{omarchy_raw}' is not supported by Tech News"
        else:
            note = f"Omarchy default '{omarchy_raw}' is not installed"

    if fallback:
        return Resolution(fallback, "fallback", omarchy_raw, note)
    return Resolution("", "none", omarchy_raw, note)


# ---------------------------------------------------------------- execution

class AgentError(RuntimeError):
    pass


def _run_cli(argv, prompt, timeout, cwd, stdin_prompt=True):
    try:
        result = subprocess.run(
            argv,
            input=prompt if stdin_prompt else None,
            stdin=None if stdin_prompt else subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout, cwd=cwd, env=agent_env(),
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


def run_agent(agent_id, prompt, ai):
    """Run one non-interactive task. Agents get no tools and an empty cwd."""
    timeout = int(ai.get("task_timeout_seconds", 300))
    if agent_id == "ollama":
        return _run_ollama(prompt, ai, timeout)

    agent = AGENTS_BY_ID.get(agent_id)
    binary = next((which(b) for b in agent.binaries if which(b)), None) if agent else None
    if not binary:
        raise AgentError(f"{agent_name(agent_id)} is not installed")

    with tempfile.TemporaryDirectory(prefix="tech-news-ai-") as workdir:
        if agent_id == "codex":
            out = Path(workdir) / "last.txt"
            _run_cli([binary, "exec", "--skip-git-repo-check", "--ephemeral",
                      "--sandbox", "read-only", "--color", "never",
                      "-C", workdir, "-o", str(out), "-"], prompt, timeout, workdir)
            return out.read_text() if out.exists() else ""
        if agent_id == "claude":
            return _run_cli([binary, "-p", "--tools", "", "--no-session-persistence",
                             "--output-format", "text"], prompt, timeout, workdir)
        if agent_id == "opencode":
            return _run_cli([binary, "run", "--archived", "--title", "Tech News digest", prompt],
                            prompt, timeout, workdir, stdin_prompt=False)
        if agent_id == "gemini":
            return _run_cli([binary, "-p", prompt], prompt, timeout, workdir, stdin_prompt=False)
    raise AgentError(f"unsupported agent {agent_id}")
