# Runbook

Operating the bot in production: backups, restoring them, incidents and secret
rotation. Commands assume the Docker Compose layout of the repository
(`docker-compose.yml`, service and container `discord_bot`, run from the
directory that holds `config/` and `data/`). The bot logs to stdout only:
`docker compose logs discord_bot`, rotated by Docker (5 files of 20 MB, see the
compose file's `logging:`).

**The container runs on Paris time**, `TZ: Europe/Paris` in the compose file. The
daily tasks follow the system's clock, while the bot reads the hours it is given in
Paris time: on another clock, the daily vote doesn't open at 20:00 and the backup
isn't made at the hour the dashboard shows. Outside Docker, set `TZ` the same way.

## Backups

**What is backed up.** Every database the bot owns (`global` and each
`guild_<id>`), except the dashboard sessions (`global.webui_sessions`), plus a
copy of `config/config.json`. The configuration copy holds every secret the bot
uses: treat a backup folder as sensitive.

**Where and when.** The daily task writes `data/backups/<YYYY-mm-dd_HH-MM-SS>/`
at the hour set in the dashboard (global config → *Sauvegarde BDD*, 04:00 by
default) and keeps the last `maxBackups` folders (7 by default). `/sauvegarde` on
the dev server runs one on demand. It can keep more folders for that run, never
fewer. A backup is written as `<timestamp>.partial` and renamed once complete: a
failed one leaves nothing behind, and only complete backups (a timestamped
folder with its `manifest.json`) count toward `maxBackups` or are ever deleted,
so nothing else under `backupDir` is touched. Folders are `0700` and files
`0600`: only the bot's user (uid 1000 in the image) can read them on the host.

**Not in a backup.** The OAuth tokens the bot keeps on disk, `data/spotify/`
(one Spotify account per server), `data/youtube_mirror/` (the YouTube account of
each server's playlist copy) and `data/twitchcreds.json` (Twitch), are not
in MongoDB. Copy them with the backups (the restic line below does), or connect
again after a restore on a new host: Spotify and YouTube from each server's
Spotify module page (*Connecter Spotify*, *Connecter YouTube*), Twitch from the
global config (*Connecter Twitch*).

**The playlist is the bot's own**: the `playlistItemsFull` collection of each
guild's database. Spotify, YouTube and Deezer hold copies, so a song deleted in
one of those apps comes back (within five minutes on Spotify, a day elsewhere), and losing a login loses nothing: the copy catches
up once connected again. To remove a song, use `/musique retirer`; emptying or
changing the Spotify playlist in the settings doesn't empty the server's. A copy
that loses more than ten songs (and a fifth) at once is read twice before they
are put back. Songs join from Discord or the Spotify app; one added by hand on
YouTube or Deezer stays there and joins nothing. After restoring an old backup,
songs added since are taken back from Spotify, and those removed since come back
too: remove them again.

**Spotify logins end after six months**, whatever the bot does
([announcement](https://developer.spotify.com/blog/2026-06-18-refresh-token-expiration)):
an admin connects the account again from the module page, which shows the date.
The bot says so in the server's Spotify channel two weeks before, and again if
Spotify ends the login. An account connected before the bot recorded the date
gets only the second notice.

**The other logins have no known end**, but their service can end them (access
revoked, password changed, Deezer's cookie expired). The bot says so once: in
the server's Spotify channel for YouTube and Deezer (from the second refused
run on, ten minutes later), and in a private message to `discord.ownerId` (or
else to the dashboard's developers) for Twitch. A Google app still in *Testing*
gives logins that end after seven days: publish it, then connect again.

**Format.** Each collection is `<database>/<collection>.jsonl.gz`: gzip-compressed
JSON Lines in MongoDB Canonical Extended JSON, one document per line, with every
BSON type kept (ObjectId, dates, 64-bit integers…). `manifest.json` records the
format version and the number of documents in each collection.

**Off-site copy and encryption.** The bot only writes local backups. `./data` is
a host directory, so copy the backups off the machine from the host, encrypted.
For example, with [restic](https://restic.net/), run from the host's crontab an
hour after the backup:

```bash
# /etc/cron.d/michel-backup: every day at 05:00, then keep a week of snapshots
0 5 * * * debian cd /home/debian/michel-discord-bot/data && RESTIC_REPOSITORY=sftp:backup@storage:/michel RESTIC_PASSWORD_FILE=/home/debian/.restic-pass restic backup backups spotify youtube_mirror twitchcreds.json --quiet && RESTIC_REPOSITORY=sftp:backup@storage:/michel RESTIC_PASSWORD_FILE=/home/debian/.restic-pass restic forget --keep-daily 7 --prune --quiet
```

The `forget --prune` matters: without it the off-site copy keeps every snapshot
for good, and a member's request to delete their data (`Privacy.md`) never
reaches it. With it, deleted data is gone from the copy a week later.

`rclone copy` to an encrypted (`crypt`) remote works the same way. Keep the
restic password somewhere other than this server.

## Restoring a backup

1. Stop the bot so nothing writes during the restore:
   ```bash
   docker compose stop discord_bot
   ```
2. See what the backup holds:
   ```bash
   docker compose run --rm discord_bot python scripts/restore_backup.py data/backups/<folder> --dry-run
   ```
3. Restore. Without `--drop`, the script refuses to touch a collection that
   already holds documents, and in that case writes nothing at all. `--db`
   (repeatable) limits the restore to some databases, e.g. a single guild:
   ```bash
   docker compose run --rm discord_bot python scripts/restore_backup.py data/backups/<folder> --drop
   docker compose run --rm discord_bot python scripts/restore_backup.py data/backups/<folder> --drop --db guild_123456789
   ```
   The script checks that each collection received as many documents as the
   manifest lists.
4. The configuration is not restored automatically. If it is needed too, copy
   `data/backups/<folder>/config.json` over `config/config.json`.
5. Start the bot again and check its logs:
   ```bash
   docker compose start discord_bot
   docker compose logs -f --tail 100 discord_bot
   ```

**Test a restore regularly** (once a month is plenty): restore the latest backup
into a scratch MongoDB with `--mongo-url mongodb://…/` and look at a few
collections. A backup that has never been restored is not a backup.

## Incidents

**Nobody can log in to the dashboard** ("Trop de tentatives") **or the session
cookie isn't `Secure`.** The reverse proxy probably isn't in
`webui.trustedProxies`, so every visitor counts as the proxy's address in one
rate-limit bucket, and `X-Forwarded-Proto` is ignored. The bot says so once in
its logs ("Forwarding headers received from … not in webui.trustedProxies"):
```bash
docker compose logs discord_bot | grep trustedProxies
docker network inspect "$(basename "$PWD")_default" --format '{{(index .IPAM.Config 0).Gateway}}'
```
Add the address it names (the compose network's gateway when the proxy runs on
the host) to *Dashboard Web → Proxys de confiance*, then restart the bot.

**A member reports an error with a reference** (`` `a1b2c3` ``). Every line the
failed command, button or modal logged carries it:
```bash
docker compose logs discord_bot | grep a1b2c3
```
With `MICHEL_LOG_FORMAT=json`, filter on the field instead:
`jq 'select(.correlation_id == "a1b2c3")'`. When error reporting is on
(global config → *Remontée d'erreurs*), the same id is the `correlation_id`
tag of the report in Sentry or GlitchTip.

**Monitoring.** With the Prometheus exporter on (global config → *Métriques
Prometheus*), `michel_task_last_success_timestamp_seconds` shows a periodic
task that stopped succeeding, `michel_http_requests_total{outcome=~"5xx|error"}`
an API that fails, `michel_event_loop_lag_seconds` a loop blocked by synchronous
work, and `michel_backup_last_success_timestamp_seconds` a backup that didn't
run. The README lists alert rules for each.

**The bot is offline or not answering.**
- `docker compose ps` shows the container state and health.
- The bot touches a heartbeat file every 45 s. If its event loop hangs, the
  watchdog exits the process and Docker restarts it (`restart: unless-stopped`).
  Repeated restarts show up in `docker compose ps` and the logs.
- `docker compose logs --tail 200 discord_bot` usually names the cause: an
  invalid token, MongoDB unreachable, or an extension failing to load.
- On a recent version, `docker compose stop` sends SIGTERM and the bot shuts
  down cleanly; `docker compose restart discord_bot` is safe.

**MongoDB is down.** Commands that read or write data fail with an error
message, and periodic tasks log errors and retry on their next run. The bot
itself keeps running. Once MongoDB is back, nothing needs restarting.

**The dashboard refuses a save (422).** The submitted configuration doesn't match
the module's schema; the error lists the fields. To check the whole file:
```bash
docker compose exec discord_bot python scripts/check_config.py
```
Unknown keys are removed from the dashboard with *Nettoyer la configuration*.

**Someone must lose dashboard access now.** Permissions are re-checked against
Discord every minute, so removing their role is enough. To log every session
out at once, empty `global.webui_sessions` in MongoDB and restart the bot.

## A server's own service is refused: « réseau privé »

The bot reaches a server's Shlink, Uptime Kuma, Minecraft or Satisfactory at a
public address only. If yours is at a private one (`192.168.…`, `10.…`, a Docker
name, `localhost`), tick your server under **Configuration globale → Réseau
privé** (`network.privateNetworkServers` in `config/config.json`, a list of
server ids). It applies at once, to every admin of that server: tick only the
servers whose admins you trust with your network.

A service in the bot's own network at a public name (a reverse proxy) can still
be refused, when your DNS gives that name a private address inside the network.

## Rotating a secret

Secrets live in `config/config.json` and are masked in the dashboard. A global
secret is pasted into its field in the dashboard (global config); a module's
secret is per server, on that server's module page. A secret tied to an
address (`sent_to`: Shlink, Minecraft SFTP, Satisfactory) must be typed again
whenever that address changes, or the save is refused. Editing the file works
too, followed by a restart so every extension picks it up.

| Secret | Where to regenerate it | Config location |
|---|---|---|
| Discord bot token | Discord Developer Portal → Bot → Reset Token | `discord.botToken` |
| Dashboard OAuth secret | Developer Portal → OAuth2 → Reset Secret | `webui.clientSecret` |
| MongoDB credentials | Your MongoDB server | `mongodb.url` |
| Spotify | Spotify's developer console | each server's `moduleSpotify` (Client ID / Secret) |
| YouTube, Notion, Uptime Kuma | The provider's console, or the server's own Kuma | each server's `moduleYoutube`, `moduleConfrerie`, `moduleUptime` |
| Twitch | Twitch's developer console | `twitch` section |
| AI providers (OpenRouter, NanoGPT) | Provider dashboard | each server's `moduleIA.openrouterApiKey`, `moduleIA.nanogptApiKey` (the base URLs stay in the `OpenRouter` / `NanoGPT` sections) |
| Shlink | Shlink server: `shlink api-key:generate` | each server's `moduleShlink.shlinkApiKey` |
| Uptime Kuma | Uptime Kuma → Settings → API Keys / the push monitor | each server's `moduleUptime.uptimeKumaApiKey`; the bot's `uptimeKuma.uptimeKumaToken` |
| Sentry / GlitchTip DSN | Project → Settings → Client Keys | `errorReporting.dsn` |
| Minecraft SFTP password (per server) | Your host's panel | `moduleMinecraft.minecraftSftpsPassword` |
| Satisfactory password and API token (per server) | Server console: `server.GenerateAPIToken` | `moduleSatisfactory.satisfactoryServerPassword`, `…ServerToken` |
| Google app of the YouTube playlist copy | Google Cloud console → APIs & Services → Credentials | each server's `moduleSpotify` (`youtubeClientId` / `youtubeClientSecret`) |
| Deezer `arl` cookie of the playlist copy | Log out of deezer.com and back in, then read the new `arl` cookie | each server's `moduleSpotify.deezerArl` |
| Spotify / YouTube / Twitch OAuth tokens | Connect again (see *Not in a backup*) | `data/spotify/<guild>.json`, `data/youtube_mirror/<guild>.json`, `data/twitchcreds.json` |

After a suspected leak, rotate the Discord bot token first: it gives full control
of the bot. Then check the backups, which also contain the secrets (see
*Backups*), and rotate whatever they exposed.
