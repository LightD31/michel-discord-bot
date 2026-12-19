// The copies of a server's playlist on Spotify, YouTube and Deezer: the YouTube
// account is connected here, like the Spotify one (spotify-auth.js); Deezer's
// arl cookie is a module setting.
import { html } from '../core/html.js';
import { EL, EVENT, VALUE, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { SPINNER, cardHtml } from '../ui/card.js';
import { closeModal, showModal } from '../ui/modal.js';
import { registerModuleCard } from '../ui/module-cards.js';
import { toast } from '../ui/toast.js';

function when(iso) {
    return iso ? new Date(iso).toLocaleString('fr-FR') : '';
}

function badge(s) {
    if (!s.enabled) return html`<span class="u-c-text-muted">○ Désactivée</span>`;
    if (!s.configured) return html`<span class="u-c-warning">○ Réglages manquants</span>`;
    if (!s.connected) return html`<span class="u-c-warning">○ Non connecté</span>`;
    if (s.paused_until && new Date(s.paused_until) > new Date()) {
        return html`<span class="u-c-warning">⏸ Quota épuisé, reprise le ${when(s.paused_until)}</span>`;
    }
    if (s.last_error) return html`<span class="u-c-danger">⚠ Erreur</span>`;
    if (!s.playlist_url) return html`<span class="u-c-warning">⏳ Première copie au prochain passage</span>`;
    return html`<span class="u-c-success">● À jour ou en cours</span>`;
}

function missingHelp(s) {
    if (s.configured || s.service === 'spotify') return '';  // Spotify's has its own card
    return s.service === 'youtube'
        ? html`<div class="u-c-text-muted u-fs-0_85rem">Renseigne le Client ID et le code secret Google dans les réglages, enregistre, puis connecte le compte.</div>`
        : html`<div class="u-c-text-muted u-fs-0_85rem">Renseigne le cookie arl de Deezer dans les réglages, puis enregistre.</div>`;
}

function serviceHtml(serverId, s, callbackUrl) {
    const youtube = s.service === 'youtube';
    const missing = s.unmatched_count - s.unmatched.length;
    return html`
        <div class="u-p-12">
            <div class="u-d-flex u-jc-space-between u-ai-center u-mb-8">
                <div><strong>${s.name}</strong> · ${badge(s)}</div>
                ${youtube && s.configured && html`<button class="${s.connected ? 'btn btn-ghost btn-sm' : 'btn btn-primary btn-sm'}"
                        data-click="startYoutubeAuth" data-click-args="${actionArgs(serverId)}">${s.connected ? '🔄 Reconnecter' : '🔌 Connecter YouTube'}</button>`}
            </div>
            ${missingHelp(s)}
            <div class="u-fs-0_9rem u-lh-1_6">
                ${s.account && html`<div><strong>Compte :</strong> ${s.account}</div>`}
                ${s.playlist_url && html`<div><strong>Playlist :</strong> <a href="${s.playlist_url}" target="_blank" rel="noopener noreferrer">${s.playlist_url}</a></div>`}
                ${s.enabled && s.service !== 'spotify' && html`<div><strong>Titres :</strong> ${s.found} trouvés sur ${s.tracks}${s.pending ? `, ${s.pending} à chercher` : ''}${s.unmatched_count ? `, ${s.unmatched_count} introuvables` : ''}</div>`}
                ${s.synced_at && html`<div><strong>Dernière copie complète :</strong> ${when(s.synced_at)}</div>`}
                ${s.last_error && html`<div class="u-c-danger"><strong>Dernière erreur</strong> (${when(s.last_error.at)}) : ${s.last_error.message}</div>`}
            </div>
            ${s.unmatched.length > 0 && html`
                <details class="u-mt-8 u-fs-0_85rem">
                    <summary>Titres introuvables sur ${s.name} (cherchés à nouveau chaque semaine, ou choisis-les toi-même)</summary>
                    <ul class="mirror-unmatched">${s.unmatched.map(t => html`<li>
                        <span>${trackLabel(t)}</span>
                        <button class="btn btn-ghost btn-sm" data-click="pickMirrorMatch"
                            data-click-args="${actionArgs(serverId, s.service, t.spotify_id, trackLabel(t))}">🔎 Choisir…</button>
                    </li>`)}</ul>
                    ${missing > 0 && html`<div class="u-c-text-muted">… et ${missing} autres (dans « Tous les titres »).</div>`}
                </details>`}
            ${s.enabled && s.tracks > 0 && s.service !== 'spotify' && html`
                <div class="u-mt-8">
                    <button class="btn btn-ghost btn-sm" data-click="showMirrorTracks"
                        data-click-args="${actionArgs(serverId, s.service, s.name)}">📋 Tous les titres…</button>
                </div>`}
            ${youtube && callbackUrl && html`
                <div class="u-mt-8 u-p-8 u-bg-bg-primary u-br-6 u-fs-0_8rem u-c-text-muted">
                    URI de redirection à autoriser dans le client OAuth Google :
                    <code class="u-us-all">${callbackUrl}</code>
                </div>`}
            ${youtube && !callbackUrl && html`
                <div class="u-mt-8 u-c-warning u-fs-0_85rem">Renseigne d'abord l'URL du dashboard (webui.baseUrl) pour pouvoir connecter YouTube.</div>`}
        </div>`;
}

function trackLabel(t) {
    const artists = (t.artists || []).join(', ');
    return artists ? `${t.name} — ${artists}` : t.name;
}

function duration(seconds) {
    if (!Number.isFinite(seconds)) return '';
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

// ── The dialog ─────────────────────────────────────────
// One at a time: the list of every track, or the candidates for one of them.

function openDialog(title, body) {
    document.getElementById('modal-title').textContent = title;
    document.getElementById('modal-save-btn').hidden = true;
    document.getElementById('modal-overlay').querySelector('.modal-body').innerHTML = body;
    showModal();
}

function dialogBody() {
    return document.getElementById('modal-overlay').querySelector('.modal-body');
}

const STATUS = {
    found: '✅',
    unmatched: '❌ introuvable',
    pending: '⏳ pas encore cherché',
};

function tracksHtml(sid, service, name, tracks) {
    return html`
        <p class="history-intro">${tracks.length} titres. Ceux choisis à la main (✋) ne sont plus cherchés par le bot ;
            un changement est appliqué au prochain passage (10 minutes au plus).</p>
        <div class="mirror-search">
            <input type="search" class="form-input" placeholder="Filtrer par titre ou artiste" aria-label="Filtrer les titres"
                data-input="filterMirrorTracks" data-input-args="${actionArgs(VALUE)}">
        </div>
        <ul class="mirror-list">${tracks.map(t => html`
            <li class="mirror-row" data-search="${trackLabel(t).toLowerCase()}">
                <div class="mirror-row-main">
                    <div class="mirror-row-title">${trackLabel(t)}</div>
                    <div class="mirror-row-meta">${STATUS[t.status] || ''}${t.manual ? ' ✋ choisi à la main' : ''}</div>
                </div>
                <div class="mirror-row-actions">
                    ${t.target_url && html`<a href="${t.target_url}" target="_blank" rel="noopener noreferrer">Écouter ↗</a>`}
                    <button class="btn btn-ghost btn-sm" data-click="pickMirrorMatch"
                        data-click-args="${actionArgs(sid, service, t.spotify_id, trackLabel(t))}">${t.status === 'found' ? 'Changer…' : 'Choisir…'}</button>
                </div>
            </li>`)}</ul>`;
}

export async function showMirrorTracks(sid, service, name) {
    openDialog(`📋 Titres copiés sur ${name}`, SPINNER);
    try {
        const data = await api(`/api/servers/${encodeURIComponent(sid)}/spotify/mirror/${encodeURIComponent(service)}/tracks`);
        dialogBody().innerHTML = tracksHtml(sid, service, name, data.tracks || []);
    } catch (e) {
        closeModal();
    }
}

export function filterMirrorTracks(value) {
    const wanted = String(value || '').trim().toLowerCase();
    for (const row of dialogBody().querySelectorAll('.mirror-row[data-search]')) {
        row.hidden = Boolean(wanted) && !row.dataset.search.includes(wanted);
    }
}

function candidateKind(c) {
    if (c.official && !c.video) return '🎵 titre du catalogue';
    if (c.official) return '🎬 clip officiel';
    return '👤 mise en ligne d\'un membre';
}

function candidatesHtml(sid, service, spotifyId, label, data) {
    const name = service === 'youtube' ? 'YouTube' : 'Deezer';
    const list = data.candidates || [];
    return html`
        <p class="history-intro">Pour <strong>${label}</strong>. En vert, ce que le bot aurait pu choisir ; écoute avant d'utiliser.</p>
        <div class="mirror-search">
            <input type="search" class="form-input" id="mirror-query" value="${data.query || ''}" aria-label="Recherche sur ${name}"
                data-keydown="searchMirrorMatchKey" data-keydown-args="${actionArgs(EVENT, sid, service, spotifyId, label)}">
            <button class="btn btn-primary btn-sm" data-click="searchMirrorMatch"
                data-click-args="${actionArgs(sid, service, spotifyId, label)}">🔎 Chercher</button>
        </div>
        ${list.length === 0 && html`<p class="history-empty">Aucun résultat : essaie d'autres mots.</p>`}
        <ul class="mirror-list">${list.map(c => html`
            <li class="${c.recommended ? 'mirror-row mirror-recommended' : 'mirror-row'}">
                <div class="mirror-row-main">
                    <div class="mirror-row-title">${c.title}</div>
                    <div class="mirror-row-meta">${[(c.artists || []).join(', '), duration(c.duration_s), candidateKind(c)].filter(Boolean).join(' · ')}</div>
                </div>
                <div class="mirror-row-actions">
                    <a href="${c.url}" target="_blank" rel="noopener noreferrer">Écouter ↗</a>
                    <button class="btn btn-success btn-sm" data-click="useMirrorMatch"
                        data-click-args="${actionArgs(sid, service, spotifyId, c.target_id, EL)}">Utiliser</button>
                </div>
            </li>`)}</ul>
        <div class="u-mt-12">
            <button class="btn btn-ghost btn-sm" data-click="useMirrorMatch"
                data-click-args="${actionArgs(sid, service, spotifyId, null, EL)}">🚫 Pas sur ${name} : ne plus chercher</button>
        </div>`;
}

async function loadCandidates(sid, service, spotifyId, label, query) {
    const params = new URLSearchParams({ spotify_id: spotifyId });
    if (query) params.set('q', query);
    try {
        const data = await api(`/api/servers/${encodeURIComponent(sid)}/spotify/mirror/${encodeURIComponent(service)}/candidates?${params}`);
        dialogBody().innerHTML = candidatesHtml(sid, service, spotifyId, label, data);
        document.getElementById('mirror-query')?.focus();
    } catch (e) {
        closeModal();
    }
}

export async function pickMirrorMatch(sid, service, spotifyId, label) {
    openDialog(`🔎 Choisir sur ${service === 'youtube' ? 'YouTube' : 'Deezer'}`, SPINNER);
    await loadCandidates(sid, service, spotifyId, label, '');
}

export async function searchMirrorMatch(sid, service, spotifyId, label) {
    const query = document.getElementById('mirror-query')?.value.trim() || '';
    dialogBody().innerHTML = SPINNER;
    await loadCandidates(sid, service, spotifyId, label, query);
}

export function searchMirrorMatchKey(event, sid, service, spotifyId, label) {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    searchMirrorMatch(sid, service, spotifyId, label);
}

export async function useMirrorMatch(sid, service, spotifyId, targetId, btn) {
    if (btn) btn.disabled = true;
    try {
        await api(`/api/servers/${encodeURIComponent(sid)}/spotify/mirror/${encodeURIComponent(service)}/match`, {
            method: 'POST',
            body: JSON.stringify({ spotify_id: spotifyId, target_id: targetId }),
        });
    } catch (e) {
        if (btn) btn.disabled = false;
        return;
    }
    closeModal();
    toast(targetId ? 'Choix enregistré : la copie suit au prochain passage.' : 'Ce titre ne sera plus cherché.', 'success');
    loadSpotifyMirror(sid);
}

export function spotifyMirrorHtml(serverId, status) {
    if (status.error) {
        return html`<div class="u-p-12 u-c-danger u-fs-0_85rem">⚠ Impossible de lire l'état des copies : ${status.error}</div>`;
    }
    return html`${(status.services || []).map(s => serviceHtml(serverId, s, status.callback_url))}`;
}

export async function loadSpotifyMirror(serverId) {
    const container = document.getElementById('spotify-mirror');
    if (!container) return;
    let status;
    try {
        status = await api(`/api/servers/${encodeURIComponent(serverId)}/spotify/mirror`);
    } catch (e) {
        status = { error: String(e?.message || e) };
    }
    container.innerHTML = spotifyMirrorHtml(serverId, status || {});
}

export function startYoutubeAuth(serverId) {
    window.location.href = `/spotify/youtube/auth/start?guild=${encodeURIComponent(serverId)}`;
}

registerActions({
    filterMirrorTracks,
    pickMirrorMatch,
    searchMirrorMatch,
    searchMirrorMatchKey,
    showMirrorTracks,
    startYoutubeAuth,
    useMirrorMatch,
});

registerModuleCard('moduleSpotify', {
    order: 0.5,  // between the Spotify account (spotify-auth.js) and the statistics
    html: () => cardHtml({
        className: 'u-mt-16',
        bodyId: 'spotify-mirror',
        title: '🔁 Copies de la playlist',
        subtitle: 'La playlist du serveur, tenue à jour sur Spotify, YouTube (et YouTube Music) et Deezer. Les chansons s\'ajoutent sur Spotify ou ici, sur Discord.',
    }),
    load: loadSpotifyMirror,
});
