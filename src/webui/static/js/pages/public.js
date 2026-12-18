// The public XP and Spotify dashboards, and their links.
import { html, raw } from '../core/html.js';
import { EVENT, VALUE, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { render } from '../core/render.js';
import { state } from '../core/state.js';
import { XP_STATS_RANGES } from '../features/xp.js';
import { SPINNER } from '../ui/card.js';
import { askConfirm } from '../ui/confirm.js';
import { PLATFORM_LOGOS } from '../ui/platform-logos.js';
import { showModal } from '../ui/modal.js';
import { toast } from '../ui/toast.js';

// ── Public dashboards ─────────────────────────────
// /public/{token}/{xp|spotify}: read-only, no login. Same renderers as the
// module pages, fed by the unauthenticated /api/public/... endpoints
// (src/webui/routes/public.py). Opt-in per guild via `publicDashboard`;
// `token` is the guild's random secret, not its id.
export const PUBLIC_DASHBOARDS = {
    xp: { tab: '⭐ XP', title: 'Statistiques XP' },
    spotify: { tab: '🎵 Playlist', title: 'La playlist : liens d\'écoute et votes' },
};

export function parsePublicPath(pathname = location.pathname) {
    // Any /public/... path stays on the public page; the server decides
    // whether the token is valid (an old /public/{guild id} link gets the 404).
    const m = /^\/public\/([^/]+)(?:\/(xp|spotify))?\/?$/.exec(pathname);
    return m ? { token: m[1], kind: m[2] || null } : null;
}

// Like api(), minus the session handling and toasts: errors are rendered in place.
export async function publicApi(url) {
    const resp = await fetch(url);
    if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${resp.status}`);
    }
    return resp.json();
}

export async function initPublic(route) {
    state.publicView = { ...route, meta: null, error: null };
    render();
    try {
        state.publicView.meta = await publicApi(`/api/public/${route.token}`);
    } catch (e) {
        state.publicView.error = e.message || String(e);
    }
    const meta = state.publicView.meta;
    if (meta && !meta.dashboards.includes(state.publicView.kind)) {
        // /public/{token} or an unpublished kind: land on the first published one.
        state.publicView.kind = meta.dashboards[0];
        history.replaceState(null, '', `/public/${route.token}/${state.publicView.kind}`);
    }
    window.addEventListener('popstate', () => {
        const next = parsePublicPath();
        if (!next || !state.publicView?.meta?.dashboards.includes(next.kind)) {
            location.reload();
            return;
        }
        state.publicView.kind = next.kind;
        render();
    });
    render();
}

export function navigatePublic(event, kind) {
    // Let modified clicks (new tab, ...) through to the plain link.
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return true;
    event.preventDefault();
    if (state.publicView.kind !== kind) {
        history.pushState(null, '', `/public/${state.publicView.token}/${kind}`);
        state.publicView.kind = kind;
        render();
    }
    return false;
}

export function renderPublicPage() {
    const { meta, kind, error } = state.publicView;
    if (error) {
        document.title = 'Michel Bot';
        return String(html`<div class="public-page"><div class="empty-state">
                <div class="icon">🔒</div><h3>Page indisponible</h3>
                <p>${error}</p></div></div>`);
    }
    if (!meta) {
        return `<div class="public-page">${SPINNER}</div>`;
    }
    const dash = PUBLIC_DASHBOARDS[kind];
    document.title = `${meta.name} — ${dash.title}`;
    const iconUrl = meta.icon
        ? `https://cdn.discordapp.com/icons/${meta.id}/${encodeURIComponent(meta.icon)}.png?size=128`
        : null;
    const tabs = meta.dashboards.map(k => `
            <a class="public-tab ${k === kind ? 'active' : ''}" href="/public/${state.publicView.token}/${k}"
               data-click="navigatePublic" data-click-args="${actionArgs(EVENT, k)}">${PUBLIC_DASHBOARDS[k].tab}</a>`).join('');
    const body = kind === 'xp' ? `
            <div id="xp-season" hidden></div>
            <div class="card">
                <div class="card-header">
                    <div>
                        <div class="card-title">📊 Activité XP</div>
                        <div class="card-subtitle">Classement et activité du serveur, heures de Paris.</div>
                    </div>
                    <div class="card-actions">
                        <select class="u-w-150 form-input" aria-label="Période" data-change="setXpStatsRange" data-change-args="${actionArgs(meta.id, VALUE)}">
                            ${XP_STATS_RANGES.map(d => `<option value="${d}" ${state.xpStatsDays === d ? 'selected' : ''}>${d} jours</option>`).join('')}
                        </select>
                    </div>
                </div>
                <div id="xp-stats">
                    ${SPINNER}
                </div>
            </div>` : `
            <div class="card">
                <div class="card-header">
                    <div>
                        <div class="card-title">🎧 Écouter la playlist</div>
                        <div class="card-subtitle">La même playlist, sur la plateforme de ton choix.</div>
                    </div>
                </div>
                <div id="listen-links">
                    ${SPINNER}
                </div>
            </div>
            <div class="card">
                <div class="card-header">
                    <div>
                        <div class="card-title">📊 Playlist et votes</div>
                        <div class="card-subtitle">Playlist et votes tels que le bot les a enregistrés.</div>
                    </div>
                </div>
                <div id="spotify-stats" class="viz-root">
                    ${SPINNER}
                </div>
            </div>`;
    return String(html`
            <div class="public-page">
                <div class="public-header">
                    <div class="server-icon">
                        ${iconUrl ? html`<img src="${iconUrl}" alt="">` : (meta.name.charAt(0) || '?')}
                    </div>
                    <div>
                        <h1>${meta.name}</h1>
                        <p>${dash.title}</p>
                    </div>
                </div>
                ${raw(meta.dashboards.length > 1 ? `<nav class="public-tabs">${tabs}</nav>` : '')}
                ${raw(body)}
                <div class="public-footer">Michel Bot · données actualisées toutes les 5 minutes<br><a href="/terms" target="_blank" rel="noopener" hreflang="en">Conditions d'utilisation</a> · <a href="/privacy" target="_blank" rel="noopener" hreflang="en">Confidentialité</a></div>
            </div>
        `);
}

// Where to listen, atop the Spotify page: Spotify and each copy that isn't private. A copy still
// filling up says how many of the playlist's tracks it already has.
function listenCount(link) {
    const titles = n => `${n} titre${n > 1 ? 's' : ''}`;
    return link.tracks >= link.total ? titles(link.total) : `${link.tracks} sur ${titles(link.total)}`;
}

function platformLogo(service) {
    const logo = PLATFORM_LOGOS[service];
    return logo && html`<svg class="listen-logo" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path fill="${logo.color}" d="${logo.path}"></path></svg>`;
}

export function renderListenLinks(links) {
    if (!links.length) {
        return String(html`<p class="history-empty">Aucun lien pour l'instant.</p>`);
    }
    return String(html`<ul class="listen-links">${links.map(link => html`
            <li class="listen-item">
                <div class="listen-row">
                    ${platformLogo(link.service)}
                    <div class="listen-text">
                        <span class="listen-name">${link.name}</span>
                        <span class="listen-meta">${listenCount(link)}</span>
                    </div>
                    <a class="btn btn-primary btn-sm listen-play" href="${link.url}" target="_blank" rel="noopener noreferrer"
                        aria-label="Écouter sur ${link.name}">▶ Écouter</a>
                </div>
                ${link.other_url && html`<a class="listen-other" href="${link.other_url}" target="_blank" rel="noopener noreferrer">ou sur YouTube ↗</a>`}
            </li>`)}</ul>`);
}

export async function loadListenLinks(token) {
    const container = document.getElementById('listen-links');
    if (!container) return;
    try {
        const data = await publicApi(`/api/public/${token}/spotify/links`);
        container.innerHTML = renderListenLinks(data.links || []);
    } catch (e) {
        container.innerHTML = String(html`<p class="history-empty">${e.message || String(e)}</p>`);
    }
}

// Module page: the public link is a per-guild secret, fetched (and minted
// on first use) from the server, then shown in the modal.
export function publicPageButton(serverId, kind, modConfig) {
    if (!modConfig?.enabled || !modConfig?.publicDashboard) return '';
    return `<button class="btn btn-ghost btn-sm" data-click="showPublicLink" data-click-args="${actionArgs(serverId, kind)}"
                    title="Lien secret vers la page publique, accessible sans connexion">🌐 Page publique</button>`;
}

export async function showPublicLink(serverId, kind, rotate = false) {
    let data;
    try {
        data = await api(`/api/servers/${encodeURIComponent(serverId)}/public-dashboard${rotate ? '/rotate' : ''}`,
            { method: 'POST' });
    } catch (e) { return; /* handled by api() */ }
    if (!data) return;
    const url = `${location.origin}/public/${encodeURIComponent(data.token)}/${encodeURIComponent(kind)}`;
    const overlay = document.getElementById('modal-overlay');
    document.getElementById('modal-title').textContent = `🌐 Page publique — ${PUBLIC_DASHBOARDS[kind].title}`;
    document.getElementById('modal-save-btn').hidden = true;
    overlay.querySelector('.modal-body').innerHTML = String(html`
            <p class="u-c-text-secondary u-fs-13 u-mb-12">
                Toute personne disposant de ce lien peut consulter la page, sans connexion.
                Régénérer le lien désactive immédiatement l'ancien, pour toutes les pages publiques du serveur.
            </p>
            <div class="u-d-flex u-gap-8 u-wrap-wrap">
                <input id="public-link-url" class="u-fx-1 u-minw-220 form-input" readonly value="${url}" data-click="select-self" data-click-args="[{&quot;$&quot;:&quot;el&quot;}]">
                <button class="btn btn-primary btn-sm" data-click="copyPublicLink">📋 Copier</button>
                <a class="btn btn-ghost btn-sm" href="${url}" target="_blank" rel="noopener">Ouvrir ↗</a>
            </div>
            <div class="u-mt-16">
                <button class="btn btn-ghost btn-sm" data-click="rotatePublicLink" data-click-args="${actionArgs(serverId, kind)}">🔄 Régénérer le lien</button>
            </div>
        `);
    showModal();
    if (rotate) toast('Nouveau lien généré : l\'ancien ne fonctionne plus.', 'success');
}

export async function copyPublicLink() {
    const input = document.getElementById('public-link-url');
    if (!input) return;
    try {
        await navigator.clipboard.writeText(input.value);
        toast('Lien copié !', 'success');
    } catch (e) {
        input.select();
        toast('Copie impossible : sélectionne le lien et copie-le à la main.', 'warning');
    }
}

export async function rotatePublicLink(serverId, kind) {
    if (!(await askConfirm('Les liens déjà partagés vers les pages publiques du serveur cesseront de fonctionner.', { title: 'Régénérer le lien ?', confirm: 'Régénérer', danger: true }))) return;
    showPublicLink(serverId, kind, true);
}

registerActions({
    copyPublicLink,
    navigatePublic,
    rotatePublicLink,
    showPublicLink,
});
