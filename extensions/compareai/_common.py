"""Shared config schema, logger and settings accessors for the AI extension.

Settings are read from the reactive config store at call time (not snapshotted
at import), so a dashboard edit — a new model, an API key, a persona — applies
on the next question without reloading the extension.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from features.ai import AiComparisonRepository, AiGlobalSettings, GuildAiSettings
from features.ai.prompt import DEFAULT_PERSONA
from features.ai.settings import (
    DEFAULT_HISTORY_LIMIT,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MENTION_COOLDOWN,
    DEFAULT_VOTE_MINUTES,
)
from src.core import logging as logutil
from src.core.config import ModuleConfig, config_store
from src.core.default_urls import NANOGPT_API, OPENROUTER_API
from src.webui.schemas import (
    ModuleHelp,
    SchemaBase,
    enabled_field,
    register_module,
    register_section,
    secret_field,
    ui,
)

MODULE_KEY = "moduleIA"


@register_module(MODULE_KEY)
class IAConfig(SchemaBase):
    __label__ = "Intelligence Artificielle"
    __description__ = (
        "Réponses de Michel·le via OpenRouter ou NanoGPT : /ask (comparaison de modèles avec vote, "
        "ou réponse rapide), en option réponses quand on le mentionne, et /rattrapage dans les "
        "salons choisis."
    )
    __icon__ = "🤖"
    __category__ = "Outils"
    __help__ = ModuleHelp(
        "Pose une question à Michel·le : plusieurs modèles d'IA répondent, et le serveur vote pour la meilleure réponse.",
        ("/ask", "/ask-stats", "/rattrapage"),
        "En option, Michel·le répond aussi quand on le mentionne, et /rattrapage résume un salon "
        "depuis ton dernier message, là où les administrateurs l'ont activé.",
    )

    enabled: bool = enabled_field()
    openrouterApiKey: str | None = secret_field(
        "Clé API OpenRouter",
        description=(
            "La clé du serveur : ses questions sont payées sur son compte OpenRouter. "
            "Il faut au moins une clé, OpenRouter ou NanoGPT, pour que Michel·le réponde."
        ),
        # The URL is the bot's (global): no admin of this server can re-point it.
        sent_to=("OpenRouter.baseUrl",),
    )
    nanogptApiKey: str | None = secret_field(
        "Clé API NanoGPT",
        description="La clé NanoGPT du serveur (sk-nano-…), pour les modèles servis par NanoGPT.",
        sent_to=("NanoGPT.baseUrl",),
    )
    persona: str = ui(
        "Personnalité",
        "text",
        default=DEFAULT_PERSONA,
        description="Identité et ton de Michel·le. Les règles techniques (format de réponse, "
        "contexte du salon, date) sont ajoutées automatiquement. Vide : personnalité par défaut.",
    )
    serverContext: str | None = ui(
        "Contexte du serveur",
        "text",
        description="Ce que Michel·le doit savoir du serveur pour être dans le ton : qui est qui, "
        "surnoms, blagues récurrentes, vocabulaire maison. Reste bref (2000 caractères max) : "
        "ce texte est envoyé avec chaque question.",
    )
    compareByDefault: bool = ui(
        "Comparer par défaut",
        "boolean",
        default=True,
        description="Mode de /ask quand l'option « mode » n'est pas précisée : comparaison de "
        "plusieurs modèles avec vote (activé) ou réponse rapide d'un seul modèle.",
    )
    voteDurationMinutes: int = ui(
        "Durée du vote (min)",
        "number",
        ge=1,
        le=24 * 60,
        default=DEFAULT_VOTE_MINUTES,
        description="Après ce délai, les modèles sont dévoilés et le gagnant affiché.",
    )
    historyLimit: int = ui(
        "Messages de contexte",
        "number",
        ge=0,
        le=50,
        default=DEFAULT_HISTORY_LIMIT,
        description="Nombre de messages récents du salon envoyés comme contexte (0 à 50).",
    )
    maxResponseTokens: int = ui(
        "Longueur max des réponses (tokens)",
        "number",
        ge=50,
        le=4000,
        default=DEFAULT_MAX_TOKENS,
    )
    defaultModel: str | None = ui(
        "Modèle par défaut",
        "aimodel",
        description="Modèle du mode rapide et des mentions sur ce serveur. Vide : le modèle "
        "par défaut global.",
    )
    mentionReplies: bool = ui(
        "Répondre aux mentions",
        "boolean",
        default=False,
        description="Michel·le répond quand on le mentionne (@Michel·le) ou qu'on répond à l'une de "
        "ses réponses. Les messages concernés et le contexte récent du salon sont envoyés au "
        "fournisseur d'IA.",
    )
    mentionCooldownSeconds: int = ui(
        "Délai entre deux mentions (s)",
        "number",
        ge=0,
        le=3600,
        default=DEFAULT_MENTION_COOLDOWN,
        description="Par utilisateur. Une mention pendant le délai reçoit la réaction ⏳.",
    )
    catchupChannelIds: list[str] = ui(
        "Salons de /rattrapage",
        "channellist",
        description="Où /rattrapage peut résumer les messages depuis le dernier du membre (200 "
        "au plus). Ces messages sont envoyés au fournisseur d'IA ; chaque résumé compte une "
        "question dans le quota du membre. Vide : /rattrapage n'est disponible nulle part.",
    )
    catchupThreads: bool = ui(
        "/rattrapage dans les fils de ces salons",
        "boolean",
        default=False,
        description="Les fils et posts de forum d'un salon de la liste en profitent aussi. "
        "Leurs messages partent alors chez le fournisseur d'IA comme ceux du salon.",
    )


logger = logutil.init_logger(__name__)

# The scope letter of a vote button's custom id. Comparisons live in the
# guild's database, the only place /ask runs.
SCOPE_GUILD = "g"


def global_settings() -> AiGlobalSettings:
    return AiGlobalSettings.from_config(config_store.get().get("config", {}))


IA = ModuleConfig(MODULE_KEY)
# The names the mixins call (and the tests replace), read live from the store.
module_enabled = IA.enabled
enabled_guild_ids = IA.guild_ids


def guild_settings(guild_id: str | int | None) -> GuildAiSettings:
    """The guild's settings when the module is enabled there, else the defaults."""
    raw = IA.get(guild_id)
    return GuildAiSettings.from_config(raw) if raw else GuildAiSettings()


