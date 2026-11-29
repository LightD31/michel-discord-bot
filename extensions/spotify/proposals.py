"""/musique proposer: a song put to the vote before it joins the playlist."""

import re

import spotipy
from interactions import (
    ActionRow,
    AutocompleteContext,
    Buckets,
    Button,
    ButtonStyle,
    ComponentContext,
    OptionType,
    OrTrigger,
    SlashContext,
    Task,
    Timestamp,
    TimeTrigger,
    component_callback,
    cooldown,
    slash_command,
    slash_option,
)

from features.spotify.votes import (
    add_vote_deadline,
    add_vote_passes,
)
from src.core import clock, log_context
from src.core import logging as logutil
from src.core.logging import log_failure
from src.discord_ext.channels import fetch_guild_channel
from src.discord_ext.messages import (
    copy_embed,
    edit_message_if_changed,
    guild_id_of,
    message_of,
    send_error,
)
from src.discord_ext.scopes import guild_scopes
from src.integrations.spotify import spotifymongoformat

from ._base import SpotifyBase
from ._common import (
    SERVERS,
    SPOTIFY,
    TOO_FAST,
    EmbedType,
    ServerData,
    autocomplete_track_choices,
    embed_message_vote_add,
    embed_song,
    has_legacy_ids,
    vote_cooldown,
)

logger = logutil.init_logger(__name__)

# A proposal's buttons: ``spotify_add:<track>:<vote>``, answered by one callback.
PROPOSAL_VOTE_PREFIX = "spotify_add"
PROPOSAL_VOTE_RE = re.compile(rf"^{PROPOSAL_VOTE_PREFIX}:([A-Za-z0-9]+):(yes|no|annuler)$")


def is_legacy_proposal_id(custom_id: str) -> bool:
    """``addwithvote_<track>_<vote>``, the ids before P48."""
    return custom_id.startswith("addwithvote_")


def proposal_buttons(song_id: str) -> list[ActionRow]:
    """Oui, Non, Annuler."""
    look = {
        "yes": ("Oui", ButtonStyle.SUCCESS, "✅"),
        "no": ("Non", ButtonStyle.DANGER, "🗑️"),
        "annuler": ("Annuler", ButtonStyle.SECONDARY, "❌"),
    }
    return [
        ActionRow(
            *(
                Button(
                    label=label,
                    style=style,
                    emoji=emoji,
                    custom_id=f"{PROPOSAL_VOTE_PREFIX}:{song_id}:{vote}",
                )
                for vote, (label, style, emoji) in look.items()
            )
        )
    ]


