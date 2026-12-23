"""Extension YouTube — notifications automatiques de nouvelles vidéos."""

from typing import Any, cast

from interactions import (
    ActionRow,
    BaseChannel,
    Client,
    ComponentContext,
    Extension,
    IntervalTrigger,
    MessageableMixin,
    Task,
    component_callback,
    listen,
)
from pydantic import BaseModel, ConfigDict, field_validator

from features.links import shorten_text
from features.youtube import (
    DEFAULT_TEMPLATE,
    YoutubeRepository,
    classify,
    render_notification,
    short_max_seconds,
    wanted,
)
from src.core import log_context
from src.core import logging as logutil
from src.core.config import ModuleConfig
from src.core.default_urls import GOOGLE_AUTH, GOOGLE_TOKEN, YOUTUBE_API
from src.core.logging import log_failure
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.live_alerts import (
    YOUTUBE_ALERT,
    alert_button,
    alert_pattern,
    configured_alert_roles,
    toggle_alert_role,
)
from src.discord_ext.mentions import everyone_if_written
from src.discord_ext.messages import guild_id_of
from src.integrations import youtube as youtube_api_client
from src.webui.schemas import (
    ModuleHelp,
    SchemaBase,
    check_template,
    enabled_field,
    register_module,
    register_section,
    secret_field,
    ui,
)


class YoutubeChannelEntry(BaseModel):
    """One followed channel of the ``youtubechannelmap`` widget (keyed by handle).

    The defaults are those ``features.youtube`` applies to a missing toggle.
    """

    model_config = ConfigDict(extra="forbid")

    shorts: bool = False
    live: bool = False
    vod: bool = True
    label: str | None = None
    # The role each new video pings, which its 🔔 button hands out.
    mentionRoleId: str | None = None


@register_section("youtube")
class YoutubeSection(SchemaBase):
    """Google's addresses, the same for every server.

    The YouTube copy of the Spotify playlist uses them too.
    """

    __label__ = "YouTube (adresses)"
    __icon__ = "▶️"

    youtubeApiUrl: str | None = ui(
        "URL de l'API YouTube",
        "url",
        default=YOUTUBE_API,
        description="Base de l'API YouTube Data v3. Vide = l'adresse officielle.",
    )
    googleAuthUrl: str | None = ui(
        "Page d'autorisation Google",
        "url",
        default=GOOGLE_AUTH,
        description="Vide = l'adresse officielle.",
    )
    googleTokenUrl: str | None = ui(
        "Point d'accès des jetons Google",
        "url",
        default=GOOGLE_TOKEN,
        description="Vide = l'adresse officielle.",
    )


@register_module("moduleYoutube")
class YoutubeConfig(SchemaBase):
    __label__ = "YouTube"
    __description__ = "Notifications de nouvelles vidéos YouTube."
    __icon__ = "▶️"
    __category__ = "Médias & Streaming"
    __help__ = ModuleHelp(
        "Les nouvelles vidéos des chaînes YouTube suivies.",
        (),
        "Chaque nouvelle vidéo, short ou live est annoncé, avec un bouton "
        "« 🔔 M'avertir des vidéos » quand la chaîne mentionne un rôle.",
    )

    enabled: bool = enabled_field()
    youtubeApiKey: str = secret_field(
        "Clé API",
        required=True,
        description="La clé YouTube Data v3 du serveur : les vérifications usent son quota.",
        sent_to=("youtube.youtubeApiUrl",),
    )
    youtubeChannelId: str = ui(
        "Salon de notification",
        "channel",
        required=True,
        description="Salon où sont publiées les notifications de nouvelles vidéos.",
    )
    youtubeChannelList: dict[str, YoutubeChannelEntry] = ui(
        "Chaînes YouTube suivies",
        "youtubechannelmap",
        required=True,
        description=(
            "Une ligne par chaîne avec ses propres bascules Shorts / Lives / "
            "VOD. Le handle accepte `@handle` ou juste le handle ; un libellé "
            "optionnel apparaît dans les logs et les notifications. Le **rôle à "
            "mentionner** est notifié à chaque nouvelle vidéo, et le bouton "
            "« 🔔 M'avertir des vidéos » le donne à qui le demande."
        ),
    )
    youtubeShortMaxSeconds: int = ui(
        "Seuil Short (secondes)",
        "number",
        ge=1,
        le=600,
        default=90,
        description=(
            "Durée maximale (en secondes) en deçà de laquelle une vidéo est "
            "considérée comme un Short. 90 par défaut."
        ),
    )
    youtubeNotificationTemplate: str = ui(
        "Modèle de notification",
        "string",
        default="https://www.youtube.com/watch?v={video_id}",
        variables="{video_id}, {handle}, {label}",
        description=(
            "Texte envoyé pour chaque nouvelle vidéo. Variables : "
            "`{video_id}`, `{handle}`, `{label}`."
        ),
    )

    @field_validator("youtubeNotificationTemplate")
    @classmethod
    def _plain_placeholders(cls, template: str) -> str:
        return check_template(template)


logger = logutil.init_logger(__name__)
YOUTUBE = ModuleConfig("moduleYoutube")


