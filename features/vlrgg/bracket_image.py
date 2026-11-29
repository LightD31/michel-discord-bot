"""L'arbre d'une compétition en image : les tours en colonnes, reliés par des traits.

Le texte d'un message Discord ne trace ni cases ni traits : l'arbre est dessiné
avec Pillow, à la manière de VLR.gg et Liquipedia. Le tableau supérieur en
haut, l'inférieur en dessous, la grande finale à droite entre les deux. Une
poule GSL est un petit arbre du même genre : ouverture puis gagnants en haut,
élimination puis match décisif en bas.

L'API ne dit pas quel match mène à quel autre : quand un tour compte deux fois
moins de matchs que le précédent, les matchs 1 et 2 mènent au 1, 3 et 4 au 2…
(l'ordre où VLR.gg les liste) ; à nombre égal, chacun mène au suivant. Ailleurs,
pas de trait plutôt qu'un faux. Les perdants qui descendent dans le tableau
inférieur ne sont pas reliés non plus, comme sur Liquipedia.

Rendu à l'échelle 2 puis réduit, pour des traits et un texte nets. Le travail
est fait hors de la boucle (``asyncio.to_thread``) par l'appelant.
"""

import hashlib
from dataclasses import dataclass
from functools import cache
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from features.vlrgg.competition import BracketMatch, BracketRound, bracket_side, round_label
from features.vlrgg.matching import same_team_name
from src.core.images import SANS_FONT_PATH

# Au-delà, une colonne ne tient plus dans un écran : les premiers tours partent
# (une qualification ouverte commence à 64 matchs), puis on renonce à l'image.
MAX_MATCHES_PER_ROUND = 8

_SCALE = 2
_BG = (24, 25, 28)
_HEADER = (43, 45, 49)
_BOX = (32, 34, 37)
_DIVIDER = (52, 54, 58)
_SCORE_BG = (43, 45, 49)
_TEXT = (242, 243, 245)
_DIM = (140, 145, 155)
_WIN = (88, 196, 132)
_LINE = (120, 124, 130)
_OURS = (250, 200, 80)
_LIVE = (235, 70, 70)

_COL_W = 230
_GAP = 46
_ROW_H = 30
_MATCH_H = 2 * _ROW_H
_MATCH_GAP = 22
_HEAD_H = 30
_HEAD_SPACE = 14  # entre l'en-tête d'une colonne et son premier match
_BAND_GAP = 40  # entre le tableau supérieur et l'inférieur
_PAD = 20
_TITLE_H = 40
_SCORE_W = 32


@dataclass(frozen=True)
class BracketImage:
    """Une image d'arbre et l'empreinte de ce qu'elle montre."""

    png: bytes
    fingerprint: str


def fingerprint(rounds: list[BracketRound], team: str, title: str) -> str:
    """Change dès qu'un score, un statut ou une équipe de l'arbre change."""
    return hashlib.sha256(repr((title, team, rounds)).encode()).hexdigest()[:16]


def drawable(rounds: list[BracketRound]) -> list[BracketRound]:
    """Les tours à dessiner, ou ``[]`` quand l'arbre ne tient pas dans une image.

    Les premiers tours du tableau supérieur partent tant qu'un tour dépasse
    :data:`MAX_MATCHES_PER_ROUND` matchs ; il en reste au moins un.
    """
    kept = [r for r in rounds if r.matches]
    while True:
        upper = [r for r in kept if bracket_side(r.name) == 0]
        if len(upper) <= 1 or len(upper[0].matches) <= MAX_MATCHES_PER_ROUND:
            break
        kept.remove(upper[0])
    if any(len(r.matches) > MAX_MATCHES_PER_ROUND for r in kept):
        return []
    return kept


@cache
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(SANS_FONT_PATH, size * _SCALE)


def _centres(rounds: list[BracketRound]) -> list[list[float]]:
    """Le milieu (en y) de chaque match, tour par tour, à partir de 0."""
    out: list[list[float]] = []
    step = _MATCH_H + _MATCH_GAP
    for rnd in rounds:
        n = len(rnd.matches)
        prev = out[-1] if out else None
        if prev is None:
            ys = [i * step + _MATCH_H / 2 for i in range(n)]
        elif len(prev) == 2 * n:
            ys = [(prev[2 * i] + prev[2 * i + 1]) / 2 for i in range(n)]
        elif len(prev) == n:
            ys = list(prev)
        else:
            middle = (prev[0] + prev[-1]) / 2
            ys = [middle + (i - (n - 1) / 2) * step for i in range(n)]
        out.append(ys)
    lowest = min((y for ys in out for y in ys), default=_MATCH_H / 2)
    shift = _MATCH_H / 2 - lowest
    return [[y + shift for y in ys] for ys in out]


