// A module's page.
import { html, raw } from '../core/html.js';
import { CHECKED, EL, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { isDeveloper, loadConfig, loadServers } from '../core/data.js';
import { render } from '../core/render.js';
import { routeHash } from '../core/router.js';
import { state } from '../core/state.js';
import { commandSyncSuffix } from '../forms/save.js';
import { renderSchemaForm } from '../forms/schema-form.js';
import { SPINNER } from '../ui/card.js';
import { moduleCardsHtml } from '../ui/module-cards.js';
import { openModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';
import { renderConfigPreview } from './global.js';

// ── Module Detail Page ────────────────────────────
export function renderModulePage() {
    const sid = state.currentServerId;
    const mod = state.currentModule;
    const server = state.servers?.[sid];
    if (!server) return SPINNER;

    const modConfig = server.config?.[mod] || {};
    const schema = state.moduleSchemas[mod];
    const noToggle = schema?.noToggle === true;
    const enabled = modConfig.enabled === true;
    const label = schema?.label || mod;
    const icon = schema?.icon || '🧩';
    const description = schema?.description || '';
    const formId = `module-${sid}-${mod}`;
    // A module whose only setting is its switch: no empty "Paramètres" card.
    const onlyToggle = !!schema && !schema.directValue
        && Object.keys(schema.fields || {}).every(k => k === 'enabled')
        && Object.keys(modConfig).every(k => k === 'enabled');

    return String(html`
            <div class="breadcrumb">
                <a href="${raw(routeHash('server', sid))}" data-click="navigate" data-click-args="${actionArgs("server", sid)}" data-prevent>${server.name || sid}</a>
                <span>›</span>
                <span>${raw(icon)} ${raw(label)}</span>
            </div>

            <div class="page-header">
                <div class="u-d-flex u-ai-center u-jc-space-between u-wrap-wrap u-gap-12">
                    <div>
                        <h2>${raw(icon)} ${raw(label)}</h2>
                        <p>${description || 'Configuration du module pour ' + (server.name || sid)}</p>
                    </div>
                    ${raw(noToggle ? '' : String(html`
                    <label class="u-tf-scale-1_2 toggle">
                        <input type="checkbox" ${raw(enabled ? 'checked' : '')} aria-label="Activer le module ${label}"
                            data-change="toggleModule" data-change-args="${actionArgs(sid, mod, CHECKED)}">
                        <span class="toggle-slider"></span>
                    </label>
                    `))}
                </div>
            </div>

            ${raw(onlyToggle ? `
            <p class="module-no-settings">Ce module n'a pas d'autre réglage que son interrupteur.</p>
            ` : `<div class="card">
                <div class="card-header">
                    <div class="card-title">Paramètres</div>
                    <div class="card-actions">
                        <button class="btn btn-ghost btn-sm" data-click="editModuleConfigJson" data-click-args="${actionArgs(sid, mod)}">
                            { } JSON
                        </button>
                        ${schema ? `
                            <button class="btn btn-ghost btn-sm" data-click="openModuleHistory" data-click-args="${actionArgs(sid, mod)}">
                                🕘 Historique
                            </button>
                            <button class="btn btn-ghost btn-sm" data-click="openModuleCopy" data-click-args="${actionArgs(sid, mod)}"
                                title="Reprendre les réglages d'un autre serveur que tu gères">📋 Copier depuis…</button>
                            ${(state.connectionChecks || []).includes(mod) ? `
                            <button class="btn btn-ghost btn-sm" data-click="checkModuleConnection" data-click-args="${actionArgs(sid, mod, EL)}"
                                title="Essaie les réglages enregistrés">🔌 Vérifier la connexion</button>` : ''}
                            <span class="unsaved-badge" role="status">● Modifié</span>
                            <button class="btn btn-success btn-sm" data-click="saveModuleForm" data-click-args="${actionArgs(sid, mod, formId)}">
                                💾 Sauvegarder
                            </button>
                        ` : ''}
                        ${mod === 'moduleEmbedManager' ? `
                        <button class="btn btn-primary btn-sm" data-click="publishEmbeds" data-click-args="${actionArgs(sid)}">
                            📢 Publier
                        </button>
                        ` : ''}
                    </div>
                </div>
                ${schema
                ? renderSchemaForm(formId, schema,
                    schema.directValue ? { [mod]: modConfig } : modConfig,
                    { excludeEnabled: true, module: mod, serverId: sid })
                : (Object.keys(modConfig).length === 0
                    ? `<div class="empty-state">
                            <h3>Configuration vide</h3>
                            <p>Le bouton « JSON » permet d'ajouter des paramètres.</p>
                        </div>`
                    : renderConfigPreview(modConfig)
                )
            }
            </div>`)}

            ${raw(moduleCardsHtml(mod, sid, { modConfig }))}
            ${raw(schema && !schema.directValue ? renderExtraKeysCard(schema, modConfig) : '')}
        `);
}

export function renderExtraKeysCard(schema, config) {
    const schemaKeys = new Set(Object.keys(schema.fields || {}));
    const extraKeys = Object.keys(config).filter(k => !schemaKeys.has(k));
    if (extraKeys.length === 0) return '';
    return `
            <div class="u-mt-16 card">
                <div class="card-header">
                    <div>
                        <div class="card-title">⚠️ Paramètres supplémentaires</div>
                        <div class="card-subtitle">Clés présentes dans la config mais pas dans le schéma</div>
                    </div>
                </div>
                <div class="kv-grid">
                    ${extraKeys.map(key => String(html`
                        <div class="u-c-warning kv-key">${key}</div>
                        <div class="kv-value"><input type="text" value="${JSON.stringify(config[key])}" readonly></div>
                    `)).join('')}
                </div>
            </div>
        `;
}

export async function editModuleConfigJson(serverId, moduleName) {
    const server = state.servers?.[serverId];
    const modConfig = server?.config?.[moduleName] || {};
    document.getElementById('modal-overlay').querySelector('.modal-body').innerHTML = `
            <textarea class="json-editor" id="json-editor" spellcheck="false"></textarea>
            <div class="json-error" id="json-error"></div>
        `;
    openModal(`${moduleName} — ${server?.name || serverId}`, modConfig, async (newData) => {
        const result = await api(`/api/servers/${serverId}/modules/${moduleName}`, {
            method: 'PUT',
            body: JSON.stringify({ config: newData }),
        });
        const syncSuffix = commandSyncSuffix(result);
        const syncFailed = !!(result?.commandSync && !result.commandSync.synced);
        if (result?.reload?.reloaded && !result.reload.error) {
            toast(`Configuration sauvegardée et extension rechargée !${syncSuffix}`,
                syncFailed ? 'warning' : 'success');
        } else if (result?.reload?.skipped || !result?.reload) {
            toast(`Configuration sauvegardée !${syncSuffix}`, syncFailed ? 'warning' : 'success');
        } else {
            toast(`Configuration sauvegardée, rechargement échoué : ${result.reload.error}`, 'warning');
        }
        await loadServers();
        if (isDeveloper()) await loadConfig();
        render();
    });
}

registerActions({
    editModuleConfigJson,
});
