# Tech News for Omarchy

A lightweight technology news reader for [Omarchy](https://omarchy.org) and Hyprland, with
optional AI digests produced by the coding agent you already use.

Tech News pulls curated RSS feeds every 30 minutes, keeps everything in a local SQLite
database, and shows it in a native GTK4 window you can open from the Omarchy bar. When AI is
enabled, new articles are batched by topic and summarized by your **Omarchy default agent**
(Claude Code or OpenAI Codex), by an agent you pick yourself, or by a
local Ollama model.

![Tech News main window](screenshots/tech-news.png)

> 🇵🇱 Polish documentation: [README.pl.md](README.pl.md)

---

## Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [Usage](#usage)
- [AI agent selection](#ai-agent-selection)
- [AI task queue](#ai-task-queue)
- [Configuration](#configuration)
- [Project layout](#project-layout)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [Privacy and security](#privacy-and-security)
- [License](#license)

---

## Features

- **Native GTK4 interface.** A dark reader with category filters (AI, Tech, Linux, Security,
  Dev, Open Source), opened from the bar or a Hyprland shortcut.
- **Omarchy bar widget.** Left-click opens the news, right-click opens the AI settings.
- **Background refresh.** A systemd user timer fetches feeds every 30 minutes, even when the
  window is closed.
- **Local-first storage.** SQLite with URL de-duplication, a size cap, and correct
  newest-first ordering across feeds with different date formats.
- **AI digests from your own subscription:**
  - **Follow Omarchy default.** Uses whichever agent is selected with
    `omarchy default agent …`, and checks it again before every AI task.
  - **Manual override.** Pins a specific agent for Tech News only.
  - **Local fallback.** Uses Ollama when the chosen agent is unavailable.
- **AI task queue.** Articles are grouped and summarized in batches instead of one agent
  call per article, which keeps subscription usage low.
- **Read-only integration.** Tech News reads your Omarchy default agent but never changes it.
- **Sandboxed agents.** Agent CLIs get no tools and run in a bubblewrap jail that hides your
  home directory, because feed text is untrusted.

## How it works

```
 systemd timer (30 min)          ┌──────────────────────────┐
 or "Refresh" button  ──────────▶│  fetcher                 │
                                 │  RSS → clean → SQLite    │
                                 │  new items → ai_status=  │
                                 │              "pending"   │
                                 └────────────┬─────────────┘
                                              ▼
                                 ┌──────────────────────────┐
                                 │  AI task queue           │
                                 │  group by category       │
                                 │  batch (12 per task)     │
                                 └────────────┬─────────────┘
                                              ▼
                   ┌──────────────────────────────────────────────┐
                   │  agent resolution (before every task)        │
                   │  Follow Omarchy ─▶ omarchy-default-agent     │
                   │  Manual         ─▶ configured agent          │
                   │  Unavailable    ─▶ Ollama fallback           │
                   └────────────┬─────────────────────────────────┘
                                ▼
          bubblewrap jail ─▶ claude / codex  (no tools)   ·   ollama (HTTP)
                                ▼
                      JSON summaries → SQLite → GTK window
```

## Requirements

- Omarchy (Arch Linux + Hyprland). The bar widget needs the Omarchy shell; the app itself
  runs on any GTK4 desktop.
- Python 3.11 or newer, PyGObject, GTK 4:

  ```bash
  sudo pacman -S --needed python python-gobject gtk4 libadwaita
  ```

- Optional, for AI digests: `bubblewrap` (`sudo pacman -S bubblewrap`, required for agent
  CLIs) and at least one of the following.

  | Agent        | Install / sign in                                   |
  |--------------|-----------------------------------------------------|
  | Claude Code  | `omarchy default agent claude`, then sign in        |
  | OpenAI Codex | `omarchy default agent codex`, then `codex login`   |
  | Ollama       | `sudo pacman -S ollama`, `ollama pull qwen2.5:3b`   |

`feedparser` is installed automatically into a private virtual environment.

## Installation

Clone the repository into your Omarchy plugins folder and run the installer:

```bash
git clone https://github.com/fitnessptuk-spec/Tech-News ~/.config/omarchy/plugins/tech-news-omarchy
cd ~/.config/omarchy/plugins/tech-news-omarchy
./install.sh
```

The installer:

1. copies the app's `.py` sources (no bytecode) to `~/.local/share/tech-news` and creates a
   virtual environment there;
2. creates the launcher `~/.local/bin/tech-news`;
3. writes `~/.config/tech-news/config.json` on first install (an existing one is kept);
4. installs and enables `tech-news.service` and `tech-news.timer` (systemd user units).

Add the widget to the bar:

```bash
omarchy plugin validate ~/.config/omarchy/plugins/tech-news-omarchy
omarchy bar put snax2.tech-news --section right
```

Optionally, add a keyboard shortcut to your Hyprland config and run `hyprctl reload`:

```ini
bind = SUPER, N, exec, ~/.local/bin/tech-news
```

To update after pulling changes, run `./install.sh` again. Your config and database stay
as they are.

## Usage

| Action                    | How                                                           |
|---------------------------|---------------------------------------------------------------|
| Open Tech News            | Click the bar widget, or run `tech-news`                      |
| Open AI settings          | Right-click the widget, the **⚙ AI** button, or `tech-news --settings` |
| Fetch now                 | **Refresh** in the window, or `systemctl --user start tech-news.service` |
| Filter                    | Category pills at the top of the window                       |
| Read the full article     | **Open article ↗** opens it in your default browser           |

AI-generated summaries are marked with **✦ AI · <agent>**. The status line at the bottom
shows which agent the next task will use.

## AI agent selection

![AI settings](screenshots/ai-settings.png)

AI is **off by default**. Turn it on with the **AI summaries** switch in the settings.

### Follow Omarchy default (recommended)

Before every AI task, Tech News runs `omarchy-default-agent` **without arguments**, which only
prints the saved default. If you switch with `omarchy default agent codex`, the next task uses
Codex; no restart is needed.

| Omarchy default    | Tech News agent |
|--------------------|-----------------|
| `claude`           | Claude Code     |
| `codex`            | OpenAI Codex    |
| anything else      | Ollama fallback |

OpenCode and Gemini CLI / Antigravity (`agy`) are not supported: Tech News only runs agents
that can be forced into inference-only use from the command line (see
[Agent isolation](#agent-isolation)). With those defaults it falls back to Ollama.

### Manual selection

Pins one agent for Tech News, whatever the Omarchy default is. The list only offers agents
that are actually installed on the machine.

### Ollama fallback

Used when the selected agent is not installed, or when the Omarchy default is not supported
(for example `pi` or `local`). You can turn it off in the settings.

### Things to know

- Tech News **never** writes the Omarchy default. It does not call
  `omarchy default agent <name>` or `omarchy-default-agent --select`, so your normal workflow
  is unaffected.
- It detects the *default* agent, not whichever agent session happens to be open on your
  desktop.
- Account and subscription switching is handled by Omarchy. Tech News asks
  `omarchy-agent-account-home` (read-only) which account is active and mounts only that
  account's directory into the jail, so it uses whichever account is currently selected.

### Agent isolation

Article text comes from public feeds, so it is treated as hostile: a feed item could contain
instructions aimed at the agent. A line in the prompt is not a security boundary, so every
agent CLI is confined by two independent layers, both enforced outside the model:

**1. No tools, enforced by the agent CLI itself**

| Agent       | How tools are removed                                                            |
|-------------|----------------------------------------------------------------------------------|
| Claude Code | `claude -p --tools "" --strict-mcp-config --setting-sources project --disable-slash-commands --no-session-persistence`: no built-in tools, no MCP servers, no user hooks or plugins |
| Codex       | `codex exec --sandbox read-only --ignore-user-config --ignore-rules --ephemeral` with `shell_tool`, apps, plugins, browser, computer use and image tools disabled and web search off; any command that still runs is confined by Codex's read-only sandbox (no writes, no network) |
| Ollama      | HTTP `POST /api/generate` with `format: json`; no tools exist                    |

**2. A bubblewrap jail, enforced by the kernel** (`technews/sandbox.py`)

- Your home directory is an empty tmpfs. Only the agent's own state/sign-in directory and its
  binary are mounted back (e.g. `~/.claude` for Claude Code); `~/.ssh`, documents, browser
  profiles, other agents' credentials and the Tech News database are not visible.
- `/usr` is read-only. From `/etc` only an allowlist is mounted (TLS roots, DNS, users, time
  zone, dynamic loader), so system-wide agent policy such as `/etc/claude-code` or
  `/etc/codex` can never override Tech News' settings inside the jail.
- `/tmp` and `/run` are private and empty, so there are no session sockets (D-Bus, Wayland,
  ssh-agent, gpg-agent).
- The environment is cleared and rebuilt from an allowlist; the agent works in an empty
  per-task directory and is killed with its parent.
- Network stays available, since the agent must reach its provider.
- Agent binaries are taken from fixed install locations (`/usr/bin/…`, mise), never from
  `PATH`, where a wrapper could run a different program.
- **Fail closed:** without bubblewrap, agent CLIs are not used at all (only Ollama).

**Why OpenCode and Gemini CLI are not supported.** OpenCode has no inference-only mode, and
its configuration cannot be fully pinned per task: system config (`/etc/opencode`) and a
remote Console workspace policy outrank project config, built-in plugins cannot be removed,
and the docs do not guarantee that a lower-level `deny` survives a higher-level `allow`.
A per-task deny rule is therefore not a guarantee, so Tech News does not run OpenCode at all.
Gemini CLI could not be verified on the reference system. Both fall back to Ollama.

Residual risk: inside the jail an agent can still read its *own* sign-in files. Reaching them
would need both its tool switches to fail and, for Codex, its sandbox too.

## AI task queue

Instead of calling an agent for every article, Tech News works in batches:

1. **Collect.** During a fetch, new articles are marked `pending`, up to `queue_per_feed`
   (5) per feed, so a first run or a busy feed cannot flood the queue.
2. **Group.** Pending articles are grouped by category.
3. **Batch.** Each group is split into tasks of `batch_size` (12) articles.
4. **Run.** At most `max_tasks_per_run` (3) tasks run per refresh. The agent is resolved again
   before each task.
5. **Store.** The agent returns JSON. Summaries are validated, stripped of markup, capped in
   length, and saved. Articles the agent skipped go back to the queue, up to `max_attempts`
   (3) tries.
6. **Repeat.** The next refresh only handles what is still pending.

With the defaults, that is at most **3 agent calls every 30 minutes**. Queue statistics and
the last task are shown in the settings window, and the full history is in the `ai_tasks`
table.

## Configuration

File: `~/.config/tech-news/config.json`. The settings window edits it for you.

```json
{
  "refresh_minutes": 30,
  "max_articles": 500,
  "ai": {
    "enabled": false,
    "selection_mode": "follow_omarchy",
    "manual_agent": "",
    "fallback_to_ollama": true,
    "ollama_endpoint": "http://127.0.0.1:11434/api/generate",
    "ollama_model": "qwen2.5:3b",
    "batch_size": 12,
    "max_tasks_per_run": 3,
    "queue_per_feed": 5,
    "task_timeout_seconds": 300,
    "max_attempts": 3,
    "language": "polski"
  }
}
```

| Key                       | Default            | Description                                          |
|---------------------------|--------------------|------------------------------------------------------|
| `max_articles`            | `500`              | Articles kept in the database                        |
| `ai.enabled`              | `false`            | Turn AI digests on or off                            |
| `ai.selection_mode`       | `follow_omarchy`   | `follow_omarchy` or `manual`                         |
| `ai.manual_agent`         | `""`               | `claude`, `codex` or `ollama`                        |
| `ai.fallback_to_ollama`   | `true`             | Use Ollama when the chosen agent is unavailable      |
| `ai.ollama_model`         | `qwen2.5:3b`       | Ollama model (must be pulled first)                  |
| `ai.batch_size`           | `12`               | Articles per agent task (1–40)                       |
| `ai.max_tasks_per_run`    | `3`                | Agent tasks per refresh (1–20)                       |
| `ai.queue_per_feed`       | `5`                | New articles queued per feed per refresh (0–40)      |
| `ai.task_timeout_seconds` | `300`              | Timeout for one agent task                           |
| `ai.max_attempts`         | `3`                | Retries before an article is marked failed           |
| `ai.language`             | `polski`           | Language of the summaries, e.g. `English`            |

The refresh interval is set in the systemd timer (`OnUnitActiveSec=30min` in
`~/.config/systemd/user/tech-news.timer`). Config files from version 1.x
(`provider` / `endpoint` / `model`) are migrated automatically.

**Feeds** are defined in [`technews/feeds.py`](technews/feeds.py) as
`(category, source name, URL)` tuples. The default set covers 10 public feeds, including the
OpenAI and Google AI blogs, Hugging Face, The Verge, TechCrunch, Phoronix, OMG! Ubuntu,
BleepingComputer, Hacker News and the GitHub Blog. Re-run `./install.sh` after editing it.

## Project layout

```
tech-news-omarchy/
├── manifest.json          # Omarchy plugin manifest (id: snax2.tech-news)
├── BarWidget.qml          # Bar widget: launcher + settings shortcut
├── i18n/                  # Widget translations (en, pl)
├── technews/
│   ├── app.py             # GTK4 window and AI settings dialog
│   ├── agents.py          # Agent detection, resolution and execution
│   ├── sandbox.py         # bubblewrap jail for agent CLIs
│   ├── ai.py              # AI task queue: batching, prompt, response parsing
│   ├── fetcher.py         # RSS fetch + queue runner (systemd entry point)
│   ├── storage.py         # SQLite schema, migrations, queries
│   ├── config.py          # Config defaults, validation, migration
│   └── feeds.py           # Feed list
├── tests/                 # unittest suite
├── screenshots/
├── install.sh
└── config.example.json
```

## Development

Run from the source tree without touching your real data:

```bash
export TECH_NEWS_CONFIG_DIR=/tmp/tn/config TECH_NEWS_DATA_DIR=/tmp/tn/data
python -m venv --system-site-packages /tmp/tn/venv
/tmp/tn/venv/bin/pip install -r requirements.txt
/tmp/tn/venv/bin/python -m technews.fetcher --no-ai   # fetch feeds only
/tmp/tn/venv/bin/python -m technews                   # open the window
```

Fetcher options:

```bash
python -m technews.fetcher            # fetch feeds, then process the AI queue
python -m technews.fetcher --no-ai    # fetch feeds only
python -m technews.fetcher --ai-only  # process the AI queue only
```

Tests (no network, no agent calls):

```bash
HOME=$(mktemp -d) python -m unittest discover -s tests
```

Check the bar widget:

```bash
omarchy plugin validate .
omarchy agent look plugin .
```

## Troubleshooting

| Symptom                                      | What to check                                                         |
|----------------------------------------------|-----------------------------------------------------------------------|
| No articles                                  | `journalctl --user -u tech-news.service -n 100 --no-pager`            |
| Timer not running                            | `systemctl --user list-timers tech-news.timer`                        |
| Status line says “AI: no agent available”    | Install or sign in to an agent, or enable the Ollama fallback          |
| Agents listed as needing bubblewrap          | `sudo pacman -S bubblewrap`                                           |
| Codex tasks fail with `401 Unauthorized`     | `codex login status`; sign in with `codex login`                      |
| Ollama shows “server stopped”                | `systemctl enable --now ollama` (or `ollama serve`)                   |
| Summaries stay pending                       | AI enabled? The settings show queue stats and the last task’s error   |
| Some articles marked failed                  | **Retry failed** in the settings                                      |
| Widget missing from the bar                  | `omarchy bar put snax2.tech-news --section right`                     |

## Privacy and security

- Articles, summaries and settings are stored locally only.
- No API keys are stored by Tech News; agents use their own sign-in.
- With AI enabled, article titles and excerpts are sent to the selected agent. Cloud agents
  (Claude Code, Codex) forward them to their provider; Ollama stays on your machine.
- Feed content is untrusted. Agent CLIs get no tools and run in a bubblewrap jail (see
  [Agent isolation](#agent-isolation)); agent output is parsed as JSON, stripped of markup and
  size-limited before it is stored.
- Only reviewed `.py` sources are installed: the installer never copies Python bytecode,
  removes any left over, and the app runs with `-B` so none is written.
- All text is rendered as plain text; links open only for `http(s)` URLs.
- Feed downloads have timeouts and a size limit; nothing from a feed is ever executed.

## License

[MIT](LICENSE) © 2026 Tech News for Omarchy contributors Author: Snax
