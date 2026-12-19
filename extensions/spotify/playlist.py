"""Playlist-centric slash commands, autocompletes, and periodic sync tasks."""

import random
import re
from datetime import datetime
from typing import Any

from interactions import (
    AutocompleteContext,
    Buckets,
    IntervalTrigger,
    MessageFlags,
    OptionType,
    Permissions,
    SlashContext,
    Task,
    Timestamp,
    TimestampStyles,
    TimeTrigger,
    cooldown,
    slash_command,
    slash_option,
)
from interactions.client.utils import timestamp_converter

from features.links import shorten_keyed
from features.messages import finishList, startList
from features.spotify.mirror import MirrorTrack, PresentItem, sync_mirror
from features.spotify.mirror_targets import SpotifyTarget
from features.spotify.songs import SERVICE_NAMES, added_time, credit, in_order, targets_on
from features.spotify.songs import SPOTIFY as ON_SPOTIFY
from features.spotify.votes import tally_daily_votes
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.logging import log_failure
from src.core.text import milliseconds_to_string
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.look import card
from src.discord_ext.mentions import NO_PINGS
from src.discord_ext.messages import (
    edit_message_if_changed,
    fetch_or_create_persistent_message,
    guild_id_of,
    member_of,
    send_error,
)
from src.discord_ext.scopes import guild_scopes
from src.integrations.spotify import SPOTIFY_UNAVAILABLE, cover_url, spotifymongoformat

from ._base import SpotifyBase
from ._common import (
    SERVERS,
    SPOTIFY,
    SPOTIFY_ERRORS,
    EmbedType,
    ServerData,
    autocomplete_track_choices,
    embed_message_vote,
    embed_song,
    find_song,
    in_playlist,
    recap_buttons,
    recap_card,
    song_url,
    track_of,
)

logger = logutil.init_logger(__name__)

# Songs named in the message that says they were put back.
MAX_NAMED = 5


