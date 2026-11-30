"""« Mon espace », P47: a Tricount group's expenses, with the commands' rules.

One test per refusal: not in the group, not the expense's author or payer, a
payer or a sharer from outside the group, an id from another group. The group's
creator and a server manager may change anyone's, as the commands allow.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tricount_fakes import MemoryTricount
from webui_fakes import FakeWebUI, member_session

import src.webui.routes.me_tricount as routes
from src.core.permissions import MANAGE_GUILD

GUILD = "1"
ME, OTHER, CREATOR, OUTSIDER = 42, 43, 44, 50
GROUP = "g1"
BASE = f"/api/me/servers/{GUILD}/tricount/{GROUP}"
NOW = datetime(2026, 11, 29, 12, tzinfo=UTC)


def coloc() -> MemoryTricount:
    """g1, ME's group with OTHER and its CREATOR; g2, ME's own; their expenses and recurrences."""
    repo = MemoryTricount(
        {"_id": GROUP, "name": "Coloc", "members": [ME, OTHER, CREATOR], "creator": CREATOR},
        {"_id": "g2", "name": "Autre", "members": [ME], "creator": ME},
    )
    for eid, payer, added_by, amount, group in (
        ("mine", OTHER, ME, 12.5, GROUP),
        ("paid", ME, OTHER, 8, GROUP),
        ("theirs", OTHER, OTHER, 30, GROUP),
        ("elsewhere", ME, ME, 1, "g2"),
    ):
        repo.expenses[eid] = {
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
    for rid, group, author in (
        ("r-mine", GROUP, ME),
        ("r-theirs", GROUP, OTHER),
        ("r-g2", "g2", ME),
    ):
        repo.recurring[rid] = {
            "_id": rid,
            "group_id": group,
            "added_by": author,
            "payer": author,
            "active": True,
            "amount": 50,
            "description": rid,
            "frequency": "monthly",
            "next_run": NOW + timedelta(days=3),
        }
    return repo


@pytest.fixture
def repo(store_config, monkeypatch):
    store_config({"servers": {GUILD: {"moduleTricount": {"enabled": True}}}})
    memory = coloc()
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
    (bread,) = [e for e in repo.expenses.values() if e["description"] == "Pain"]
    assert bread["participants"] == [ME, OTHER, CREATOR]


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
