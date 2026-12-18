// « Mon espace », P47: the member's ZUnivers and Spotify reminders, their
// suggestions and their giveaways. ZUnivers and Spotify keep their reminders in
// the bot's memory, so their cards read their own route once shown
// (src/webui/routes/me_modules.py); the suggestions and giveaways come with the
// server's overview. Every request acts on the session's own user.
import { EL, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { setDirty } from '../core/dirty.js';
import { html, raw } from '../core/html.js';
import { SPINNER } from '../ui/card.js';
import { askConfirm } from '../ui/confirm.js';
import { toast } from '../ui/toast.js';

const base = sid => `/api/me/servers/${encodeURIComponent(sid)}`;
const KINDS = { NORMAL: 'Normal', HARDCORE: 'Hardcore', BOTH: 'Les deux' };
const STATUS = {
    pending: '🟦 En attente',
    approved: '✅ Approuvée',
    denied: '❌ Refusée',
    implemented: '🚀 Implémentée',
};
const HOURS = Array.from({ length: 24 }, (_, h) => h);

// Set by the page: reloads the server's overview after a change it shows.
let reloadServer = async () => {};
export function onServerChange(fn) { reloadServer = fn; }

function lazyCard(id, title) {
    return html`<div class="card me-card" id="${id}"><div class="card-title">${title}</div>
        <div id="${id}-body">${raw(SPINNER)}</div></div>`;
}

async function fill(id, url, render) {
    const el = document.getElementById(`${id}-body`);
    if (!el) return;
    let data;
    try {
        data = await api(url, { quiet: true });
    } catch (e) {
        el.innerHTML = String(html`<p class="me-empty">Indisponible pour le moment : réessaie dans un instant.</p>`);
        return;
    }
    if (document.getElementById(`${id}-body`) === el) el.innerHTML = String(render(data));
}

// "20:30" from <input type="time">, or null.
function readTime(id) {
    const [hour, minute] = (document.getElementById(id)?.value || '').split(':').map(Number);
    return Number.isInteger(hour) && Number.isInteger(minute) ? { hour, minute } : null;
}

async function send(btn, url, options, success) {
    if (btn) btn.disabled = true;
    try {
        const result = await api(url, options);
        if (success) toast(success, 'success');
        setDirty(false);
        return result ?? true;
    } catch (e) {
        return null;  // said by api()
    } finally {
        if (btn) btn.disabled = false;
    }
}

function timeRow(label, removeAction, args, aria) {
    return html`<li class="me-row">
        <div class="me-row-main"><div class="me-row-title">${label}</div></div>
        <div class="me-row-actions">
            <button type="button" class="btn btn-ghost btn-sm btn-ghost-danger" data-click="${removeAction}"
                data-click-args="${args}" aria-label="${aria}">🗑️</button>
        </div>
    </li>`;
}

// ── ZUnivers ──────────────────────────────────────
export function zuniversCardHtml() {
    return lazyCard('me-zunivers', '🃏 ZUnivers');
}

export function zuniversBodyHtml(sid, data) {
    const ninja = data.ninja;
    const requests = data.requests;
    const reminders = data.reminders.length
        ? html`<ul class="me-list">${data.reminders.map(r => timeRow(`${r.time} · ${KINDS[r.type]}`, 'meZuniversRemove',
            actionArgs(sid, r.at, r.type, EL), `Retirer le rappel ${KINDS[r.type]} de ${r.time}`))}</ul>`
        : html`<p class="me-empty">Aucun rappel : Michel·le t'écrit en MP si ton /journa n'est pas fait.</p>`;
    const ninjaForm = ninja.available && html`
        <div class="me-form">
            <label class="me-check"><input type="checkbox" id="me-zu-ninja" ${ninja.enabled ? 'checked' : ''}>
                Ajouter à mes rappels le lien vers mon plan ZUnivers Ninja</label>
            ${ninja.strategies.length > 0 && html`
                <label class="form-label" for="me-zu-strategy">Stratégie du lien</label>
                <select class="form-input" id="me-zu-strategy">
                    <option value="">Par défaut (celle de ZUnivers Ninja)</option>
                    ${ninja.strategies.map(st => html`<option value="${st.id}" ${st.id === ninja.strategy ? 'selected' : ''}>${st.label}</option>`)}
                </select>`}
            <div class="me-actions">
                <button type="button" class="btn btn-ghost btn-sm" data-click="meZuniversNinja" data-click-args="${actionArgs(sid, EL)}">Enregistrer le lien</button>
            </div>
        </div>`;
    const hourOptions = selected => HOURS.map(h => html`<option value="${h}" ${h === selected ? 'selected' : ''}>${h}h</option>`);
    const requestsBlock = requests.available && html`
        <div class="me-group">
            <div class="me-row-title">📼 !request sur ZeratoR 24/7</div>
            ${requests.status && html`<p class="me-row-sub">${requests.status}</p>`}
            <p class="me-row-sub">${requests.subscribed
                ? `Tu reçois un MP quand les !request s'ouvrent, ${requests.hours} (heure de Paris).`
                : 'Reçois un MP quand les !request s\'ouvrent.'}</p>
            <div class="me-form">
                <label class="me-check"><input type="checkbox" id="me-zu-allday" ${requests.start === null ? 'checked' : ''}> Toute la journée</label>
                <div class="me-inline">
                    <label class="form-label" for="me-zu-start">De</label>
                    <select class="form-input" id="me-zu-start">${hourOptions(requests.start ?? 9)}</select>
                    <label class="form-label" for="me-zu-end">à</label>
                    <select class="form-input" id="me-zu-end">${hourOptions(requests.end ?? 23)}</select>
                </div>
                <div class="me-actions">
                    ${requests.subscribed && html`<button type="button" class="btn btn-ghost btn-sm btn-ghost-danger" data-click="meZuniversStopRequests" data-click-args="${actionArgs(sid, EL)}">Arrêter</button>`}
                    <button type="button" class="btn btn-primary btn-sm" data-click="meZuniversRequests" data-click-args="${actionArgs(sid, EL)}">${requests.subscribed ? 'Enregistrer' : 'Activer'}</button>
                </div>
            </div>
        </div>`;
    return html`
        <div class="me-row-title">Rappels /journa</div>
        ${reminders}
        <div class="me-form">
            <div class="me-inline">
                <label class="form-label" for="me-zu-time">À</label>
                <input type="time" class="form-input" id="me-zu-time" value="20:00">
                <label class="form-label" for="me-zu-type">Type</label>
                <select class="form-input" id="me-zu-type">${Object.entries(KINDS).map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>
            </div>
            <div class="me-actions">
                <button type="button" class="btn btn-primary btn-sm" data-click="meZuniversAdd" data-click-args="${actionArgs(sid, EL)}">+ Ajouter le rappel</button>
            </div>
        </div>
        ${ninjaForm}
        ${requestsBlock}`;
}

export function loadMeZunivers(sid) {
    return fill('me-zunivers', `${base(sid)}/zunivers`, data => zuniversBodyHtml(sid, data));
}

export async function meZuniversAdd(sid, btn) {
    const time = readTime('me-zu-time');
    if (!time) { toast('Choisis une heure.', 'error'); return; }
    const type = document.getElementById('me-zu-type')?.value || 'NORMAL';
    const done = await send(btn, `${base(sid)}/zunivers/reminders`, { method: 'POST', body: JSON.stringify({ ...time, type }) });
    if (done) {
        toast(`Rappel ajouté à ${done.time}.`, 'success');
        loadMeZunivers(sid);
    }
}

export async function meZuniversRemove(sid, at, type, btn) {
    const url = `${base(sid)}/zunivers/reminders?at=${encodeURIComponent(at)}&type=${encodeURIComponent(type)}`;
    if (await send(btn, url, { method: 'DELETE' }, 'Rappel retiré.')) loadMeZunivers(sid);
}

export async function meZuniversNinja(sid, btn) {
    const body = {
        enabled: !!document.getElementById('me-zu-ninja')?.checked,
        strategy: document.getElementById('me-zu-strategy')?.value || null,
    };
    if (await send(btn, `${base(sid)}/zunivers/ninja`, { method: 'PUT', body: JSON.stringify(body) },
        body.enabled ? 'Tes rappels auront le lien vers ton plan.' : 'Tes rappels n\'auront plus le lien.')) {
        loadMeZunivers(sid);
    }
}

export async function meZuniversRequests(sid, btn) {
    const allDay = !!document.getElementById('me-zu-allday')?.checked;
    const body = allDay ? { start: null, end: null } : {
        start: Number(document.getElementById('me-zu-start')?.value),
        end: Number(document.getElementById('me-zu-end')?.value),
    };
    const done = await send(btn, `${base(sid)}/zunivers/requests`, { method: 'PUT', body: JSON.stringify(body) });
    if (done) {
        toast(`Tu recevras un MP quand les !request s'ouvrent, ${done.hours}.`, 'success');
        loadMeZunivers(sid);
    }
}

