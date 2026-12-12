import sys
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GLib, Gdk

from . import agents
from .config import load_config, save_config
from .storage import list_articles, queue_stats, retry_failed

CATEGORIES = ["ALL", "AI", "TECH", "LINUX", "SECURITY", "DEV", "OPEN SOURCE"]
PACKAGE_ROOT = Path(__file__).resolve().parent.parent

CSS = b"""
window { background: #10111a; color: #eef0fa; }
.header { padding: 18px 20px 10px 20px; }
.brand { font-size: 19px; font-weight: 800; letter-spacing: 1.5px; color: #f4f1ff; }
.subtitle { color: #9698aa; font-size: 11px; }
button { border-radius: 10px; }
.refresh { background: #8065e8; color: white; padding: 8px 15px; font-weight: 700; }
.pill { background: #222334; color: #c9c8d8; padding: 7px 12px; }
.pill:checked { background: #3a315d; color: #d9ccff; }
.article { background: #191b28; border: 1px solid #292b3d; border-radius: 14px; padding: 14px; }
.article-title { font-size: 14px; font-weight: 700; color: #f1efff; }
.muted { color: #9698aa; font-size: 11px; }
.summary { color: #c2c3d0; font-size: 12px; }
.tag { color: #b9a7ff; font-size: 10px; font-weight: 800; }
.ai-tag { color: #7fd6b0; font-size: 10px; font-weight: 800; }
.status { color: #9698aa; font-size: 10px; padding: 8px 20px 14px; }
.section { color: #b9a7ff; font-size: 10px; font-weight: 800; letter-spacing: 1.4px; }
.crumb { color: #9698aa; font-size: 10px; font-weight: 800; letter-spacing: 1.6px; }
.option { background: #191b28; border: 1px solid #292b3d; border-radius: 14px; padding: 12px 14px; }
.option-title { font-size: 13px; font-weight: 700; color: #f1efff; }
.badge { background: #3a315d; color: #d9ccff; border-radius: 8px; padding: 1px 8px; font-size: 10px; font-weight: 800; }
.badge-ok { background: #1f3a30; color: #7fd6b0; border-radius: 8px; padding: 1px 8px; font-size: 10px; font-weight: 700; }
.badge-off { background: #2a2b3a; color: #9698aa; border-radius: 8px; padding: 1px 8px; font-size: 10px; font-weight: 700; }
.agent-row { padding: 6px 4px; }
.note { color: #9698aa; font-size: 11px; }
.save { background: #8065e8; color: white; padding: 8px 18px; font-weight: 700; }
"""


def label(text, css=None, xalign=0, wrap=False):
    widget = Gtk.Label(label=text, xalign=xalign, wrap=wrap)
    widget.set_use_markup(False)
    if css:
        widget.add_css_class(css)
    return widget


def display_date(article):
    """Local-time date from the normalized UTC column, else the raw feed text."""
    stamp = article.get("published_at") or ""
    try:
        when = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone()
    except ValueError:
        return (article.get("published") or "Recently published")[:45]
    return when.strftime("%d %b %Y · %H:%M")


def describe_resolution(res):
    if not res.agent_id:
        return "AI: no agent available"
    where = {"omarchy": "Omarchy default", "manual": "manual", "fallback": "local fallback"}[res.source]
    return f"AI: {agents.agent_name(res.agent_id)} · {where}"


