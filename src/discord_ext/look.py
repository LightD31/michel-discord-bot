"""One look for everything Michel posts (P6): colours, the author line, the footer.

Every embed the bot builds comes from :func:`card`: the module's accent
colour (or a status colour for a success, a warning, an error), the module's
icon and name as the author line, and a ``Michel·le · <module>`` footer, which
:func:`sign` rewrites when a card adds its own words to it ("Page 2/3"). An
embed whose look a server's admins chose (the Embed manager, role menus) is
built by :func:`custom` instead and carries no branding.

The palette is softened: every colour keeps at least 3:1 against the embed
background of Discord's dark and light themes (``tests/test_look.py``), where
the old pure ``#00FF00`` / ``#FF0000`` glared on the dark one. Nothing outside
this file writes a colour, builds an ``Embed`` or sets a footer
(``tests/test_look.py`` scans the sources).

Replies to a member start with an icon that says what happened:
:func:`ok` (✅ done), :func:`oops` (❌ refused, or a more telling icon: 🔒 a
right, 📅 a date), :func:`ask` (❓ a question). The voice is in ``docs/VOIX.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from interactions import (
    Color,
    ContainerComponent,
    Embed,
    MediaGalleryComponent,
    SectionComponent,
    SeparatorComponent,
    TextDisplayComponent,
    ThumbnailComponent,
)

# Discord's embed backgrounds, dark and light themes.
DARK_EMBED_BACKGROUND = 0x2B2D31
LIGHT_EMBED_BACKGROUND = 0xF2F3F5


class Palette:
    """The hues, each tuned to a luminance both themes read (≥ 3:1)."""

    GREEN = 0x349051
    RED = 0xEC3D40
    BLUE = 0x2386C7
    BLURPLE = 0x6773F3
    AMBER = 0xB1720C
    ORANGE = 0xC46816
    TEAL = 0x149178
    CYAN = 0x008D9E
    PURPLE = 0xA469BD
    PINK = 0xEB3673
    GREY = 0x7B808A
    GOLD = 0x9A7D1E
    LIME = 0x618C33
    BROWN = 0xC56538
    SPOTIFY = 0x179443
    TWITCH = 0x9D59FF


Kind = Literal["info", "success", "warning", "error", "neutral"]
# A card's colour: the module's accent for information, else the status.
STATUS: dict[str, int] = {
    "success": Palette.GREEN,
    "warning": Palette.ORANGE,
    "error": Palette.RED,
    "neutral": Palette.GREY,
}


@dataclass(frozen=True)
class Look:
    icon: str
    label: str
    accent: int


MICHEL = "michel"
# Each module's look, keyed by its config module. Icon and label are the
# dashboard's (``tests/test_look.py`` keeps them in step with the schemas).
LOOKS: dict[str, Look] = {
    MICHEL: Look("🤖", "Michel·le", Palette.BLURPLE),
    "discord2name": Look("👤", "Discord → Prénoms", Palette.GREY),
    "moduleAchievements": Look("🏆", "Succès", Palette.AMBER),
    "moduleAgenda": Look("🗓️", "Agenda", Palette.TEAL),
    "moduleBirthday": Look("🎂", "Anniversaires", Palette.PINK),
    "moduleConfrerie": Look("📚", "Confrérie", Palette.BROWN),
    "moduleCustomCommands": Look("✨", "Commandes personnalisées", Palette.CYAN),
    "moduleEmbedManager": Look("📝", "Gestionnaire d'Embeds", Palette.BLUE),
    "moduleFeur": Look("🇫", "Feur", Palette.PURPLE),
    "moduleGazette": Look("📰", "La Gazette", Palette.BLUE),
    "moduleGiveaway": Look("🎁", "Giveaways", Palette.TEAL),
    "moduleIA": Look("🤖", "Intelligence Artificielle", Palette.BLURPLE),
    "moduleLldap": Look("🔐", "LLDAP", Palette.GREY),
    "moduleMDI": Look("🐉", "MDI Tracker (Raider.IO)", Palette.ORANGE),
    "moduleMinecraft": Look("⛏️", "Minecraft", Palette.LIME),
    "moduleModeration": Look("🛡️", "Modération", Palette.RED),
    "moduleOlympics": Look("🏅", "Jeux Olympiques", Palette.BLUE),
    "moduleReactionRoles": Look("🎭", "Rôles à boutons", Palette.PURPLE),
    "moduleRss": Look("📰", "Flux RSS", Palette.ORANGE),
    "moduleSatisfactory": Look("🏭", "Satisfactory", Palette.TEAL),
    "moduleSecretSanta": Look("🎁", "Secret Santa", Palette.RED),
    "moduleShlink": Look("🔗", "Liens courts", Palette.BLUE),
    "moduleSpeedons": Look("🏃", "Speedons", Palette.LIME),
    "moduleSpotify": Look("🎵", "Spotify", Palette.SPOTIFY),
    "moduleStarboard": Look("⭐", "Starboard", Palette.AMBER),
    "moduleStreamlabsCharity": Look("❤️", "Streamlabs Charity", Palette.PINK),
    "moduleSuggestions": Look("💡", "Boîte à suggestions", Palette.GOLD),
    "moduleTricount": Look("💰", "Tricount", Palette.GREEN),
    "moduleTwitch": Look("📺", "Twitch", Palette.TWITCH),
    "moduleUptime": Look("📡", "Uptime", Palette.TEAL),
    "moduleUtils": Look("🛠️", "Utilitaires", Palette.BLUE),
    "moduleVlrgg": Look("🎮", "Esport Tracker (VLR.gg)", Palette.RED),
    "moduleWelcome": Look("👋", "Bienvenue", Palette.GREEN),
    "moduleXp": Look("⭐", "Système d'XP", Palette.BLURPLE),
    "moduleYoutube": Look("▶️", "YouTube", Palette.RED),
    "moduleZevent": Look("🎉", "Zevent", Palette.LIME),
    "moduleZunivers": Look("🎲", "Zunivers", Palette.PURPLE),
}


def look_of(module: str) -> Look:
    """*module*'s look; an unknown key gets Michel's (it raises in the tests, not live)."""
    return LOOKS.get(module) or LOOKS[MICHEL]


def colour(module: str, kind: Kind = "info") -> int:
    """The colour of a *kind* card of *module*: its accent, or the status colour."""
    return STATUS.get(kind, look_of(module).accent)


def footer_text(module: str, extra: str | None = None) -> str:
    """``Michel·le · Système d'XP``, then *extra* (``… · Page 2/3``)."""
    label = look_of(module).label
    base = "Michel·le" if label == "Michel·le" else f"Michel·le · {label}"
    return f"{base} · {extra}" if extra else base


