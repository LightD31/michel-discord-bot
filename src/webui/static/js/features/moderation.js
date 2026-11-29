// The infraction browser.
import { EL, VALUE, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { html, raw } from '../core/html.js';
import { getDiscord2NameMap, getPickerSelectedId, memberOptionLabel, memberPickerHtml, memberStore, resolveServerMembers } from '../forms/pickers/members.js';
import { SPINNER, cardHtml } from '../ui/card.js';
import { askConfirm } from '../ui/confirm.js';
import { registerModuleCard } from '../ui/module-cards.js';
import { toast } from '../ui/toast.js';

// ── Moderation: infraction browser ──────────────────────────────────
export const INFRACTION_TYPE_LABELS = {
    warn: '⚠️ Avertissement', timeout: '🔇 Timeout', untimeout: '🔊 Fin de timeout',
    kick: '👢 Expulsion', ban: '🔨 Bannissement', unban: '♻️ Débannissement',
    note: '📝 Note', automod: '🛡️ Automod',
};

export async function loadInfractions(serverId) {
    const container = document.getElementById('infractions-list');
    if (!container) return;
    container.innerHTML = SPINNER;
    const userId = (document.getElementById('inf-filter-user')?.value || '').trim();
    const type = document.getElementById('inf-filter-type')?.value || '';
    const active = document.getElementById('inf-filter-active')?.value || '';
    const params = new URLSearchParams();
    if (userId) params.set('user_id', userId);
    if (type) params.set('type', type);
    if (active) params.set('active', active);
    try {
        const data = await api(`/api/servers/${serverId}/infractions?${params.toString()}`);
        const items = data?.infractions || [];
        if (items.length === 0) {
            container.innerHTML = `<div class="empty-state"><h3>Aucune infraction</h3><p>Aucune sanction ne correspond aux filtres.</p></div>`;
            return;
        }
        // Names, not ids: the members behind the cases, looked up by id.
        let members = new Map();
        try {
            members = await resolveServerMembers(serverId, items.flatMap(i => [i.user_id, i.moderator_id]));
        } catch (e) {
            console.warn('Could not resolve members', e);
        }
        const who = (id) => {
            const m = members.get(String(id));
            if (!m) return String(html`<span title="${id}">Ancien membre</span>`);
            const prenom = getDiscord2NameMap()[m.id];
            const name = prenom || m.display_name || m.username;
            const uname = m.username && m.username !== name ? String(html` <span class="u-c-text-muted">(${m.username})</span>`) : '';
            return String(html`${name}${raw(uname)}`);
        };
        container.innerHTML = items.map(i => {
            const label = INFRACTION_TYPE_LABELS[i.type] || i.type;
            const date = i.created_at ? new Date(i.created_at).toLocaleString('fr-FR') : '';
            const dur = i.duration_seconds ? ` · ${Math.round(i.duration_seconds / 60)} min` : '';
            const by = i.moderator_id === 'automod' ? '🛡️ Automod' : who(i.moderator_id);
            const lift = i.active && (i.type === 'timeout' || i.type === 'ban')
                ? String(html`<button class="btn btn-ghost btn-sm" data-click="liftSanction" data-click-args="${actionArgs(serverId, i.type === 'ban' ? 'unban' : 'untimeout', String(i.user_id), EL)}">${i.type === 'ban' ? '♻️ Débannir' : '🔊 Lever l\'exclusion'}</button>`)
                : '';
            const revokeBtn = i.active
                ? `${lift}<button class="u-c-danger btn btn-ghost btn-sm" data-click="revokeInfraction" data-click-args="${actionArgs(serverId, i.id)}">Révoquer</button>`
                : `<span class="u-c-text-muted u-fs-12">Révoqué</span>`;
            return String(html`
                    <div class="inf-row u-bd-1-solid-border u-br-radius u-p-12 u-mb-8 u-d-flex u-fd-column u-gap-6" ${raw(i.active ? '' : 'data-revoked')}>
                        <div class="u-d-flex u-ai-center u-jc-space-between u-gap-8 u-wrap-wrap">
                            <div>
                                <strong>#${raw(i.id)} · ${label}</strong>${raw(dur)}
                                <a href="#" class="u-ml-8 inf-member" title="Voir l'historique de ce membre"
                                   data-click="filterInfractionsByUser" data-click-args="${actionArgs(serverId, String(i.user_id))}" data-prevent>${raw(who(i.user_id))}</a>
                            </div>
                            <div class="u-d-flex u-gap-6 u-ai-center">${raw(revokeBtn)}</div>
                        </div>
                        <div class="u-fs-13">${i.reason || 'Aucune raison'}</div>
                        <div class="u-fs-12 u-c-text-muted">Par ${raw(by)} · ${date}</div>
                    </div>
                `);
        }).join('');
    } catch (e) {
        container.innerHTML = String(html`<div class="empty-state"><h3>Erreur</h3><p>${String(e)}</p></div>`);
    }
}

// ── Moderation: the reported messages (P15) ─────────────────────────
export const REPORT_STATUS_LABELS = {
    open: '🚩 À traiter', deleted: '🗑️ Message supprimé', warned: '⚠️ Averti',
    timed_out: '🔇 Exclu', dismissed: '✅ Classé sans suite',
};

export async function loadReports(serverId) {
    const container = document.getElementById('reports-list');
    if (!container) return;
    container.innerHTML = SPINNER;
    const status = document.getElementById('report-filter')?.value ?? 'open';
    let data;
    try {
        data = await api(`/api/servers/${serverId}/reports?status=${encodeURIComponent(status)}`, { quiet: true });
    } catch (e) {
        container.innerHTML = String(html`<div class="empty-state"><p>${e.message || String(e)}</p></div>`);
        return;
    }
    if (data === null) {
        container.innerHTML = String(html`<div class="empty-state"><p>🔒 Les signalements sont réservés aux modérateurs : il faut la permission « Exclure temporairement des membres ».</p></div>`);
        return;
    }
    const items = data?.reports || [];
    if (items.length === 0) {
        container.innerHTML = String(html`<div class="empty-state"><h3>Aucun signalement</h3><p>${status === 'open' ? 'Rien à traiter pour l\'instant.' : 'Aucun message n\'a été signalé.'}</p></div>`);
        return;
    }
    let members = new Map();
    try {
        members = await resolveServerMembers(serverId, items.flatMap(r => [r.author_id, r.handled_by, ...r.reporters.map(x => x.user_id)].filter(Boolean)));
    } catch (e) {
        console.warn('Could not resolve members', e);
    }
    const name = (id) => {
        const m = members.get(String(id));
        return m ? (getDiscord2NameMap()[m.id] || m.display_name || m.username) : 'Ancien membre';
    };
    container.innerHTML = String(html`${items.map(r => html`
            <div class="report-item${r.status === 'open' ? '' : ' report-done'}">
                <div class="report-head">
                    <strong>Message de ${name(r.author_id)}</strong>
                    <span class="report-status">${REPORT_STATUS_LABELS[r.status] || r.status}</span>
                </div>
                <ul class="report-reasons">${r.reporters.map(x => html`
                    <li><span class="report-who">${name(x.user_id)}</span> : ${x.reason || 'sans raison'}</li>`)}</ul>
                <div class="report-meta">
                    ${new Date(r.created_at).toLocaleString('fr-FR')}
                    ${r.handled_by && html` · traité par ${name(r.handled_by)}`}
                    ${r.message_url && html` · <a href="${r.message_url}" target="_blank" rel="noopener">Voir le message</a>`}
                    ${r.card_url && html` · <a href="${r.card_url}" target="_blank" rel="noopener">Voir la carte</a>`}
                </div>
            </div>`)}`);
}

// A click on a member: their history, through the member filter.
export async function filterInfractionsByUser(serverId, userId) {
    const manual = document.getElementById('inf-filter-user');
    const picker = manual?.closest('.member-picker');
    if (!picker) return;
    manual.value = userId;
    picker.dataset.current = userId;
    const select = picker.querySelector('.member-picker-select');
    if (select && !select.querySelector(`option[value="${CSS.escape(userId)}"]`)) {
        const m = memberStore(serverId).byId.get(userId);
        select.add(new Option(m ? memberOptionLabel(m) : 'Ancien membre', userId), 1);
    }
    if (select) select.value = userId;
    picker.scrollIntoView({ block: 'nearest' });
    await loadInfractions(serverId);
}

export async function revokeInfraction(serverId, caseId) {
    if (!(await askConfirm(`Révoquer le cas #${caseId} ?`, { title: 'Révoquer', confirm: 'Révoquer', danger: true }))) return;
    try {
        await api(`/api/servers/${serverId}/infractions/${caseId}`, { method: 'DELETE' });
        toast(`Cas #${caseId} révoqué.`, 'success');
        loadInfractions(serverId);
    } catch (e) { /* handled by api() */ }
}

registerActions({
    applySanction,
    banFromDashboard,
    filterInfractionsByUser,
    liftSanction,
    onSanctionAction,
    loadInfractions,
    loadReports,
    revokeInfraction,
});

// ── Sanctions from the dashboard (P46) ──────────────────────────────
// The rules of Discord, read live by the API on whoever clicks: the
// permission each command asks for, and the role order. « Bannir » sits
// apart, in red, behind a warning that starts on « Annuler ».
const SANCTIONS = { warn: '⚠️ Avertir', timeout: '🔇 Exclure (durée)', untimeout: '🔊 Lever l\'exclusion', kick: '👢 Expulser', unban: '♻️ Débannir' };
const SANCTION_DONE = { warn: 'averti', timeout: 'exclu', untimeout: 'Exclusion levée', kick: 'expulsé', ban: 'banni', unban: 'débanni' };

export function sanctionFormHtml(sid) {
    return html`
        <div class="sanction-form">
            <div class="sanction-member">${raw(memberPickerHtml('', 'id="sanction-user"'))}</div>
            <div class="sanction-row">
                <select class="form-input u-w-200" id="sanction-action" aria-label="Sanction" data-change="onSanctionAction" data-change-args="${actionArgs(VALUE)}">
                    ${Object.entries(SANCTIONS).map(([value, label]) => html`<option value="${value}">${label}</option>`)}
                </select>
                <input type="text" class="form-input u-w-150" id="sanction-duration" placeholder="Durée : 10m, 1h, 2d" maxlength="20" aria-label="Durée de l'exclusion" hidden>
                <input type="text" class="form-input sanction-reason" id="sanction-reason" placeholder="Raison (le membre la reçoit en MP)" maxlength="512" aria-label="Raison">
                <button class="btn btn-primary btn-sm" data-click="applySanction" data-click-args="${actionArgs(sid, EL)}">Appliquer</button>
            </div>
            <div class="sanction-ban">
                <select class="form-input u-w-200" id="sanction-delete-days" aria-label="Messages à supprimer avec le bannissement">
                    <option value="0">Garder ses messages</option>
                    <option value="1">Supprimer 1 jour de messages</option>
                    <option value="7">Supprimer 7 jours de messages</option>
                </select>
                <button class="btn btn-danger btn-sm" data-click="banFromDashboard" data-click-args="${actionArgs(sid, EL)}">🔨 Bannir…</button>
            </div>
        </div>`;
}

export function onSanctionAction(value) {
    const duration = document.getElementById('sanction-duration');
    if (duration) duration.hidden = value !== 'timeout';
}

function chosenMember() {
    const picker = document.getElementById('sanction-user')?.closest('.member-picker');
    const id = picker ? getPickerSelectedId(picker) : '';
    const option = picker?.querySelector('.member-picker-select')?.selectedOptions?.[0];
    const name = option && option.value === id ? option.textContent.trim() : id;
    return { id, name };
}

async function sendSanction(sid, body, btn) {
    if (btn) btn.disabled = true;
    try {
        const result = await api(`/api/servers/${encodeURIComponent(sid)}/moderation/sanctions`, {
            method: 'POST',
            body: JSON.stringify(body),
        });
        toast(`${SANCTION_DONE[body.action]} (cas #${result.case}).`.replace(/^./, c => c.toUpperCase()), 'success');
        loadInfractions(sid);
        return true;
    } catch (e) {
        return false;  // handled by api()
    } finally {
        if (btn) btn.disabled = false;
    }
}

export async function applySanction(sid, btn) {
    const member = chosenMember();
    if (!member.id) {
        toast('Choisis le membre à sanctionner.', 'warning');
        return;
    }
    const action = document.getElementById('sanction-action')?.value || 'warn';
    const body = {
        action,
        user_id: member.id,
        reason: document.getElementById('sanction-reason')?.value.trim() || null,
        duration: action === 'timeout' ? document.getElementById('sanction-duration')?.value.trim() || '' : null,
    };
    if (action === 'kick' && !(await askConfirm(`${member.name} est expulsé du serveur : il pourra revenir avec une invitation.`, { title: `Expulser ${member.name} ?`, confirm: `Expulser ${member.name}`, danger: true }))) return;
    if (await sendSanction(sid, body, btn)) {
        const reason = document.getElementById('sanction-reason');
        if (reason) reason.value = '';
    }
}

export async function banFromDashboard(sid, btn) {
    const member = chosenMember();
    if (!member.id) {
        toast('Choisis le membre à bannir.', 'warning');
        return;
    }
    const days = Number(document.getElementById('sanction-delete-days')?.value || 0);
    const deleted = days ? ` Ses messages des ${days === 1 ? 'dernières 24 heures' : `${days} derniers jours`} sont supprimés.` : '';
    const warning = `${member.name} est retiré du serveur et ne peut plus y revenir tant qu'il n'est pas débanni. Il est prévenu par MP si ses MP sont ouverts.${deleted} C'est la sanction la plus lourde : le cas est noté dans le journal de modération et dans celui du tableau de bord.`;
    if (!(await askConfirm(warning, { title: `Bannir ${member.name} ?`, confirm: `Bannir ${member.name}`, danger: true }))) return;
    await sendSanction(sid, {
        action: 'ban',
        user_id: member.id,
        reason: document.getElementById('sanction-reason')?.value.trim() || null,
        delete_days: days,
    }, btn);
}

export async function liftSanction(sid, action, userId, btn) {
    const what = action === 'unban' ? 'Débannir ce membre ?' : 'Lever son exclusion ?';
    if (!(await askConfirm('La sanction est levée tout de suite, et un cas est ajouté à son historique.', { title: what, confirm: action === 'unban' ? '♻️ Débannir' : '🔊 Lever l\'exclusion' }))) return;
    await sendSanction(sid, { action, user_id: userId }, btn);
}

registerModuleCard('moduleModeration', {
    order: -1,  // above the history: what a moderator comes to do
    html: sid => cardHtml({
        className: 'u-mt-16',
        bodyId: 'sanction-card',
        title: '⚖️ Sanctionner un membre',
        subtitle: "Comme /avertir, /exclure, /expulser, /bannir : il te faut la même permission que dans Discord, et un rôle au-dessus du membre.",
        body: sanctionFormHtml(sid),
    }),
});

// The module page: the infractions with their filters, then the reports (P43 registry).
function infractionFiltersHtml(sid) {
    return html`
            <div class="inf-filters">
                <div class="inf-filter-member" aria-label="Filtrer par membre">${raw(memberPickerHtml('', 'id="inf-filter-user"'))}</div>
                <select id="inf-filter-type" class="u-w-150 form-input">
                    <option value="">Tous les types</option>
                    <option value="warn">Avertissement</option>
                    <option value="timeout">Timeout</option>
                    <option value="untimeout">Fin de timeout</option>
                    <option value="kick">Expulsion</option>
                    <option value="ban">Bannissement</option>
                    <option value="unban">Débannissement</option>
                    <option value="automod">Automod</option>
                    <option value="note">Note</option>
                </select>
                <select id="inf-filter-active" class="u-w-120 form-input">
                    <option value="">Tous</option>
                    <option value="true">Actifs</option>
                    <option value="false">Révoqués</option>
                </select>
                <button class="btn btn-primary btn-sm" data-click="loadInfractions" data-click-args="${actionArgs(sid)}">🔍 Filtrer</button>
            </div>
            <div id="infractions-list">${raw(SPINNER)}</div>`;
}

registerModuleCard('moduleModeration', {
    html: sid => cardHtml({
        className: 'u-mt-16',
        bodyId: 'infractions-card',
        title: 'Infractions',
        subtitle: 'Historique des sanctions enregistrées pour ce serveur.',
        body: infractionFiltersHtml(sid),
    }),
    load: loadInfractions,
});
registerModuleCard('moduleModeration', {
    html: sid => cardHtml({
        className: 'u-mt-16',
        bodyId: 'reports-list',
        title: '🚩 Signalements',
        subtitle: 'Les messages signalés par les membres. On les traite avec les boutons de leur carte, dans le salon de modération.',
        tools: html`<select id="report-filter" class="form-input" aria-label="Signalements à afficher" data-change="loadReports" data-change-args="${actionArgs(sid)}">
                    <option value="open">À traiter</option>
                    <option value="">Tous</option>
                </select>`,
    }),
    load: loadReports,
});