export async function meZuniversStopRequests(sid, btn) {
    if (await send(btn, `${base(sid)}/zunivers/requests`, { method: 'DELETE' }, 'Rappels !request arrêtés.')) {
        loadMeZunivers(sid);
    }
}

// ── Spotify ───────────────────────────────────────
export function spotifyCardHtml() {
    return lazyCard('me-spotify', '🎵 Vote du jour');
}

export function spotifyBodyHtml(sid, data) {
    if (!data.dailyVote) {
        return html`<p class="me-empty">Pas de vote quotidien sur ce serveur pour l'instant.</p>`;
    }
    return html`
        <p class="me-row-sub">Michel·le t'écrit en MP, à l'heure dite, si tu n'as pas encore voté pour la chanson du jour.</p>
        ${data.reminders.length
            ? html`<ul class="me-list">${data.reminders.map(r => timeRow(r.time, 'meSpotifyRemove', actionArgs(sid, r.at, EL), `Retirer le rappel de ${r.time}`))}</ul>`
            : html`<p class="me-empty">Aucun rappel de vote.</p>`}
        <div class="me-inline">
            <label class="form-label" for="me-spotify-time">À</label>
            <input type="time" class="form-input" id="me-spotify-time" value="18:00">
            <button type="button" class="btn btn-primary btn-sm" data-click="meSpotifyAdd" data-click-args="${actionArgs(sid, EL)}">+ Ajouter le rappel</button>
        </div>`;
}

