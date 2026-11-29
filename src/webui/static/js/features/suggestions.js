// The suggestions board on its module page (P44): the staff decide as with the
// card's buttons in Discord; the reason, optional, goes to the author by DM.
import { EL, VALUE, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { html, raw } from '../core/html.js';
import { SPINNER, cardHtml, loadCard } from '../ui/card.js';
import { registerModuleCard } from '../ui/module-cards.js';
import { toast } from '../ui/toast.js';

const BODY = 'suggestions-board';
const FILTERS = [['pending', 'En attente'], ['approved', 'Approuvées'], ['implemented', 'Implémentées'], ['denied', 'Refusées'], ['', 'Toutes']];
// What each decision is called on its button, as on the card in Discord.
const DECISIONS = { approved: '✅ Approuver', denied: '❌ Refuser', implemented: '🛠️ Implémentée' };
let filter = 'pending';

const base = sid => `/api/servers/${encodeURIComponent(sid)}/suggestions`;

export function suggestionsCardHtml(sid) {
    return cardHtml({
        className: 'u-mt-16',
        bodyId: BODY,
        title: '💡 Suggestions',
        subtitle: "Les idées des membres. Le staff tranche ici comme avec les boutons de la suggestion ; l'auteur reçoit la décision en MP.",
        tools: html`<select class="form-input" aria-label="Suggestions à afficher" data-change="filterSuggestions" data-change-args="${actionArgs(sid, VALUE)}">
                ${FILTERS.map(([value, label]) => html`<option value="${value}" ${raw(value === filter ? 'selected' : '')}>${label}</option>`)}
            </select>
            <button class="btn btn-ghost btn-sm" data-click="loadSuggestions" data-click-args="${actionArgs(sid)}">↻ Actualiser</button>`,
    });
}

function suggestionRowHtml(sid, s, canDecide) {
    const day = new Date(s.created_at).toLocaleDateString('fr-FR');
    const decide = canDecide && s.next.length ? html`
            <div class="giveaway-actions">
                ${s.next.map(status => html`<button class="btn btn-ghost btn-sm" data-click="openSuggestionDecision" data-click-args="${actionArgs(s.id, status)}">${DECISIONS[status]}</button>`)}
            </div>` : '';
    return html`
        <li class="badge-stat sugg-row">
            <div class="me-row-main">
                <div class="me-row-title">${s.url ? html`<a href="${s.url}" target="_blank" rel="noopener noreferrer">#${s.id}${s.title ? ` · ${s.title}` : ''}</a>` : `#${s.id}${s.title ? ` · ${s.title}` : ''}`}
                    <span class="sugg-status">${s.status_label}</span></div>
                <p class="me-row-sub">${s.author} · 👍 ${s.up} · 👎 ${s.down} · ${day}${s.thread_url ? html` · <a href="${s.thread_url}" target="_blank" rel="noopener noreferrer">discussion</a>` : ''}</p>
                <p class="sugg-text">${s.text}</p>
                ${s.reason || s.decided_by ? html`<p class="me-row-sub">${s.decided_by ? `Décision : ${s.decided_by}` : ''}${s.decided_by && s.reason ? ' · ' : ''}${s.reason ? `Motif : ${s.reason}` : ''}</p>` : ''}
                <div class="sugg-decide" id="sugg-decide-${s.id}" hidden>
                    <textarea class="form-input" maxlength="500" rows="2" aria-label="Motif" placeholder="Motif (facultatif) : l'auteur le reçoit en MP, et il s'affiche sur la suggestion"></textarea>
                    <div class="u-d-flex u-gap-8">
                        <button class="btn btn-primary btn-sm" data-click="confirmSuggestionDecision" data-click-args="${actionArgs(sid, s.id, EL)}">Confirmer</button>
                        <button class="btn btn-ghost btn-sm" data-click="closeSuggestionDecision" data-click-args="${actionArgs(s.id)}">Annuler</button>
                    </div>
                </div>
            </div>
            ${decide}
        </li>`;
}

export function suggestionsHtml(sid, data) {
    const off = !data.enabled
        ? html`<p class="me-empty">Le module est désactivé : personne ne peut proposer ni trancher tant qu'il ne l'est pas.</p>`
        : '';
    const staff = data.enabled && !data.can_decide
        ? html`<p class="me-empty">Tu peux lire les suggestions ; les trancher demande le rôle staff choisi dans les réglages, ou d'être administrateur.</p>`
        : '';
    return html`${off}${staff}<ul class="badge-stats">${data.suggestions.map(s => suggestionRowHtml(sid, s, data.can_decide))}</ul>`;
}

export async function loadSuggestions(sid) {
    const el = document.getElementById(BODY);
    if (el) el.innerHTML = SPINNER;
    await loadCard(BODY, `${base(sid)}?status=${encodeURIComponent(filter)}`, data => suggestionsHtml(sid, data), {
        empty: filter === 'pending' ? 'Aucune suggestion en attente.' : 'Aucune suggestion ici.',
        isEmpty: data => !data.suggestions.length,
    });
}

export function filterSuggestions(sid, value) {
    filter = value;
    loadSuggestions(sid);
}

export function openSuggestionDecision(id, status) {
    const box = document.getElementById(`sugg-decide-${id}`);
    if (!box) return;
    box.dataset.status = status;
    box.querySelector('[data-click="confirmSuggestionDecision"]').textContent = DECISIONS[status];
    box.hidden = false;
    box.querySelector('textarea')?.focus();
}

export function closeSuggestionDecision(id) {
    const box = document.getElementById(`sugg-decide-${id}`);
    if (box) box.hidden = true;
}

export async function confirmSuggestionDecision(sid, id, btn) {
    const box = document.getElementById(`sugg-decide-${id}`);
    if (!box?.dataset.status) return;
    if (btn) btn.disabled = true;
    try {
        const result = await api(`${base(sid)}/${encodeURIComponent(id)}/decide`, {
            method: 'POST',
            body: JSON.stringify({ status: box.dataset.status, reason: box.querySelector('textarea')?.value || null }),
        });
        toast(`Suggestion #${id} : ${result.status_label}.`, 'success');
        loadSuggestions(sid);
    } catch (e) { /* handled by api() */ }
    finally { if (btn) btn.disabled = false; }
}

registerActions({
    closeSuggestionDecision,
    confirmSuggestionDecision,
    filterSuggestions,
    loadSuggestions,
    openSuggestionDecision,
});

registerModuleCard('moduleSuggestions', { html: suggestionsCardHtml, load: loadSuggestions });
