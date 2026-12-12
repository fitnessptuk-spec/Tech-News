#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/.local/share/tech-news"
BIN_DIR="$HOME/.local/bin"
SYSTEMD_DIR="$HOME/.config/systemd/user"

command -v python >/dev/null || { echo "Python is required"; exit 1; }
python -c 'import gi' 2>/dev/null || {
  echo "Missing PyGObject. Install: sudo pacman -S python-gobject gtk4 libadwaita"
  exit 1
}

mkdir -p "$APP_DIR" "$BIN_DIR" "$SYSTEMD_DIR" "$HOME/.config/tech-news"
rm -rf "$APP_DIR/technews"
cp -r "$ROOT/technews" "$APP_DIR/"
cp "$ROOT/requirements.txt" "$APP_DIR/"
python -m venv --system-site-packages "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

if [ ! -f "$HOME/.config/tech-news/config.json" ]; then
  cp "$ROOT/config.example.json" "$HOME/.config/tech-news/config.json"
fi

cat > "$BIN_DIR/tech-news" <<EOF
#!/usr/bin/env bash
cd "$APP_DIR"
exec "$APP_DIR/.venv/bin/python" -m technews "\$@"
EOF
chmod +x "$BIN_DIR/tech-news"

cat > "$SYSTEMD_DIR/tech-news.service" <<EOF
[Unit]
Description=Fetch technology news for Tech News

[Service]
Type=oneshot
WorkingDirectory=$APP_DIR
# AI tasks run through your agent CLIs (subscription limits apply); cap a run.
TimeoutStartSec=45min
Nice=10
ExecStart=$APP_DIR/.venv/bin/python -m technews.fetcher
EOF

cat > "$SYSTEMD_DIR/tech-news.timer" <<'EOF'
[Unit]
Description=Refresh Tech News every 30 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=30min
Persistent=true
Unit=tech-news.service

[Install]
WantedBy=timers.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now tech-news.timer
echo "Installed. Run: ~/.local/bin/tech-news"
echo "Bar widget: omarchy bar put snax2.tech-news --section right"
echo "Hyprland shortcut: bind = \$mainMod, N, exec, ~/.local/bin/tech-news"
