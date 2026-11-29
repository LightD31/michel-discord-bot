// The giveaways on their module page: the running ones, what /concours liste shows,
// with /concours tirer and annuler as buttons (P42); the latest draws, with
// /concours nouveau-tirage (P44).
import { EL, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { html } from '../core/html.js';
import { SPINNER, cardHtml, loadCard } from '../ui/card.js';
import { askConfirm } from '../ui/confirm.js';
import { registerModuleCard } from '../ui/module-cards.js';
import { toast } from '../ui/toast.js';

const BODY = 'giveaways-running';
const base = sid => `/api/servers/${encodeURIComponent(sid)}/giveaways`;

export function giveawaysCardHtml(sid) {
    return cardHtml({
        className: 'u-mt-16',
        bodyId: BODY,
        title: '🎁 Giveaways',
        subtitle: 'Les tirages ouverts, comme /concours liste, puis les derniers tirés ; les boutons font /concours tirer, annuler et nouveau-tirage.',
        tools: html`<button class="btn btn-ghost btn-sm" data-click="loadGiveaways" data-click-args="${actionArgs(sid)}">↻ Actualiser</button>`,
    });
}

export function giveawayFacts(g) {
    const ends = new Date(g.ends_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' });
    const parts = [
        g.channel ? `#${g.channel}` : 'salon introuvable',
        `par ${g.host}`,
        `${g.entrants} participant${g.entrants > 1 ? 's' : ''}`,
        `${g.winners} gagnant${g.winners > 1 ? 's' : ''}`,
        `fin le ${ends}`,
    ];
    if (g.role) parts.push(`rôle ${g.role}`);
    if (g.min_level) parts.push(`niveau ${g.min_level} ou plus`);
    return parts.join(' · ');
}

function runningHtml(sid, data) {
    if (!data.giveaways.length) return html`<p class="me-empty">Aucun giveaway en cours. Lances-en un sur Discord avec /concours lancer.</p>`;
    return html`<ul class="badge-stats">${data.giveaways.map(g => html`
        <li class="badge-stat giveaway-row">
            <div class="me-row-main">
                <div class="me-row-title"><a href="${g.url}" target="_blank" rel="noopener noreferrer">${g.prize}</a></div>
                <p class="me-row-sub">${giveawayFacts(g)}</p>
            </div>
            <div class="giveaway-actions">
                <button class="btn btn-primary btn-sm" data-click="drawGiveaway" data-click-args="${actionArgs(sid, g.id, g.prize, EL)}" ${data.enabled ? '' : 'disabled'}>🎲 Tirer maintenant</button>
                <button class="btn btn-ghost btn-sm" data-click="cancelGiveaway" data-click-args="${actionArgs(sid, g.id, g.prize, EL)}" ${data.enabled ? '' : 'disabled'}>Annuler</button>
            </div>
        </li>`)}</ul>`;
}

function recentHtml(sid, data) {
    const recent = data.recent || [];
    if (!recent.length) return '';
    return html`
        <h4 class="u-m-16-0-8">Derniers tirages</h4>
        <ul class="badge-stats">${recent.map(g => html`
            <li class="badge-stat giveaway-row">
                <div class="me-row-main">
                    <div class="me-row-title"><a href="${g.url}" target="_blank" rel="noopener noreferrer">${g.prize}</a></div>
                    <p class="me-row-sub">${g.winners.length ? `Gagnant${g.winners.length > 1 ? 's' : ''} : ${g.winners.join(', ')}` : 'Aucun gagnant'} · ${g.entrants} participant${g.entrants > 1 ? 's' : ''} · tiré le ${new Date(g.ended_at).toLocaleDateString('fr-FR')}</p>
                </div>
                <div class="giveaway-actions">
                    <input type="number" class="u-w-48 form-input" min="1" max="20" value="${g.winners_count}" aria-label="Nouveaux gagnants pour ${g.prize}" id="reroll-${g.id}">
                    <button class="btn btn-ghost btn-sm" data-click="rerollGiveaway" data-click-args="${actionArgs(sid, g.id, g.prize, EL)}" ${data.enabled ? '' : 'disabled'}>🎲 Nouveau tirage</button>
                </div>
            </li>`)}</ul>`;
}

export function giveawaysHtml(sid, data) {
    const off = !data.enabled
        ? html`<p class="me-empty">Le module est désactivé : rien n'est tiré à l'heure dite tant qu'il ne l'est pas, et les boutons attendent qu'il le soit.</p>`
        : '';
    return html`${off}${runningHtml(sid, data)}${recentHtml(sid, data)}`;
}

export async function loadGiveaways(sid) {
    const el = document.getElementById(BODY);
    if (el) el.innerHTML = SPINNER;
    await loadCard(BODY, base(sid), data => giveawaysHtml(sid, data));
}

async function act(sid, id, path, btn, done, body = undefined) {
    if (btn) btn.disabled = true;
    try {
        const result = await api(`${base(sid)}/${encodeURIComponent(id)}/${path}`, { method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}) });
        toast(done(result), 'success');
    } catch (e) { /* handled by api() */ }
    finally {
        if (btn) btn.disabled = false;
        loadGiveaways(sid);
    }
}

export async function drawGiveaway(sid, id, prize, btn) {
    if (!(await askConfirm(`Les gagnants de « ${prize} » sont tirés tout de suite et annoncés dans son salon. Les inscriptions ferment.`, { title: 'Tirer maintenant ?', confirm: '🎲 Tirer' }))) return;
    await act(sid, id, 'draw', btn, r => (r.winners.length
        ? `Tirage effectué : ${r.winners.join(', ')}.`
        : 'Tirage effectué : aucune participation valide.'));
}

export async function cancelGiveaway(sid, id, prize, btn) {
    if (!(await askConfirm(`« ${prize} » est annulé sans tirage, et son annonce le dit. On ne peut pas revenir en arrière.`, { title: 'Annuler le giveaway ?', confirm: 'Annuler le giveaway', danger: true }))) return;
    await act(sid, id, 'cancel', btn, () => 'Giveaway annulé.');
}

export async function rerollGiveaway(sid, id, prize, btn) {
    const count = Number(document.getElementById(`reroll-${id}`)?.value || 1);
    if (!(await askConfirm(`${count} nouveau${count > 1 ? 'x' : ''} gagnant${count > 1 ? 's' : ''} de « ${prize} » ${count > 1 ? 'sont tirés' : 'est tiré'} parmi les participants qui n'ont pas gagné, et annoncé${count > 1 ? 's' : ''} sous le giveaway.`, { title: 'Nouveau tirage ?', confirm: '🎲 Tirer' }))) return;
    await act(sid, id, 'reroll', btn, r => `Nouveau tirage : ${r.winners.join(', ')}.`, { count });
}

registerActions({
    cancelGiveaway,
    rerollGiveaway,
    drawGiveaway,
    loadGiveaways,
});

registerModuleCard('moduleGiveaway', { html: giveawaysCardHtml, load: loadGiveaways });
