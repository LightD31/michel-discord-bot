// guildlist: servers of the bot, ticked by name (a global setting: a developer sees them all).
import { html } from '../../core/html.js';
import { state } from '../../core/state.js';

export function guildName(id) {
    return state.servers?.[id]?.name || `Serveur inconnu (${id})`;
}

const asIds = (value) => (Array.isArray(value) ? value.map(String) : []);

export const guildListField = {
    render: ({ key, value }) => {
        const ticked = new Set(asIds(value));
        // A server the bot has left stays listed, so that it can be unticked.
        const ids = [...new Set([...Object.keys(state.servers || {}), ...ticked])]
            .sort((a, b) => guildName(a).localeCompare(guildName(b), 'fr'));
        return html`<div class="guild-list" role="group" aria-label="Serveurs" data-field="${key}" data-type="guildlist">
                ${ids.length ? ids.map(id => html`<label class="guild-choice">
                    <input type="checkbox" value="${id}" ${ticked.has(id) ? 'checked' : ''}> <span>${guildName(id)}</span>
                </label>`) : html`<span class="preview-muted">Le bot n'est sur aucun serveur.</span>`}
            </div>`;
    },
    collect: (el) => [...el.querySelectorAll('input:checked')].map(box => box.value),
};
