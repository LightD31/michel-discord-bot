// « Mon espace », P47: a Tricount group's expenses under its balances. The
// latest ones, « Voir tout », « Ajouter une dépense » (the group's members as a
// picker), « Modifier » / « Supprimer » on the member's own, and the group's
// recurring expenses with « Arrêter » on theirs (src/webui/routes/me_tricount.py,
// which checks each rule as the commands do).
import { EL, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { setDirty } from '../core/dirty.js';
import { html, raw } from '../core/html.js';
import { SPINNER } from '../ui/card.js';
import { askConfirm } from '../ui/confirm.js';
import { toast } from '../ui/toast.js';

const FREQUENCIES = {
    daily: 'tous les jours',
    weekly: 'toutes les semaines',
    monthly: 'tous les mois',
    yearly: 'tous les ans',
};

// sid → gid → { data, all, editing }: the groups whose expenses are open.
const open = {};
let reloadServer = async () => {};
export function onTricountChange(fn) { reloadServer = fn; }

const url = (sid, gid, rest = '') =>
    `/api/me/servers/${encodeURIComponent(sid)}/tricount/${encodeURIComponent(gid)}${rest}`;

export function money(cents, currency) {
    const amount = (cents / 100).toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return `${amount} ${currency || '€'}`;
}

function day(iso) {
    return iso ? new Date(iso).toLocaleDateString('fr-FR', { timeZone: 'Europe/Paris', day: 'numeric', month: 'short' }) : '';
}

function opened(sid, gid) {
    return open[sid]?.[gid];
}

// The button under a group's balances, and its panel once open.
export function expensesHtml(sid, gid) {
    const panel = opened(sid, gid);
    return html`
        <div class="me-actions me-actions-start">
            <button type="button" class="btn btn-ghost btn-sm" aria-expanded="${String(!!panel)}"
                data-click="meToggleExpenses" data-click-args="${actionArgs(sid, gid)}">${panel ? 'Masquer les dépenses' : '🧾 Dépenses'}</button>
        </div>
        <div class="me-expenses" id="me-expenses-${gid}" ${panel ? '' : 'hidden'}>${panel ? panelHtml(sid, gid, panel) : ''}</div>`;
}

function panelHtml(sid, gid, panel) {
    const data = panel.data;
    if (!data) return raw(SPINNER);
    const name = id => data.names[id] || 'un membre';
    const cur = data.currency;
    const rows = data.expenses.map(e => panel.editing === e.id ? editFormHtml(sid, gid, data, e) : html`
        <li class="me-row">
            <div class="me-row-main">
                <div class="me-row-title">${e.transfer ? '↔️ ' : ''}${e.description} · ${money(e.cents, cur)}</div>
                <p class="me-row-sub">${e.transfer
                    ? `${name(e.payer)} → ${name(e.recipient)}`
                    : `Payé par ${name(e.payer)} · ${e.category} · partagé à ${e.shared}`} · ${day(e.date)}</p>
            </div>
            ${e.mine && html`<div class="me-row-actions">
                <button type="button" class="btn btn-ghost btn-sm" data-click="meEditExpense" data-click-args="${actionArgs(sid, gid, e.id)}"
                    aria-label="Modifier la dépense « ${e.description} »">✏️</button>
                <button type="button" class="btn btn-ghost btn-sm btn-ghost-danger" data-click="meDeleteExpense" data-click-args="${actionArgs(sid, gid, e.id, e.description, EL)}"
                    aria-label="Supprimer la dépense « ${e.description} »">🗑️</button>
            </div>`}
        </li>`);
    const more = !panel.all && data.total > data.expenses.length;
    const recurring = data.recurring.length > 0 && html`
        <div class="me-row-title">🔁 Dépenses récurrentes</div>
        <ul class="me-list">${data.recurring.map(r => html`
            <li class="me-row">
                <div class="me-row-main">
                    <div class="me-row-title">${r.description} · ${money(r.cents, cur)}</div>
                    <p class="me-row-sub">${FREQUENCIES[r.frequency] || r.frequency} · payé par ${name(r.payer)} · prochaine le ${day(r.nextRun)}</p>
                </div>
                ${r.mine && html`<div class="me-row-actions">
                    <button type="button" class="btn btn-ghost btn-sm btn-ghost-danger" data-click="meStopRecurring" data-click-args="${actionArgs(sid, gid, r.id, r.description, EL)}">Arrêter</button>
                </div>`}
            </li>`)}</ul>`;
    return html`
        ${data.expenses.length
            ? html`<ul class="me-list">${rows}</ul>`
            : html`<p class="me-empty">Aucune dépense pour l'instant.</p>`}
        ${more && html`<button type="button" class="btn btn-ghost btn-sm" data-click="meAllExpenses" data-click-args="${actionArgs(sid, gid)}">Voir tout (${data.total})</button>`}
        ${panel.editing === 'new'
            ? addFormHtml(sid, gid, data)
            : html`<div class="me-actions me-actions-start"><button type="button" class="btn btn-primary btn-sm" data-click="meNewExpense" data-click-args="${actionArgs(sid, gid)}">+ Ajouter une dépense</button></div>`}
        ${recurring}`;
}

function payerSelect(id, data, selected) {
    return html`<select class="form-input" id="${id}">${data.members.map(m =>
        html`<option value="${m}" ${m === selected ? 'selected' : ''}>${data.names[m] || m}</option>`)}</select>`;
}

function addFormHtml(sid, gid, data) {
    return html`
        <div class="me-form" id="me-exp-form-${gid}">
            <label class="form-label" for="me-exp-amount-${gid}">Montant (${data.currency})</label>
            <input type="number" class="form-input" id="me-exp-amount-${gid}" min="0.01" step="0.01" inputmode="decimal">
            <label class="form-label" for="me-exp-desc-${gid}">Description</label>
            <input type="text" class="form-input" id="me-exp-desc-${gid}" maxlength="100" placeholder="Courses, plein d'essence…">
            <label class="form-label" for="me-exp-cat-${gid}">Catégorie</label>
            <input type="text" class="form-input" id="me-exp-cat-${gid}" maxlength="50" list="me-exp-cats-${gid}" value="Autre">
            <datalist id="me-exp-cats-${gid}">${data.categories.map(c => html`<option value="${c}"></option>`)}</datalist>
            <label class="form-label" for="me-exp-payer-${gid}">Qui a payé</label>
            ${payerSelect(`me-exp-payer-${gid}`, data, data.self)}
            <fieldset class="me-share">
                <legend class="form-label">Partagée entre</legend>
                ${data.members.map(m => html`<label class="me-check"><input type="checkbox" class="me-exp-share" value="${m}" checked> ${data.names[m] || m}</label>`)}
            </fieldset>
            <div class="me-actions">
                <button type="button" class="btn btn-ghost btn-sm" data-click="meCancelExpense" data-click-args="${actionArgs(sid, gid)}">Annuler</button>
                <button type="button" class="btn btn-primary btn-sm" data-click="meSaveExpense" data-click-args="${actionArgs(sid, gid, '', EL)}">Ajouter</button>
            </div>
        </div>`;
}

function editFormHtml(sid, gid, data, e) {
    return html`
        <li class="me-form" id="me-exp-form-${gid}">
            <label class="form-label" for="me-exp-amount-${gid}">Montant (${data.currency})</label>
            <input type="number" class="form-input" id="me-exp-amount-${gid}" min="0.01" step="0.01" inputmode="decimal" value="${(e.cents / 100).toFixed(2)}">
            <label class="form-label" for="me-exp-desc-${gid}">Description</label>
            <input type="text" class="form-input" id="me-exp-desc-${gid}" maxlength="100" value="${e.description}">
            <label class="form-label" for="me-exp-payer-${gid}">Qui a payé</label>
            ${payerSelect(`me-exp-payer-${gid}`, data, e.payer)}
            <div class="me-actions">
                <button type="button" class="btn btn-ghost btn-sm" data-click="meCancelExpense" data-click-args="${actionArgs(sid, gid)}">Annuler</button>
                <button type="button" class="btn btn-primary btn-sm" data-click="meSaveExpense" data-click-args="${actionArgs(sid, gid, e.id, EL)}">Enregistrer</button>
            </div>
        </li>`;
}

function redraw(sid, gid) {
    const el = document.getElementById(`me-expenses-${gid}`);
    const panel = opened(sid, gid);
    if (!el || !panel) return;
    el.innerHTML = String(panelHtml(sid, gid, panel));
}

async function load(sid, gid) {
    const panel = opened(sid, gid);
    if (!panel) return;
    try {
        const data = await api(url(sid, gid, `/expenses${panel.all ? '?all=1' : ''}`));
        panel.data = data;
    } catch (e) {
        delete open[sid][gid];
        const el = document.getElementById(`me-expenses-${gid}`);
        if (el) el.hidden = true;
        return;
    }
    redraw(sid, gid);
}

// After the page is drawn again (a repayment, a change): read the open groups again.
export function loadOpenExpenses(sid) {
    for (const gid of Object.keys(open[sid] || {})) load(sid, gid);
}

export function meToggleExpenses(sid, gid) {
    open[sid] = open[sid] || {};
    if (open[sid][gid]) {
        delete open[sid][gid];
    } else {
        open[sid][gid] = { data: null, all: false, editing: null };
    }
    const el = document.getElementById(`me-expenses-${gid}`);
    const panel = opened(sid, gid);
    if (el) {
        el.hidden = !panel;
        el.innerHTML = panel ? String(raw(SPINNER)) : '';
        const btn = el.previousElementSibling?.querySelector('button');
        if (btn) {
            btn.textContent = panel ? 'Masquer les dépenses' : '🧾 Dépenses';
            btn.setAttribute('aria-expanded', String(!!panel));
        }
    }
    if (panel) load(sid, gid);
}

export function meAllExpenses(sid, gid) {
    const panel = opened(sid, gid);
    if (!panel) return;
    panel.all = true;
    load(sid, gid);
}

export function meNewExpense(sid, gid) {
    const panel = opened(sid, gid);
    if (!panel) return;
    panel.editing = 'new';
    redraw(sid, gid);
    document.getElementById(`me-exp-amount-${gid}`)?.focus();
}

export function meEditExpense(sid, gid, id) {
    const panel = opened(sid, gid);
    if (!panel) return;
    panel.editing = id;
    redraw(sid, gid);
    document.getElementById(`me-exp-amount-${gid}`)?.focus();
}

export function meCancelExpense(sid, gid) {
    const panel = opened(sid, gid);
    if (!panel) return;
    panel.editing = null;
    setDirty(false);
    redraw(sid, gid);
}

async function write(btn, target, options, success) {
    if (btn) btn.disabled = true;
    try {
        await api(target, options);
        toast(success, 'success');
        setDirty(false);
        return true;
    } catch (e) {
        if (btn) btn.disabled = false;
        return false;
    }
}

export async function meSaveExpense(sid, gid, id, btn) {
    const cents = Math.round(Number.parseFloat(document.getElementById(`me-exp-amount-${gid}`)?.value || '') * 100);
    const description = document.getElementById(`me-exp-desc-${gid}`)?.value.trim() || '';
    if (!Number.isInteger(cents) || cents < 1 || !description) {
        toast('Indique un montant positif et une description.', 'error');
        return;
    }
    const payer = document.getElementById(`me-exp-payer-${gid}`)?.value;
    let done;
    if (id) {
        done = await write(btn, url(sid, gid, `/expenses/${encodeURIComponent(id)}`),
            { method: 'PUT', body: JSON.stringify({ cents, description, payer }) }, 'Dépense modifiée.');
    } else {
        const form = document.getElementById(`me-exp-form-${gid}`);
        const participants = [...(form?.querySelectorAll('.me-exp-share:checked') || [])].map(el => el.value);
        if (!participants.length) {
            toast('Coche au moins un membre qui partage la dépense.', 'error');
            return;
        }
        const category = document.getElementById(`me-exp-cat-${gid}`)?.value.trim() || 'Autre';
        done = await write(btn, url(sid, gid, '/expenses'),
            { method: 'POST', body: JSON.stringify({ cents, description, category, payer, participants }) }, 'Dépense ajoutée.');
    }
    if (!done) return;
    opened(sid, gid).editing = null;
    await reloadServer(sid);  // the balances change; the open panels are read again
}

export async function meDeleteExpense(sid, gid, id, description, btn) {
    if (!(await askConfirm(`Supprimer la dépense « ${description} » ? Le bilan du groupe sera mis à jour.`,
        { title: 'Supprimer la dépense', confirm: 'Supprimer', danger: true }))) return;
    if (await write(btn, url(sid, gid, `/expenses/${encodeURIComponent(id)}`), { method: 'DELETE' }, 'Dépense supprimée.')) {
        await reloadServer(sid);
    }
}

export async function meStopRecurring(sid, gid, id, description, btn) {
    if (!(await askConfirm(`« ${description} » ne sera plus ajoutée toute seule. Les dépenses déjà ajoutées restent.`,
        { title: 'Arrêter la récurrence', confirm: 'Arrêter', danger: true }))) return;
    if (await write(btn, url(sid, gid, `/recurring/${encodeURIComponent(id)}/stop`), { method: 'POST' }, 'Récurrence arrêtée.')) {
        load(sid, gid);
    }
}

registerActions({
    meAllExpenses,
    meCancelExpense,
    meDeleteExpense,
    meEditExpense,
    meNewExpense,
    meSaveExpense,
    meStopRecurring,
    meToggleExpenses,
});
