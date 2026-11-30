"""One guild's Tricount repository in memory, for the commands' and the routes' tests (P50).

Groups, expenses and recurrences are dicts by id; a test seeds what it needs.
Every write is filtered as :class:`features.tricount.TricountRepository`
filters it: on the group, on ``active``, on the due date it was listed with.
"""

from __future__ import annotations

from typing import Any


class MemoryTricount:
    def __init__(self, *groups: dict[str, Any]) -> None:
        self.groups: dict[Any, dict[str, Any]] = {}
        for group in groups:
            self.groups[group["_id"]] = {"active": True, **group}
        self.expenses: dict[Any, dict[str, Any]] = {}
        self.recurring: dict[Any, dict[str, Any]] = {}
        self.stopped_for: list[int] = []  # members whose recurrences a departure stopped

    @property
    def group(self) -> dict[str, Any]:
        """The only group, for the tests that seed one."""
        (only,) = self.groups.values()
        return only

    def _active(self, group: dict[str, Any] | None) -> dict[str, Any] | None:
        return group if group and group.get("active", True) else None

    # --- Groups --------------------------------------------------------

    async def find_active_group(self, name: str) -> dict | None:
        return next(
            (g for g in self.groups.values() if g["name"] == name and self._active(g)), None
        )

    async def find_active_group_by_id(self, group_id: Any) -> dict | None:
        return self._active(self.groups.get(group_id))

    async def find_active_group_by_str(self, group_id: str) -> dict | None:
        return self._active(self.groups.get(group_id))

    async def remove_group_member(self, group_id: Any, user_id: int) -> None:
        self.groups[group_id]["members"].remove(user_id)

    # --- Expenses ------------------------------------------------------

    def _in_group(self, group_id: Any) -> list[dict[str, Any]]:
        return [e for e in self.expenses.values() if e.get("group_id") == group_id]

    async def add_expense(self, data: dict[str, Any]) -> None:
        eid = f"new{len(self.expenses) + 1}"
        self.expenses[eid] = {"_id": eid, **data}

    async def list_group_expenses(self, group_id: Any) -> list[dict]:
        return self._in_group(group_id)

    async def list_recent_expenses(self, group_id: Any, limit: int) -> list[dict]:
        return self._in_group(group_id)[:limit]

    async def count_group_expenses(self, group_id: Any) -> int:
        return len(self._in_group(group_id))

    async def find_expense_in_group(self, expense_id: Any, group_id: Any) -> dict | None:
        found = self.expenses.get(expense_id)
        return found if found and found.get("group_id") == group_id else None

    async def update_expense_fields(self, expense_id: Any, fields: dict, group_id: Any = None):
        found = self.expenses.get(expense_id)
        if found is None or (group_id is not None and found.get("group_id") != group_id):
            return False
        found.update(fields)
        return True

    async def delete_expense(self, expense_id: Any, group_id: Any) -> bool:
        if await self.find_expense_in_group(expense_id, group_id) is None:
            return False
        del self.expenses[expense_id]
        return True

    # --- Recurring expenses --------------------------------------------

    async def add_recurring(self, data: dict[str, Any]) -> str:
        rid = f"r{len(self.recurring) + 1}"
        self.recurring[rid] = {**data, "_id": rid}
        return rid

    async def list_active_recurring(self, user_id: int, group_name: str | None = None) -> list:
        return [
            d
            for d in self.recurring.values()
            if d["active"]
            and d["added_by"] == user_id
            and (group_name is None or d.get("group_name") == group_name)
        ]

    async def list_group_recurring(self, group_id: Any) -> list[dict]:
        return [r for r in self.recurring.values() if r.get("group_id") == group_id and r["active"]]

    async def list_due_recurring(self, now: Any) -> list[dict]:
        return [d for d in self.recurring.values() if d["active"] and d["next_run"] <= now]

    async def claim_recurring(self, doc: dict[str, Any], next_run: Any) -> bool:
        stored = self.recurring[doc["_id"]]
        if stored["next_run"] != doc["next_run"]:
            return False
        stored["next_run"] = next_run
        return True

    async def find_active_recurring(self, recurring_id: Any) -> dict | None:
        found = self.recurring.get(str(recurring_id))
        return found if found and found["active"] else None

    async def stop_recurring(self, recurring_id: Any) -> bool:
        found = self.recurring.get(recurring_id)
        if not found or not found["active"]:
            return False
        found["active"] = False
        return True

    async def stop_member_recurring(self, group_id: Any, user_id: int) -> int:
        self.stopped_for.append(user_id)
        stopped = 0
        for doc in self.recurring.values():
            if (
                doc.get("group_id") == group_id
                and doc["active"]
                and user_id in (doc.get("payer"), doc.get("added_by"))
            ):
                doc["active"] = False
                stopped += 1
        return stopped

    async def deactivate_recurring(self, recurring_id: Any) -> None:
        self.recurring[recurring_id]["active"] = False


__all__ = ["MemoryTricount"]
