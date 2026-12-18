// Module pages that show their module (P44): the next birthdays, the AI ranking,
// the running polls, the RSS feeds' state, and the Zevent's final recap.
import { EL, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { html } from '../core/html.js';
import { cardHtml, loadCard } from '../ui/card.js';
import { askConfirm } from '../ui/confirm.js';
import { registerModuleCard } from '../ui/module-cards.js';
import { toast } from '../ui/toast.js';

const server = sid => `/api/servers/${encodeURIComponent(sid)}`;
const plural = (n, word) => `${n} ${word}${n > 1 ? 's' : ''}`;

// ── Birthdays ────────────────────────────────────────────────────────
function birthdayWhen(b) {
    if (b.in_days === 0) return "aujourd'hui";
    if (b.in_days === 1) return 'demain';
    return `dans ${b.in_days} jours`;
}

export function birthdaysHtml(data) {
    return html`<p class="me-row-sub">${data.total > 1 ? `${data.total} membres ont donné leur anniversaire.` : '1 membre a donné son anniversaire.'}</p>
        <ul class="badge-stats">${data.birthdays.map(b => html`
            <li class="badge-stat">
                <span class="me-badge-emoji" aria-hidden="true">🎂</span>
                <div class="me-row-main">
                    <div class="me-row-title">${b.name}</div>
                    <p class="me-row-sub">${b.label}${b.age !== null ? ` · ${b.age} ans` : ''}</p>
                </div>
                <span class="badge-stat-count">${birthdayWhen(b)}</span>
            </li>`)}</ul>`;
}

registerModuleCard('moduleBirthday', {
    html: () => cardHtml({
        className: 'u-mt-16',
        bodyId: 'birthdays-next',
        title: '🎂 Prochains anniversaires',
        subtitle: "Comme /anniversaire liste : l'âge seulement quand le membre a donné son année sans la masquer.",
    }),
    load: sid => loadCard('birthdays-next', `${server(sid)}/birthdays`, birthdaysHtml, {
        empty: "Personne n'a encore donné son anniversaire : /anniversaire ajouter.",
        isEmpty: data => !data.birthdays.length,
    }),
});

// ── AI ranking ───────────────────────────────────────────────────────
export function rankingHtml(data) {
    const l = data.limits;
    const limits = html`<p class="me-row-sub">${l.paused ? '⏸️ Les appels sont en pause pour tout le bot. ' : ''}Limites par jour : ${plural(l.daily, 'appel')} pour tout le bot, ${plural(l.per_member, 'appel')} par membre.</p>`;
    if (!data.models.length) {
        return html`${limits}<p class="me-empty">Aucun vote pour l'instant : le classement se remplit avec les comparaisons de /demander.</p>`;
    }
    return html`${limits}
        <ul class="badge-stats">${data.models.map((m, i) => html`
            <li class="badge-stat">
                <span class="me-badge-emoji" aria-hidden="true">${['🥇', '🥈', '🥉'][i] || `${i + 1}.`}</span>
                <div class="me-row-main">
                    <div class="me-row-title">${m.name}</div>
                    <p class="me-row-sub">${m.wins}/${m.appearances} victoires · ${plural(m.votes, 'vote')}</p>
                </div>
                <span class="badge-stat-count">${Math.round(m.win_rate * 100)} %</span>
            </li>`)}</ul>
        <p class="me-row-sub">${plural(data.voted, 'comparaison')} votée${data.voted > 1 ? 's' : ''}.</p>`;
}

registerModuleCard('moduleIA', {
    html: () => cardHtml({
        className: 'u-mt-16',
        bodyId: 'ai-ranking',
        title: '🏆 Classement des modèles',
        subtitle: 'Comme /classement-ia : les victoires de chaque modèle dans les comparaisons votées de ce serveur.',
    }),
    load: sid => loadCard('ai-ranking', `${server(sid)}/ai/ranking`, rankingHtml),
});

// ── Running polls ────────────────────────────────────────────────────
export function pollsHtml(data) {
    return html`<ul class="badge-stats">${data.polls.map(p => html`
        <li class="badge-stat">
            <span class="me-badge-emoji" aria-hidden="true">📊</span>
            <div class="me-row-main">
                <div class="me-row-title"><a href="${p.url}" target="_blank" rel="noopener noreferrer">${p.question}</a></div>
                <p class="me-row-sub">${p.mode} · par ${p.author} · ${p.options} choix · ${p.closes_at ? `fin le ${new Date(p.closes_at).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })}` : 'sans fin'}</p>
            </div>
            <span class="badge-stat-count">${plural(p.voters, 'votant')}</span>
        </li>`)}</ul>`;
}

registerModuleCard('moduleUtils', {
    html: () => cardHtml({
        className: 'u-mt-16',
        bodyId: 'polls-running',
        title: '📊 Sondages en cours',
        subtitle: 'Les sondages anonymes et classés encore ouverts, avec combien ont voté (jamais qui ni quoi). Un sondage public est celui de Discord.',
    }),
    load: sid => loadCard('polls-running', `${server(sid)}/polls`, pollsHtml, {
        empty: 'Aucun sondage anonyme ou classé en cours.',
        isEmpty: data => !data.polls.length,
    }),
});

// ── RSS: each feed's state, and its reset ────────────────────────────
const when = iso => new Date(iso).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' });

function feedStatus(f) {
    if (f.last_error) {
        const retry = f.retry_at ? ` · nouvel essai le ${when(f.retry_at)}` : '';
        return html`<span class="u-c-warning">⚠️ ${f.last_error}</span> (${plural(f.failures, 'échec')} de suite${retry})`;
    }
    if (f.last_poll_at) return `Relevé le ${when(f.last_poll_at)}`;
    return 'Pas encore relevé';
}

export function feedsHtml(sid, data) {
    return html`<ul class="badge-stats">${data.feeds.map(f => html`
        <li class="badge-stat giveaway-row">
            <div class="me-row-main">
                <div class="me-row-title">${f.label}</div>
                <p class="me-row-sub">${feedStatus(f)}</p>
            </div>
            <div class="giveaway-actions">
                <button class="btn btn-ghost btn-sm" data-click="resetRssFeed" data-click-args="${actionArgs(sid, f.id, f.label, EL)}" ${f.has_state ? '' : 'disabled'}>↺ Réinitialiser</button>
            </div>
        </li>`)}</ul>`;
}

export function loadRssFeeds(sid) {
    return loadCard('rss-feeds', `${server(sid)}/rss/feeds`, data => feedsHtml(sid, data), {
        empty: 'Aucun flux dans les réglages ci-dessus.',
        isEmpty: data => !data.feeds.length,
    });
}

export async function resetRssFeed(sid, feedId, label, btn) {
    if (!(await askConfirm(`« ${label} » oublie ce qu'il a déjà posté. Au prochain passage, Michel·le relit le flux sans rien poster, puis reprend avec les articles suivants.`, { title: 'Réinitialiser le flux ?', confirm: '↺ Réinitialiser' }))) return;
    if (btn) btn.disabled = true;
    try {
        await api(`${server(sid)}/rss/${encodeURIComponent(feedId)}/reset`, { method: 'POST' });
        toast(`« ${label} » réinitialisé.`, 'success');
        loadRssFeeds(sid);
    } catch (e) {
        if (btn) btn.disabled = false;
    }
}

registerModuleCard('moduleRss', {
    html: sid => cardHtml({
        className: 'u-mt-16',
        bodyId: 'rss-feeds',
        title: '📡 État des flux',
        subtitle: 'Comme /rss liste : la dernière relève de chaque flux, ou son erreur. Réinitialiser fait /rss reinitialiser.',
        tools: html`<button class="btn btn-ghost btn-sm" data-click="loadRssFeeds" data-click-args="${actionArgs(sid)}">↻ Actualiser</button>`,
    }),
    load: loadRssFeeds,
});

// ── Zevent: the final recap ──────────────────────────────────────────
export async function publishZeventRecap(sid, btn) {
    if (!(await askConfirm("Le message de suivi est figé avec le récapitulatif final, et l'événement Discord du serveur se termine. À faire une fois le Zevent fini.", { title: 'Publier le récapitulatif final ?', confirm: '🏁 Publier' }))) return;
    if (btn) btn.disabled = true;
    try {
        await api(`${server(sid)}/zevent/final-recap`, { method: 'POST' });
        toast('Récapitulatif final publié.', 'success');
    } catch (e) { /* handled by api() */ }
    finally { if (btn) btn.disabled = false; }
}

registerModuleCard('moduleZevent', {
    html: sid => cardHtml({
        className: 'u-mt-16',
        bodyId: 'zevent-recap',
        title: '🏁 Fin du Zevent',
        subtitle: 'Comme /zevent-fin : fige le suivi du serveur avec le récapitulatif final.',
        body: html`<button class="btn btn-primary btn-sm" data-click="publishZeventRecap" data-click-args="${actionArgs(sid, EL)}">🏁 Publier le récapitulatif final</button>`,
    }),
});

registerActions({
    loadRssFeeds,
    publishZeventRecap,
    resetRssFeed,
});