def repo_for(guild_id: str | int) -> AiComparisonRepository:
    """The comparisons of *guild_id* (its own database)."""
    return AiComparisonRepository(str(guild_id))


# ── The global sections of the AI (P49: moved from src/webui/schemas.py).


class AiModelEntry(BaseModel):
    """One entry of the ``models`` widget (``AI.models``), as the SPA writes it.

    ``api`` names one of ``src.integrations.llm.SUPPORTED_APIS``.
    """

    model_config = ConfigDict(extra="forbid")

    key: str | None = None
    api: Literal["openrouter", "nanogpt"] = "openrouter"
    model_id: str = Field(min_length=1)
    display_name: str | None = None


@register_section("AI")
class AISection(SchemaBase):
    __label__ = "Intelligence Artificielle"
    __icon__ = "🧠"

    models: list[AiModelEntry] = ui(
        "Modèles IA",
        "models",
        description="Modèles utilisés par /ask et les réponses aux mentions. Chaque modèle a une "
        "clé (identifiant stable des votes), l'API qui le sert (OpenRouter ou NanoGPT), son "
        "identifiant chez ce fournisseur et un nom d'affichage. « Parcourir les modèles » liste "
        "les catalogues des API configurées.",
    )
    modelsToCompare: int = ui(
        "Modèles à comparer",
        "number",
        ge=2,
        le=5,
        default=3,
        description="Nombre de modèles tirés au sort par question en mode comparaison (2 à 5).",
    )
    defaultModel: str | None = ui(
        "Modèle par défaut",
        "aimodel",
        description="Modèle du mode rapide et des réponses aux mentions (clé d'un modèle "
        "ci-dessus). Vide : le premier modèle utilisable.",
    )
    requestTimeoutSeconds: int = ui(
        "Délai max par requête (s)",
        "number",
        ge=5,
        le=300,
        default=30,
        description="Au-delà, le modèle est abandonné et les autres réponses sont affichées.",
    )
    appTitle: str = ui(
        "Nom de l'application",
        "string",
        default="Michel.le",
        description="Envoyé à OpenRouter (en-tête X-Title) pour identifier le bot.",
    )
    paused: bool = ui(
        "Suspendre l'IA",
        "boolean",
        default=False,
        description="Coupe-circuit : tant que c'est activé, /ask et les réponses aux mentions "
        "refusent toute question.",
    )
    dailyCallLimit: int = ui(
        "Plafond quotidien global (appels)",
        "number",
        ge=0,
        le=1_000_000,
        default=1000,
        description="Appels aux modèles par jour (UTC), tous utilisateurs et serveurs confondus. "
        "Une comparaison de 3 modèles compte pour 3. 0 : illimité.",
    )
    userDailyCallLimit: int = ui(
        "Plafond quotidien par utilisateur (appels)",
        "number",
        ge=0,
        le=1_000_000,
        default=60,
        description="Appels aux modèles par jour (UTC) pour une même personne. 0 : illimité.",
    )


@register_section("OpenRouter")
class OpenRouterSection(SchemaBase):
    __label__ = "OpenRouter"
    __icon__ = "🤖"

    baseUrl: str | None = ui(
        "URL de l'API",
        "url",
        default=OPENROUTER_API,
        description="Base de l'API compatible OpenAI (celle qui sert /chat/completions et "
        "/models). Vide = l'adresse officielle.",
    )
    appUrl: str | None = ui(
        "URL de l'application",
        "url",
        description="Optionnel : envoyée à OpenRouter (en-tête HTTP-Referer) pour attribuer "
        "l'usage au bot.",
    )


@register_section("NanoGPT")
class NanoGPTSection(SchemaBase):
    __label__ = "NanoGPT"
    __icon__ = "🔹"

    baseUrl: str | None = ui(
        "URL de l'API",
        "url",
        default=NANOGPT_API,
        description="Base de l'API compatible OpenAI de NanoGPT (celle qui sert "
        "/chat/completions et /models). Vide = l'adresse officielle.",
    )
