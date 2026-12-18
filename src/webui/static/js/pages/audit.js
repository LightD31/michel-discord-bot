// The audit log card.
import { actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { html } from '../core/html.js';
import { state } from '../core/state.js';
import { UNAVAILABLE, cardHtml, noteHtml } from '../ui/card.js';

// ── Audit log ───────────────────────────────
// Who changed what from the dashboard: field names only, never a value.
export const AUDIT_ACTIONS = {
    'module.save': 'a enregistré le module',
    'secretsanta.draw': 'a lancé le tirage du Père Noël Secret',
    'secretsanta.reveal': 'a révélé les attributions du Père Noël Secret',
    'secretsanta.create': 'a créé une session de Père Noël Secret',
    'secretsanta.change': 'a modifié la session de Père Noël Secret',
    'secretsanta.cancel': 'a annulé la session de Père Noël Secret',
    'secretsanta.exclude': 'a exclu une paire du Père Noël Secret',
    'secretsanta.allow': 'a réautorisé une paire du Père Noël Secret',
    'gazette.publish': 'a publié la Gazette',
    'giveaway.draw': 'a tiré un giveaway',
    'giveaway.cancel': 'a annulé un giveaway',
    'giveaway.reroll': 'a refait le tirage d\'un giveaway',
    'suggestion.decide': 'a tranché une suggestion',
    'zevent.final_recap': 'a publié le récapitulatif final du Zevent',
    'rss.reset': 'a réinitialisé un flux RSS',
    'lldap.sync': 'a synchronisé LLDAP',
    'backup.run': 'a lancé une sauvegarde',
    'moderation.warn': 'a averti un membre',
    'moderation.timeout': 'a exclu temporairement un membre',
    'moderation.untimeout': 'a levé l\'exclusion d\'un membre',
    'moderation.kick': 'a expulsé un membre',
    'moderation.ban': 'a banni un membre',
    'moderation.unban': 'a débanni un membre',
    'module.toggle': 'a basculé le module',
    'module.restore': 'a restauré une version du module',
    'module.copy': 'a copié les réglages du module depuis un autre serveur',
    'embeds.publish': 'a publié les embeds',
    'bot_message.republish': 'a republié le message',
    'public_dashboard.create': 'a créé le lien des pages publiques',
    'public_dashboard.rotate': 'a renouvelé le lien des pages publiques',
    'rolemenu.create': 'a créé le menu de rôles',
    'rolemenu.update': 'a modifié le menu de rôles',
    'rolemenu.delete': 'a supprimé le menu de rôles',
    'infraction.revoke': 'a révoqué le cas',
    'template.test': 's\'est envoyé un test du modèle',
    'global_config.save': 'a enregistré la section',
    'config.cleanup': 'a nettoyé la configuration',
    'extensions.reload_all': 'a rechargé toutes les extensions',
    'extensions.reload': 'a rechargé l\'extension',
    'extensions.toggle': 'a basculé l\'extension',
    'short_url.create': 'a créé le lien court',
    'short_url.update': 'a modifié le lien court',
    'short_url.delete': 'a supprimé le lien court',
    'spotify.authorize': 'a connecté le compte Spotify du serveur',
    'youtube.authorize': 'a connecté le compte YouTube de la copie de la playlist',
    'spotify.mirror_match': 'a choisi un titre de la copie de la playlist',
    'twitch.connect': 'a connecté le compte Twitch',
    'onboarding.pack': 'a appliqué le pack',
    'onboarding.dismiss': 'a changé la liste « Pour bien démarrer »',
    'onboarding.announce': 'a annoncé Michel·le aux membres',
};

export function renderAuditCard() {
    return cardHtml({
        id: 'audit-card',
        bodyId: 'audit-list',
        title: 'Journal des modifications',
        subtitle: "Ce qui a été fait depuis le dashboard, par qui et quand (un an d'historique). Seuls les noms des champs modifiés sont notés, jamais leurs valeurs.",
    });
}

export function auditDetails(details) {
    const parts = [];
    if ('enabled' in details) parts.push(details.enabled ? 'activé' : 'désactivé');
    if ('count' in details) parts.push(`${details.count} embed(s)`);
    if ('participants' in details) parts.push(`${details.participants} participant(s)`);
    if ('dismissed' in details) parts.push(details.dismissed ? 'masquée' : 'réaffichée');
    if ('reloaded' in details) parts.push(`${details.reloaded} rechargée(s), ${details.failed} en échec`);
    if (details.error) parts.push('avec une erreur');
    return parts.join(', ');
}

export function auditEntryHtml(e) {
    const when = e.at ? new Date(e.at).toLocaleString('fr-FR') : '';
    const what = AUDIT_ACTIONS[e.action] || e.action;
    const label = e.target ? (state.moduleSchemas[e.target]?.label || e.target) : '';
    const extra = auditDetails(e.details || {});
    const changes = (e.changes || []).length > 0
        && html`<div class="u-c-text-muted u-fs-0_85em">Champs : ${e.changes.map((c, i) => html`${i ? ', ' : ''}<code>${c}</code>`)}</div>`;
    return html`
            <div class="u-p-6-0 u-bdb-1-solid-border audit-entry">
                <div><span class="u-c-text-muted">${when}</span> ·
                    <strong>${e.username || e.user_id || '?'}</strong>
                    ${what} ${label && html`<strong>${label}</strong>`}
                    ${extra && `(${extra})`}</div>
                ${changes}
            </div>`;
}

export async function loadAudit(serverId, before) {
    const container = document.getElementById('audit-list');
    if (!container) return;
    const base = serverId ? `/api/servers/${encodeURIComponent(serverId)}/audit` : '/api/audit';
    const url = before ? `${base}?before=${encodeURIComponent(before)}` : base;
    let entries = [];
    try {
        const data = await api(url, { quiet: true });
        entries = data?.entries || [];
    } catch (e) {
        if (!before) container.innerHTML = String(noteHtml(UNAVAILABLE));
        return;
    }
    container.querySelector('.audit-more')?.remove();
    if (!before) container.innerHTML = '';
    if (!before && entries.length === 0) {
        container.innerHTML = String(noteHtml('Aucune modification enregistrée.'));
        return;
    }
    container.insertAdjacentHTML('beforeend', html`${entries.map(auditEntryHtml)}`);
    if (entries.length >= 100) {
        const last = entries[entries.length - 1].id;
        container.insertAdjacentHTML('beforeend', html`
                <button type="button" class="u-mt-8 btn btn-ghost btn-sm audit-more"
                        data-click="loadAudit" data-click-args="${actionArgs(serverId || null, last)}">Plus ancien…</button>`);
    }
}

registerActions({
    loadAudit,
});