class YoutubeExtension(Extension):
    MODULE_KEYS = ("moduleYoutube",)

    def __init__(self, bot: Client):
        self.bot: Client = bot
        self.playlist_cache: dict[str, Any] = {}  # Add a cache for playlists

    @listen()
    async def on_startup(self):
        if not self.check_youtube.running:
            self.check_youtube.start()
        # await self.check_youtube()

    @component_callback(alert_pattern(YOUTUBE_ALERT))
    async def on_video_alert(self, ctx: ComponentContext) -> None:
        """ "🔔 M'avertir des vidéos": the channel's mention role, given or taken back."""
        settings = YOUTUBE.get(guild_id_of(ctx))
        roles = configured_alert_roles(settings.get("youtubeChannelList"), "mentionRoleId")
        await toggle_alert_role(ctx, roles, what="des nouvelles vidéos")

    @Task.create(IntervalTrigger(minutes=5))
    async def check_youtube(self):
        # One read of every guild's last-seen videos per tick, not one per guild.
        youtube_data = await self.get_youtube_data()
        for server in YOUTUBE.guild_ids():
            if not youtube_api_client.configured(YOUTUBE.get(server)):
                continue  # no key of its own yet (P37): the health card says so
            with log_context.scope(guild_id=server):
                try:
                    await self._check_server(str(server), youtube_data)
                except Exception as e:  # noqa: BLE001 — one guild's failure must not stop the others
                    log_failure(logger, "YouTube check failed for server %s: %s", server, e)

    async def _check_server(self, server: str, youtube_data: dict) -> None:
        """Notify one guild of its channels' new videos and save what it has seen.

        Each channel is handled on its own: a deleted handle or a failed API
        call is logged and retried next tick, while the others still post and
        their progress is saved.
        """
        srv_config = YOUTUBE.get(server)
        channel_id = srv_config.get("youtubeChannelId")
        if not channel_id:
            return
        found = await fetch_guild_channel(self.bot, server, channel_id, logger=logger)
        if found is None or not hasattr(found, "send"):
            logger.warning("YouTube: server %s's channel %s is unavailable", server, channel_id)
            return
        channel = cast(MessageableMixin, found)
        is_initial_sync = server not in youtube_data
        if is_initial_sync:
            logger.warning(
                "Initial YouTube sync for server %s – skipping notifications",
                server,
            )
        template = srv_config.get("youtubeNotificationTemplate") or DEFAULT_TEMPLATE
        short_max = short_max_seconds(srv_config)

        channels = [(handle, cfg) for handle, cfg in self._iter_channels(srv_config) if handle]
        followed = {handle for handle, _ in channels}
        stored: dict[str, str] = youtube_data.get(server) or {}
        # Forget channels the guild no longer follows.
        seen = {handle: video for handle, video in stored.items() if handle in followed}
        changed = seen != stored
        for raw_handle, channel_cfg in channels:
            handle = raw_handle.lstrip("@")
            try:
                video_id = await self.get_video_id(
                    srv_config, await self.get_uploads(srv_config, handle)
                )
                if seen.get(raw_handle) == video_id:
                    continue
                if not is_initial_sync and await self.is_video_valid(
                    srv_config, video_id, channel_cfg, short_max
                ):
                    rendered = render_notification(
                        template,
                        video_id=video_id,
                        handle=handle,
                        label=channel_cfg.get("label") or handle,
                    )
                    # Shortens every link the template rendered — the video URL
                    # and any extra link the guild added to its template.
                    rendered = await shorten_text(
                        rendered, guild_id=server, tags=["youtube", handle]
                    )
                    # @everyone pings only when the template writes it, not
                    # through a value (a handle) it is filled with.
                    role_id = str(channel_cfg.get("mentionRoleId") or "").strip()
                    components = []
                    if role_id.isdigit():
                        rendered = f"<@&{role_id}> {rendered}"
                        components = [
                            ActionRow(alert_button(YOUTUBE_ALERT, role_id, "M'avertir des vidéos"))
                        ]
                    await channel.send(
                        rendered,
                        components=components,
                        allowed_mentions=everyone_if_written(template),
                    )
            except Exception as e:  # noqa: BLE001 — retried next tick, others carry on
                logger.warning("YouTube check failed for %s on server %s: %s", handle, server, e)
                continue
            # Recorded only once handled (posted or filtered out), so a failure
            # above is retried instead of silently swallowing the video.
            seen[raw_handle] = video_id
            changed = True

        if changed or is_initial_sync:
            youtube_data[server] = seen
            await YoutubeRepository(server).save_last_video_ids(seen)

    @staticmethod
    def _iter_channels(srv_config: dict):
        """Yield ``(handle, channel_cfg)`` pairs from the configured channel map."""
        for handle, cfg in (srv_config.get("youtubeChannelList") or {}).items():
            yield handle, (cfg if isinstance(cfg, dict) else {})

    async def get_uploads(self, settings: dict, user: str) -> str:
        """The channel's uploads playlist, asked once (with the first server's key)."""
        if user not in self.playlist_cache:
            self.playlist_cache[user] = await youtube_api_client.uploads_playlist(settings, user)
        return self.playlist_cache[user]

    async def get_video_id(self, settings: dict, uploads: str) -> str:
        snippet = await youtube_api_client.latest_upload(settings, uploads)
        return snippet["resourceId"]["videoId"]

    async def get_youtube_data(self):
        data = {}
        for server_id in YOUTUBE.guild_ids():
            ids = await YoutubeRepository(server_id).get_last_video_ids()
            if ids is not None:
                data[str(server_id)] = ids
        return data

    async def is_video_valid(
        self, settings: dict, video_id: str, channel_cfg: dict, short_max: int
    ) -> bool:
        """Whether the channel's Shorts / Lives / VOD toggles ask for this video."""
        data = await youtube_api_client.youtube_api(
            settings, "videos", part="snippet,contentDetails", id=video_id
        )
        kind = classify(data["items"][0], short_max)
        if wanted(kind, channel_cfg):
            return True
        logger.info("New video %s is a %s — skipped by the channel's filters", video_id, kind)
        return False
