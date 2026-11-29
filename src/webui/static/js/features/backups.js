// Backups under the global page's « Sauvegardes » section (P45): the list, and
// « Sauvegarder maintenant » (as /sauvegarde). Developers only, as the page.
import { EL, actionArgs, registerActions } from '../core/actions.js';
import { api } from '../core/api.js';
import { html, raw } from '../core/html.js';
import { SPINNER, loadCard } from '../ui/card.js';
import { toast } from '../ui/toast.js';

const BODY = 'backups-list';

const decimal = n => n.toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

function bytes(n) {
    if (n >= 1024 ** 3) return `${decimal(n / 1024 ** 3)} Go`;
    if (n >= 1024 ** 2) return `${decimal(n / 1024 ** 2)} Mo`;
    return `${Math.max(1, Math.round(n / 1024))} Ko`;
}

export function renderBackupsPanel() {
    return String(html`
        <div class="backups-panel">
            <div class="u-d-flex u-jc-space-between u-ai-center u-mb-8">
                <strong>Sauvegardes sur le disque</strong>
                <button class="btn btn-primary btn-sm" data-click="runBackup" data-click-args="${actionArgs(EL)}">💾 Sauvegarder maintenant</button>
            </div>
            <div id="${BODY}">${raw(SPINNER)}</div>
            <p class="u-c-text-muted u-fs-0_8rem">La restauration se fait en ligne de commande (<code>scripts/restore_backup.py</code>, voir le RUNBOOK).</p>
        </div>`);
}

export function backupsHtml(data) {
    return html`<p class="me-row-sub">Les ${data.keep} plus récentes sont gardées.</p>
        <ul class="badge-stats">${data.backups.map(b => html`
            <li class="badge-stat">
                <div class="me-row-main">
                    <div class="me-row-title">${new Date(b.at).toLocaleString('fr-FR', { dateStyle: 'medium', timeStyle: 'short' })}</div>
                    <p class="me-row-sub">${b.databases} base${b.databases > 1 ? 's' : ''} · ${b.documents.toLocaleString('fr-FR')} documents</p>
                </div>
                <span class="badge-stat-count">${bytes(b.size)}</span>
            </li>`)}</ul>`;
}

export function loadBackups() {
    return loadCard(BODY, '/api/backups', backupsHtml, {
        empty: 'Aucune sauvegarde pour le moment.',
        isEmpty: data => !data.backups.length,
    });
}

export async function runBackup(btn) {
    if (btn) {
        btn.disabled = true;
        btn.textContent = '⏳ Sauvegarde en cours…';
    }
    try {
        await api('/api/backups/run', { method: 'POST' });
        toast('Sauvegarde terminée.', 'success');
        loadBackups();
    } catch (e) { /* handled by api() */ }
    finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = '💾 Sauvegarder maintenant';
        }
    }
}

registerActions({
    runBackup,
});
