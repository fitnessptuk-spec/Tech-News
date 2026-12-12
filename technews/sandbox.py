"""Filesystem jail for agent CLIs (bubblewrap).

Feed text is untrusted, and agent CLIs can carry tools (shell, file reads,
MCP, browsers). Per-agent flags turn those tools off, but a flag list can lag
behind a CLI's new features, so every CLI agent also runs inside this jail,
which is enforced by the kernel rather than by the agent:

  * home is an empty tmpfs: only the agent's own state/auth directories and
    its binary are mounted back in, so ~/.ssh, documents, browser profiles,
    other agents' credentials and the Tech News database are not visible;
  * /usr is read-only; from /etc only an allowlist (TLS roots, DNS, users,
    time zone, dynamic loader) is mounted, so system-wide agent policy such
    as /etc/opencode, /etc/claude-code or /etc/codex never reaches the jail;
  * /tmp and /run are private and empty (no session sockets: no D-Bus,
    Wayland, ssh-agent or gpg-agent), apart from the DNS stub's resolv.conf;
  * the environment is cleared and rebuilt from an allowlist;
  * the agent works in an empty per-task directory and dies with its parent.

Network stays available (the agent must reach its provider).
Without bubblewrap, CLI agents are refused (fail closed).
"""
import os
from pathlib import Path

HOME = Path.home()
JAIL_WORKDIR = "/work"

# The only parts of /etc an agent CLI needs. Everything else in /etc, notably
# managed/system agent configuration that would outrank our per-task settings,
# stays outside the jail. Symlinks (resolv.conf, localtime) are bound as their
# targets' content.
ETC_ALLOWLIST = (
    "/etc/ssl", "/etc/ca-certificates", "/etc/pki",
    "/etc/resolv.conf", "/etc/hosts", "/etc/host.conf", "/etc/gai.conf",
    "/etc/nsswitch.conf", "/etc/passwd", "/etc/group",
    "/etc/localtime", "/etc/ld.so.cache", "/etc/os-release",
)


def bwrap_path():
    for candidate in ("/usr/bin/bwrap", "/usr/local/bin/bwrap"):
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def available():
    return bwrap_path() is not None


def _under_usr(path):
    return str(path).startswith("/usr/")


def build_command(argv, workdir, rw_paths=(), ro_paths=(), env=None):
    """Wrap argv in bwrap. `argv[0]` must be an absolute, resolved path."""
    bwrap = bwrap_path()
    if not bwrap:
        raise RuntimeError("bubblewrap (bwrap) is not installed")

    args = [
        bwrap,
        "--unshare-all", "--share-net",
        "--die-with-parent", "--new-session",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/bin", "/sbin",
        "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib", "/lib64",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--tmpfs", "/run",
        "--tmpfs", str(HOME),
    ]
    for path in ETC_ALLOWLIST:
        args += ["--ro-bind-try", path, path]

    binary = Path(argv[0])
    if not _under_usr(binary):
        # e.g. a CLI installed by mise under ~/.local/share/mise/installs/...
        args += ["--ro-bind", str(binary.parent), str(binary.parent)]

    for path in ro_paths:
        if Path(path).exists():
            args += ["--ro-bind", str(path), str(path)]
    for path in rw_paths:
        if Path(path).exists():
            args += ["--bind", str(path), str(path)]

    args += ["--bind", str(workdir), JAIL_WORKDIR, "--chdir", JAIL_WORKDIR]

    base_env = {
        "HOME": str(HOME),
        "USER": os.environ.get("USER", HOME.name),
        "PATH": "/usr/local/bin:/usr/bin",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "TERM": "dumb",
        "NO_COLOR": "1",
        "TMPDIR": "/tmp",
        "XDG_CONFIG_HOME": str(HOME / ".config"),
        "XDG_DATA_HOME": str(HOME / ".local/share"),
        "XDG_STATE_HOME": str(HOME / ".local/state"),
        "XDG_CACHE_HOME": str(HOME / ".cache"),
    }
    base_env.update(env or {})
    args.append("--clearenv")
    for key, value in base_env.items():
        args += ["--setenv", key, value]

    return args + ["--"] + list(argv)


def ensure_dirs(paths):
    """Create an agent's own state directories so they can be bind-mounted."""
    for path in paths:
        path = Path(path)
        if path.suffix == ".json":
            continue
        path.mkdir(parents=True, exist_ok=True, mode=0o700)


def resolve_binary(candidates):
    """First existing executable among trusted candidate paths, fully resolved.

    PATH lookup is deliberately not used: wrappers on PATH can run something
    else entirely (an `opencode` shim that runs another tool, the account
    dispatchers that re-enter themselves).
    """
    for candidate in candidates:
        candidate = Path(candidate).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate.resolve())
    return None