def card(
    module: str,
    kind: Kind = "info",
    *,
    footer: str | None = None,
    footer_icon: str | None = None,
    author: bool = True,
    accent: int | None = None,
    **fields: Any,
) -> Embed:
    """An embed in Michel's look for *module* (a ``module…`` config key, or ``"michel"``).

    *fields* are the ``Embed`` ones (``title``, ``description``, ``url``,
    ``timestamp``, ``fields``…). *footer* adds words after ``Michel·le · <module>``.
    The author line is the module's icon and name; pass ``author=False`` where
    the embed names someone instead (it may also call ``set_author`` after).
    *accent* is a colour a server's admins chose for this card (an RSS feed's),
    in place of the module's.
    """
    embed = Embed(color=accent if accent is not None else colour(module, kind), **fields)
    if author:
        found = look_of(module)
        embed.set_author(name=f"{found.icon} {found.label}")
    sign(embed, module, footer, icon_url=footer_icon)
    return embed


def sign(
    embed: Embed, module: str, extra: str | None = None, *, icon_url: str | None = None
) -> Embed:
    """Set *embed*'s footer to ``Michel·le · <module>``, then *extra*; returns the embed."""
    embed.set_footer(text=footer_text(module, extra), icon_url=icon_url)
    return embed


def recolour(embed: Embed, module: str, kind: Kind) -> Embed:
    """Give *embed* the colour of a *kind* card of *module* (a giveaway once drawn)."""
    embed.color = colour(module, kind)
    return embed


# Components V2 (P22): Discord's limits for a message's text displays.
V2_TEXT_LIMIT = 4000
V2_MAX_TEXTS = 30  # a message holds 40 components at most, the frame included


def v2_texts(blocks: list[str], limit: int = V2_TEXT_LIMIT) -> list[str]:
    """*blocks* packed into as few texts as fit, a blank line between two blocks."""
    texts: list[str] = []
    for block in blocks:
        block = block[:limit]
        if texts and len(texts[-1]) + 2 + len(block) <= limit:
            texts[-1] += "\n\n" + block
        else:
            texts.append(block)
    return texts[:V2_MAX_TEXTS]


def card_v2(
    module: str,
    kind: Kind = "info",
    *,
    title: str,
    blocks: list[str],
    footer: str | None = None,
) -> ContainerComponent:
    """A Components V2 card in Michel's look: the module's accent stripe, its name,
    the *title*, the *blocks* (packed into as few texts as Discord allows), and
    ``Michel·le · <module>`` at the bottom. Sent with ``MessageFlags.IS_COMPONENTS_V2``,
    without ``content`` nor ``embeds``.
    """
    found = look_of(module)
    parts: list[Any] = [TextDisplayComponent(f"-# {found.icon} {found.label}\n## {title}")]
    body = v2_texts([b for b in blocks if b])
    if body:
        parts.append(SeparatorComponent(divider=True))
        parts.extend(TextDisplayComponent(text) for text in body)
    parts.append(SeparatorComponent(divider=False))
    parts.append(TextDisplayComponent(f"-# {footer_text(module, footer)}"))
    return ContainerComponent(*parts, accent_color=colour(module, kind))


