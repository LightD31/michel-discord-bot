"""The dashboard without raw ids, in a real browser, against the demo's fake bot (P3).

Roles, channels and members are picked and shown by name: the role picker
says before the save why a role would be refused, a list of channels or
roles is a row of chips, an infraction names its member. No MongoDB here:
the fake bot of ``tools/dashboard_demo.py`` answers for Discord, and the
reads that need a database are answered by ``page.route``.
"""

import json
import time

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

from spa_harness import bot_loop, free_port, logged_in_page, serve  # noqa: E402

import extensions.moderation._common  # noqa: E402, F401 — registers moduleModeration
import extensions.rss._common  # noqa: E402, F401 — registers moduleRss
import extensions.xp._common  # noqa: E402, F401 — registers moduleXp
from features.userinfo.repository import UserInfoRepository  # noqa: E402
from src.core import config as core_config  # noqa: E402
from src.core.config import config_store  # noqa: E402
from src.core.errors import DatabaseError  # noqa: E402
from src.webui.auth import Session  # noqa: E402
from tools.dashboard_demo import ADMIN, CH, GA, FakeBot, _roles, demo_config  # noqa: E402

pytestmark = pytest.mark.browser

ROLE = {name: rid for name, (rid, *_rest) in _roles().items()}


class Moderation:
    MODULE_KEYS = ("moduleModeration",)
    extension_name = "extensions.moderation"


