"""Tricount's rules, shared by the commands and « Mon espace » (P47).

What an expense may be (:data:`MAX_AMOUNT`, the categories offered), and who
may change what in a group.

A *manager* is the group's creator or a server manager (MANAGE_GUILD): they may
fix anyone's entries, so an expense or a recurrence isn't stuck once its author
leaves. The caller works out ``manager`` (the command from the interaction,
the dashboard from the member's live permissions).
"""

from __future__ import annotations

from src.core.config import ModuleConfig

# Default expense categories offered by /tricount depense and « Mon espace ».
# Free-form input is also accepted so guilds can use their own taxonomy.
DEFAULT_CATEGORIES = [
    "Alimentation",
    "Logement",
    "Transport",
    "Loisirs",
    "Restaurant",
    "Cadeaux",
    "Voyages",
    "Autre",
]
DEFAULT_CATEGORY = "Autre"
# Ceiling on one expense, reimbursement or recurrence: past it, a typo (or a
# prank) would swamp a group's balances.
MAX_AMOUNT = 100_000


def guild_categories(guild_id: str | int) -> list[str]:
    """Per-guild category list, falling back to defaults when the override is empty."""
    custom = ModuleConfig("moduleTricount").get(guild_id).get("tricountCategories") or []
    return list(custom) if custom else list(DEFAULT_CATEGORIES)


def is_group_creator(user_id: int, group: dict) -> bool:
    return user_id == group.get("creator")


def may_change_expense(user_id: int, group: dict, expense: dict, *, manager: bool) -> bool:
    """Its author or payer, while still in the group; a manager in any case."""
    if manager:
        return True
    return user_id in group["members"] and user_id in (expense["added_by"], expense["payer"])


def may_stop_recurring(user_id: int, recurring: dict, *, manager: bool) -> bool:
    """Its author; a manager in any case."""
    return manager or user_id == recurring["added_by"]


__all__ = [
    "DEFAULT_CATEGORIES",
    "DEFAULT_CATEGORY",
    "MAX_AMOUNT",
    "guild_categories",
    "is_group_creator",
    "may_change_expense",
    "may_stop_recurring",
]
