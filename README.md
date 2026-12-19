# Michel·le

[![License](https://img.shields.io/badge/license-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)
[![Python](https://img.shields.io/badge/python-3.12%2B-brightgreen.svg)](https://www.python.org/)
[![interactions.py](https://img.shields.io/badge/interactions.py-latest-blueviolet.svg)](https://github.com/interactions-py/interactions.py)
[![CI](https://github.com/LightD31/michel-discord-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/LightD31/michel-discord-bot/actions/workflows/ci.yml)
[![Docker](https://github.com/LightD31/michel-discord-bot/actions/workflows/docker.yml/badge.svg)](https://github.com/LightD31/michel-discord-bot/actions/workflows/docker.yml)

A modular, multi-guild Discord bot built with **interactions.py**. Michel·le ships with a plugin-based architecture where each feature is an independently loadable extension, a per-guild MongoDB backend, and an optional FastAPI web dashboard for live configuration. Most user-facing strings are in French.

---

## Table of Contents

- [Features](#features)
- [Architecture](#architecture)
- [Getting Started](#getting-started)
- [Configuration](#configuration)
- [Extensions](#extensions)
- [Web UI](#web-ui)
- [Prometheus metrics](#prometheus-metrics)
- [Development](#development)
- [Contributing](#contributing)
- [License](#license)

---

## Features

39 extensions are auto-discovered from `extensions/` at startup. Each one can be toggled per server from the Web UI.

### Community & engagement

| Module | Description |
|--------|-------------|
| **XP & Levels** | Message- and voice-based XP with cooldowns, level-up announcements, Pillow rank cards, a paginated leaderboard, and a stats view in the Web UI (daily activity, level distribution, top members, weekday × hour heatmap). |
| **Birthday** | Store birthdays ("12/03", the year and timezone optional), send daily greetings, and assign a birthday role. |
| **Welcome** | Weighted-random welcome and farewell messages, with an optional illustrated welcome card. |
| **Feur** | Classic French joke — the bot replies "feur" when someone ends a message with "quoi", with per-user stats. |
| **Starboard** | Mirrors highly-reacted messages to a dedicated channel once a reaction threshold is hit. |
| **Suggestions** | `/suggerer` opens a form; each suggestion gets up/down votes, a discussion thread, and staff buttons (approve / deny / implemented, with a reason) that DM the author the decision. |
| **Polls** | `/sondage mode:` opens a form. A public poll is a native Discord poll; an anonymous or ranked-choice one has buttons, is persisted across restarts, can be edited by its author, and closes on its own. |
| **Giveaway** | `/concours lancer` opens a form; giveaways with a "Participer" button, an optional required role or XP level, and a scheduled random draw. |
| **Secret Santa** | Organize a Secret Santa entirely in Discord — registrations, forbidden pairings, random draw, and DM delivery. |
| **Reaction Roles** | Self-assignable roles via persistent buttons, with a menu builder in the Web UI. |
| **Reminders** | `/rappel creer quand:"samedi 9h"` ("dans 2h", "demain 18h30", read back as you type) with optional recurrence (25 per member and server), `/rappel liste` to see them and when they next fire, `/rappel supprimer` (a menu, several at once). DM delivery to its author with a snooze button, persisted and restored across restarts. |
| **Custom Commands** | Slash commands defined per server from the Web UI — a name, a description, and a pool of responses (GIF links or plain text) picked at random. New commands reach Discord without a restart. |
| **Random** | `/choisir (/pick)` (a choice from a list), `/lancer-de (/roll)` (a die), `/pile-ou-face (/coin)` (heads or tails) and `/melanger (/shuffle)` (a list in random order). French clients see the French names, any other the English ones. |
| **User Info** | Per-user profile lookup and shared member-tracking stats. |
| **Tricount** | Shared expense tracker — groups, expenses, recurring charges, balances, and chart reports. |

### Moderation & administration

| Module | Description |
|--------|-------------|
| **Moderation** | `/avertir`, `/exclure`, `/expulser`, `/bannir`, `/debannir`, numbered infraction history, a modlog channel, and automod (anti-invite / anti-spam / banned-words). Infractions are browsable and revocable from the Web UI. |
| **Admin** | Moderator utilities: `/ping`, `/effacer`, `/envoyer`, `/mode-lent`, `/verrouiller`, `/deverrouiller`. |
| **Help** | `/aide` lists the commands a member can use on the server, grouped by module and built from what is loaded (nothing to maintain by hand), with an optional search. |
| **Embed Manager** | Custom embeds created and managed from the Web UI, auto-published to a channel. |
| **Backup** | Daily (and on-demand `/sauvegarde`) exports of all MongoDB databases as compressed Extended JSON that keeps every BSON type, with configurable retention and a copy of `config/config.json` (owner-only permissions). `scripts/restore_backup.py` restores them; see [docs/RUNBOOK.md](docs/RUNBOOK.md). Dashboard sessions are never exported. |
| **Metrics** | Prometheus exporter: per-guild XP and Spotify statistics, bot health (periodic tasks, HTTP errors per host, event-loop lag, last backup) and command counters on a dedicated `/metrics` port. |

### Integrations & notifications

| Module | Description |
|--------|-------------|
| **Twitch** | Live notifications, stream status embeds, Discord scheduled-event sync, and emote sync via Twitch EventSub WebSocket. |
| **YouTube** | Polls YouTube channels every 5 min and posts new video links in a configured channel. |
| **Spotify** | The server's collaborative playlist, with song proposals and community voting. The bot holds the playlist, and Spotify, YouTube and Deezer each keep a copy: songs join it from Discord or the Spotify app, one deleted from a copy is put back, and songs leave by the daily vote or `/musique retirer`. Each server connects its own Spotify app and account from the Web UI, whose Spotify module page also charts the playlist (additions per month, top contributors and artists, track lengths) and the vote history (open poll, outcomes, per-person split, turnout). |
| **RSS** | Generic feed poller (RSS / Atom / Steam / Epic / subreddit) with per-feed channel and message-template overrides. |
| **AI Compare** | `/demander (/ask)`: compare anonymous answers from several LLMs (OpenRouter and/or NanoGPT) and let everyone vote, or get a quick single-model answer; `/classement-ia (/ask-stats)` ranks the models. Optional per-server replies when Michel·le is @mentioned. `/demander` exists only on the servers where the module is enabled. Cost guards in the global `AI` section: a kill switch, and global and per-user daily model-call limits. |
| **Confrérie** | Literary guild features backed by the Notion API — hourly recap stats, forum posts and `/demande` turned into drafts the owner approves, `/texte` / `/auteur` / `/outil` lookups, publisher management. |
| **Zunivers** | Everything lives under `/zunivers`. Daily reminders (`/zunivers journa activer\|retirer`, or « Mon espace » on the dashboard), event tracking (`/zunivers verifier`), Hardcore season monitoring, corporation recaps (`/zunivers corpo [date]`), and Advent calendar for the Zunivers collectible game. Optional [ZUnivers Ninja](https://github.com/LightD31/ZUnivers-Ninja) plans: `/zunivers ninja [membre] [hardcore] [strategie] [public]` on demand (only visible to the caller unless `public`; the ZUnivers pseudo is the Discord username), with a button to the player's page on the Ninja web UI, and an opt-in link in the `/journa` reminders (`/zunivers journa activer ninja:True`, with an optional `strategie` the link opens with). ZeratoR 24/7 `!request` reminders (for the card that asks for them): `/zunivers 247 activer [debut] [fin]` DMs the member each time the requests window opens before a vote on the 24/7 channel telling them to type `!request random` (the 24/7 bot picks an archive VOD itself) or `!request <ID>` with the Twitch video ID of a VOD of their choice (optionally only between two hours, Paris time); once the window closes the DM is edited to say so. `/zunivers 247 retirer` stops them and `/zunivers 247 statut` says when the next window opens. Needs `zerator247Url` set in the module config. |
| **VLR.gg Tracker** | Valorant esports match tracking — schedules, live score updates, and post-match results from VLR.gg. |
| **MDI Tracker** | Mythic Dungeon International (World of Warcraft) tracking via the Raider.IO API. |
| **Shlink** | Shortens the external links the bot posts (RSS entries, YouTube uploads, Embed manager links, MDI, Streamlabs, recap messages) through each server's own self-hosted [Shlink](https://shlink.io) instance, and manages its short links from the module's dashboard page. |
| **My data** | `/mes-donnees exporter` sends a member a JSON file (ephemeral) of everything the bot stores about them; `/mes-donnees supprimer` deletes what is theirs alone and anonymises what they share, on every server. The same happens on one server 30 days after a member leaves it, unless they come back. |
| **Uptime** | Mirrors Uptime Kuma status changes (down, back up, maintenance) into channels by polling Kuma's `/metrics` with a read-only API key, and reports the bot's own liveness to a Kuma push monitor. |
| **LLDAP** | Self-service [LLDAP](https://github.com/lldap/lldap) accounts for members holding a mapped role: `/inscription <email> [username]` creates the account with a temporary password, and group membership follows the Discord roles (synced every 10 min, or `/lldap synchroniser` for admins). Each server configures its own LLDAP instance; needs a custom string user attribute (`discordid` by default) and an `lldap_admin` account. The bot never adds anyone to LLDAP's built-in groups (`lldap_admin`, `lldap_password_manager`, `lldap_strict_readonly`), whatever a role maps to. Ported from [LLDAP-Discord](https://github.com/JaidenW/LLDAP-Discord). |
| **Minecraft** | Server status monitoring and player stats via SFTP. *(disabled by default)* |
| **Satisfactory** | Game server status via pyfactorybridge. |

### Event trackers (time-bound)

| Module | Description |
|--------|-------------|
| **Zevent** | Zevent charity marathon tracker — amount raised, streamer status, planning, milestones, optional Discord server event. Follows the current edition automatically. *(disabled by default)* |
| **Olympics** | Medal tracking for the Milan-Cortina 2026 Winter Olympics. *(disabled by default)* |
| **Speedons** | Speedons speedrun charity marathon tracker. *(disabled by default)* |
| **Streamlabs Charity** | Charity campaign amount & streamer status tracker. |

---

## Architecture

The codebase (~38k lines, excluding tests) is split into three top-level layers, each with a clear role:

```
main.py                 # Entry point — discovers & loads extensions, starts client,
                        # heartbeat task + watchdog thread, optional Web UI

extensions/             # Discord-facing layer — one file or package per feature
├── birthday.py         #   single-file extension
├── xp/                 #   package extension: mixins composed in __init__.py
│   ├── __init__.py     #     Extension subclass + setup(bot)
│   ├── _common.py      #     shared constants + Pydantic Web UI schema
│   ├── leveling.py     #     one mixin per concern
│   ├── voice.py
│   ├── commands.py
│   └── leaderboard.py
└── …                   #   37 extensions total (see Features above)

features/               # Domain logic — pure Python, no Discord imports
├── xp/                 #   level curve, TTL cache, rank card, repository
├── moderation/         #   duration parsing, automod filters, models, repository
├── rss/                #   feed parser, network, repository
├── links/              #   URL shortening rules on top of the Shlink client
└── …                   #   one package per feature; each owns its repository.py

src/                    # Shared infrastructure
├── core/               # Framework-free essentials (strictly typed under mypy)
│   ├── config.py       #   reactive ConfigStore with atomic writes
│   ├── db.py           #   MongoManager singleton (PyMongo async, per-event-loop clients)
│   ├── http.py         #   shared aiohttp session with retry/backoff + URL redaction
│   ├── logging.py      #   colored ANSI logger factory
│   ├── errors.py       #   exception hierarchy (BotError, HttpError, …)
│   ├── images.py       #   Pillow helpers (dynamic text images)
│   └── text.py         #   markdown escaping, weighted message picker, text utils
├── discord_ext/        # interactions.py-dependent UI helpers
│   ├── embeds.py       #   color palette, spacer field, timestamp formatter
│   ├── messages.py     #   send_error/success, persistent-message bootstrap
│   ├── autocomplete.py #   shared autocomplete handlers + enabled-guild check
│   └── paginator.py    #   CustomPaginator + reaction-poll formatter
├── integrations/       # Pure external-API clients (no Discord imports)
│   ├── spotify.py      #   One Spotify account per server, calls on a worker thread
│   ├── notion.py       #   Notion API client
│   ├── shlink.py       #   Shlink URL shortener (CRUD + shortening cache)
│   └── lldap.py        #   LLDAP GraphQL client + LDAP password reset
├── webui/              # FastAPI dashboard
│   ├── app.py          #   router assembly + session restore on startup
│   ├── auth.py         #   Discord OAuth2, CSRF state, session persistence
│   ├── sessions.py     #   MongoDB-backed sessions with TTL index
│   ├── context.py      #   WebUIContext + authorization helpers
│   ├── schemas.py      #   @register_module / @register_section Pydantic registry
│   ├── routes/         #   auth, bot, config, extensions, servers, rolemenus,
│   │                   #   moderation, spotify, shlink, frontend (SPA catch-all)
│   ├── sse/            #   live log streaming over Server-Sent Events
│   ├── log_handler.py  #   in-memory ring buffer feeding the log view
│   └── static/         #   single-page app (index.html + js/ ES modules)
└── assets/             # Bundled fonts used by image rendering

tests/                  # pytest suite (core, webui auth/config, feature logic)
scripts/                # generate_config_example.py — config skeleton from schemas
```

**Key design choices:**

- **Three-layer split** — `extensions/` owns Discord I/O, `features/` owns domain logic and persistence, `src/` owns shared infrastructure. Features are unit-testable without importing `interactions`.
- **Per-guild isolation** — Each Discord server has its own MongoDB database (`guild_{id}`), plus a shared `global` database.
- **Auto-discovered extensions** — Extensions are loaded at startup unless disabled via the Web UI or `config["extensions"]`.
- **Mixin-based extensions** — Larger extensions (xp, twitch, uptime, zevent, tricount…) are split into mixin classes by concern and composed in the package's `__init__.py`.
- **Schema-driven dashboard** — Each module declares a Pydantic config schema; the Web UI renders typed forms, per-server toggles, and validation from it.
- **Async everywhere** — PyMongo's async API for MongoDB, aiohttp for HTTP, asyncssh for SFTP. The bot loop and the Web UI loop each get their own MongoDB/aiohttp clients.
- **Self-healing** — The bot touches a heartbeat file while its loop runs and the Discord gateway still heartbeats; a watchdog thread exits the process when the file goes stale (a wedged loop, or a gateway stuck reconnecting), and Docker's restart policy (`restart: unless-stopped`) starts it again. Docker's own healthcheck only marks the container unhealthy: it restarts nothing.

---

## Getting Started

### Prerequisites

- Python 3.12+ (CI and the Docker image run 3.15)
- [uv](https://docs.astral.sh/uv/) for local development (it can install Python too)
- A running MongoDB instance
- A Discord bot token

### Docker Compose (recommended)

Images are published to GHCR (`ghcr.io/lightd31/michel-discord-bot`) with SBOM and provenance attestations.

```bash
git clone https://github.com/LightD31/michel-discord-bot.git
cd michel-discord-bot
# Create and edit your configuration
mkdir -p config
cp config.example.json config/config.json   # generated skeleton — fill in the secrets
# (regenerate the skeleton after schema changes: python scripts/generate_config_example.py)
# Launch
docker compose up -d
```

Volumes:
- `./config` → `/app/config` (configuration files)
- `./data` → `/app/data` (persistent data, backups)
- `./logs` → `/app/logs` (log files)

The Web UI is published on `127.0.0.1:8080` — put a TLS-terminating reverse proxy in front of it, and list that proxy in `webui.trustedProxies`. With the compose file, requests reach the container from the gateway of the project's network, not from loopback: read it with `docker network inspect <project>_default --format '{{(index .IPAM.Config 0).Gateway}}'` (often `172.18.0.1`). Until it is listed, every visitor shares one login rate limit and the dashboard never sees HTTPS (no `Secure` cookie, no HSTS); the bot logs a warning naming the peer the first time it sees forwarding headers from an address it doesn't trust. Inside the container it listens on every interface (`MICHEL_BIND_HOST=0.0.0.0` in the image); run outside Docker, it and `/metrics` listen on `127.0.0.1` unless `webui.host` / `metrics.host` say otherwise. The container runs as a non-root user and has a healthcheck that reads the bot's heartbeat file (it shows as unhealthy; the restart itself comes from the watchdog exiting the process, see *Self-healing*). Docker keeps at most 5 × 20 MB of logs (`logging:` in the compose file).

### Local Development

```bash
git clone https://github.com/LightD31/michel-discord-bot.git
cd michel-discord-bot

# Create .venv with the locked runtime deps + dev tooling
# (ruff, mypy, pytest, pre-commit, detect-secrets, pip-audit)
uv sync
uv run pre-commit install

uv run python main.py
```

Dependencies are declared (as ranges) in `pyproject.toml` and locked to exact
versions in `uv.lock`, which is what the Docker image and CI install from.
After changing dependencies in `pyproject.toml`, update the lock with:

```bash
uv lock
```

CI fails if the lockfile drifts from `pyproject.toml`.

---

## Configuration

All configuration lives in `config/config.json`, with two top-level keys:

- **`config`** — global sections: `discord` (token, IDs), `mongodb`, `webui`, `backup`, plus the bot's own accounts (Twitch, the Uptime Kuma push) and the AI APIs' base URLs; every service key (YouTube, Notion, Uptime Kuma, Shlink, the OpenRouter / NanoGPT keys) is per server, in its module and an optional `extensions` map of `"extensions.<name>": bool` to explicitly enable or disable discovered extensions.
- **`servers`** — per-guild module configs keyed by guild ID (`moduleXp`, `moduleBirthday`, …, each with an `enabled` flag), plus a `discord2name` display-name mapping.

Config is read through `src.core.config`. An extension declares `MODULE = ModuleConfig("moduleName")` and reads `MODULE.get(guild_id)` (that guild's settings), `MODULE.enabled(guild_id)` or `MODULE.items()` when it needs them; `global_config()` returns the global sections. Every call reads the in-memory store the dashboard writes to, so a saved setting applies on the next read, without reloading the extension. Only command scopes are taken at import, which is why switching a module on or off in a guild reloads its extensions.

`config.example.json` is generated from the registered Pydantic schemas by `scripts/generate_config_example.py` — regenerate it after adding or changing schemas.

---

## Extensions

An extension is either a single Python file (`extensions/myext.py`) or a package (`extensions/myext/__init__.py`) containing an `interactions.py` `Extension` subclass. To create a new one:

1. Create `extensions/myext.py` (or `extensions/myext/__init__.py` for a multi-file package).
2. Define an `Extension` subclass, and list the per-guild config modules it reads in a `MODULE_KEYS` class attribute (`MODULE_KEYS = ("moduleMyext",)`, or `()` for none). The dashboard reloads the loaded extensions that declare a module when that module is switched on or off in a guild (their commands follow the enabled guilds). If the extension takes its settings when it loads instead of reading them at use time, also declare `RELOAD_ON_SAVE = True`, and every save of the module reloads it.
3. Expose a module-level `setup(bot)` function that instantiates it.
4. Declare a Pydantic config schema with `@register_module("moduleMyext")` so it shows up in the Web UI.
5. Restart the bot — the extension will be auto-loaded.

To disable, use the Web UI or set `"extensions.myext": false` in `config.json`. (Entries whose name starts with `_` are disabled by default; none currently exist.)

**Composition convention** — When an extension grows beyond ~200 lines, promote it to a package and split responsibilities into mixin modules (`leveling.py`, `commands.py`, `leaderboard.py`, …) assembled via multiple inheritance in `__init__.py`. Shared constants and the Pydantic config schema go in `_common.py`. Domain logic (persistence, pure functions, API clients) moves into a matching `features/<name>/` package so it can be tested without Discord.

A few extensions intentionally share config rather than registering their own module: `polls` and `reminders` read `moduleUtils` (owned by `admin`).

---

## Web UI

An optional FastAPI-based dashboard, enabled when `webui.enabled` is `true` in config. It runs in a daemon thread alongside the bot.

- **Authentication** — Discord OAuth2 with CSRF-protected state and 24-hour sessions (httponly cookies, persisted in MongoDB under a hash of the cookie, TTL-indexed; OAuth tokens are not kept).
- **Authorization tiers** — Any authenticated user sees the guilds they manage (`MANAGE_GUILD`/`ADMINISTRATOR` or guild owner), checked live through the bot on every request (cached for a minute), so revoked permissions stop working right away; user IDs listed in `webui.developerUserIds` additionally get global config, extension reload, and live logs.
- **Role menus follow Discord's rules** — Building a menu requires `MANAGE_ROLES` and a role higher than every listed role, and roles carrying moderation or administration permissions are never self-assignable.
- **Security headers** — No framing, `nosniff`, same-origin referrers, HSTS over HTTPS.
- **Homepage** — `/` presents Michel·le to anyone not signed in (`src/webui/static/home.html`, no script), including why it asks for a YouTube account; signed in, it is the dashboard. `/invite` adds the bot to a server, with the permissions its modules use and never Administrator (`src/webui/invite.py`).
- **Terms and privacy policy** — `ToS.md` and `Privacy.md` are served as public pages at `/terms` and `/privacy` (`src/webui/legal.py`), linked from the login page, the sidebar and the public statistics pages.
- **Schema-driven forms** — Module and global config forms are generated from the Pydantic schemas registered via `@register_module` / `@register_section` in `src/webui/schemas.py`.
- **Custom views** — Beyond plain forms, cards that call back into Discord or an external API: the reaction-role menu builder (`routes/rolemenus.py`); moderation, its infraction browser and sanctions (`routes/moderation.py`); the Secret Santa (session, draw, reveal, exclusions: `routes/secretsanta.py`); the Gazette, the Achievements and the Uptime alerts; giveaways and suggestions (`routes/giveaways.py`, `routes/suggestions.py`); each server's Spotify and Twitch connections and Spotify statistics (`routes/spotify.py`, `routes/twitch.py`); the short-link manager (`routes/shlink.py`); and copying a module's settings from another server (`routes/module_copy.py`). Members have « Mon espace » (`routes/me.py`, `me_modules.py`, `me_tricount.py`).
- **Stable short links** — Config-driven links (Embed-manager entries…) each own a slug: changing the target in the dashboard retargets the same short URL instead of creating a new one.
- **Short links** — Each server's « Liens courts » module page lists its Shlink instance's short URLs, for its admins, and creates, retargets, retags or deletes them; Shlink stays the source of truth (nothing is mirrored into MongoDB).
- **No URLs in the code** — every user-facing link, icon and third-party endpoint is a `url` config field (per-guild module config or a global section), so dashboards, playlists, GIFs, logos and self-hosted API bases are edited from the Web UI. Public services' APIs (Google, YouTube, Deezer, OpenRouter…) have a default in `src/core/default_urls.py`, used while the field is empty. Other unset URLs degrade gracefully: the embed field is omitted, or the task logs and skips.
- **Live logs** — Streaming over Server-Sent Events from an in-memory ring buffer (developer-only).
- **Frontend** — A single-page app: `src/webui/static/index.html` and its native ES modules under `static/js/` (`core/`, `ui/`, `forms/`, `pages/`, `features/`, no build step), under a Content-Security-Policy that runs no inline code; `routes/frontend.py` catch-alls unknown paths back to the page.

---

## Prometheus metrics

The `metrics` extension serves `/metrics` in the Prometheus text format on its own port, independent of the Web UI. Enable it in the `metrics` global section (Web UI → global config, or `config.metrics` in `config.json`):

| Key | Default | Meaning |
|-----|---------|---------|
| `enabled` | `false` | Start the exporter. |
| `host` / `port` | empty / `9108` | Where `/metrics` listens. An empty host means `127.0.0.1`, or `0.0.0.0` in the Docker image (`MICHEL_BIND_HOST`). |
| `refreshSeconds` | `300` | How often XP and Spotify statistics are recomputed from MongoDB (minimum 60). |
| `topMembers` | `25` | How many members get their own series (XP leaderboard, Spotify contributors and voters). |

`refreshSeconds` and `topMembers` apply on the next refresh; after changing `enabled`, `host` or `port`, reload the `metrics` extension from the Extensions page (or restart the bot). Scrapes never query MongoDB: the statistics are recomputed on the bot loop every `refreshSeconds` and served from memory.

| Group | Metrics |
|-------|---------|
| XP (per guild with `moduleXp`) | `michel_xp_members`, `michel_xp_points`, `michel_xp_messages`, `michel_xp_level_members{level}`, `michel_xp_active_members{window="1d"\|"7d"\|"30d"}`, `michel_xp_source_points{source}`, `michel_xp_source_events{source}`, and for the top members `michel_xp_member_points` / `_level` / `_messages` / `_rank{member}` |
| Spotify (per guild with `moduleSpotify`) | `michel_spotify_tracks`, `michel_spotify_duration_seconds`, `michel_spotify_artists`, `michel_spotify_contributors`, `michel_spotify_polls_closed`, `michel_spotify_polls_outcome{outcome}`, `michel_spotify_poll_removal_ratio`, `michel_spotify_poll_participation_avg` / `_max`, `michel_spotify_poll_open`, `michel_spotify_poll_voters`, `michel_spotify_contributor_tracks{member}`, `michel_spotify_artist_tracks{artist}`, `michel_spotify_voter_votes{member,choice}` |
| Bot | `michel_gateway_latency_seconds`, `michel_guilds`, `michel_extension_loaded{extension}`, `michel_commands_total{command,status}`, `michel_stats_refresh_timestamp_seconds`, `michel_stats_refresh_duration_seconds`, `michel_stats_refresh_failures_total{module}`, plus the standard `process_*` and `python_*` series |
| Health | `michel_task_runs_total{task,status}`, `michel_task_last_success_timestamp_seconds{task}`, `michel_task_last_failure_timestamp_seconds{task}`, `michel_task_last_duration_seconds{task}` (every periodic task, e.g. `task="YoutubeExtension.check_youtube"`), `michel_http_requests_total{host,outcome}` (`2xx`…`5xx`, or `error` when no response came; each retry counts), `michel_background_task_failures_total{name}`, `michel_event_loop_lag_seconds` (histogram), `michel_backup_last_success_timestamp_seconds` |

Every per-guild series carries `guild_id` and `guild` (the server name). The values are gauges of the current state; let Prometheus derive the history, e.g. `delta(michel_xp_points[1d])` for the XP earned per day. The open Spotify poll's tally is not exported, only whether a poll is open and how many members voted.

Alerts worth having, for instance:

```yaml
groups:
  - name: michel
    rules:
      - alert: MichelTaskStalled          # a 5-minute task with no success for 15 minutes
        expr: time() - michel_task_last_success_timestamp_seconds{task="YoutubeExtension.check_youtube"} > 900
      - alert: MichelDown                 # the exporter (and so the bot) doesn't answer
        expr: up{job="michel"} == 0
        for: 5m
      - alert: MichelBackupMissing        # the daily backup didn't run
        expr: time() - michel_backup_last_success_timestamp_seconds > 26 * 3600
      - alert: MichelNeverBackedUp        # the series only exists after a first backup
        expr: absent(michel_backup_last_success_timestamp_seconds)
        for: 26h
      - alert: MichelApiFailing
        expr: sum by (host) (rate(michel_http_requests_total{outcome=~"5xx|error"}[15m])) > 0.1
      - alert: MichelLoopBlocked          # 1% of the loop samples a second late or worse
        expr: 1 - sum(rate(michel_event_loop_lag_seconds_bucket{le="1.0"}[10m])) / sum(rate(michel_event_loop_lag_seconds_count[10m])) > 0.01
```

Scrape config, with Prometheus on the same Docker network as the bot:

```yaml
scrape_configs:
  - job_name: michel
    static_configs:
      - targets: ["discord_bot:9108"]
```

---

## Development

### Tech Stack

| Layer | Technology |
|-------|-----------|
| Bot framework | [interactions.py](https://github.com/interactions-py/interactions.py) (`discord-py-interactions`) |
| Database | MongoDB via [PyMongo](https://pymongo.readthedocs.io/)'s async API (`AsyncMongoClient`) |
| Web UI | [FastAPI](https://fastapi.tiangolo.com/) + [Uvicorn](https://www.uvicorn.org/) + [sse-starlette](https://github.com/sysid/sse-starlette) |
| Config validation | [Pydantic v2](https://docs.pydantic.dev/) |
| Spotify | [Spotipy](https://spotipy.readthedocs.io/) |
| Twitch | [twitchAPI](https://pytwitchapi.dev/) (EventSub) |
| Notion | [notion-client](https://github.com/ramnes/notion-sdk-py) |
| AI | [OpenRouter](https://openrouter.ai/) and [NanoGPT](https://nano-gpt.com/) via the OpenAI SDK |
| Minecraft | mcstatus, asyncssh |
| Monitoring | Uptime Kuma (`/metrics` + push monitor), Prometheus exporter ([prometheus-client](https://github.com/prometheus/client_python)) |
| Image gen | Pillow |

### Tooling

- **Lint & format** — [ruff](https://docs.astral.sh/ruff/) (`ruff check`, `ruff format`).
- **Type checking** — [mypy](https://mypy-lang.org/) (`mypy src`). `src.core.*` is strict and `features.*` checks unannotated function bodies; the rest is lenient during incremental typing adoption. Runs in CI on every PR, and locally as an opt-in hook: `pre-commit run mypy --hook-stage manual`.
- **Tests** — [pytest](https://docs.pytest.org/) with `pytest-asyncio` (auto mode) and coverage over `src`, `features` and `extensions` (handlers are called with the Discord fakes of `tests/discord_fakes.py`). The suite covers core infrastructure (db, http, config saving), Web UI auth (OAuth, sessions, CSRF), and feature logic (giveaway draw, moderation, MDI client, RSS parser, weighted messages, reminders, birthdays, starboard, YouTube…). Repository queries are tested against a real MongoDB when `MONGO_TEST_URL` is set (`docker run -d --rm -p 27017:27017 mongo:8`, then `MONGO_TEST_URL=mongodb://localhost:27017 uv run pytest -m mongo`); CI provides one.
- **Pre-commit** — ruff (lint + format), [detect-secrets](https://github.com/Yelp/detect-secrets) (against `.secrets.baseline`), and hygiene hooks (whitespace, JSON/YAML validity, large files, merge conflicts).
- **CI** (`.github/workflows/ci.yml`) — nine jobs, all installing from `uv.lock` (dev tools included, so every run uses the same ruff/mypy/pytest): ruff lint/format (findings annotated inline on the PR), mypy, pytest with coverage on Python 3.15 against a MongoDB service container (per-file table in the run summary, XML artifact kept 14 days, fails below the `fail_under` floor in `pyproject.toml`, and below 78% on `src` + `features` alone), the test suite again on Python 3.12 (the oldest version `requires-python` allows), lockfile drift check (`uv lock --check`), `config.example.json` drift check, `pip-audit` CVE scan of the runtime pins, a detect-secrets sweep, and the pre-commit hygiene hooks (whitespace, final newlines, JSON/YAML, large files, merge-conflict markers). A weekly scheduled run re-audits the lock so CVE scanning doesn't stall between pushes.
- **Docker** (`.github/workflows/docker.yml`) — multi-stage build published to GHCR with provenance and SBOM attestations. Each build is scanned with [Trivy](https://trivy.dev/) first: fixable HIGH/CRITICAL findings are listed in the run summary, and a fixable CRITICAL fails the build.
- **Actions** are pinned to full commit SHAs (with the release in a comment), so a moved or hijacked tag can't change what runs; Dependabot updates the SHA and the comment together.
- **Dependabot** — weekly grouped updates for the uv lock (re-resolved as a whole), the Docker base images, and GitHub Actions, each held back a few days after release (`cooldown`).

### Project Conventions

- Python 3.12+ (`requires-python >= 3.12`; CI/Docker run 3.15), async/await throughout.
- **Layering** — Discord code in `extensions/`, domain logic in `features/`, shared infrastructure in `src/`. `features/` must not import `interactions`.
- **Persistence** — One MongoDB database per guild (`guild_{id}`), shared data in `global`. Each feature owns a repository module under `features/<name>/repository.py`.
- **Logging** — `src.core.logging.init_logger(name)`: colored text by default, one JSON object per line with `MICHEL_LOG_FORMAT=json` (`MICHEL_DEBUG=1` for debug level). Every line logged during a command, button, modal or periodic task carries its guild, its name and a correlation id (`src/core/log_context.py`) — the same id a member sees as the reference when their interaction fails.
- **Error reporting** — optional: with a DSN in the `errorReporting` global section, exceptions (failed interactions, tasks, background jobs, backups) go to a [Sentry](https://sentry.io/) or [GlitchTip](https://glitchtip.com/) project, tagged with that context. Off by default; see `src/core/error_reporting.py` for what is sent.
- **HTTP** — Use the shared session from `src.core.http` rather than creating per-call aiohttp clients.
- **Language** — User-facing strings (command descriptions, embeds) are in French.

---

## Contributing

Contributions are welcome! Feel free to open an issue or submit a pull request.

## License

This project is licensed under the [GNU General Public License v3.0](https://www.gnu.org/licenses/gpl-3.0).
