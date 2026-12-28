// #/art and #/art/<deck id>: choose the artwork of each card in one of your decks (LAB-5). A real printing or a
// picture of your own (POST /api/printings); the deck keeps it, so everyone at the table sees it (deck_tools.py).
const printingOf = c => c.set && c.number ? `${c.set}:${c.number}` : c.number;
const zoneOf = c => c.side ? "side" : c.commander ? "commander" : "main";

async function viewArt(id) {
  if (id) return artDeck(id);
  const mine = turn;
  main.innerHTML = `<div class="wrap deck-page"><h1>Card art</h1><p role="status">Loading your decks&hellip;</p></div>`;
  const decks = await api("decks");
  if (mine !== turn) return;
  const all = [...decks.cockatrice, ...decks.synced].sort((a, b) => b.updated.localeCompare(a.updated));
  main.innerHTML = `<div class="wrap deck-page"><h1>Card art</h1><p class="lead">Choose the printing of each card in a deck, or a picture of your own. The deck keeps it, so everyone at the table sees it, in Webatrice and in Cockatrice.</p>
    ${all.length ? `<ul class="deck-grid">${all.map(d => deckTile(d, `#/art/${d.id}`)).join("")}</ul>` : `<p>No decks of yours yet. <a href="#/decks">Add one</a>.</p>`}</div>`;
  covers = null; await paintCovers();
}

async function artDeck(id) {
  const mine = turn, deck = await api(`decks/${id}`);
  if (mine !== turn) return;
  document.title = `Art: ${deck.name} - ultra-mtg`;
  const cards = deck.cards.filter(c => !c.custom).sort((a, b) => b.commander - a.commander || a.side - b.side || a.name.localeCompare(b.name));
  main.innerHTML = `<div class="wrap deck-page"><p class="small"><a href="#/decks/${deck.id}">&larr; ${esc(deck.name)}</a></p><h1>Card art</h1>
    <p class="lead">Pick a card to see its printings and the pictures players here gave it.${deck.source !== "cockatrice" ? " Art you choose stays when the deck syncs." : ""}</p>
    <ul class="cards art-cards">${cards.map((c, i) => `<li><button type="button" class="open" data-art="${i}" aria-label="${esc(c.name)}: choose its art">${c.img ? `<img class="pic" src="${esc(c.img)}" alt="" loading="lazy">` : ""}</button>
      <p>${esc(c.name)}${c.commander ? " (commander)" : c.side ? " (sideboard)" : ""}</p></li>`).join("") || "<li>No cards to choose art for.</li>"}</ul></div>`;
  main.onclick = e => { const n = e.target.closest("[data-art]")?.dataset.art; if (n !== undefined) artPicker(deck, cards[n]); };
}

async function artPicker(deck, c) {
  const now = printingOf(c), at = turn;
  dlg.className = "wide-dlg";
  dlg.innerHTML = `<h2>${esc(c.name)}</h2><p role="status">Loading its printings&hellip;</p>`;
  dlg.onclick = e => { if (e.target.closest("[data-close]")) dlg.close(); };
  dlg.showModal();
  let found;
  try { found = await api("printings?name=" + encodeURIComponent(c.name)); }
  catch (ex) { dlg.innerHTML = `<h2>${esc(c.name)}</h2><p class="msg err" role="alert">${esc(ex.message)}</p><div class="actions"><button type="button" class="plain" data-close>Close</button></div>`; return; }
  if (at !== turn || !dlg.open) return;
  const tile = (p, label) => `<li><button type="button" class="open" data-use="${esc(p.printing)}" aria-pressed="${p.printing === now}" aria-label="Use ${esc(label)}">
    <img class="pic" src="${esc(p.img)}" alt="" loading="lazy"></button><p>${p.printing === now ? "<b>In the deck</b><br>" : ""}${esc(label)}</p></li>`;
  const ownLabel = p => `${p.shown_name ? `"${p.shown_name}", ` : ""}a picture by ${p.by}`;
  const realLabel = p => [p.set, p.set.includes(p.released.slice(0, 4)) ? "" : p.released.slice(0, 4), ...p.style].filter(Boolean).join(" · ");
  dlg.innerHTML = `<h2>${esc(found.name)}</h2>
    ${found.own.length ? `<h3>Pictures players gave it</h3><ul class="cards own-prints">${found.own.map(p => tile(p, ownLabel(p))).join("")}</ul>` : ""}
    <h3>Printings, newest first</h3><ul class="cards own-prints">${found.real.filter(p => p.img).sort((x, y) => (y.printing === now) - (x.printing === now)).map(p => tile(p, realLabel(p))).join("")}</ul>
    <form id="art-own"><h3>A picture of your own</h3><label for="art-file">JPEG or PNG, landscape (about 4:3), or the whole card</label><input type="file" id="art-file" accept="image/jpeg,image/png" required>
      <label class="check"><input type="checkbox" id="art-full"> It is the whole card</label><button>Use my picture</button></form>
    <div class="actions"><button type="button" class="plain" data-close>Close</button></div>`;
  const use = async printing => {
    const r = await api(`decks/${deck.id}`, "POST", { cards: [{ name: c.name, zone: zoneOf(c), printing }] });
    dlg.close(); toast(r.message); route();
  };
  dlg.onclick = async e => {
    if (e.target.closest("[data-close]")) return dlg.close();
    const p = e.target.closest("[data-use]")?.dataset.use;
    if (!p) return;
    if (p === now) return dlg.close();
    try { await use(p); } catch (ex) { toast(ex.message); }
  };
  $("#art-own", dlg).onsubmit = async e => {
    e.preventDefault();
    const f = $("#art-file", dlg).files[0], b = $("button", e.target);
    if (!/^image\/(jpeg|png)$/.test(f?.type)) return toast("Choose a JPEG or PNG");
    b.disabled = true; b.textContent = "Saving\u2026";
    try {
      const body = new FormData(); body.append("image", await shrink(f), "art");
      const { url } = await api("cards/art", "POST", body);
      const made = await api("printings", "POST", { name: found.name, art: url, full_card: $("#art-full", dlg).checked, save: true });
      await use(made.printing);
    } catch (ex) { toast(ex.message || "That picture could not be read."); b.disabled = false; b.textContent = "Use my picture"; }
  };
}