class SettingsWindow(Gtk.Window):
    def __init__(self, app, parent=None):
        super().__init__(application=app, title="Tech News · AI Settings")
        if parent:
            self.set_transient_for(parent)
        self.set_default_size(560, 760)
        self.app = app
        self.config = load_config()
        self.ai = dict(self.config["ai"])
        self.agent_buttons = {}

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_child(scroller)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("start", "end", "top", "bottom"):
            getattr(box, f"set_margin_{side}")(20)
        scroller.set_child(box)

        box.append(label("TECH NEWS / AI SETTINGS", "crumb"))

        # --- enable
        enable_row = Gtk.Box(spacing=10)
        enable_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        enable_text.set_hexpand(True)
        enable_text.append(label("AI summaries", "option-title"))
        enable_text.append(label("New articles are batched by category into a few agent tasks.", "note", wrap=True))
        enable_row.append(enable_text)
        self.enable_switch = Gtk.Switch(active=self.ai["enabled"], valign=Gtk.Align.CENTER)
        enable_row.append(self.enable_switch)
        enable_row.add_css_class("option")
        box.append(enable_row)

        # --- selection mode
        box.append(label("AGENT SELECTION MODE", "section"))
        omarchy_raw = agents.get_omarchy_default()
        mapped = agents.from_omarchy_id(omarchy_raw)
        if not omarchy_raw:
            detected = "Omarchy has no default agent set"
        elif mapped:
            detected = f"Detected now: {agents.agent_name(mapped)}"
        else:
            detected = f"Detected now: {omarchy_raw} (not supported, fallback will be used)"

        self.follow_btn = Gtk.CheckButton()
        follow = self._option(self.follow_btn, "Follow Omarchy default",
                              "Automatically detects the Omarchy default agent before every AI task.",
                              badge=("Recommended", "badge"), extra=detected)
        box.append(follow)

        self.manual_btn = Gtk.CheckButton(group=self.follow_btn)
        manual = self._option(self.manual_btn, "Manual selection",
                              "You choose the agent Tech News uses.")
        self.agent_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.agent_list.set_margin_start(30)
        self.agent_list.set_margin_top(6)
        manual.get_first_child().get_next_sibling().append(self.agent_list)
        box.append(manual)

        first_group = None
        detected_rows = agents.detect_agents(self.ai)
        available = [r for r in detected_rows if r["installed"]]
        for row in available:
            button = Gtk.CheckButton()
            if first_group is None:
                first_group = button
            else:
                button.set_group(first_group)
            line = Gtk.Box(spacing=8)
            line.add_css_class("agent-row")
            line.append(button)
            name = label(row["name"], "option-title")
            name.set_hexpand(True)
            line.append(name)
            status = {"installed": ("Installed · sandboxed", "badge-ok"), "running": ("Local · running", "badge-ok"),
                      "stopped": ("Local · server stopped", "badge-off")}[row["status"]]
            line.append(label(status[0], status[1]))
            click = Gtk.GestureClick()
            click.connect("released", lambda *_a, b=button: b.set_active(True))
            line.add_controller(click)
            self.agent_list.append(line)
            self.agent_buttons[row["id"]] = button
            button.set_active(row["id"] == self.ai["manual_agent"])
        missing = [r["name"] for r in detected_rows if r["status"] == "missing"]
        unsandboxed = [r["name"] for r in detected_rows if r["status"] == "no-sandbox"]
        if not available:
            self.agent_list.append(label("No supported agents are installed.", "note"))
        if missing:
            self.agent_list.append(label("Not installed: " + ", ".join(missing), "note", wrap=True))
        self.agent_list.append(label("Not supported, no enforceable tool isolation: OpenCode, Gemini CLI",
                                     "note", wrap=True))
        if unsandboxed:
            self.agent_list.append(label("Disabled until bubblewrap is installed (sudo pacman -S bubblewrap): "
                                         + ", ".join(unsandboxed), "note", wrap=True))
        if self.agent_buttons and not any(b.get_active() for b in self.agent_buttons.values()):
            preferred = mapped if mapped in self.agent_buttons else next(iter(self.agent_buttons))
            self.agent_buttons[preferred].set_active(True)

        (self.manual_btn if self.ai["selection_mode"] == "manual" else self.follow_btn).set_active(True)
        self.manual_btn.connect("toggled", self._sync_sensitivity)
        self._sync_sensitivity()

        # --- fallback
        box.append(label("LOCAL FALLBACK", "section"))
        fb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        fb.add_css_class("option")
        fb_row = Gtk.Box(spacing=10)
        fb_text = label("Use Ollama when the chosen agent is unavailable", "option-title", wrap=True)
        fb_text.set_hexpand(True)
        fb_row.append(fb_text)
        self.fallback_switch = Gtk.Switch(active=self.ai["fallback_to_ollama"], valign=Gtk.Align.CENTER)
        fb_row.append(self.fallback_switch)
        fb.append(fb_row)
        model_row = Gtk.Box(spacing=10)
        model_row.append(label("Ollama model", "note"))
        self.model_entry = Gtk.Entry(text=self.ai["ollama_model"], hexpand=True)
        model_row.append(self.model_entry)
        fb.append(model_row)
        box.append(fb)

        # --- queue
        box.append(label("AI TASK QUEUE", "section"))
        q = Gtk.Grid(column_spacing=12, row_spacing=8)
        q.add_css_class("option")
        self.batch_spin = Gtk.SpinButton.new_with_range(1, 40, 1)
        self.batch_spin.set_value(self.ai["batch_size"])
        self.tasks_spin = Gtk.SpinButton.new_with_range(1, 20, 1)
        self.tasks_spin.set_value(self.ai["max_tasks_per_run"])
        q.attach(label("Articles per task", "note"), 0, 0, 1, 1)
        q.attach(self.batch_spin, 1, 0, 1, 1)
        q.attach(label("Max tasks per refresh", "note"), 0, 1, 1, 1)
        q.attach(self.tasks_spin, 1, 1, 1, 1)
        stats = queue_stats()
        last = stats["last_task"]
        last_text = "No tasks yet"
        if last:
            last_text = (f"Last task: {last['status']} · {agents.agent_name(last['agent'])} · "
                         f"{last['article_count']} articles · {last['created_at']} UTC")
        info = label(f"Pending {stats['pending']} · Summarized {stats['done']} · Failed {stats['failed']}\n{last_text}",
                     "note", wrap=True)
        q.attach(info, 0, 2, 2, 1)
        if stats["failed"]:
            retry = Gtk.Button(label="Retry failed")
            retry.add_css_class("pill")
            retry.connect("clicked", lambda b: (retry_failed(), b.set_sensitive(False)))
            q.attach(retry, 0, 3, 1, 1)
        box.append(q)

        box.append(label("Tech News only reads the Omarchy default agent. It never changes it.",
                         "note", wrap=True))

        actions = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.add_css_class("pill")
        cancel.connect("clicked", lambda _b: self.close())
        save = Gtk.Button(label="Save")
        save.add_css_class("save")
        save.connect("clicked", self.on_save)
        actions.append(cancel)
        actions.append(save)
        box.append(actions)

    def _option(self, radio, title, description, badge=None, extra=None):
        card = Gtk.Box(spacing=10)
        card.add_css_class("option")
        radio.set_valign(Gtk.Align.START)
        card.append(radio)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        text.set_hexpand(True)
        head = Gtk.Box(spacing=8)
        head.append(label(title, "option-title"))
        if badge:
            head.append(label(badge[0], badge[1]))
        text.append(head)
        text.append(label(description, "note", wrap=True))
        if extra:
            text.append(label(extra, "ai-tag", wrap=True))
        card.append(text)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_a: radio.set_active(True))
        head.add_controller(click)
        return card

    def _sync_sensitivity(self, *_args):
        self.agent_list.set_sensitive(self.manual_btn.get_active())

    def on_save(self, _button):
        manual_agent = next((aid for aid, b in self.agent_buttons.items() if b.get_active()),
                            self.ai["manual_agent"])
        self.ai.update({
            "enabled": self.enable_switch.get_active(),
            "selection_mode": "manual" if self.manual_btn.get_active() else "follow_omarchy",
            "manual_agent": manual_agent,
            "fallback_to_ollama": self.fallback_switch.get_active(),
            "ollama_model": self.model_entry.get_text().strip() or "qwen2.5:3b",
            "batch_size": int(self.batch_spin.get_value()),
            "max_tasks_per_run": int(self.tasks_spin.get_value()),
        })
        self.config["ai"] = self.ai
        save_config(self.config)
        self.app.update_agent_status()
        self.close()