def _band_height(centres: list[list[float]]) -> float:
    return max((y for ys in centres for y in ys), default=0) + _MATCH_H / 2 if centres else 0


def _fit(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: float) -> str:
    """*text* raccourci d'un « … » s'il dépasse *width* (en pixels à l'échelle)."""
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


class _Canvas:
    def __init__(self, width: float, height: float, team: str) -> None:
        self.width, self.height = int(width), int(height)
        self.image = Image.new("RGB", (self.width * _SCALE, self.height * _SCALE), _BG)
        self.draw = ImageDraw.Draw(self.image)
        self.team = team

    @staticmethod
    def _s(*values: float) -> list[float]:
        return [v * _SCALE for v in values]

    @staticmethod
    def _at(x: float, y: float) -> tuple[float, float]:
        return (x * _SCALE, y * _SCALE)

    def title(self, text: str) -> None:
        font = _font(20)
        fitted = _fit(self.draw, text, font, (self.width - 2 * _PAD) * _SCALE)
        self.draw.text(self._at(_PAD, _PAD), fitted, font=font, fill=_TEXT)

    def header(self, x: float, y: float, name: str) -> None:
        self.draw.rounded_rectangle(
            self._s(x, y, x + _COL_W, y + _HEAD_H), radius=4 * _SCALE, fill=_HEADER
        )
        font = _font(13)
        label = _fit(self.draw, round_label(name), font, (_COL_W - 12) * _SCALE)
        self.draw.text(
            self._at(x + _COL_W / 2, y + _HEAD_H / 2), label, font=font, fill=_TEXT, anchor="mm"
        )

    def match(self, x: float, centre: float, match: BracketMatch) -> None:
        top = centre - _ROW_H
        self.draw.rounded_rectangle(
            self._s(x, top, x + _COL_W, top + _MATCH_H), radius=4 * _SCALE, fill=_BOX
        )
        self.draw.line(self._s(x, centre, x + _COL_W, centre), fill=_DIVIDER, width=_SCALE)
        self.draw.rectangle(
            self._s(x + _COL_W - _SCORE_W, top, x + _COL_W, top + _MATCH_H), fill=_SCORE_BG
        )
        name_font, score_font = _font(14), _font(14)
        name_width = (_COL_W - _SCORE_W - 18) * _SCALE
        if match.live:
            name_width -= 46 * _SCALE
            self.draw.text(
                self._at(x + _COL_W - _SCORE_W - 8, top + 6),
                "DIRECT",
                font=_font(10),
                fill=_LIVE,
                anchor="ra",
            )
        sides = ((match.team1, match.score1), (match.team2, match.score2))
        for i, (name, score) in enumerate(sides):
            row_top = top + _ROW_H * i
            mid = row_top + _ROW_H / 2
            won = match.winner == i
            lost = match.winner is not None and not won
            ours = bool(self.team) and same_team_name(self.team, name)
            if ours:
                self.draw.rectangle(
                    self._s(x, row_top + 2, x + 3, row_top + _ROW_H - 2), fill=_OURS
                )
            colour = _DIM if lost else _OURS if ours else _TEXT
            self.draw.text(
                self._at(x + 12, mid),
                _fit(self.draw, name, name_font, name_width),
                font=name_font,
                fill=colour,
                anchor="lm",
            )
            score_colour = _WIN if won else _LIVE if match.live else _DIM
            self.draw.text(
                self._at(x + _COL_W - _SCORE_W / 2, mid),
                score.strip() or "–",
                font=score_font,
                fill=score_colour,
                anchor="mm",
            )

    def elbow(self, x1: float, y1: float, x2: float, y2: float) -> None:
        """Un trait de (x1, y1) à (x2, y2), coudé au milieu de l'écart entre colonnes."""
        bend = x2 - _GAP / 2
        self.draw.line(
            self._s(x1, y1, bend, y1, bend, y2, x2, y2),
            fill=_LINE,
            width=2 * _SCALE,
            joint="curve",
        )

    def png(self) -> bytes:
        out = BytesIO()
        self.image.resize((self.width, self.height), Image.Resampling.LANCZOS).save(
            out, "PNG", optimize=True
        )
        return out.getvalue()


