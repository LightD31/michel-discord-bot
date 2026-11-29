// LLDAP on its module page (P45): the members' linked accounts, and
// « Synchroniser maintenant ». For administrators, as /lldap (the API checks it).
import { EL, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { html } from '../core/html.js';
import { SPINNER, cardHtml, loadCard } from '../ui/card.js';
import { registerModuleCard } from '../ui/module-cards.js';
import { toast } from '../ui/toast.js';

const BODY = 'lldap-accounts';
const base = sid => `/api/servers/${encodeURIComponent(sid)}/lldap`;

export function lldapAccountsHtml(data) {
    return html`<ul class="badge-stats">${data.accounts.map(a => html`
        <li class="badge-stat">
            <span class="me-badge-emoji" aria-hidden="true">🔑</span>
            <div class="me-row-main">
                <div class="me-row-title">${a.user_id}</div>
                <p class="me-row-sub">${a.member || 'membre inconnu'} · ${a.groups.length ? a.groups.join(', ') : 'aucun groupe'}</p>
            </div>
        </li>`)}</ul>`;
}

export async function loadLldapAccounts(sid) {
    const el = document.getElementById(BODY);
    if (el) el.innerHTML = SPINNER;
    await loadCard(BODY, `${base(sid)}/accounts`, lldapAccountsHtml, {
        empty: "Aucun membre de ce serveur n'a encore de compte : /inscription, ou « Mon espace ».",
        isEmpty: data => !data.accounts.length,
        unavailable: "Indisponible : réservé aux administrateurs du serveur (comme /lldap), ou le serveur LLDAP ne répond pas.",
    });
}

export async function syncLldap(sid, btn) {
    if (btn) btn.disabled = true;
    try {
        const result = await api(`${base(sid)}/sync`, { method: 'POST' });
        const report = document.getElementById('lldap-report');
        if (report) {
            report.textContent = result.report;
            report.hidden = false;
        }
        toast('Synchronisation terminée.', 'success');
        loadLldapAccounts(sid);
    } catch (e) { /* handled by api() */ }
    finally { if (btn) btn.disabled = false; }
}

registerModuleCard('moduleLldap', {
    html: sid => cardHtml({
        className: 'u-mt-16',
        bodyId: BODY,
        title: '🔑 Comptes LLDAP',
        subtitle: 'Les membres de ce serveur reliés à un compte, et leurs groupes. Les groupes suivent les rôles toutes les 10 minutes ; « Synchroniser maintenant » fait /lldap synchroniser.',
        tools: html`<button class="btn btn-primary btn-sm" data-click="syncLldap" data-click-args="${actionArgs(sid, EL)}">🔄 Synchroniser maintenant</button>`,
    }) + String(html`<pre class="lldap-report" id="lldap-report" hidden></pre>`),
    load: loadLldapAccounts,
});

registerActions({
    loadLldapAccounts,
    syncLldap,
});
