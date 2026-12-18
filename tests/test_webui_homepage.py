"""The public homepage at ``/``, and the dashboard at the same address once signed in."""

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from spa_sources import CSS, INDEX
from test_voice import POLITE
from webui_fakes import FakeWebUI

from src.webui.routes import frontend


def client(**kwargs) -> TestClient:
    app = FastAPI()
    app.include_router(frontend.create_router(FakeWebUI(**kwargs)))
    return TestClient(app)


@pytest.fixture
def home() -> str:
    resp = client(session=None).get("/")
    assert resp.status_code == 200
    assert resp.headers["vary"] == "Cookie"
    return resp.text


def test_a_visitor_gets_the_homepage_without_any_script(home):
    assert "<h1>" in home and 'href="/auth/login"' in home and 'href="/invite"' in home
    assert "<script" not in home and 'id="app"' not in home
    assert f"/static/home.css?v={frontend.static_version()}" in home


def test_signed_in_the_same_address_is_the_dashboard():
    resp = client().get("/")
    assert 'id="app"' in resp.text and 'id="app"' in INDEX
    assert resp.headers["vary"] == "Cookie"


def test_signing_in_is_not_answered_with_the_cached_homepage():
    etag = client(session=None).get("/").headers["etag"]
    assert client().get("/", headers={"If-None-Match": etag}).status_code == 200


def test_it_has_what_google_asks_of_an_apps_homepage(home):
    """The app's name, its legal links, and what the YouTube access is for (in English too)."""
    assert "Michel Bot" in re.search(r"<title>(.*?)</title>", home)[1]
    assert 'href="/privacy"' in home and 'href="/terms"' in home
    assert 'id="youtube"' in home and 'lang="en"' in home


def test_its_links_to_sections_lead_somewhere(home):
    for anchor in re.findall(r'href="#([^"]+)"', home):
        assert f'id="{anchor}"' in home


def test_its_classes_are_not_the_dashboards(home):
    """Both stylesheets are loaded: a shared name would bring the dashboard's styles along."""
    used = {c for names in re.findall(r'class="([^"]+)"', home) for c in names.split()}
    shared = {c for c in used if re.search(rf"\.{re.escape(c)}(?![\w-])", CSS)}
    assert shared == {"login-btn"}


def test_michel_says_tu_there_too(home):
    french = re.sub(r'<p[^>]*lang="en".*?</p>', "", home, flags=re.DOTALL)
    assert POLITE.findall(re.sub(r"<[^>]+>", " ", french)) == []