class ProposalsMixin(SpotifyBase):
    """/musique proposer, its vote buttons, and the hourly close."""

    @slash_command(
        name="musique",
        description="La playlist du serveur",
        sub_cmd_name="proposer",
        sub_cmd_description="Pas sûr d'ajouter une chanson ? Mets-la au vote",
        scopes=guild_scopes(SPOTIFY.guild_ids()),
    )
    @slash_option(
        name="titre",
        description="Nom de la chanson",
        opt_type=OptionType.STRING,
        required=True,
        autocomplete=True,
        argument_name="song",
    )
    @cooldown(Buckets.USER, 1, 10)
    async def addwithvote(self, ctx: SlashContext, song):
        server = self.get_server(guild_id_of(ctx))
        if str(ctx.channel_id) == str(server.channel_id):
            # Spotify and MongoDB can take longer than Discord's 3 s.
            await ctx.defer()
            last_track_ids = await server.repo.playlist_track_ids()
            logger.info(
                "/musique proposer '%s' utilisé par %s(id:%s)",
                song,
                ctx.author.username,
                ctx.author_id,
            )
            try:
                track = await server.spotify.track(song, market="FR")
                song = spotifymongoformat(
                    track, ctx.author_id, spotify2discord=server.spotify2discord
                )
            except spotipy.exceptions.SpotifyException:
                await send_error(ctx, "Cette chanson n'existe pas.")
                logger.info("Commande /musique proposer utilisée avec une chanson inexistante")
                return
            data = await server.vote_manager.load_data()
            song_ids = list(data.keys())
            if song["_id"] not in last_track_ids and song["_id"] not in song_ids:
                logger.debug("song : %s", song)
                components = proposal_buttons(song["_id"])
                time_deadline = add_vote_deadline(clock.now())
                embed, file = await embed_song(
                    song=song,
                    track=track,
                    embedtype=EmbedType.VOTE_ADD,
                    time=time_deadline,
                    person=str(ctx.author.id),
                    icon=ctx.author.avatar.url,
                    guild_id=guild_id_of(ctx),
                )
                message = await ctx.send(
                    content=(
                        f"On **ajoute** cette chanson à la playlist ? "
                        f"(Demandé par <@{ctx.author_id}>)\n"
                        f"{track['external_urls']['spotify']}"
                    ),
                    embeds=embed,
                    files=[file] if file else None,
                    components=components,
                )
                await server.vote_manager.open_poll(
                    song["_id"],
                    {
                        "channel_id": ctx.channel.id,
                        "message_id": message.id,
                        "author_id": ctx.author.id,
                        "deadline": time_deadline.timestamp(),
                        "votes": {str(ctx.author.id): "yes"},
                    },
                )
                logger.info("%s ajouté au vote par %s", track["name"], ctx.author.display_name)
            else:
                await send_error(ctx, "Cette chanson est déjà dans la playlist.")
                logger.info("Commande /musique proposer utilisée avec une chanson déjà présente")
        else:
            await send_error(
                ctx, f"/musique proposer se lance dans <#{server.channel_id}>.", icon="🎵"
            )
            logger.info(
                "Commande /musique proposer utilisée dans un mauvais salon(%s)",
                ctx.channel.name,
            )

    @component_callback(PROPOSAL_VOTE_RE)
    async def on_proposal_vote(self, ctx: ComponentContext):
        """A click on a /musique proposer poll: yes, no, or take the vote back."""
        match = PROPOSAL_VOTE_RE.match(ctx.custom_id)
        if match is None:  # the regex routed it here
            return
        song_id, vote = match.groups()
        server = self.get_server(guild_id_of(ctx))
        user_id = str(ctx.author.id)
        if await vote_cooldown.is_on_cooldown(user_id):
            await send_error(ctx, TOO_FAST)
            return
        await vote_cooldown.record(user_id)
        # One update on this poll alone: a concurrent vote, on it or on another
        # poll, is kept, and a poll the sweep closed stays closed.
        poll = await server.vote_manager.save_vote(
            user_id, None if vote == "annuler" else vote, song_id
        )
        if poll is None:
            await send_error(
                ctx, "Ce vote est terminé : propose une autre chanson avec /musique proposer."
            )
            return
        yes, no, users = server.vote_manager.count_votes({song_id: poll}, song_id)
        message = message_of(ctx)
        embed = copy_embed(message.embeds[0])
        embed.fields[4].value = f"{yes + no} vote{'s' if yes + no > 1 else ''} ({', '.join(users)})"
        await edit_message_if_changed(message, embeds=[embed], logger=logger)
        if vote == "annuler":
            await ctx.send("Ton vote a bien été annulé ! 🗳️", ephemeral=True)
        else:
            await ctx.send(
                f"Ton vote pour **{vote}** cette musique a bien été pris en compte ! 🗳️",
                ephemeral=True,
            )
        logger.info("Vote %s sur la proposition %s", vote, song_id)

    async def upgrade_proposal_buttons(self, server: ServerData) -> int:
        """Give the open proposals the prefixed buttons, once (P48); how many were edited."""
        edited = 0
        for song_id, poll in (await server.vote_manager.load_data()).items():
            channel = await fetch_guild_channel(self.bot, server.guild_id, poll["channel_id"])
            if channel is None:
                continue
            message = await channel.fetch_message(poll["message_id"])
            if message is None or not has_legacy_ids(message, is_legacy_proposal_id):
                continue
            await edit_message_if_changed(
                message, components=proposal_buttons(song_id), logger=logger
            )
            edited += 1
        return edited

    @addwithvote.autocomplete("titre")
    async def autocomplete_from_spotify_addwithvote(self, ctx: AutocompleteContext):
        await ctx.send(choices=await autocomplete_track_choices(guild_id_of(ctx), ctx.input_text))

    async def endvote(self, song_id: str, server: ServerData) -> bool:
        """Close an add-with-vote poll once its deadline is reached.

        Returns whether the poll is over and can be deleted. ``False`` keeps it
        for the next hourly sweep (Spotify didn't answer).
        """
        data = await server.vote_manager.load_data()
        yes_votes, no_votes, users = server.vote_manager.count_votes(data, song_id)
        channel = await fetch_guild_channel(
            self.bot, server.guild_id, data[song_id]["channel_id"], raise_outages=True
        )
        if channel is None:  # gone, or no longer readable: kept, and retried next sweep
            raise LookupError(f"salon {data[song_id]['channel_id']} introuvable")
        message = await channel.fetch_message(data[song_id]["message_id"])
        if not message.components:
            # Posting the result removes the buttons, so this poll was closed before.
            logger.info("Vote pour %s déjà clos, suppression", song_id)
            return True
        try:
            track = await server.spotify.track(song_id, market="FR")
            song = spotifymongoformat(
                track, data[song_id]["author_id"], spotify2discord=server.spotify2discord
            )
        except spotipy.exceptions.SpotifyException as e:
            logger.error("Spotify API Error while using /musique proposer: %s", e)
            return False
        if add_vote_passes(yes_votes, no_votes):
            logger.debug("song : %s", song)
            if await server.repo.add_playlist_item(song):
                try:
                    await server.spotify.playlist_add_items(server.playlist_id, [song["_id"]])
                except Exception:
                    # Undo the mirror entry so the next sweep retries the whole add.
                    await server.repo.delete_playlist_item(song["_id"])
                    raise
                content = "La chanson a été ajoutée à la playlist."
            else:
                # Added through /musique ajouter or straight in Spotify while the vote was open.
                content = "La chanson était déjà dans la playlist."
            embed, file = await embed_song(
                song=song,
                track=track,
                embedtype=EmbedType.VOTE_WIN,
                time=Timestamp.utcnow(),
                person=data[song_id]["author_id"],
                guild_id=server.guild_id,
            )
            await edit_message_if_changed(
                message,
                content=content,
                embeds=[
                    embed,
                    await embed_message_vote_add(
                        yes_votes, no_votes, users, guild_id=server.guild_id
                    ),
                ],
                components=[],
                logger=logger,
            )
            logger.info(content)
        else:
            embed, file = await embed_song(
                song=song,
                track=track,
                embedtype=EmbedType.VOTE_LOSE,
                time=Timestamp.utcnow(),
                person=data[song_id]["author_id"],
                guild_id=server.guild_id,
            )
            await edit_message_if_changed(
                message,
                content="La chanson n'a pas été ajoutée à la playlist.",
                embeds=[
                    embed,
                    await embed_message_vote_add(
                        yes_votes, no_votes, users, guild_id=server.guild_id
                    ),
                ],
                components=[],
                logger=logger,
            )
            logger.info("La chanson n'a pas été ajoutée à la playlist.")
        return True

    @Task.create(OrTrigger(*[TimeTrigger(hour=hour) for hour in range(24)]))
    async def check_for_end(self):
        """Hourly sweep: close any add-with-vote poll whose deadline has passed."""
        for server in SERVERS.values():
            if not server.connected:
                continue  # no Spotify account connected here yet (P36)
            with log_context.scope(guild_id=server.guild_id):
                try:
                    data = await server.vote_manager.load_data()
                except Exception as e:
                    log_failure(
                        logger, "Error in check_for_end for server %s: %s", server.guild_id, e
                    )
                    continue
                # One try per poll, so a failing poll doesn't keep the others open.
                for song_id in data:
                    try:
                        if not await server.vote_manager.check_deadline(song_id):
                            continue
                        if await self.endvote(song_id, server):
                            await server.vote_manager.delete(song_id)
                    except Exception as e:
                        log_failure(
                            logger,
                            "Error in check_for_end for server %s, song %s: %s",
                            server.guild_id,
                            song_id,
                            e,
                        )
