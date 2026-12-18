"""Global configuration + module schema endpoints."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src.core import logging as logutil
from src.core.config import global_config
from src.core.default_urls import LOOTSCRAPER_FEEDS, url_or_default
from src.core.logging import log_failure
from src.discord_ext.messages import fetch_user_safe
from src.webui import audit, schemas
from src.webui.botops import reload_extensions, sync_commands
from src.webui.context import WebUIContext
from src.webui.schemas import (
    EXTENSION_SECTIONS,
    MODULE_SCHEMAS,
    section_model,
    validation_errors,
)
from src.webui.secrets import (
    SecretRebindError,
    mask_full_config,
    mask_section,
    restore_section,
)

logger = logutil.init_logger("webui.routes.config")


class GlobalConfigUpdate(BaseModel):
    section: str
    config: dict


async def account_names(bot: Any, ids: list[str]) -> dict[str, dict[str, str]]:
    """``id → {name, username}`` of the accounts Discord knows (bot loop)."""
    out: dict[str, dict[str, str]] = {}
    for uid in ids:
        _, user = await fetch_user_safe(bot, int(uid))
        if user is None:
            continue
        username = str(getattr(user, "username", "") or "")
        name = str(getattr(user, "global_name", None) or username)
        out[uid] = {"name": name, "username": username}
    return out


def create_router(ctx: WebUIContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/config")
    async def api_get_config(request: Request):
        """Get the full configuration, secrets masked (developer only)."""
        ctx.require_developer(request)
        data = ctx.get_full_config()
        return JSONResponse(mask_full_config(data))

    @router.get("/api/accounts")
    async def api_accounts(request: Request, ids: str = ""):
        """The Discord accounts behind the ids a global setting names (P17, developer only).

        No server's member search fits a bot's owner or the developers: an
        account is named from its id, as Discord shows it. At most 25 ids.
        """
        ctx.require_developer(request)
        wanted = [i for i in dict.fromkeys(ids.split(",")) if i.isdigit()][:25]
        if not wanted or ctx.bot is None:
            return JSONResponse({})
        found = await ctx.call_bot(
            account_names, ctx.bot, wanted, what="name the accounts of the global settings"
        )
        return JSONResponse(found)

    @router.get("/api/schemas/modules")
    async def api_module_schemas(request: Request):
        """Get all module configuration schemas."""
        ctx.require_admin(request)
        return JSONResponse(MODULE_SCHEMAS)

    @router.get("/api/schemas/modules/{module_name}")
    async def api_module_schema(request: Request, module_name: str):
        """Get schema for a specific module."""
        ctx.require_admin(request)
        schema = MODULE_SCHEMAS.get(module_name)
        if not schema:
            return JSONResponse({"fields": {}, "label": module_name})
        return JSONResponse(schema)

    @router.get("/api/presets/rss")
    async def api_rss_presets(request: Request):
        """Where the RSS presets' feeds live (global section ``rss``)."""
        ctx.require_admin(request)
        section = global_config().get("rss") or {}
        saved = section if isinstance(section, dict) else {}
        base = url_or_default(saved, "lootScraperBaseUrl", LOOTSCRAPER_FEEDS)
        return JSONResponse({"lootScraperBaseUrl": base})

    @router.get("/api/schemas/global")
    async def api_global_schemas(request: Request):
        """Get all global config section schemas."""
        ctx.require_admin(request)
        return JSONResponse(schemas.GLOBAL_CONFIG_SCHEMAS)

    @router.get("/api/global-config")
    async def api_get_global_config(request: Request):
        """Get global configuration, secrets masked (developer only)."""
        ctx.require_developer(request)
        data = ctx.get_full_config()
        global_config = data.get("config", {})
        section_schemas = schemas.GLOBAL_CONFIG_SCHEMAS
        masked = {
            section: mask_section(section_data, section_schemas.get(section))
            for section, section_data in global_config.items()
        }
        return JSONResponse(masked)

    @router.put("/api/global-config/{section}")
    async def api_update_global_config(request: Request, section: str, body: GlobalConfigUpdate):
        """Update a section of the global configuration (developer only).

        Secret fields submitted as the untouched mask placeholder keep their
        current on-disk value (the dashboard never sees real secrets).
        """
        session = ctx.require_developer(request)
        model = section_model(section)
        if model is None and section in EXTENSION_SECTIONS:
            raise HTTPException(
                status_code=409,
                detail=f"L'extension « {EXTENSION_SECTIONS[section]} » n'a pas chargé : "
                "recharge-la depuis la page Extensions avant de modifier ces réglages.",
            )
        if model is None:
            raise HTTPException(status_code=404, detail=f"Section inconnue : {section}")
        schema = schemas.GLOBAL_CONFIG_SCHEMAS.get(section)

        changes: list[str] = []

        def mutator(data: dict) -> None:
            current = data.get("config", {}).get(section)
            try:
                restored = restore_section(body.config, current, schema)
            except SecretRebindError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
            errors = validation_errors(model, restored, module=False)
            if errors:
                # Raising here leaves config.json untouched (mutate writes after).
                raise HTTPException(
                    status_code=422, detail="Configuration invalide : " + " ; ".join(errors[:10])
                )
            changes[:] = audit.changed_fields(current, restored)
            data.setdefault("config", {})[section] = restored

        ctx.mutate_config(mutator)
        logger.info(
            "Updated global config section %s (by %s/%s)",
            section,
            session.username,
            session.user_id,
        )
        await audit.record(None, session, "global_config.save", target=section, changes=changes)
        out: dict = {"status": "ok"}
        readers = ctx.section_extensions(section) if ctx.bot else []
        if readers and changes:
            out["reload"] = await reload_extensions(ctx, readers, f"global section {section}")
            if out["reload"]["reloaded"] and not out["reload"]["error"]:
                # Their command scopes may follow the section (devGuildId).
                try:
                    await sync_commands(ctx)
                except Exception as e:
                    log_failure(logger, "Command sync after %s failed: %s", section, e)
        return JSONResponse(out)

    def _strip_unknown_keys(data: dict, removed: list[dict], apply: bool) -> None:
        """Collect (and optionally delete) config keys absent from the schemas."""
        # Clean up per-server module configs
        servers = data.get("servers", {})
        for server_id, server_config in servers.items():
            for module_name, module_config in list(server_config.items()):
                if not isinstance(module_config, dict):
                    continue
                schema = MODULE_SCHEMAS.get(module_name)
                if not schema or not schema.get("fields"):
                    continue
                # directValue modules store raw data, not field-based config
                if schema.get("directValue"):
                    continue
                allowed_keys = set(schema["fields"].keys())
                # Always keep "enabled" even if not explicitly in schema
                allowed_keys.add("enabled")
                for key in list(module_config.keys()):
                    if key not in allowed_keys:
                        removed.append(
                            {
                                "location": f"servers.{server_id}.{module_name}",
                                "key": key,
                                "value": module_config[key],
                            }
                        )
                        if apply:
                            del module_config[key]

        # Clean up global config sections
        global_config = data.get("config", {})
        section_schemas = schemas.GLOBAL_CONFIG_SCHEMAS
        for section_name, section_data in global_config.items():
            if not isinstance(section_data, dict):
                continue
            schema = section_schemas.get(section_name)
            if not schema or not schema.get("fields"):
                continue
            allowed_keys = set(schema["fields"].keys())
            for key in list(section_data.keys()):
                if key not in allowed_keys:
                    removed.append(
                        {
                            "location": f"config.{section_name}",
                            "key": key,
                            "value": section_data[key],
                        }
                    )
                    if apply:
                        del section_data[key]

    @router.post("/api/cleanup-config")
    async def api_cleanup_config(request: Request, dry_run: bool = False):
        """Remove config keys not present in the schemas.

        Query params:
            dry_run: if true, return what would be removed without saving.
        """
        session = ctx.require_developer(request)
        removed: list[dict] = []

        # Probe on a plain read first; only take the write path when there is
        # something to delete, so a no-op cleanup never rewrites the file.
        _strip_unknown_keys(ctx.get_full_config(), removed, apply=False)

        if not dry_run and removed:
            removed = []
            ctx.mutate_config(lambda data: _strip_unknown_keys(data, removed, apply=True))
            logger.info(
                "Config cleanup: removed %d key(s) (by %s/%s)",
                len(removed),
                session.username,
                session.user_id,
            )
            await audit.record(
                None,
                session,
                "config.cleanup",
                changes=sorted({f"{entry['location']}.{entry['key']}" for entry in removed}),
            )

        # Sanitise values for JSON response (avoid huge blobs)
        for entry in removed:
            v = entry["value"]
            if isinstance(v, (dict, list)):
                entry["value"] = f"({type(v).__name__}, {len(v)} items)"
            else:
                entry["value"] = str(v)[:120]

        return JSONResponse(
            {
                "status": "ok",
                "dry_run": dry_run,
                "removed_count": len(removed),
                "removed": removed,
            }
        )

    return router
