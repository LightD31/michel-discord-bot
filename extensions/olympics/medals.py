"""MedalsMixin — slash commands and embed display logic for the Olympics extension."""

from typing import TYPE_CHECKING, Any

from interactions import Embed, OptionType, SlashContext, Timestamp, slash_command, slash_option

from features.olympics import medals
from src.discord_ext.look import card, oops, sign
from src.discord_ext.scopes import guild_scopes

from ._common import (
    COUNTRY_CODE,
    MEDAL_EMOJIS,
    MEDAL_LABELS,
    MEDALS_PATH,
    OLYMPICS,
    _get_flag,
    logger,
)

FOOTER = "JO d'hiver Milan-Cortina 2026"


class MedalsMixin:
    """Mixin providing medal-table slash commands and embed builders."""

    if TYPE_CHECKING:  # TasksMixin's, after this mixin in the MRO

        async def _olympics_fetch(self, path: str, retries: int = 3) -> dict: ...

    # ─── Récupération de données ──────────────────────────────────────────────

    async def _fetch_medal_standings(self) -> list[dict[str, Any]]:
        """Le classement complet des médailles."""
        return medals.standings(await self._olympics_fetch(MEDALS_PATH))

    async def _fetch_france_medals(self) -> list[dict[str, Any]]:
        """Toutes les médailles de la France, avec leur discipline."""
        table = await self._fetch_medal_standings()
        return medals.country_medals(medals.country_standing(table, COUNTRY_CODE))

    _medal_key = staticmethod(medals.medal_key)
    _get_country_standing = staticmethod(medals.country_standing)

    # ─── Embeds ───────────────────────────────────────────────────────────────

    def _build_medal_alert_embed(
        self, medal: dict[str, Any], france_standing: dict[str, Any] | None, logo_url: str = ""
    ) -> Embed:
        """L'alerte d'une nouvelle médaille française."""
        medal_type = medal.get("medalType", "")
        emoji = MEDAL_EMOJIS.get(medal_type, "🏅")
        label = MEDAL_LABELS.get(medal_type, "Médaille")
        who = (
            "🇫🇷 **Équipe de France**"
            if medal.get("competitorType") == "T"
            else f"🇫🇷 **{medal.get('competitorDisplayName', 'France')}**"
        )
        lines = [
            who,
            f"📋 **{medal.get('disciplineName', '')}** — "
            f"{medal.get('eventDescription', 'Épreuve inconnue')}",
        ]
        if medal.get("date"):
            lines.append(f"📅 {medals.long_date(medal['date'])}")
        embed = card(
            "moduleOlympics",
            title=f"{emoji} Médaille de {label} pour la France ! {emoji}",
            description="\n".join(lines),
        )
        if france_standing:
            counts = medals.totals(france_standing)
            if counts["total"]:
                embed.add_field(
                    name="🇫🇷 Bilan France", value=medals.totals_text(counts), inline=False
                )
            rank = france_standing.get("rank")
            if rank:
                embed.add_field(
                    name="📊 Classement",
                    value=f"**{medals.rank_text(rank)}** au tableau des médailles",
                    inline=False,
                )
        sign(embed, "moduleOlympics", FOOTER)
        if logo_url:
            embed.set_thumbnail(url=logo_url)
        return embed

    def _build_standings_embed(self, standings: list[dict[str, Any]], top_n: int = 15) -> Embed:
        """Le tableau des médailles, les *top_n* premiers, et la France en dessous sinon."""
        embed = card("moduleOlympics", title="🏅 Tableau des médailles — Milan-Cortina 2026")
        embed.description = medals.standings_table(
            standings, top_n, highlight=COUNTRY_CODE, flag=_get_flag
        )
        if not any(c.get("organisation") == COUNTRY_CODE for c in standings[:top_n]):
            france = medals.country_standing(standings, COUNTRY_CODE)
            if france:
                embed.add_field(
                    name=f"🇫🇷 France (#{france.get('rank', '?')})",
                    value=medals.totals_text(medals.totals(france), bold_total=False),
                    inline=False,
                )
        sign(embed, "moduleOlympics", f"{FOOTER} · Mis à jour")
        embed.timestamp = Timestamp.now()
        return embed

    def _build_france_medals_embed(
        self, won: list[dict[str, Any]], france_standing: dict[str, Any] | None
    ) -> Embed:
        """Les médailles de la France, une par ligne, et son bilan."""
        return self._country_medals_embed(
            "🇫🇷 Médailles de la France — Milan-Cortina 2026",
            won,
            france_standing,
            who="France",
            team="Équipe de France",
            totals_always=False,
        )

    def _country_medals_embed(
        self,
        title: str,
        won: list[dict[str, Any]],
        standing: dict[str, Any] | None,
        *,
        who: str,
        team: str,
        totals_always: bool,
    ) -> Embed:
        embed = card("moduleOlympics", title=title)
        if not won and not totals_always:
            embed.description = "Aucune médaille pour le moment."
            return embed
        if not won:
            embed.description = "Aucune médaille pour le moment."
        for medal in medals.by_colour(won):
            name, value = medals.medal_line(medal, MEDAL_EMOJIS, who=who, team=team)
            embed.add_field(name=name, value=value, inline=False)
        counts = medals.totals(standing)
        if standing and (counts["total"] or totals_always):
            embed.add_field(
                name="📊 Bilan",
                value=f"{medals.totals_text(counts)} (#{standing.get('rank', '?')})",
                inline=False,
            )
        sign(embed, "moduleOlympics", FOOTER)
        embed.timestamp = Timestamp.now()
        return embed

    # ─── Commandes Slash ──────────────────────────────────────────────────────

    @slash_command(
        name="jo",
        description="Commandes des JO d'hiver Milan-Cortina 2026",
        sub_cmd_name="medailles",
        sub_cmd_description="Affiche le tableau des médailles",
        scopes=guild_scopes(OLYMPICS.guild_ids()),
    )
    @slash_option(
        name="top",
        description="Nombre de pays à afficher (défaut : 15)",
        opt_type=OptionType.INTEGER,
        required=False,
        min_value=5,
        max_value=30,
    )
    async def cmd_medailles(self, ctx: SlashContext, top: int = 15) -> None:
        """Affiche le tableau des médailles."""
        await ctx.defer()
        try:
            standings = await self._fetch_medal_standings()
            if not standings:
                await ctx.send(
                    oops("Impossible de récupérer le tableau des médailles."), ephemeral=True
                )
                return

            embed = self._build_standings_embed(standings, top_n=top)
            await ctx.send(embeds=[embed])
        except Exception as e:
            logger.exception(f"Erreur commande /jo medailles : {e}")
            await ctx.send(oops("Une erreur est survenue."), ephemeral=True)

    @slash_command(
        name="jo",
        description="Commandes des JO d'hiver Milan-Cortina 2026",
        sub_cmd_name="france",
        sub_cmd_description="Affiche les médailles de la France",
        scopes=guild_scopes(OLYMPICS.guild_ids()),
    )
    async def cmd_france(self, ctx: SlashContext) -> None:
        """Affiche le détail des médailles françaises."""
        await ctx.defer()
        try:
            medals = await self._fetch_france_medals()
            standings = await self._fetch_medal_standings()
            france_standing = self._get_country_standing(standings, COUNTRY_CODE)

            embed = self._build_france_medals_embed(medals, france_standing)
            await ctx.send(embeds=[embed])
        except Exception as e:
            logger.exception(f"Erreur commande /jo france : {e}")
            await ctx.send(oops("Une erreur est survenue."), ephemeral=True)

    @slash_command(
        name="jo",
        description="Commandes des JO d'hiver Milan-Cortina 2026",
        sub_cmd_name="pays",
        sub_cmd_description="Affiche les médailles d'un pays spécifique",
        scopes=guild_scopes(OLYMPICS.guild_ids()),
    )
    @slash_option(
        name="code",
        description="Code IOC du pays (ex: FRA, USA, NOR, ITA...)",
        opt_type=OptionType.STRING,
        required=True,
    )
    async def cmd_pays(self, ctx: SlashContext, code: str) -> None:
        """Affiche les médailles d'un pays donné."""
        await ctx.defer()
        code = code.upper().strip()
        try:
            country = medals.country_standing(await self._fetch_medal_standings(), code)
            if not country:
                await ctx.send(
                    oops(
                        f"Pays avec le code **{code}** non trouvé dans le tableau des médailles : "
                        "essaie un code du CIO, comme FRA, NOR ou ITA."
                    ),
                    ephemeral=True,
                )
                return
            name = country.get("description", code)
            embed = self._country_medals_embed(
                f"{_get_flag(code)} Médailles — {name} — Milan-Cortina 2026",
                medals.country_medals(country),
                country,
                who=name,
                team="Équipe",
                totals_always=True,
            )
            await ctx.send(embeds=[embed])
        except Exception as e:
            logger.exception(f"Erreur commande /jo pays : {e}")
            await ctx.send(oops("Une erreur est survenue."), ephemeral=True)

    @slash_command(
        name="jo",
        description="Commandes des JO d'hiver Milan-Cortina 2026",
        sub_cmd_name="recap",
        sub_cmd_description="Envoie un récapitulatif complet (classement + France)",
        scopes=guild_scopes(OLYMPICS.guild_ids()),
    )
    async def cmd_recap(self, ctx: SlashContext) -> None:
        """Envoie un récapitulatif complet : classement + médailles France."""
        await ctx.defer()
        try:
            standings = await self._fetch_medal_standings()
            medals = await self._fetch_france_medals()
            france_standing = self._get_country_standing(standings, COUNTRY_CODE)

            embed_standings = self._build_standings_embed(standings, top_n=10)
            embed_france = self._build_france_medals_embed(medals, france_standing)

            await ctx.send(embeds=[embed_standings, embed_france])
        except Exception as e:
            logger.exception(f"Erreur commande /jo recap : {e}")
            await ctx.send(oops("Une erreur est survenue."), ephemeral=True)
