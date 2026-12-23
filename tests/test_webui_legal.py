"""The public /terms and /privacy pages, rendered from ToS.md and Privacy.md."""

import ast
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from source_scan import parse, python_files
from webui_fakes import FakeWebUI

from src.webui import legal
from src.webui.routes import frontend

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(frontend.create_router(FakeWebUI()))
    return TestClient(app)


@pytest.mark.parametrize("document", legal.DOCUMENTS, ids=lambda d: d.path)
def test_the_page_shows_the_whole_document_without_signing_in(client, document):
    resp = client.get(document.path)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert f"<h1>{document.title}</h1>" in resp.text
    source = (ROOT / document.filename).read_text(encoding="utf-8")
    assert resp.text.count("<h2>") == len(re.findall(r"^## ", source, re.MULTILINE)) > 0
    # Readable with no script, and not the dashboard's own page.
    assert "<script" not in resp.text and 'id="app"' not in resp.text


@pytest.mark.parametrize("document", legal.DOCUMENTS, ids=lambda d: d.path)
def test_no_link_points_to_a_markdown_file(client, document):
    assert not re.search(r'href="[^"]*\.md', client.get(document.path).text)


def test_the_terms_link_to_the_policy_and_the_table_is_drawn(client):
    assert '<a href="/privacy">Privacy Policy</a>' in client.get("/terms").text
    assert '<div class="legal-table"><table>' in client.get("/privacy").text


def test_the_policy_names_every_cookie_the_dashboard_sets():
    """It named two of the five: each OAuth flow has its own."""
    cookies = set()
    for path in python_files("src/webui"):
        tree = parse(path)[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and "COOKIE" in ast.unparse(node.targets[0]):
                cookies.add(ast.literal_eval(node.value))
            elif (
                isinstance(node, ast.Call)
                and ast.unparse(node.func).endswith(".set_cookie")
                and isinstance(node.args[0], ast.Constant)
            ):
                cookies.add(node.args[0].value)
    assert len(cookies) >= 5
    policy = (ROOT / "Privacy.md").read_text(encoding="utf-8")
    assert {name for name in cookies if f"`{name}`" not in policy} == set()


def test_an_unchanged_page_is_revalidated(client):
    etag = client.get("/terms").headers["etag"]
    assert client.get("/terms", headers={"If-None-Match": etag}).status_code == 304


def test_html_in_the_source_stays_text():
    assert "<script>" not in legal.render_page(legal.TERMS, "# T\n\n<script>x</script>\n")


def test_a_missing_file_is_a_404_not_the_dashboard(client, monkeypatch, tmp_path):
    monkeypatch.setattr(legal, "ROOT", tmp_path)
    assert client.get("/terms").status_code == 404


def test_the_image_gets_the_documents():
    """.dockerignore is an allowlist: a file it doesn't name is missing in production."""
    allowed = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for document in legal.DOCUMENTS:
        assert f"!{document.filename}" in allowed
