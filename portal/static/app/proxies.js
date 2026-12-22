// Proxies. Still SAMPLE data (phase 2b).
/* ── proxies ── */
const setups = new Map();                    // deck key -> { title, qty, paper, page }: one sheet per deck, kept for the visit
let proxyTab = "cockatrice", target = "custom";
const cardKey = c => "custom:" + c.id;
const official = n => OFFICIAL.find(o => o.name.toLowerCase() === n.toLowerCase());
const DECKS = () => ({ cockatrice: D.cockatriceDecks, moxfield: D.moxfieldDecks });
const deckOf = key => { const [from, i] = key.split("-"); return DECKS()[from]?.[i]; };
const newSetup = (title, names = []) => ({ title, paper: "a4", page: 0, qty: new Map(names.map(n => [n, 1])) });
function setup(key) {
  if (!setups.has(key)) {
    const deck = deckOf(key);
    if (!deck && key !== "custom") return null;
    setups.set(key, deck ? newSetup(deck.name, deck.list) : newSetup("Custom cards"));
  }
  return setups.get(key);
}
// Adding is idempotent: a card already on the sheet keeps its quantity.
const addCustom = (ids, key) => { const s = setup(key) || setup("custom"); ids.forEach(id => { const k = "custom:" + id; if (!s.qty.has(k)) s.qty.set(k, 1); }); };
const total = s => [...s.qty.values()].reduce((a, b) => a + b, 0);
const proxyName = k => k.startsWith("custom:") ? oneLine(D.custom.find(c => cardKey(c) === k)?.name || "Deleted card") : k;
const proxyFace = k => { const c = D.custom.find(c => cardKey(c) === k); return c ? cardHTML(c) : official(k) ? `<img src="${official(k).img}" alt="${esc(k)}">` : ""; };
const day = t => new Date(t).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

