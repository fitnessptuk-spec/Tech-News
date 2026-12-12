# Tech News for Omarchy

> 🇬🇧 English documentation: [README.md](README.md)

Lekki agregator technologiczny dla Omarchy / Hyprland. Interfejs GTK4, lokalna baza SQLite,
odświeżanie przez RSS i timer systemd. Opcjonalne streszczenia AI przez agenta wybranego
w Omarchy (Codex, Claude Code, OpenCode, Gemini CLI) albo lokalny Ollama.

![Tech News](screenshots/tech-news.png)

## Funkcje
- Popup GTK4 otwierany skrótem Hyprland.
- RSS: AI, technologie, Linux, bezpieczeństwo, programowanie i open source.
- Automatyczne pobieranie co 30 minut przez systemd user timer.
- Ręczne odświeżanie, filtrowanie kategorii, otwieranie oryginalnego artykułu.
- SQLite, deduplikacja po URL, ograniczenie liczby przechowywanych wpisów.
- Opcjonalne streszczenia AI: agent Omarchy, ręczny wybór agenta albo lokalny Ollama.
- AI Task Queue: nowe artykuły są grupowane tematycznie i streszczane paczkami.
- Widget na pasek Omarchy (`snax2.tech-news`): klik otwiera newsy, prawy klik ustawienia AI.

## Wymagania (Arch / Omarchy)
```bash
sudo pacman -S --needed python python-gobject gtk4 libadwaita
```
`feedparser` można zainstalować w środowisku wirtualnym przez instalator.

## Instalacja
```bash
chmod +x install.sh
./install.sh
```
Instalator tworzy środowisko `.venv`, kopiuje aplikację do `~/.local/share/tech-news`,
instaluje jednostki systemd użytkownika i aktywuje timer.

Po instalacji:
```bash
systemctl --user status tech-news.timer
systemctl --user start tech-news.service
```

## Uruchamianie
```bash
~/.local/bin/tech-news
```
Przykładowy skrót do `~/.config/hypr/hyprland.conf`:
```ini
# Tech News popup
bind = $mainMod, N, exec, ~/.local/bin/tech-news
```

Opcjonalna reguła okna Hyprland (dopasuj nazwę klasy, jeśli Twoja wersja Hyprland używa innego formatu):
```ini
# Najpierw uruchom aplikację i sprawdź `hyprctl clients`,
# następnie dopasuj regułę do wyświetlonego class/app_id.
# Przykładowo, jeśli app_id to io.omarchy.technews:
windowrule = float, match:class ^(io.omarchy.technews)$
windowrule = size 900 760, match:class ^(io.omarchy.technews)$
windowrule = center, match:class ^(io.omarchy.technews)$
```
Po zmianie konfiguracji wykonaj `hyprctl reload`.

## Widget na pasku
```bash
omarchy plugin validate ~/.config/omarchy/plugins/tech-news-omarchy
omarchy bar put snax2.tech-news --section right
```

## AI: wybór agenta
![Ustawienia AI](screenshots/ai-settings.png)

Ustawienia: przycisk **⚙ AI** w oknie, prawy klik na widgecie albo `tech-news --settings`.

- **Follow Omarchy default** (zalecane) – przed każdym zadaniem AI aplikacja odczytuje
  `omarchy-default-agent` (bez argumentów, tylko odczyt). Zmiana przez
  `omarchy default agent codex` działa od następnego zadania.
- **Manual selection** – stały agent wybrany w Tech News. Lista pokazuje tylko
  zainstalowanych agentów.
- **Ollama** – lokalny fallback, gdy wybrany agent nie jest zainstalowany albo domyślny
  agent Omarchy nie jest obsługiwany (np. `pi`, `local`).

Tech News **nigdy nie zmienia** domyślnego agenta Omarchy. Wykrywany jest domyślny agent,
a nie sesja otwarta na pulpicie. Konto/subskrypcję wybiera dispatcher kont Omarchy
(`~/.local/state/omarchy/agent-accounts/bin`), z którego korzysta Tech News.

Agenci CLI działają nieinteraktywnie, bez narzędzi, w pustym katalogu tymczasowym:
`claude -p --tools ""`, `codex exec --sandbox read-only --ephemeral`, `opencode run`,
`gemini -p`.

### AI Task Queue
1. Pobieranie RSS oznacza nowe artykuły jako `pending` (maks. `queue_per_feed` na kanał).
2. Kolejka grupuje je po kategorii w paczki po `batch_size`.
3. Jedna paczka = jedno zadanie agenta, maks. `max_tasks_per_run` na odświeżenie.
4. Agent zwraca JSON; streszczenia trafiają do SQLite, pominięte artykuły wracają do
   kolejki (do `max_attempts` prób), historia zadań jest w tabeli `ai_tasks`.
5. Kolejne odświeżenie analizuje tylko nowości.

Domyślnie to maks. 3 zadania na 30 minut zamiast jednego wywołania na artykuł.

## Konfiguracja
Plik: `~/.config/tech-news/config.json`. Powstaje przy pierwszym uruchomieniu.
- `refresh_minutes`: harmonogram systemd (domyślnie 30; timer należy ponownie zainstalować po zmianie).
- `max_articles`: maksymalna liczba wpisów w bazie.
- `ai.enabled`: domyślnie `false`.
- `ai.selection_mode`: `follow_omarchy` albo `manual`.
- `ai.manual_agent`: `codex`, `claude`, `opencode`, `gemini` lub `ollama`.
- `ai.fallback_to_ollama`, `ai.ollama_endpoint`, `ai.ollama_model`.
- `ai.batch_size` (12), `ai.max_tasks_per_run` (3), `ai.queue_per_feed` (5),
  `ai.task_timeout_seconds` (300), `ai.max_attempts` (3), `ai.language` (`polski`).

Stary format (`provider`/`endpoint`/`model`) jest migrowany automatycznie.
Brak agenta nie blokuje pobierania newsów.

## Źródła
Lista RSS jest w `technews/feeds.py`. To przykładowy zestaw publicznych feedów;
adresy i dostępność mogą się zmieniać. Można je edytować lub dodawać własne.

## Diagnostyka
```bash
journalctl --user -u tech-news.service -n 100 --no-pager
~/.local/share/tech-news/.venv/bin/python -m technews.fetcher          # RSS + kolejka AI
~/.local/share/tech-news/.venv/bin/python -m technews.fetcher --no-ai  # tylko RSS
~/.local/share/tech-news/.venv/bin/python -m technews.fetcher --ai-only
```

Testy: `HOME=$(mktemp -d) python -m unittest discover -s tests`

## Prywatność i bezpieczeństwo
- Dane artykułów i ustawienia są lokalne.
- Bez kluczy API w kodzie i bez wysyłania danych konta.
- Przy włączonym AI tytuły i fragmenty artykułów trafiają do wybranego agenta
  (Codex/Claude/OpenCode/Gemini wysyłają je do swojego dostawcy; Ollama działa lokalnie).
  Treść jest oznaczona w prompcie jako dane, a agenci nie dostają narzędzi.
- RSS to zewnętrzne, niezaufane dane. Aplikacja wyświetla tekst jako tekst i nie
  wykonuje kodu pochodzącego z feedów.
