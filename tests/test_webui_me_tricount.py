"""« Mon espace », P47: a Tricount group's expenses, with the commands' rules.

One test per refusal: not in the group, not the expense's author or payer, a
payer or a sharer from outside the group, an id from another group. The group's
creator and a server manager may change anyone's, as the commands allow.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webui_fakes import FakeWebUI, member_session

import src.webui.routes.me_tricount as routes
from src.core.permissions import MANAGE_GUILD

GUILD = "1"
ME, OTHER, CREATOR, OUTSIDER = 42, 43, 44, 50
GROUP = "g1"
BASE = f"/api/me/servers/{GUILD}/tricount/{GROUP}"
NOW = datetime(2026, 11, 29, 12, tzinfo=UTC)


class MemoryTricount:
    def __init__(self):
        self.groups = {
            GROUP: {
                "_id": GROUP,
                "name": "Coloc",
                "members": [ME, OTHER, CREATOR],
                "creator": CREATOR,
            },
            "g2": {"_id": "g2", "name": "Autre", "members": [ME], "creator": ME},
        }
        self.expenses = {
            "mine": self._expense("mine", payer=OTHER, added_by=ME, amount=12.5),
            "paid": self._expense("paid", payer=ME, added_by=OTHER, amount=8),
            "theirs": self._expense("theirs", payer=OTHER, added_by=OTHER, amount=30),
            "elsewhere": self._expense("elsewhere", group="g2", payer=ME, added_by=ME, amount=1),
        }
        self.recurring = {
            "r-mine": {"_id": "r-mine", "group_id": GROUP, "added_by": ME, "payer": ME},
            "r-theirs": {"_id": "r-theirs", "group_id": GROUP, "added_by": OTHER, "payer": OTHER},
            "r-g2": {"_id": "r-g2", "group_id": "g2", "added_by": ME, "payer": ME},
        }
        for doc in self.recurring.values():
            doc.update(active=True, amount=50, description=doc["_id"], frequency="monthly")
            doc["next_run"] = NOW + timedelta(days=3)

    @staticmethod
    def _expense(eid, *, payer, added_by, amount, group=GROUP):
        return {
            "_id": eid,
            "group_id": group,
            "payer": payer,
            "added_by": added_by,
            "amount": amount,
            "description": eid,
            "category": "Autre",
            "participants": [ME, OTHER, CREATOR],
            "date": NOW,
        }

    async def find_active_group_by_str(self, group_id):
        return self.groups.get(group_id)

    async def list_recent_expenses(self, group_id, limit):
        return [e for e in self.expenses.values() if e["group_id"] == group_id][:limit]

    async def count_group_expenses(self, group_id):
        return sum(1 for e in self.expenses.values() if e["group_id"] == group_id)

    async def list_group_recurring(self, group_id):
        return [r for r in self.recurring.values() if r["group_id"] == group_id and r["active"]]

    async def add_expense(self, data):
        self.expenses[f"new{len(self.expenses)}"] = {"_id": f"new{len(self.expenses)}", **data}

    async def find_expense_in_group(self, expense_id, group_id):
        e = self.expenses.get(expense_id)
        return e if e and e["group_id"] == group_id else None

    async def update_expense_fields(self, expense_id, fields, group_id=None):
        e = await self.find_expense_in_group(expense_id, group_id)
        if e is None:
            return False
        e.update(fields)
        return True

    async def delete_expense(self, expense_id, group_id):
        if await self.find_expense_in_group(expense_id, group_id) is None:
            return False
        del self.expenses[expense_id]
        return True

    async def find_active_recurring(self, recurring_id):
        r = self.recurring.get(recurring_id)
        return r if r and r["active"] else None

    async def stop_recurring(self, recurring_id):
        r = self.recurring[recurring_id]
        was, r["active"] = r["active"], False
        return was


@pytest.fixture
def repo(store_config, monkeypatch):
    store_config({"servers": {GUILD: {"moduleTricount": {"enabled": True}}}})
    memory = MemoryTricount()
    monkeypatch.setattr(routes, "TricountRepository", lambda gid: memory)
    return memory


def client(user=ME, permissions=0) -> TestClient:
    ctx = FakeWebUI(
        session=member_session(str(user), [{"id": GUILD}]),
        member_of=(GUILD,),
        permissions=permissions,
    )
    app = FastAPI()
    app.include_router(routes.create_router(ctx))
    return TestClient(app)


def test_the_groups_expenses_with_mine_marked(repo):
    data = client().get(f"{BASE}/expenses").json()
    assert {e["id"]: e["mine"] for e in data["expenses"]} == {
        "mine": True,  # I added it
        "paid": True,  # I paid it
        "theirs": False,
    }
    assert data["expenses"][0]["cents"] == 1250 and data["total"] == 3
    assert {r["id"]: r["mine"] for r in data["recurring"]} == {"r-mine": True, "r-theirs": False}
    assert data["self"] == str(ME) and data["members"] == [str(ME), str(OTHER), str(CREATOR)]
    assert data["currency"] == "€" and "Alimentation" in data["categories"]


def test_not_in_the_group_reads_and_changes_nothing(repo):
    http = client(OUTSIDER)
    for method, path in (
        ("GET", "/expenses"),
        ("POST", "/expenses"),
        ("PUT", "/expenses/theirs"),
        ("DELETE", "/expenses/theirs"),
        ("POST", "/recurring/r-theirs/stop"),
    ):
        body = {"cents": 100, "description": "x", "payer": str(OUTSIDER)}
        response = http.request(method, f"{BASE}{path}", json=body if method != "GET" else None)
        assert response.status_code == 403, (method, path)
        assert "rejoins-le" in response.json()["detail"]
    assert len(repo.expenses) == 4 and repo.recurring["r-theirs"]["active"]


def test_an_expense_added_shared_by_the_members_ticked(repo):
    http = client()
    added = http.post(
        f"{BASE}/expenses",
        json={
            "cents": 4590,
            "description": " Courses ",
            "category": "Alimentation",
            "payer": str(OTHER),
            "participants": [str(ME), str(OTHER), str(ME)],
        },
    )
    assert added.status_code == 200
    new = next(e for e in repo.expenses.values() if e["_id"].startswith("new"))
    assert (new["amount"], new["description"], new["category"]) == (45.9, "Courses", "Alimentation")
    assert (new["payer"], new["added_by"], new["participants"]) == (OTHER, ME, [ME, OTHER])
    # Nobody ticked: all of them, as /tricount depense.
    http.post(f"{BASE}/expenses", json={"cents": 100, "description": "Pain", "payer": str(ME)})
    assert repo.expenses["new5"]["participants"] == [ME, OTHER, CREATOR]


def test_a_payer_or_a_sharer_from_outside_is_refused(repo):
    http = client()
    outside = http.post(
        f"{BASE}/expenses", json={"cents": 100, "description": "x", "payer": str(OUTSIDER)}
    )
    assert outside.status_code == 422 and "payeur" in outside.json()["detail"]
    shared = http.post(
        f"{BASE}/expenses",
        json={"cents": 100, "description": "x", "payer": str(ME), "participants": [str(OUTSIDER)]},
    )
    assert shared.status_code == 422 and len(repo.expenses) == 4


def test_i_change_and_delete_mine_not_theirs(repo):
    http = client()
    assert http.put(f"{BASE}/expenses/mine", json={"cents": 999}).status_code == 200
    assert repo.expenses["mine"]["amount"] == 9.99
    refused = http.put(f"{BASE}/expenses/theirs", json={"description": "à moi"})
    assert refused.status_code == 403 and "ajoutées ou payées" in refused.json()["detail"]
    assert http.delete(f"{BASE}/expenses/theirs").status_code == 403
    assert http.delete(f"{BASE}/expenses/paid").status_code == 200
    assert set(repo.expenses) == {"mine", "theirs", "elsewhere"}
    assert http.put(f"{BASE}/expenses/mine", json={}).status_code == 422  # nothing to change


def test_an_id_from_another_group_is_not_found(repo):
    http = client()
    assert http.put(f"{BASE}/expenses/elsewhere", json={"cents": 5}).status_code == 404
    assert http.delete(f"{BASE}/expenses/elsewhere").status_code == 404
    assert http.post(f"{BASE}/recurring/r-g2/stop").status_code == 404
    assert repo.expenses["elsewhere"]["amount"] == 1 and repo.recurring["r-g2"]["active"]


def test_the_creator_and_a_server_manager_may_fix_anyones(repo):
    assert client(CREATOR).put(f"{BASE}/expenses/theirs", json={"cents": 100}).status_code == 200
    manager = client(OUTSIDER, permissions=MANAGE_GUILD)
    assert manager.get(f"{BASE}/expenses").json()["expenses"][2]["mine"] is True
    assert manager.delete(f"{BASE}/expenses/theirs").status_code == 200
    assert manager.post(f"{BASE}/recurring/r-theirs/stop").status_code == 200
    # Adding still takes a member: an expense is shared by those in the group.
    adding = manager.post(
        f"{BASE}/expenses", json={"cents": 100, "description": "x", "payer": str(ME)}
    )
    assert adding.status_code == 403


def test_i_stop_my_recurrence_not_theirs(repo):
    http = client()
    refused = http.post(f"{BASE}/recurring/r-theirs/stop")
    assert refused.status_code == 403 and repo.recurring["r-theirs"]["active"]
    assert http.post(f"{BASE}/recurring/r-mine/stop").status_code == 200
    assert http.post(f"{BASE}/recurring/r-mine/stop").status_code == 404  # already stopped


def test_tricount_off_or_unknown_group(repo, store_config):
    assert client().get(f"/api/me/servers/{GUILD}/tricount/nope/expenses").status_code == 404
    store_config({"servers": {GUILD: {"moduleTricount": {"enabled": False}}}})
    assert client().get(f"{BASE}/expenses").status_code == 404