function viewProxies(key) {
  // A real server deck: the working proxy page until this view is wired up.
  if (/^\d+$/.test(key || "")) return location.replace("/proxies?deck=" + key);
  if (key) return viewSheet(key);
  main.innerHTML = preview("/proxies", "the current proxy printing page") + `<h1>Proxy printing</h1><p class="lead">Pick a deck or some custom cards. Each deck keeps its own sheet.</p>
    <div class="seg" role="group" aria-label="Where from">${[["cockatrice", "Cockatrice decks"], ["moxfield", "Moxfield decks"], ["custom", "Custom cards"], ["paste", "Paste or link"]].map(([k, t]) => `<button type="button" data-tab="${k}" aria-pressed="${proxyTab === k}">${t}</button>`).join("")}</div><div id="source" style="margin-top:1rem"></div>`;
  const picked = new Set();
  let q = "", order = "updated";
  const SORTS = { updated: ["Recently updated", (a, b) => b.updated - a.updated], created: ["Recently created", (a, b) => b.created - a.created], name: ["Name", (a, b) => oneLine(a.name).localeCompare(oneLine(b.name))], mv: ["Mana value", (a, b) => mvOf(a) - mvOf(b)] };
  const shown = () => D.custom.filter(c => (oneLine(c.name) + " " + c.creator + " " + typeLine(c)).toLowerCase().includes(q.toLowerCase())).sort(SORTS[order][1]);
  const table = () => {
    const r = shown();
    $("#rows").innerHTML = `<table class="pick"><tr><th><input type="checkbox" id="all" aria-label="Select all shown" ${r.length && r.every(c => picked.has(c.id)) ? "checked" : ""}></th><th>Name</th><th>Type</th><th>By</th><th>Created</th><th>Updated</th></tr>
      ${r.map(c => `<tr><td><input type="checkbox" data-pickc="${c.id}" aria-label="Select ${esc(oneLine(c.name))}" ${picked.has(c.id) ? "checked" : ""}></td><td><b>${esc(oneLine(c.name))}</b></td><td>${esc(typeLine(c))}</td><td>${esc(c.creator)}</td><td>${day(c.created)}</td><td>${day(c.updated)}</td></tr>`).join("") || `<tr><td></td><td colspan="5">Nothing matches.</td></tr>`}</table>`;
    $("#addsel").textContent = `Add ${picked.size || ""} to sheet`; $("#addsel").disabled = !picked.size;
  };
  const source = () => {
    const el = $("#source");
    if (DECKS()[proxyTab]) el.innerHTML = `<section class="card"><ul class="list">${DECKS()[proxyTab].map((d, i) => { const s = setups.get(`${proxyTab}-${i}`); return `<li><span><b>${esc(d.name)}</b><span class="small muted">${d.cards} cards, ${d.when}${s ? `. Sheet saved: ${total(s)} cards` : ""}</span></span><a class="button small ${s ? "" : "plain"}" href="#/proxies/${proxyTab}-${i}">${s ? "Open sheet" : "Load"}</a></li>`; }).join("")}</ul></section>`;
    else if (proxyTab === "paste") el.innerHTML = `<section class="card"><form id="paste"><label for="pl">One card per line, or a Moxfield / Archidekt link</label><textarea id="pl" rows="6" placeholder="1 Sol Ring&#10;4 Lightning Bolt"></textarea><button>Make a sheet</button></form></section>`;
    else {
      el.innerHTML = `<section class="card"><div class="row"><label class="grow">Search<input type="search" id="pq" value="${esc(q)}"></label><label>Sort by<select id="ps">${Object.entries(SORTS).map(([k, [t]]) => `<option value="${k}" ${k === order ? "selected" : ""}>${t}</option>`).join("")}</select></label></div>
        <div class="scroll" id="rows"></div><div class="row" style="margin-top:1rem"><label>Sheet<select id="pt">${[...new Set(["custom", target, ...setups.keys()])].filter(k => k !== "paste").map(k => `<option value="${k}" ${k === target ? "selected" : ""}>${esc(setups.get(k)?.title || "Custom cards")}</option>`).join("")}</select></label>
        <button type="button" id="addsel"></button>${setups.has(target) ? `<a class="button plain" href="#/proxies/${target}">Open sheet</a>` : ""}</div></section>`;
      table();
    }
  };
  main.oninput = e => {
    const t = e.target;
    if (t.id === "pq") { q = t.value; table(); }
    else if (t.id === "ps") { order = t.value; table(); }
    else if (t.id === "pt") { target = t.value; source(); }
    else if (t.id === "all") { shown().forEach(c => t.checked ? picked.add(c.id) : picked.delete(c.id)); table(); $("#all").focus(); }
    else if (t.dataset.pickc) { const id = +t.dataset.pickc; t.checked ? picked.add(id) : picked.delete(id); table(); $(`[data-pickc="${id}"]`).focus(); }
  };
  main.onsubmit = e => {
    e.preventDefault(); const v = $("#pl").value.trim(); if (!v) return toast("Paste a list or a link first");
    if (/^https?:/.test(v)) return nope("links are not fetched; paste card names to try it");
    const s = newSetup("Pasted list"), miss = [];
    for (const line of v.split("\n")) { const m = line.trim().match(/^(?:(\d+)x?\s+)?(.+)$/); if (!m) continue; const o = official(m[2].trim()); o ? s.qty.set(o.name, Math.min(+m[1] || 1, 99)) : miss.push(m[2]); }
    if (!s.qty.size) return toast(`Not in the sample cards: ${miss.join(", ")}`);
    setups.set("paste", s); location.hash = "#/proxies/paste"; if (miss.length) toast(`Not in the sample cards: ${miss.join(", ")}`);
  };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.tab) { proxyTab = b.dataset.tab; $$("[data-tab]").forEach(x => x.setAttribute("aria-pressed", x === b)); source(); }
    if (b.id === "addsel") { addCustom([...picked], target); location.hash = "#/proxies/" + target; }
  };
  source();
}

