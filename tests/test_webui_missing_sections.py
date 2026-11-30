"""A global section whose extension didn't import stays on the page, masked (P49).

The sections moved next to their extension (``EXTENSION_SECTIONS``) are only
registered once it imports. One that fails must neither vanish from the global
page nor show its values unmasked, and its settings can't be saved over.
"""

import asyncio

import pytest
from fastapi import HTTPException
from webui_fakes import DEVELOPER, FakeWebUI

import src.webui.routes.config as config_routes
from src.webui import schemas
from src.webui.secrets import SECRET_PLACEHOLDER, mask_full_config


@pytest.fixture
def openrouter_missing(monkeypatch):
    import extensions.compareai._common  # noqa: F401 — registers AI, OpenRouter, NanoGPT

    monkeypatch.delitem(schemas._SECTION_REGISTRY, "OpenRouter")


@pytest.mark.usefixtures("openrouter_missing")
def test_the_section_is_listed_unavailable_with_its_extension():
    assert schemas.missing_sections().get("OpenRouter") == "compareai"
    stub = schemas.GLOBAL_CONFIG_SCHEMAS["OpenRouter"]
    assert stub["fields"] == {} and "« compareai » n'a pas chargé" in stub["unavailable"]
    assert (
        "AI" in schemas.GLOBAL_CONFIG_SCHEMAS
        and "unavailable" not in schemas.GLOBAL_CONFIG_SCHEMAS["AI"]
    )


@pytest.mark.usefixtures("openrouter_missing")
def test_every_value_of_it_is_masked():
    data = {
        "config": {
            "OpenRouter": {
                "baseUrl": "https://openrouter.example/api/v1",
                "apiKey": "sk-old",  # pragma: allowlist secret
                "empty": "",
            }
        }
    }
    masked = mask_full_config(data)["config"]["OpenRouter"]
    assert masked == {"baseUrl": SECRET_PLACEHOLDER, "apiKey": SECRET_PLACEHOLDER, "empty": ""}


@pytest.mark.usefixtures("openrouter_missing")
def test_it_cannot_be_saved_over():
    ctx = FakeWebUI(session=DEVELOPER, developer=True)
    router = config_routes.create_router(ctx)
    (route,) = [
        r for r in router.routes if r.path == "/api/global-config/{section}" and "PUT" in r.methods
    ]
    body = config_routes.GlobalConfigUpdate(section="OpenRouter", config={"baseUrl": ""})
    with pytest.raises(HTTPException) as refused:
        asyncio.run(route.endpoint(None, "OpenRouter", body))
    assert refused.value.status_code == 409 and "recharge-la" in refused.value.detail
    assert ctx.written == []