class Xp:
    MODULE_KEYS = ("moduleXp",)
    extension_name = "extensions.xp"


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    from src.webui.app import create_app

    port = free_port()
    config = demo_config(str(tmp_path), port, "")
    config["config"]["webui"]["developerUserIds"] = []
    del config["config"]["mongodb"]
    config["servers"] = {
        GA: {k: config["servers"][GA][k] for k in ("moduleModeration", "moduleXp", "moduleRss")}
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(core_config, "CONFIG_PATH", str(path))
    config_store._data = None

    # The members come from the bot's cache alone: no "users" collection here.
    async def no_stored_members(self):
        raise DatabaseError("pas de MongoDB dans ce test")

    monkeypatch.setattr(UserInfoRepository, "all_members", no_stored_members)
    bot = FakeBot()
    bot.ext = {"Moderation": Moderation(), "Xp": Xp()}
    session = Session(
        user_id=ADMIN,
        username="camille.b",
        avatar=None,
        guilds=[{"id": GA, "name": "Les Copains d'abord", "permissions": str(0x8)}],
        expires_at=time.time() + 3600,
    )
    with bot_loop() as loop:
        app = create_app(bot=bot, bot_loop=loop)
        app.state.webui.oauth.sessions[session.token_hash] = session
        with serve(app, port) as base:
            yield {"base": base, "session": session, "config": path}
    config_store._data = None


@pytest.fixture
def page(browser, dashboard):
    with logged_in_page(browser, dashboard["base"], dashboard["session"].session_token) as page:
        # What MongoDB would answer: no case, no message, no audit entry.
        page.route(
            "**/api/servers/*/infractions**", lambda route: route.fulfill(json={"infractions": []})
        )
        page.route(
            "**/api/servers/*/xp/stats**",
            lambda route: route.fulfill(status=503, json={"detail": "x"}),
        )
        yield page


def open_module(page, dashboard, module):
    page.goto(f"{dashboard['base']}/#/module/{GA}/{module}")
    page.wait_for_selector(".schema-form")
    page.wait_for_function(
        "() => ![...document.querySelectorAll('.schema-form select')]"
        ".some(s => s.textContent.includes('Chargement'))"
    )


def stored(dashboard, module):
    return json.loads(dashboard["config"].read_text(encoding="utf-8"))["servers"][GA][module]


def test_roles_and_channels_show_by_name_never_by_id(page, dashboard):
    open_module(page, dashboard, "moduleModeration")
    staff = page.get_by_label("Rôle staff")
    assert staff.locator("option:checked").inner_text() == "Modérateur"
    channels = page.locator('.multi-picker[data-field="ignoredChannelIds"]')
    roles = page.locator('.multi-picker[data-field="ignoredRoleIds"]')
    assert channels.locator(".chip-label").all_inner_texts() == ["#jeux"]
    assert roles.locator(".chip-label").all_inner_texts() == ["Modérateur"]
    form = page.locator(".schema-form").inner_text()
    assert ROLE["Modérateur"] not in form and CH["jeux"] not in form


def test_a_list_of_channels_and_roles_is_edited_with_chips(page, dashboard):
    open_module(page, dashboard, "moduleModeration")
    channels = page.locator('.multi-picker[data-field="ignoredChannelIds"]')
    channels.get_by_label("Ajouter un salon").select_option(label="#général")
    assert channels.locator(".chip-label").all_inner_texts() == ["#jeux", "#général"]
    # A channel already in the list is no longer offered.
    assert (
        channels.get_by_label("Ajouter un salon").locator("option", has_text="#jeux").count() == 0
    )
    roles = page.locator('.multi-picker[data-field="ignoredRoleIds"]')
    roles.get_by_role("button", name="Retirer Modérateur").click()
    assert roles.locator(".chip").count() == 0
    assert page.locator(".unsaved-badge").is_visible()
    page.get_by_role("button", name="💾 Sauvegarder").click()
    page.locator("#toasts .toast", has_text="sauvegardée").first.wait_for()
    saved = stored(dashboard, "moduleModeration")
    assert saved["ignoredChannelIds"] == [CH["jeux"], CH["général"]]
    assert "ignoredRoleIds" not in saved
    assert saved["staffRoleId"] == ROLE["Modérateur"]


def test_a_role_the_save_would_refuse_says_why_before_the_save(page, dashboard):
    open_module(page, dashboard, "moduleXp")
    first = page.locator(".keyvaluemap-entry").first
    picker = first.locator(".role-picker")
    assert picker.locator("option:checked").inner_text() == "Niveau 5"
    assert picker.locator(".picker-warning").inner_text() == ""
    # Above the bot's highest role: locked in the list, and the reason shows.
    assert "🔒" in picker.locator("option", has_text="Fondateurs").inner_text()
    picker.locator("select").select_option(value=ROLE["Fondateurs"])
    warning = picker.locator(".picker-warning").inner_text()
    assert "« Fondateurs »" in warning and "au-dessus" in warning
    assert ROLE["Fondateurs"] not in warning
    page.get_by_role("button", name="💾 Sauvegarder").click()
    error = page.locator("#toasts .toast.error", has_text="Fondateurs").first
    error.wait_for()
    assert "« Fondateurs »" in error.inner_text() and "<@&" not in error.inner_text()
    assert stored(dashboard, "moduleXp")["levelRewards"]["5"] == ROLE["Niveau 5"]


def test_a_new_level_reward_picks_its_role(page, dashboard):
    open_module(page, dashboard, "moduleXp")
    page.get_by_role("button", name="+ Ajouter une entrée").click()
    row = page.locator(".keyvaluemap-entry").last
    row.locator('input[data-kvmap-field="key"]').fill("30")
    row.locator(".role-picker select").select_option(label="Gamers")
    page.get_by_role("button", name="💾 Sauvegarder").click()
    page.locator("#toasts .toast", has_text="sauvegardée").first.wait_for()
    assert stored(dashboard, "moduleXp")["levelRewards"]["30"] == ROLE["Gamers"]


def test_an_infraction_names_its_member_and_opens_their_history(page, dashboard):
    hugo = "200000000000000044"

    def answer(route):
        case = {
            "id": 7,
            "type": "warn",
            "user_id": hugo,
            "moderator_id": ADMIN,
            "reason": "Spam",
            "active": True,
            "created_at": "2026-11-10T10:00:00+00:00",
        }
        route.fulfill(json={"infractions": [case]})

    page.unroute("**/infractions**")
    page.route("**/api/servers/*/infractions**", answer)
    page.goto(f"{dashboard['base']}/#/module/{GA}/moduleModeration")
    case = page.locator("#infractions-list > div").first
    case.get_by_text("Spam").wait_for()
    text = case.inner_text()
    assert "Hugo" in text and "Par Camille" in text and hugo not in text
    with page.expect_request(lambda r: "/infractions" in r.url and hugo in r.url) as request:
        case.get_by_role("link", name="Hugo").click()
    page.wait_for_function(f"() => document.getElementById('inf-filter-user').value === '{hugo}'")
    assert f"user_id={hugo}" in request.value.url


def test_a_switch_asks_in_the_apps_own_dialog(page, dashboard):
    open_module(page, dashboard, "moduleXp")
    page.locator("label.toggle", has=page.get_by_label("Activer le module Système d'XP")).click()
    dialog = page.get_by_role("alertdialog")
    dialog.wait_for()
    assert "Désactiver le module Système d'XP" in dialog.inner_text()
    dialog.get_by_role("button", name="Annuler").click()
    dialog.wait_for(state="hidden")
    assert page.get_by_label("Activer le module Système d'XP").is_checked()
    assert stored(dashboard, "moduleXp")["enabled"] is True


def test_a_long_page_has_an_index_of_its_sections(page, dashboard):
    page.route("**/api/servers/*/bot-messages", lambda route: route.fulfill(json={"messages": []}))
    page.route("**/api/servers/*/audit**", lambda route: route.fulfill(json={"entries": []}))
    page.set_viewport_size({"width": 390, "height": 700})
    page.goto(f"{dashboard['base']}/#/server/{GA}")
    index = page.get_by_role("navigation", name="Sur cette page")
    index.wait_for()
    names = index.get_by_role("button").all_inner_texts()
    assert "Journal des modifications" in names and len(names) >= 3
    index.get_by_role("button", name="Journal des modifications").click()
    page.wait_for_function(  # the smooth scroll has brought the card on screen
        "() => { const card = [...document.querySelectorAll('.card')]"
        ".find(c => c.textContent.includes('Journal des modifications'));"
        " const top = card.getBoundingClientRect().top; return top >= 0 && top < 700; }"
    )
    box = page.locator(".card", has_text="Journal des modifications").first.bounding_box()
    assert box is not None and 0 <= box["y"] < 700
    assert index.bounding_box()["y"] < 120  # still on screen, under the header


def test_a_developer_ticks_the_servers_allowed_on_the_private_network(browser, dashboard):
    """Servers are listed by name; one the bot has left stays there to be unticked."""
    path = dashboard["config"]

    def listed():
        return json.loads(path.read_text(encoding="utf-8"))["config"]["network"]

    def change(data):
        data["config"]["webui"]["developerUserIds"] = [ADMIN]
        data["config"]["network"] = {"privateNetworkServers": ["111111111111111111"]}

    config_store.mutate(change)
    token = dashboard["session"].session_token
    with logged_in_page(browser, dashboard["base"], token) as page:
        page.goto(f"{dashboard['base']}/#/global")
        card = page.locator(".card", has=page.get_by_text("Réseau privé"))
        assert "Serveur inconnu (111111111111111111)" in card.inner_text()
        card.get_by_role("button", name="Éditer").click()
        choices = page.locator('[data-field="privateNetworkServers"]')
        page.get_by_role("group", name="Serveurs").wait_for()
        assert GA not in choices.inner_text()
        choices.get_by_label("Serveur inconnu").uncheck()
        choices.get_by_label("Les Copains d'abord").check()
        page.locator("#modal-save-btn").click()
        page.wait_for_selector("#modal-overlay.active", state="detached")
        card.get_by_text("Les Copains d'abord").wait_for()
        assert listed() == {"privateNetworkServers": [GA]}

        # None ticked: nobody is allowed.
        card.get_by_role("button", name="Éditer").click()
        choices.get_by_label("Les Copains d'abord").uncheck()
        page.locator("#modal-save-btn").click()
        page.wait_for_selector("#modal-overlay.active", state="detached")
        assert listed() == {"privateNetworkServers": []}


def test_a_global_field_left_empty_is_cleared(browser, dashboard):
    def section():
        return json.loads(dashboard["config"].read_text(encoding="utf-8"))["config"]["webui"]

    def change(data):
        data["config"]["webui"] |= {"developerUserIds": [ADMIN], "trustedProxies": ["10.9.8.7"]}

    config_store.mutate(change)
    before = section()
    token = dashboard["session"].session_token
    with logged_in_page(browser, dashboard["base"], token) as page:
        page.goto(f"{dashboard['base']}/#/global")
        card = page.locator(".card", has=page.locator(".card-title", has_text="Dashboard Web"))
        card.get_by_role("button", name="Éditer").click()
        page.locator('[data-field="trustedProxies"]').fill("")
        page.locator("#modal-save-btn").click()
        page.wait_for_selector("#modal-overlay.active", state="detached")
    after = section()
    assert not after.get("trustedProxies")
    assert after["clientSecret"] == before["clientSecret"]  # still the stored one, not the mask
    assert after["developerUserIds"] == [ADMIN]


def test_the_login_page_says_what_michel_is(browser, dashboard):
    context = browser.new_context()
    page = context.new_page()
    page.goto(f"{dashboard['base']}/login")  # "/" is the homepage until you sign in
    card = page.locator(".login-card")
    card.get_by_role("link", name="Se connecter avec Discord").wait_for()
    text = card.inner_text()
    assert "Gérer le serveur" in text and "/aide" in text
    context.close()


def test_a_template_shows_as_discord_will_show_it(page, dashboard):
    """The live preview: rendered by the bot's function, mentions by name, escaped."""
    open_module(page, dashboard, "moduleXp")
    field = page.locator('.form-field[data-key="levelUpMessageList"]')
    preview = field.locator(".discord-preview")
    message = preview.locator(".dc-message").first
    message.wait_for()
    text = message.locator(".dc-content").inner_text()
    assert text.startswith("Bravo @") and "niveau 5" in text
    assert "{mention}" not in text and "<@" not in text  # filled, and named

    field.locator('[data-msg-field="message"]').first.fill(
        "**Salut** {mention} <img src=x onerror=alert(1)> [site](https://example.com) {oops}"
    )
    preview.locator(".dc-content strong", has_text="Salut").wait_for()
    content = preview.locator(".dc-content").first
    assert content.locator("img").count() == 0
    assert "<img src=x onerror=alert(1)>" in content.inner_text()
    assert content.locator("a").get_attribute("href") == "https://example.com"
    assert "{oops}" in preview.locator(".dc-warning").first.inner_text()
    # Typing never showed an error toast (the XP stats' 503 is this fixture's own).
    errors = page.locator("#toasts .toast.error").all_inner_texts()
    assert all(t.strip() == "x" for t in errors), errors


def test_a_feed_is_tested_from_its_row(page, dashboard):
    """ "Tester" reads the feed now and shows its entries as they'd be posted."""
    asked = []

    def answer(route):
        asked.append(json.loads(route.request.post_data))
        route.fulfill(
            json={
                "count": 12,
                "entries": [
                    {
                        "title": "Un",
                        "link": "https://korben.info/1",
                        "summary": "",
                        "author": "",
                        "text": "**Korben** — [Un <b>gras</b>](https://korben.info/1)",
                    },
                ],
            }
        )

    page.route("**/api/servers/*/rss/test", answer)
    open_module(page, dashboard, "moduleRss")
    page.locator(".rssfeed-entry").first.get_by_role("button", name="🧪 Tester").click()
    modal = page.locator("#modal-overlay")
    modal.locator(".dc-message").first.wait_for()
    assert asked[0]["url"] == "https://korben.info/feed" and asked[0]["label"] == "korben"
    assert "12 article(s)" in modal.inner_text()
    content = modal.locator(".dc-content").first
    assert content.locator("strong").inner_text() == "Korben"
    assert content.locator("b").count() == 0  # the title's markup stays text
    assert content.locator("a").get_attribute("href") == "https://korben.info/1"


def test_a_ban_asks_with_a_warning_that_starts_on_annuler(page, dashboard):
    """P46: « Bannir » is apart and in red; its dialog names the member and doesn't ban on Entrée."""
    page.route("**/api/servers/*/reports**", lambda route: route.fulfill(json={"reports": []}))
    banned = []
    page.route(
        "**/api/servers/*/moderation/sanctions",
        lambda route: (banned.append(route.request.post_data), route.fulfill(json={"case": 1})),
    )
    open_module(page, dashboard, "moduleModeration")
    card = page.locator(".card", has_text="Sanctionner un membre")
    card.locator(".member-picker-select").first.wait_for()
    page.wait_for_function(
        "() => document.querySelector('#sanction-card .member-picker-select').options.length > 1"
    )
    select = card.locator(".member-picker-select").first
    select.select_option(index=1)
    name = select.locator("option:checked").inner_text().strip()
    card.get_by_role("button", name="🔨 Bannir…").click()
    dialog = page.get_by_role("alertdialog")
    dialog.wait_for()
    assert (
        f"Bannir {name}" in dialog.inner_text() and "ne peut plus y revenir" in dialog.inner_text()
    )
    assert page.evaluate("document.activeElement.textContent.trim()") == "Annuler"
    page.keyboard.press("Enter")  # on « Annuler »: nothing is sent
    dialog.wait_for(state="hidden")
    assert banned == []