def _column_x(index: int) -> float:
    return _PAD + index * (_COL_W + _GAP)


def _band(
    canvas: _Canvas, rounds: list[BracketRound], centres: list[list[float]], top: float
) -> None:
    """Une rangée de tours (un tableau), ses en-têtes au-dessus de *top*."""
    for col, (rnd, ys) in enumerate(zip(rounds, centres, strict=True)):
        x = _column_x(col)
        canvas.header(x, top - _HEAD_H - _HEAD_SPACE, rnd.name)
        if col:
            prev = centres[col - 1]
            if len(prev) == 2 * len(ys):
                for i, y in enumerate(ys):
                    for source in (prev[2 * i], prev[2 * i + 1]):
                        canvas.elbow(x - _GAP, top + source, x, top + y)
            elif len(prev) == len(ys):
                for source, y in zip(prev, ys, strict=True):
                    canvas.elbow(x - _GAP, top + source, x, top + y)
        for match, y in zip(rnd.matches, ys, strict=True):
            canvas.match(x, top + y, match)


def render_bracket(rounds: list[BracketRound], team: str = "", title: str = "") -> bytes:
    """L'arbre de *rounds* en PNG, l'équipe *team* en jaune.

    *rounds* vient de :func:`drawable` : non vide, aucun tour trop long.
    """
    if not rounds:
        raise ValueError("Aucun tour à dessiner")
    upper = [r for r in rounds if bracket_side(r.name) == 0]
    lower = [r for r in rounds if bracket_side(r.name) == 1]
    finals = [r for r in rounds if bracket_side(r.name) == 2]
    if not upper or not lower:  # un seul tableau : les finales le prolongent
        upper, lower, finals = [*upper, *lower, *finals], [], []

    up_centres, low_centres = _centres(upper), _centres(lower)
    top = _PAD + (_TITLE_H if title else 0) + _HEAD_H + _HEAD_SPACE
    low_top = top + _band_height(up_centres) + _BAND_GAP + _HEAD_H + _HEAD_SPACE
    bottom = low_top + _band_height(low_centres) if lower else top + _band_height(up_centres)
    columns = max(len(upper), len(lower)) + len(finals)
    width = 2 * _PAD + columns * _COL_W + (columns - 1) * _GAP

    canvas = _Canvas(width, bottom + _PAD, team)
    if title:
        canvas.title(title)
    _band(canvas, upper, up_centres, top)
    if lower:
        _band(canvas, lower, low_centres, low_top)

    if finals:
        # Les deux tableaux mènent à la grande finale, à mi-hauteur entre leurs derniers matchs.
        ends = [
            (_column_x(len(upper)) - _GAP, top + up_centres[-1][0]),
            (_column_x(len(lower)) - _GAP, low_top + low_centres[-1][0]),
        ]
        centre = (ends[0][1] + ends[1][1]) / 2
        first = max(len(upper), len(lower))
        for i, rnd in enumerate(finals):
            x = _column_x(first + i)
            canvas.header(x, top - _HEAD_H - _HEAD_SPACE, rnd.name)
            sources = ends if i == 0 else [(x - _GAP, centre)]
            for sx, sy in sources:
                canvas.elbow(sx, sy, x, centre)
            ys = [
                centre + (j - (len(rnd.matches) - 1) / 2) * (_MATCH_H + _MATCH_GAP)
                for j in range(len(rnd.matches))
            ]
            for match, y in zip(rnd.matches, ys, strict=True):
                canvas.match(x, y, match)
    return canvas.png()


def bracket_image(
    rounds: list[BracketRound], team: str = "", title: str = ""
) -> BracketImage | None:
    """L'image de l'arbre, None quand il ne tient pas dans une image."""
    kept = drawable(rounds)
    if not kept:
        return None
    return BracketImage(render_bracket(kept, team, title), fingerprint(kept, team, title))


__all__ = [
    "MAX_MATCHES_PER_ROUND",
    "BracketImage",
    "bracket_image",
    "drawable",
    "fingerprint",
    "render_bracket",
]