function viewSheet(key) {
  const s = setup(key);
  if (!s) { location.hash = "#/proxies"; return; }
  main.innerHTML = preview("/proxies", "the current proxy printing page") + `<p><a href="#/proxies">All decks</a></p><div class="head"><div><h1>${esc(s.title)}</h1><p class="muted">This sheet is remembered for this deck. Print at 100% size.</p></div>
    <div class="actions"><button type="button" data-custom>Add custom cards</button>${deckOf(key) ? `<button type="button" class="plain" data-reload>Reset to deck list</button>` : ""}<button type="button" class="plain" data-clear>Clear</button></div></div>
    <div class="work even"><section class="card"><h2>Cards</h2><ul class="list qtys" id="qtys"></ul></section>
    <section class="card"><h2>Preview</h2><div class="row" style="justify-content:space-between"><span class="seg">${[["a4", "A4"], ["letter", "Letter"]].map(([k, t]) => `<button type="button" data-paper="${k}" aria-pressed="${s.paper === k}">${t}</button>`).join("")}</span><span class="sum" id="sum" role="status"></span></div>
    <div id="sheet"></div><div class="actions"><button type="button" data-out="pdf">Download PDF</button><button type="button" class="plain" data-out="mpc">MPC Autofill order</button></div></section></div>`;
  const draw = () => {
    const all = [...s.qty].flatMap(([k, n]) => Array(n).fill(k)), pages = Math.max(Math.ceil(all.length / 9), 1);
    s.page = Math.min(s.page, pages - 1);
    $("#sum").textContent = `${all.length} cards on ${all.length ? pages : 0} pages`;
    $("#sheet").innerHTML = `<div class="sheet ${s.paper}">${Array.from({ length: 9 }, (_, i) => `<div>${all[s.page * 9 + i] ? proxyFace(all[s.page * 9 + i]) : ""}</div>`).join("")}</div>
      ${pages > 1 ? `<div class="row" style="justify-content:center"><button type="button" class="small ghost" data-page="-1" ${s.page ? "" : "disabled"}>Previous</button><span class="small">Page ${s.page + 1} of ${pages}</span><button type="button" class="small ghost" data-page="1" ${s.page < pages - 1 ? "" : "disabled"}>Next</button></div>` : ""}`;
    $("#qtys").innerHTML = [...s.qty].map(([k, n]) => `<li><span>${esc(proxyName(k))}</span><span class="row" style="flex-wrap:nowrap;align-items:center"><button type="button" class="ghost" data-q="${esc(k)}" data-n="-1" aria-label="One less ${esc(proxyName(k))}">&minus;</button><b>${n}</b><button type="button" class="ghost" data-q="${esc(k)}" data-n="1" aria-label="One more ${esc(proxyName(k))}">+</button></span></li>`).join("") || `<li class="muted">The sheet is empty. Add custom cards, or pick a deck.</li>`;
  };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.paper) { s.paper = d.paper; $$("[data-paper]").forEach(x => x.setAttribute("aria-pressed", x === b)); draw(); }
    if (d.q) { const n = Math.min((s.qty.get(d.q) || 0) + +d.n, 99); n > 0 ? s.qty.set(d.q, n) : s.qty.delete(d.q); draw(); $$("[data-q]").find(x => x.dataset.q === d.q && x.dataset.n === d.n)?.focus(); }
    if (d.page) { s.page += +d.page; draw(); }
    if ("clear" in d) { s.qty.clear(); draw(); }
    if ("reload" in d) { setups.delete(key); viewSheet(key); }
    if ("custom" in d) { target = key === "paste" ? "custom" : key; proxyTab = "custom"; location.hash = "#/proxies"; }
    if (d.out) nope(s.qty.size ? "nothing is generated here yet" : "the sheet is empty");
  };
  draw();
}