class PlaylistMixin(SpotifyBase):
    """Slash commands + periodic tasks for playlist adds, info, and sync."""

    @slash_command(
        name="musique",
        description="La playlist du serveur",
        sub_cmd_name="ajouter",
        sub_cmd_description="Ajoute une chanson à la playlist",
        scopes=guild_scopes(SPOTIFY.guild_ids()),
    )
    @slash_option(
        name="titre",
        description="Nom de la chanson à ajouter",
        opt_type=OptionType.STRING,
        required=True,
        autocomplete=True,
        argument_name="song",
    )
    @cooldown(Buckets.USER, 1, 10)
    async def addsong(self, ctx: SlashContext, song):
        server = self.get_server(guild_id_of(ctx))
        if str(ctx.channel_id) != str(server.channel_id):
            await send_error(
                ctx, f"/musique ajouter se lance dans <#{server.channel_id}>.", icon="🎵"
            )
            logger.info(
                "Commande /musique ajouter utilisée dans un mauvais salon(%s)", ctx.channel.name
            )
            return

        logger.info(
            "/musique ajouter '%s' utilisé par %s(id:%s)",
            song,
            ctx.author.username,
            ctx.author_id,
        )
        # Spotify, MongoDB and the cover image can take longer than Discord's 3 s.
        await ctx.defer()

        found = await find_song(server, song, str(ctx.author_id))
        if found is None:
            await send_error(ctx, "Cette chanson n'existe pas.")
            logger.info("Commande /musique ajouter utilisée avec une chanson inexistante")
            return
        song_data, track = found

        # The copies follow: Spotify within a minute, the others at their next run.
        known = in_playlist(song_data, await server.repo.find_playlist_items({}))
        if known is None and await server.repo.add_playlist_item(song_data):
            embed, file = await embed_song(
                song=song_data,
                track=track,
                embedtype=EmbedType.ADD,
                time=Timestamp.utcnow(),
                person=ctx.author.username,
                icon=ctx.author.avatar.url,
                guild_id=guild_id_of(ctx),
            )
            await ctx.send(
                content=(
                    f"{random.choice(startList)} {ctx.author.mention}, {random.choice(finishList)}"
                ),
                embeds=[embed],
                files=[file] if file else None,
            )
            logger.info("%s ajouté par %s", track["name"], ctx.author.display_name)
        else:
            await send_error(ctx, "Cette chanson a déjà été ajoutée à la playlist.")
            logger.info("Commande /musique ajouter utilisée avec une chanson déjà présente")

    @addsong.autocomplete("titre")
    async def autocomplete_from_spotify(self, ctx: AutocompleteContext):
        await ctx.send(choices=await autocomplete_track_choices(guild_id_of(ctx), ctx.input_text))

    @Task.create(IntervalTrigger(minutes=1, seconds=0))
    async def check_playlist_changes(self):
        """Keep the Spotify playlist in line with the server's, and the recap with both."""
        for server in SERVERS.values():
            with log_context.scope(guild_id=server.guild_id):
                try:
                    await self._check_playlist_changes_for_server(server)
                except Exception as e:
                    log_failure(
                        logger,
                        "Error in check_playlist_changes for server %s: %s",
                        server.guild_id,
                        e,
                    )

    async def _check_playlist_changes_for_server(self, server: ServerData) -> None:
        await self.ensure_state(server)
        channel = await fetch_guild_channel(self.bot, server.guild_id, server.channel_id)
        if channel is None:
            logger.warning("Spotify: le salon du serveur %s est introuvable", server.guild_id)
            return
        if server.connected and server.playlist_id:
            try:
                async with server.sync_lock:
                    await self._sync_spotify(server, channel)
            except SPOTIFY_UNAVAILABLE as e:
                # The playlist and the votes go on: Spotify catches up later.
                logger.error("Spotify API Error : %s", e)
                await server.repo.record_mirror_error(ON_SPOTIFY, str(e), clock.now())

        length, duration = await server.repo.playlist_totals()
        if (length, duration) != (server.snapshot.get("length"), server.snapshot.get("duration")):
            server.snapshot.update(length=length, duration=duration)
            await self.save_snapshot(server)
        if server.recap_channel_id and (length or server.connected):
            await self._refresh_recap(server)

    async def _sync_spotify(self, server: ServerData, channel: Any) -> None:
        """One run of the Spotify copy; what someone added there joins the playlist."""
        playlist = await server.repo.find_playlist_items({})
        report = await sync_mirror(
            server.repo,
            SpotifyTarget(server.spotify),
            [MirrorTrack.from_playlist_item(song) for song in in_order(playlist.values())],
            now=clock.now(),
            playlist_id=server.playlist_id,
        )
        if report.skipped:
            if report.skipped != "à jour":
                logger.warning("Copie Spotify : %s", report.skipped)
            return
        if report.added or report.removed:
            logger.info("Copie Spotify : %s ajouté(s), %s retiré(s)", report.added, report.removed)
        await self._keep_covers(server, playlist, report.present)
        if not playlist and report.new:
            logger.warning(
                "Initial playlist sync for server %s: %d tracks – skipping notifications",
                server.guild_id,
                len(report.new),
            )
        for item in report.new:
            song = spotifymongoformat(item.data, spotify2discord=server.spotify2discord)
            known = in_playlist(song, playlist)
            if known is not None:
                # Here already from YouTube or Deezer: this is where Spotify has it.
                await self._adopt(server, ON_SPOTIFY, known, item.target_id)
            elif await server.repo.add_playlist_item(song) and playlist:
                await self._announce_added(server, channel, song)
        if report.put_back:
            await self._tell_put_back(channel, [playlist[song_id] for song_id in report.put_back])

    async def _keep_covers(
        self, server: ServerData, playlist: dict[str, dict], present: list[PresentItem]
    ) -> None:
        """Covers of songs stored before they were kept, from the listing just read."""
        covers = {
            item.target_id: cover
            for item in present
            if item.data
            and "image" not in playlist.get(item.target_id, {"image": ""})
            and (cover := cover_url(item.data["track"]))
        }
        if covers:
            await server.repo.set_playlist_images(covers)

    async def _adopt(
        self, server: ServerData, service: str, song: dict[str, Any], target_id: str
    ) -> None:
        """*target_id*, added by someone on *service*, is *song*, already in the playlist.

        It becomes the song's match there when it had none; else it is a second
        version of it, left where it is.
        """
        matches = await server.repo.mirror_matches(service)
        if targets_on(service, [song["_id"]], matches)[song["_id"]]:
            await server.repo.ignore_mirror_items(service, [target_id])
        else:
            track = MirrorTrack.from_playlist_item(song)
            await server.repo.save_mirror_match(service, track, target_id, None)

    async def _announce_added(self, server: ServerData, channel: Any, song: dict[str, Any]) -> None:
        """Tell the channel about a song someone added on a service."""
        track = await track_of(server, song)
        added_by = str(song["added_by"])
        by = credit(added_by)
        name = by if added_by in SERVICE_NAMES else added_by
        embed, file = await embed_song(
            song=song,
            track=track,
            embedtype=EmbedType.ADD,
            time=added_time(song),
            person=server.discord2name.get(added_by, name),
            guild_id=server.guild_id,
        )
        await channel.send(
            content=(
                f"{random.choice(startList)} {by}, {random.choice(finishList)}\n{song_url(song)}"
            ),
            embeds=[embed],
            files=[file] if file else None,
        )
        logger.info("%s ajouté par %s", track["name"], added_by)

    async def _tell_put_back(self, channel: Any, songs: list[dict[str, Any]]) -> None:
        """Someone deleted songs in Spotify: say they are back, and how to remove one."""
        shown = ", ".join(f"**{song.get('name')}**" for song in songs[:MAX_NAMED])
        more = len(songs) - MAX_NAMED
        if more > 0:
            shown += f" et {more} autre{'s' if more > 1 else ''}"
        await channel.send(
            f"🔁 Supprimé sur Spotify, remis dans la playlist : {shown}.\n"
            "Pour retirer une chanson, passe par `/musique retirer`.",
            allowed_mentions=NO_PINGS,
        )

    async def _refresh_recap(self, server: ServerData) -> None:
        links = server.links
        listen = [("Spotify", links.playlist)] if links.playlist else []
        listen += await self.mirror_links(server)
        dashboard = ""
        if links.dashboard:
            dashboard = await shorten_keyed(
                f"spotify-dashboard-{server.guild_id}",
                links.dashboard,
                guild_id=server.guild_id,
                title="Dashboard playlist",
                tags=["spotify"],
            )
        recap = recap_card(
            server.snapshot.get("length", 0),
            milliseconds_to_string(server.snapshot.get("duration", 0)),
            listen,
            dashboard,
        )
        try:
            # Resolved again when the recap channel changes in the dashboard.
            recap_message = await fetch_or_create_persistent_message(
                self.bot,
                guild_id=server.guild_id,
                slot="spotify:recap",
                channel_id=server.recap_channel_id,
                label="Récap playlist Spotify",
                initial_content="🎵 Le récap de la playlist arrive…",
                pin=server.recap_pin,
                logger=logger,
            )
            if recap_message is not None:
                await edit_message_if_changed(
                    recap_message,
                    components=[recap, *recap_buttons(listen, dashboard)],
                    flags=MessageFlags.IS_COMPONENTS_V2,
                    logger=logger,
                )
        except Exception as e:
            log_failure(logger, "Error while trying to edit recap message: %s", e)

    @slash_command(
        name="musique",
        description="La playlist du serveur",
        sub_cmd_name="retirer",
        sub_cmd_description="Retire de la playlist une chanson que tu as ajoutée",
        scopes=guild_scopes(SPOTIFY.guild_ids()),
    )
    @slash_option(
        name="titre",
        description="Nom de la chanson à retirer",
        opt_type=OptionType.STRING,
        required=True,
        autocomplete=True,
        argument_name="song_id",
    )
    @cooldown(Buckets.USER, 1, 10)
    async def removesong(self, ctx: SlashContext, song_id):
        """Take a song out of the playlist, and so off every service."""
        server = self.get_server(guild_id_of(ctx))
        if str(ctx.channel_id) != str(server.channel_id):
            await send_error(
                ctx, f"/musique retirer se lance dans <#{server.channel_id}>.", icon="🎵"
            )
            return
        song = await server.repo.get_playlist_item(song_id)
        if song is None:
            await send_error(
                ctx, "Cette chanson n'est pas dans la playlist : choisis-la dans la liste proposée."
            )
            return
        mine = str(song.get("added_by")) == str(ctx.author_id)
        if not mine and not member_of(ctx).has_permission(Permissions.MANAGE_MESSAGES):
            await send_error(
                ctx,
                "Tu peux retirer les chansons que tu as ajoutées. Pour celle-ci, demande à "
                "la modération, ou attends qu'elle passe au vote quotidien.",
            )
            return
        await self.ensure_state(server)
        if server.vote_infos.get("track_id") == song_id:
            await send_error(
                ctx, "Cette chanson est au vote en ce moment : vote, et attends le résultat."
            )
            return
        await ctx.defer()
        if await server.repo.remove_playlist_item(song_id, clock.now()) is None:
            await send_error(ctx, "Cette chanson vient déjà d'être retirée : rien d'autre à faire.")
            return
        embed, file = await embed_song(
            song=song,
            track=await track_of(server, song),
            embedtype=EmbedType.DELETE,
            time=Timestamp.utcnow(),
            guild_id=server.guild_id,
        )
        await ctx.send(
            f"{ctx.author.mention} a retiré une chanson de la playlist.",
            embeds=[embed],
            files=[file] if file else None,
        )
        logger.info("%s retiré par %s", song.get("name"), ctx.author_id)

    @removesong.autocomplete("titre")
    async def autocomplete_removable(self, ctx: AutocompleteContext):
        server = self.get_server(guild_id_of(ctx))
        await ctx.send(choices=await self._stored_choices(server, ctx.input_text, votes=False))

    @slash_command(
        name="musique",
        description="La playlist du serveur",
        sub_cmd_name="info",
        sub_cmd_description="Affiche les informations d'une chanson",
        scopes=guild_scopes(SPOTIFY.guild_ids()),
    )
    @slash_option(
        name="titre",
        description="Nom de la chanson",
        opt_type=OptionType.STRING,
        required=True,
        autocomplete=True,
        argument_name="song_id",
    )
    @cooldown(Buckets.USER, 1, 10)
    async def songinfo(self, ctx: SlashContext, song_id):
        """Show combined MongoDB + Spotify info (and any vote history) for a song."""
        server = self.get_server(guild_id_of(ctx))
        # Spotify, MongoDB and the cover image can take longer than Discord's 3 s.
        await ctx.defer()
        embed = None
        song = await server.repo.get_playlist_item(song_id)
        # A song neither in the playlist nor ever voted on has no votes document.
        votes = await server.repo.get_votes_doc(song_id) or {}
        if not song and not votes:
            await send_error(ctx, "Cette chanson n'existe pas.")
            return
        if song:
            embed, file = await embed_song(
                song=song,
                track=await track_of(server, song),
                embedtype=EmbedType.INFOS,
                time=added_time(song),
                person=song["added_by"],
                guild_id=server.guild_id,
            )
        else:
            # It left the playlist: its vote keeps "Artistes - Titre".
            song = {"_id": song_id, "name": votes.get("name")}
            embed, file = await embed_song(
                song=song,
                track=await track_of(server, song),
                embedtype=EmbedType.INFOS,
                time=Timestamp.utcnow(),
                person=votes.get("added_by", "Inconnu"),
                guild_id=server.guild_id,
            )
        if votes:
            if votes.get("votes"):
                tally = tally_daily_votes(votes.get("votes", {}), server.discord2name)
                date = votes.get("date")
                if date:
                    date = timestamp_converter(
                        datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=clock.LOCAL_TZ)
                    ).format(TimestampStyles.LongDate)
                embeds = [
                    embed,
                    await embed_message_vote(
                        keep=tally.conserver,
                        remove=tally.supprimer,
                        menfou=tally.menfou,
                        users=tally.voters,
                        kind="info",
                        guild_id=server.guild_id,
                        description=(
                            f"Vote effectué le {date}\n"
                            f"La chanson a été **{votes.get('state', '')}**"
                        ),
                    ),
                ]
            else:
                embeds = [
                    embed,
                    card(
                        "moduleSpotify",
                        title="Vote",
                        description=(
                            f"La chanson est passée au vote et a été "
                            f"**{votes.get('state', '')}**\nPas de détails sur le vote."
                        ),
                        author=False,
                    ),
                ]
        else:
            embeds = [embed]
        await ctx.send(embeds=embeds, files=[file] if file else None)

    @songinfo.autocomplete("titre")
    async def autocomplete_from_db(self, ctx: AutocompleteContext):
        """Match name/artist against the playlist and the vote archives."""
        server = self.get_server(guild_id_of(ctx))
        await ctx.send(choices=await self._stored_choices(server, ctx.input_text, votes=True))

    async def _stored_choices(
        self, server: ServerData, typed: str | None, *, votes: bool
    ) -> list[dict[str, Any]]:
        """Songs of the playlist (and, with *votes*, once voted on) matching *typed*."""
        if not typed:
            return [{"name": "Tape le nom d'une chanson", "value": "error"}]
        pattern = "|".join(re.escape(word) for word in typed.split())
        query = {
            "$or": [
                {"name": {"$regex": pattern, "$options": "i"}},
                {"artists": {"$regex": pattern, "$options": "i"}},
            ]
        }
        results = await server.repo.find_playlist_items(query)
        if votes:
            results |= await server.repo.find_vote_docs(query)
        if not results:
            return [{"name": "Aucun résultat", "value": "error"}]
        return [
            {
                "name": (
                    f"{', '.join(result['artists'])} - {result['name']}"
                    if result.get("artists")
                    else f"{result['name']}"
                )[:100],
                "value": result["_id"],
            }
            for result in results.values()
        ][:25]

    @Task.create(TimeTrigger(hour=4, minute=30, utc=False))
    async def new_titles_playlist(self):
        """Rebuild the ‘découvertes’ playlist: 100 most-recent distinct-artist tracks."""
        for server in SERVERS.values():
            if not server.connected:
                continue  # no Spotify account connected here yet (P36)
            with log_context.scope(guild_id=server.guild_id):
                try:
                    await self._new_titles_playlist_for_server(server)
                except Exception as e:
                    log_failure(
                        logger,
                        "Error in new_titles_playlist for server %s: %s",
                        server.guild_id,
                        e,
                    )

    async def _new_titles_playlist_for_server(self, server: ServerData):
        logger.debug("new_titles_playlist lancé pour le serveur %s", server.guild_id)
        if not server.playlist_id or not server.new_playlist_id:
            # Both playlists are optional settings: no découvertes without them.
            logger.debug("Pas de playlist découvertes configurée sur %s", server.guild_id)
            return

        songs = in_order((await server.repo.find_playlist_items({})).values())
        matches = await server.repo.mirror_matches(ON_SPOTIFY)
        targets = targets_on(ON_SPOTIFY, [song["_id"] for song in songs], matches)
        new_tracks: list[str] = []
        artists: set[str] = set()
        for song in reversed(songs):
            target = targets[song["_id"]]
            song_artists = set(song.get("artists") or ())
            if target and not artists & song_artists:
                new_tracks.append(target)
                artists |= song_artists
            if len(new_tracks) >= 100:
                break
        if not new_tracks:
            return
        await server.spotify.playlist_replace_items(server.new_playlist_id, new_tracks)
        logger.info("Playlist découvertes : %s titres", len(new_tracks))
