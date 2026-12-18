"""Playlist-centric slash commands, autocompletes, and periodic sync tasks."""

import os
import random
from datetime import datetime
from typing import Any

import spotipy
from interactions import (
    AutocompleteContext,
    Buckets,
    Embed,
    IntervalTrigger,
    MessageFlags,
    OptionType,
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
from features.spotify import plan_duplicate_removal
from features.spotify.votes import tally_daily_votes
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.logging import log_failure
from src.core.text import milliseconds_to_string
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.look import card
from src.discord_ext.messages import (
    edit_message_if_changed,
    fetch_or_create_persistent_message,
    guild_id_of,
    send_error,
)
from src.discord_ext.scopes import guild_scopes
from src.integrations.spotify import spotifymongoformat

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
    recap_buttons,
    recap_card,
)

logger = logutil.init_logger(__name__)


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

        try:
            track = await server.spotify.track(song, market="FR")
            song_data = spotifymongoformat(
                track, ctx.author_id, spotify2discord=server.spotify2discord
            )
        except spotipy.exceptions.SpotifyException:
            await send_error(ctx, "Cette chanson n'existe pas.")
            logger.info("Commande /musique ajouter utilisée avec une chanson inexistante")
            return

        existing_ids = await server.repo.playlist_track_ids()
        if song_data["_id"] not in existing_ids:
            await server.repo.add_playlist_item(song_data)
            await server.spotify.playlist_add_items(server.playlist_id, [song_data["_id"]])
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
                embeds=embed,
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
        """Reconcile MongoDB with the live Spotify playlist, sending adds/removes."""
        for server in SERVERS.values():
            if not server.connected:
                continue  # no Spotify account connected here yet (P36)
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
        logger.debug("check_playlist_changes lancé pour le serveur %s", server.guild_id)
        await self.ensure_state(server)

        channel = await fetch_guild_channel(self.bot, server.guild_id, server.channel_id)
        if channel is None:
            logger.warning("Spotify: le salon du serveur %s est introuvable", server.guild_id)
            return
        logger.debug(
            "old_snap : %s, duration : %s, length : %s",
            server.snapshot.get("snapshot"),
            server.snapshot.get("duration"),
            server.snapshot.get("length"),
        )
        try:
            new_snap = (await server.spotify.playlist(server.playlist_id, fields="snapshot_id"))[
                "snapshot_id"
            ]
        except SPOTIFY_ERRORS as e:
            logger.error("Spotify API Error : %s", e)
            return

        if new_snap != server.snapshot.get("snapshot"):
            try:
                results = await server.spotify.playlist_tracks(
                    playlist_id=server.playlist_id, limit=100, offset=0
                )
            except SPOTIFY_ERRORS as e:
                logger.error("Spotify API Error : %s", e)
                return
            tracks = results["items"]
            while results["next"]:
                results = await server.spotify.next(results)
                tracks.extend(results["items"])

            # Spotify keeps a second copy of a track added both from the app and
            # through /musique ajouter; the mirror is keyed by id and would never see it.
            # ``new_snap`` deliberately stays the pre-cleanup snapshot, so the
            # next run re-fetches and catches anything added meanwhile.
            tracks = await self._remove_duplicate_tracks(server, tracks)

            length = len(tracks)
            duration = 0
            last_track_ids = await server.repo.playlist_track_ids()
            current_track_ids = {track["track"]["id"] for track in tracks}
            added_track_ids = list(set(current_track_ids) - set(last_track_ids))
            removed_track_ids = list(set(last_track_ids) - set(current_track_ids))
            logger.debug("added_track_ids : %s", added_track_ids)
            logger.debug("removed_track_ids : %s", removed_track_ids)

            skip_notifications = not last_track_ids
            if skip_notifications:
                logger.warning(
                    "Initial playlist sync for server %s: %d tracks – skipping notifications",
                    server.guild_id,
                    len(added_track_ids),
                )

            for track in tracks:
                song = spotifymongoformat(track, spotify2discord=server.spotify2discord)
                duration += track["track"]["duration_ms"]
                if track["track"]["id"] in added_track_ids:
                    song = spotifymongoformat(track, spotify2discord=server.spotify2discord)
                    await server.repo.add_playlist_item(song)
                    if not skip_notifications:
                        track = await server.spotify.track(track["track"]["id"], market="FR")
                        dt = timestamp_converter(
                            datetime.fromisoformat(song["added_at"]).astimezone(clock.LOCAL_TZ)
                        )
                        embed, file = await embed_song(
                            song=song,
                            track=track,
                            embedtype=EmbedType.ADD,
                            time=dt,
                            person=server.discord2name.get(song["added_by"], song["added_by"]),
                            guild_id=server.guild_id,
                        )
                        await channel.send(
                            content=(
                                f"{random.choice(startList)} <@{song['added_by']}>, "
                                f"{random.choice(finishList)}\n"
                                f"{track['external_urls']['spotify']}"
                            ),
                            embeds=embed,
                            files=[file] if file else None,
                        )
                        logger.info(
                            "%s ajouté par %s",
                            track["name"],
                            server.discord2name.get(song["added_by"], song["added_by"]),
                        )
            if removed_track_ids:
                logger.info(
                    "%s chanson(s) ont été supprimée(s) depuis la dernière vérification",
                    len(removed_track_ids),
                )
                for track_id in removed_track_ids:
                    song = await server.repo.pop_playlist_item(track_id)
                    if song is not None and not skip_notifications:
                        track = await server.spotify.track(track_id, market="FR")
                        embed, file = await embed_song(
                            song=song,
                            track=track,
                            embedtype=EmbedType.DELETE,
                            time=Timestamp.utcnow(),
                            guild_id=server.guild_id,
                        )
                        await channel.send(
                            track["external_urls"]["spotify"],
                            embeds=embed,
                            files=[file] if file else None,
                        )

            server.snapshot["snapshot"] = new_snap
            server.snapshot["length"] = length
            server.snapshot["duration"] = duration
            await self.save_snapshot(server)
            logger.debug("Snapshot mis à jour")

        if server.recap_channel_id:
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

    async def _remove_duplicate_tracks(self, server: ServerData, tracks: list[dict]) -> list[dict]:
        """Collapse duplicate tracks in the Spotify playlist to their first copy.

        Returns *tracks* without the removed copies.
        """
        plan = plan_duplicate_removal([track["track"]["id"] for track in tracks])
        if not plan:
            return tracks
        for track_id, position in plan:
            await server.spotify.playlist_remove_all_occurrences_of_items(
                server.playlist_id, [track_id]
            )
            await server.spotify.playlist_add_items(
                server.playlist_id, [track_id], position=position
            )
            logger.info("Doublon %s retiré de la playlist du serveur %s", track_id, server.guild_id)
        seen: set[str | None] = set()
        unique = []
        for track in tracks:
            track_id = track["track"]["id"]
            if track_id is None or track_id not in seen:
                seen.add(track_id)
                unique.append(track)
        return unique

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
        track = await server.spotify.track(song_id, market="FR")
        if song:
            embed, file = await embed_song(
                song=song,
                track=track,
                embedtype=EmbedType.INFOS,
                time=song["added_at"],
                person=song["added_by"],
                guild_id=server.guild_id,
            )
        else:
            song = spotifymongoformat(
                track, votes.get("added_by", "Inconnu"), spotify2discord=server.spotify2discord
            )
            embed, file = await embed_song(
                song=song,
                track=track,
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
        if not song and not votes:
            await send_error(ctx, "Cette chanson n'existe pas.")

    @songinfo.autocomplete("titre")
    async def autocomplete_from_db(self, ctx: AutocompleteContext):
        """Match name/artist against the local MongoDB playlist + vote archives."""
        server = self.get_server(guild_id_of(ctx))
        choices: list[dict[str, Any]]
        if not ctx.input_text:
            choices = [{"name": "Tape le nom d'une chanson", "value": "error"}]
        else:
            words = ctx.input_text.split()
            regex_pattern = "|".join(words)

            query = {
                "$or": [
                    {"name": {"$regex": regex_pattern, "$options": "i"}},
                    {"artists": {"$regex": regex_pattern, "$options": "i"}},
                ]
            }
            playlist_items = await server.repo.find_playlist_items(query)
            votes = await server.repo.find_vote_docs(query)

            results = {**playlist_items, **votes}
            if not results:
                choices = [{"name": "Aucun résultat", "value": "error"}]
            else:
                choices = [
                    {
                        "name": (
                            f"{', '.join(result['artists'])} - {result['name']}"
                            if result.get("artists")
                            else f"{result['name']}"
                        )[:100],
                        "value": result["_id"],
                    }
                    for _songresult_id, result in results.items()
                ]
                logger.debug("choices : %s", choices)
        await ctx.send(choices=choices[0:25])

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

        results = await server.spotify.playlist_tracks(
            playlist_id=server.playlist_id, limit=100, offset=0
        )
        tracks = results["items"]

        while results["next"]:
            results = await server.spotify.next(results)
            tracks.extend(results["items"])

        tracks.reverse()

        new_tracks = []
        artists: set[str] = set()
        for i, track in enumerate(tracks, 1):
            track_artists = {artist["name"] for artist in track["track"]["artists"]}

            if not artists.intersection(track_artists):
                new_tracks.append(track["track"]["id"])
                artists.update(track_artists)

            if len(new_tracks) >= 100:
                logger.info(
                    "Playlist 'Les découvertes' créée à partir de %s titres",
                    i,
                )
                break

        await server.spotify.playlist_replace_items(server.new_playlist_id, new_tracks)