class TechNews(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.omarchy.technews",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.category = "ALL"
        self.refreshing = False
        self.open_settings = False
        self.agent_text = ""
        self.window = None

    def do_command_line(self, command_line):
        # Runs in the primary instance, also for `tech-news --settings`
        # launched while the window is already open.
        wants_settings = "--settings" in command_line.get_arguments()[1:]
        if self.window:
            self.window.present()
            if wants_settings:
                self.show_settings()
        else:
            self.open_settings = wants_settings
            self.activate()
        return 0

    def do_activate(self):
        if self.window:
            self.window.present()
            return
        self.window = Gtk.ApplicationWindow(application=self)
        self.window.set_title("Tech News")
        self.window.set_default_size(900, 760)
        self.window.set_name("tech-news")
        self.window.add_css_class("tech-news")
        self.window.set_resizable(True)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.window.set_child(outer)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.add_css_class("header")
        titlebox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        titlebox.append(label("TECH NEWS", "brand"))
        titlebox.append(label("Your technology briefing", "subtitle"))
        header.append(titlebox)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        header.append(spacer)
        settings_button = Gtk.Button(label="⚙  AI")
        settings_button.add_css_class("pill")
        settings_button.set_tooltip_text("AI settings")
        settings_button.connect("clicked", lambda _b: self.show_settings())
        header.append(settings_button)
        self.refresh_button = Gtk.Button(label="↻  Refresh")
        self.refresh_button.add_css_class("refresh")
        self.refresh_button.connect("clicked", self.on_refresh)
        header.append(self.refresh_button)
        outer.append(header)

        self.category_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        self.category_bar.set_margin_start(20)
        self.category_bar.set_margin_end(20)
        for cat in CATEGORIES:
            button = Gtk.ToggleButton(label=cat)
            button.add_css_class("pill")
            button.set_active(cat == self.category)
            button.connect("toggled", self.on_category, cat)
            self.category_bar.append(button)
        outer.append(self.category_bar)

        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_vexpand(True)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.listbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.listbox.set_margin_start(20)
        self.listbox.set_margin_end(20)
        self.listbox.set_margin_top(8)
        self.listbox.set_margin_bottom(10)
        self.scroller.set_child(self.listbox)
        outer.append(self.scroller)

        self.status = label("Local news cache", "status")
        outer.append(self.status)
        self.reload_articles()
        self.update_agent_status()
        self.window.present()
        if self.open_settings:
            self.show_settings()

    def show_settings(self):
        existing = getattr(self, "settings_window", None)
        if existing and existing.get_visible():
            existing.present()
            return
        self.settings_window = SettingsWindow(self, self.window)
        self.settings_window.present()

    def update_agent_status(self):
        def worker():
            ai = load_config()["ai"]
            text = describe_resolution(agents.resolve_agent(ai)) if ai["enabled"] else "AI: off"
            GLib.idle_add(self._set_agent_text, text)
        threading.Thread(target=worker, daemon=True).start()

    def _set_agent_text(self, text):
        self.agent_text = text
        self.reload_status()
        return GLib.SOURCE_REMOVE

    def reload_status(self, prefix=None):
        if prefix is None:
            prefix = f"{self.article_count} articles · Local cache · {datetime.now().strftime('%H:%M')}"
        self.status.set_text(prefix + (f"  ·  {self.agent_text}" if self.agent_text else ""))

    def on_category(self, button, category):
        if button.get_active():
            self.category = category
            child = self.category_bar.get_first_child()
            while child:
                if child is not button and isinstance(child, Gtk.ToggleButton):
                    child.set_active(False)
                child = child.get_next_sibling()
            self.reload_articles()

    def clear_list(self):
        child = self.listbox.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.listbox.remove(child)
            child = nxt

    def reload_articles(self):
        self.clear_list()
        articles = list_articles(self.category)
        self.article_count = len(articles)
        if not articles:
            empty = label("No articles yet. Press Refresh to fetch the latest news.", "muted", xalign=0.5)
            empty.set_margin_top(35)
            self.listbox.append(empty)
        for article in articles:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            card.add_css_class("article")
            meta = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            meta.append(label(article["category"], "tag"))
            meta.append(label(article["source"], "muted"))
            if article.get("ai_summary"):
                meta.append(label("✦ AI · " + agents.agent_name(article.get("ai_agent", "")), "ai-tag"))
            card.append(meta)

            headline = label(article["title"], "article-title", wrap=True)
            headline.set_selectable(True)
            card.append(headline)

            description = article.get("ai_summary") or article.get("summary") or ""
            if description:
                desc = label(description[:420], "summary", wrap=True)
                desc.set_max_width_chars(100)
                card.append(desc)

            bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bottom.append(label(display_date(article), "muted"))
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bottom.append(spacer)
            open_btn = Gtk.Button(label="Open article ↗")
            open_btn.add_css_class("pill")
            open_btn.connect("clicked", self.open_url, article["url"])
            bottom.append(open_btn)
            card.append(bottom)
            self.listbox.append(card)
        self.reload_status()

    @staticmethod
    def open_url(_button, url):
        if url.startswith(("https://", "http://")):
            Gio.AppInfo.launch_default_for_uri(url, None)

    def on_refresh(self, _button):
        if self.refreshing:
            return
        self.refreshing = True
        self.refresh_button.set_sensitive(False)
        self.reload_status("Fetching feeds and running the AI queue…")
        threading.Thread(target=self.refresh_worker, daemon=True).start()

    def refresh_worker(self):
        try:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "technews.fetcher"],
                cwd=str(PACKAGE_ROOT), capture_output=True, text=True, timeout=1800
            )
            message = "Updated" if result.returncode == 0 else "Some feeds could not be fetched"
        except Exception as exc:
            message = f"Refresh failed: {exc}"
        GLib.idle_add(self.refresh_done, message)

    def refresh_done(self, message):
        self.refreshing = False
        self.refresh_button.set_sensitive(True)
        self.reload_articles()
        self.reload_status(message + " · " + datetime.now().strftime("%H:%M"))
        return GLib.SOURCE_REMOVE


def main():
    TechNews().run(sys.argv)


if __name__ == "__main__":
    main()