V2_MAX_COMPONENTS = 40  # Discord's limit for a whole message, nested ones included


def _count(component: Any) -> int:
    """*component* and everything nested in it, as Discord counts them."""
    inner = list(getattr(component, "components", None) or [])
    accessory = getattr(component, "accessory", None)
    return 1 + sum(_count(c) for c in inner) + (1 if accessory is not None else 0)


def _blank(text: str | None) -> bool:
    """Empty, or only spaces and zero-width characters (a ``SPACER_FIELD``)."""
    return not (text or "").replace("​", "").strip()


def _field_block(name: str | None, value: str | None) -> str:
    """A field as a text: its name in bold above its value, the blank half left out.

    A name that already carries its own bold (« **Mandatory** **2**-1 Barça »)
    is kept as written: wrapping it again would pair the wrong ``**``.
    """
    name, value = (name or "").strip(), (value or "").strip()
    if _blank(name):
        return "" if _blank(value) else value
    heading = name if "**" in name else f"**{name}**"
    return heading if _blank(value) else f"{heading}\n{value}"


def _embed_card(embed: Embed, *, compact: bool) -> ContainerComponent:
    head = []
    if embed.author and embed.author.name:
        head.append(f"-# {embed.author.name}")
    if embed.title:
        head.append(f"## [{embed.title}]({embed.url})" if embed.url else f"## {embed.title}")
    blocks = [embed.description or ""] + [_field_block(f.name, f.value) for f in embed.fields or []]
    blocks = [b for b in blocks if b and b.strip()]
    footer = embed.footer.text if embed.footer and embed.footer.text else ""
    parts: list[Any] = []
    if compact:  # one text for the whole embed: Discord's 40 components were short
        text = "\n".join(head)
        body = v2_texts([text, *blocks, f"-# {footer}" if footer else ""], V2_TEXT_LIMIT)
        parts.extend(TextDisplayComponent(t) for t in body[:1] if t)
    else:
        top = TextDisplayComponent("\n".join(head) or "\u200b")
        thumbnail = embed.thumbnail.url if embed.thumbnail and embed.thumbnail.url else None
        if thumbnail:
            parts.append(
                SectionComponent(components=[top], accessory=ThumbnailComponent(thumbnail))
            )
        elif head:
            parts.append(top)
        if blocks:
            parts.append(SeparatorComponent(divider=True))
            parts.extend(TextDisplayComponent(t) for t in v2_texts(blocks))
        if embed.image and embed.image.url:
            parts.append(MediaGalleryComponent(items=[embed.image.url]))
        if footer:
            parts.append(SeparatorComponent(divider=False))
            parts.append(TextDisplayComponent(f"-# {footer}"))
    accent = embed.color if isinstance(embed.color, Color | int | str) else None
    return ContainerComponent(*parts, accent_color=accent)


def embeds_to_v2(embeds: list[Embed], extra: int = 0) -> list[ContainerComponent]:
    """Cards built with ``card()`` as Components V2 containers, one per embed (P26).

    The title (a link when it has one), the author line, the thumbnail beside
    the title, the description and each field as a text, the image, the footer
    (the timestamp is left out: a refresher would differ every time). When the
    whole would pass Discord's 40 components (*extra*: those sent beside, a row
    of buttons), each embed becomes one text instead.
    """
    cards = [_embed_card(e, compact=False) for e in embeds]
    if sum(_count(c) for c in cards) + extra > V2_MAX_COMPONENTS:
        cards = [_embed_card(e, compact=True) for e in embeds]
    return cards


# A zero-width field, to leave a cell empty in a three-column embed.
SPACER_FIELD: dict[str, Any] = {"name": "\u200b", "value": "\u200b", "inline": True}


def custom(**fields: Any) -> Embed:
    """An embed whose look a server's admins chose (Embed manager, role menus): no branding."""
    return Embed(**fields)


def ok(text: str) -> str:
    """``✅ text``: something was done."""
    return f"✅ {text}"


def oops(text: str, icon: str = "❌") -> str:
    """``❌ text``: a refusal, with a more telling *icon* where one exists (🔒, 📅, ⏱️)."""
    return f"{icon} {text}"


def ask(text: str) -> str:
    """``❓ text``: a question the member answers with the buttons below."""
    return f"❓ {text}"


__all__ = [
    "DARK_EMBED_BACKGROUND",
    "LIGHT_EMBED_BACKGROUND",
    "LOOKS",
    "MICHEL",
    "SPACER_FIELD",
    "STATUS",
    "Kind",
    "Look",
    "Palette",
    "ask",
    "V2_MAX_TEXTS",
    "V2_TEXT_LIMIT",
    "card",
    "card_v2",
    "colour",
    "embeds_to_v2",
    "custom",
    "footer_text",
    "look_of",
    "ok",
    "oops",
    "recolour",
    "sign",
    "v2_texts",
]