export function loadMeSpotify(sid) {
    return fill('me-spotify', `${base(sid)}/spotify`, data => spotifyBodyHtml(sid, data));
}

export async function meSpotifyAdd(sid, btn) {
    const time = readTime('me-spotify-time');
    if (!time) { toast('Choisis une heure.', 'error'); return; }
    const done = await send(btn, `${base(sid)}/spotify/reminders`, { method: 'POST', body: JSON.stringify(time) });
    if (done) {
        toast(`Rappel défini à ${done.time}.`, 'success');
        loadMeSpotify(sid);
    }
}

export async function meSpotifyRemove(sid, at, btn) {
    const url = `${base(sid)}/spotify/reminders?at=${encodeURIComponent(at)}`;
    if (await send(btn, url, { method: 'DELETE' }, 'Rappel retiré.')) loadMeSpotify(sid);
}

// ── My suggestions ────────────────────────────────
export function suggestionsCardHtml(data, unavailable) {
    const items = data.suggestions || [];
    const inner = unavailable || (items.length ? html`<ul class="me-list">${items.map(s => html`
        <li class="me-row">
            <div class="me-row-main">
                <div class="me-row-title">#${s.number} ${s.title}</div>
                <p class="me-row-sub">${STATUS[s.status] || s.status} · 👍 ${s.up} · 👎 ${s.down}${s.jumpUrl && html` · <a href="${s.jumpUrl}" target="_blank" rel="noopener noreferrer">le message</a>`}</p>
                ${s.reason && html`<p class="me-row-sub">Raison : ${s.reason}</p>`}
            </div>
        </li>`)}</ul>`
        : html`<p class="me-empty">Aucune suggestion : propose une idée avec <code>/suggerer</code>.</p>`);
    return html`<div class="card me-card" id="me-suggestions"><div class="card-title">💡 Mes suggestions</div>${inner}</div>`;
}

// ── My giveaways ──────────────────────────────────
function endLabel(iso) {
    return new Date(iso).toLocaleString('fr-FR', { timeZone: 'Europe/Paris', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
}

export function giveawaysCardHtml(sid, data, unavailable) {
    const items = data.giveaways || [];
    const row = g => html`
        <li class="me-row">
            <div class="me-row-main">
                <div class="me-row-title">${g.won ? '🏆 ' : ''}${g.prize}</div>
                <p class="me-row-sub">${g.won
                    ? `Gagné · tiré le ${endLabel(g.endsAt)}`
                    : `${g.open ? 'Tirage' : 'Clos'} le ${endLabel(g.endsAt)} · ${g.entrants} participant${g.entrants > 1 ? 's' : ''}`}
                    · <a href="${g.jumpUrl}" target="_blank" rel="noopener noreferrer">l'annonce</a></p>
            </div>
            ${g.open && !g.won && html`<div class="me-row-actions">
                <button type="button" class="btn btn-ghost btn-sm" data-click="meGiveawayLeave" data-click-args="${actionArgs(sid, g.messageId, g.prize, EL)}">Me retirer</button>
            </div>`}
        </li>`;
    const inner = unavailable || (items.length
        ? html`<ul class="me-list">${items.map(row)}</ul>`
        : html`<p class="me-empty">Aucun giveaway en cours ni gagné : participe avec le bouton de son annonce.</p>`);
    return html`<div class="card me-card" id="me-giveaways"><div class="card-title">🎉 Mes giveaways</div>${inner}</div>`;
}

export async function meGiveawayLeave(sid, messageId, prize, btn) {
    if (!(await askConfirm(`Tu ne participeras plus au giveaway « ${prize} ». Tu pourras revenir avec le bouton de son annonce tant qu'il est ouvert.`,
        { title: 'Me retirer', confirm: 'Me retirer', danger: true }))) return;
    const done = await send(btn, `${base(sid)}/giveaways/${encodeURIComponent(messageId)}/leave`, { method: 'POST' });
    if (done) {
        toast(done.withdrawn ? 'Ta participation est retirée.' : 'Tu ne participais pas.', 'success');
        await reloadServer(sid);
    }
}

registerActions({
    meGiveawayLeave,
    meSpotifyAdd,
    meSpotifyRemove,
    meZuniversAdd,
    meZuniversNinja,
    meZuniversRemove,
    meZuniversRequests,
    meZuniversStopRequests,
});
