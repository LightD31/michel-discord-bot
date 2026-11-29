// The cards a module page shows under its settings (P43). Each feature registers
// its own here, so a new card touches its feature's file alone: the module page
// draws what is registered for the module, and render() loads it.
const CARDS = new Map();

// *card*: { html(sid, { modConfig }) → markup, load(sid) → starts filling it (optional),
// order → where it goes among the module's cards (default 0; modules load in import
// order, which isn't the page's) }.
export function registerModuleCard(module, card) {
    if (!CARDS.has(module)) CARDS.set(module, []);
    const cards = CARDS.get(module);
    cards.push(card);
    cards.sort((a, b) => (a.order || 0) - (b.order || 0));
}

export function moduleCardsHtml(module, sid, context = {}) {
    return (CARDS.get(module) || []).map(card => String(card.html(sid, context))).join('');
}

export function loadModuleCards(module, sid) {
    for (const card of CARDS.get(module) || []) card.load?.(sid);
}

export function registeredModules() {
    return [...CARDS.keys()];
}
