// Proxies: every deck keeps its own sheet on the server (portal/proxies.py).
let proxyTab = "cockatrice", target = "custom";
// Adding is idempotent: a card already on the sheet keeps its quantity. The card view (custom.js) calls this too.
const addCustom = (ids, key = "custom") => api(`proxies/${key}/add`, "POST", { ids: ids.map(String) }).catch(ex => toast(ex.message));
const day = t => new Date(t.replace(" ", "T")).toLocaleDateString("en-GB", { day: "numeric", month: "short" });

async function viewProxies(key) {
  if (key) return viewSheet(key);
  const mine = turn;
  main.innerHTML = `<h1>Proxy printing</h1><p class="lead">Pick a deck or some custom cards. Each deck keeps its own sheet.</p>
    <div class="seg" role="group" aria-label="Where from">${[["cockatrice", "Cockatrice decks"], ["synced", "Synced decks"], ["custom", "Custom cards"], ["paste", "Paste or link"]].map(([k, t]) => `<button type="button" data-tab="${k}" aria-pressed="${proxyTab === k}">${t}</button>`).join("")}</div><div id="source" style="margin-top:1rem"><p role="status">Loading&hellip;</p></div>`;
  const [decks, { sheets, custom }] = await Promise.all([api("decks"), api("proxies")]);
  if (mine !== turn) return;
  const picked = new Set();
  let q = "", order = "updated";
  const SORTS = { updated: ["Recently updated", (a, b) => b.updated.localeCompare(a.updated)], created: ["Recently created", (a, b) => b.created.localeCompare(a.created)], name: ["Name", (a, b) => a.name.localeCompare(b.name)], mv: ["Mana value", (a, b) => a.mv - b.mv] };
  const shown = () => custom.filter(c => `${c.name} ${c.by} ${c.type}`.toLowerCase().includes(q.toLowerCase())).sort(SORTS[order][1]);
  const table = () => {
    const r = shown();
    $("#rows").innerHTML = `<table class="pick"><tr><th><input type="checkbox" id="all" aria-label="Select all shown" ${r.length && r.every(c => picked.has(c.id)) ? "checked" : ""}></th><th>Name</th><th>Type</th><th>By</th><th>Created</th><th>Updated</th></tr>
      ${r.map(c => `<tr><td><input type="checkbox" data-pickc="${c.id}" aria-label="Select ${esc(c.name)}" ${picked.has(c.id) ? "checked" : ""}></td><td><b>${esc(c.name)}</b></td><td>${esc(c.type)}</td><td>${esc(c.by)}</td><td>${day(c.created)}</td><td>${day(c.updated)}</td></tr>`).join("") || `<tr><td></td><td colspan="5">${custom.length ? "Nothing matches." : "No custom cards yet."}</td></tr>`}</table>`;
    $("#addsel").textContent = `Add ${picked.size || ""} to sheet`; $("#addsel").disabled = !picked.size;
  };
  const source = () => {
    const el = $("#source");
    if (proxyTab === "cockatrice" || proxyTab === "synced") el.innerHTML = `<section class="card">${decks[proxyTab].length ? `<ul class="list">${decks[proxyTab].map(d => { const s = sheets[d.id]; return `<li><span><b>${esc(d.name)}</b><span class="small muted">${d.creator ? `By ${esc(d.creator)}, ` : ""}${d.cards} cards, ${when(d.updated)}${s ? `. Sheet saved: ${s.total} cards` : ""}</span></span><a class="button small ${s ? "" : "plain"}" href="#/proxies/${d.id}">${s ? "Open sheet" : "Load"}</a></li>`; }).join("")}</ul>`
      : `<p class="muted">${proxyTab === "synced" ? `No synced decks. Add your Moxfield or Archidekt username in <a href="#/settings">settings</a>, or paste a deck link.` : `No decks on the server yet. Build one in <a href="/web/#/decks">Webatrice</a>.`}</p>`}</section>`;
    else if (proxyTab === "paste") el.innerHTML = `<section class="card"><form id="paste"><label for="pl">One card per line, or a Moxfield / Archidekt link</label><textarea id="pl" rows="6" maxlength="20000" placeholder="1 Sol Ring&#10;4 Lightning Bolt"></textarea><button>Make a sheet</button></form>${sheets.paste ? `<p class="small"><a href="#/proxies/paste">Open your last one: ${esc(sheets.paste.title)}, ${sheets.paste.total} cards</a></p>` : ""}</section>`;
    else {
      const keys = [...new Set(["custom", target, ...Object.keys(sheets)])];
      const title = k => sheets[k]?.title || [...decks.cockatrice, ...decks.synced].find(d => String(d.id) === k)?.name || (k === "paste" ? "Pasted list" : "Custom cards");
      el.innerHTML = `<section class="card"><div class="row"><label class="grow">Search<input type="search" id="pq" value="${esc(q)}"></label><label>Sort by<select id="ps">${Object.entries(SORTS).map(([k, [t]]) => `<option value="${k}" ${k === order ? "selected" : ""}>${t}</option>`).join("")}</select></label></div>
        <div class="scroll" id="rows"></div><div class="row" style="margin-top:1rem"><label>Sheet<select id="pt">${keys.map(k => `<option value="${k}" ${k === target ? "selected" : ""}>${esc(title(k))}</option>`).join("")}</select></label>
        <button type="button" id="addsel"></button>${sheets[target] ? `<a class="button plain" href="#/proxies/${target}">Open sheet</a>` : ""}</div></section>`;
      table();
    }
  };
  main.oninput = e => {
    const t = e.target;
    if (t.id === "pq") { q = t.value; table(); }
    else if (t.id === "ps") { order = t.value; table(); }
    else if (t.id === "pt") { target = t.value; source(); }
    else if (t.id === "all") { shown().forEach(c => t.checked ? picked.add(c.id) : picked.delete(c.id)); table(); $("#all").focus(); }
    else if (t.dataset.pickc) { const id = t.dataset.pickc; t.checked ? picked.add(id) : picked.delete(id); table(); $(`[data-pickc="${id}"]`).focus(); }
  };
  main.onsubmit = e => {
    e.preventDefault(); const text = $("#pl").value.trim(); if (!text) return toast("Paste a list or a link first");
    api("proxies/paste", "POST", { text }).then(() => location.hash = "#/proxies/paste", ex => toast(ex.message));
  };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.tab) { proxyTab = b.dataset.tab; $$("[data-tab]").forEach(x => x.setAttribute("aria-pressed", x === b)); source(); }
    if (b.id === "addsel") addCustom([...picked], target).then(() => location.hash = "#/proxies/" + target);
  };
  source();
}

let sheetSaving = Promise.resolve();                                 // sheet saves go out one at a time, in order
async function viewSheet(key) {
  const mine = turn, back = `<p><a href="#/proxies">All decks</a></p>`;
  main.innerHTML = back + `<p role="status">Loading the sheet&hellip;</p>`;
  await sheetSaving;
  let s;
  try { s = await api("proxies/" + encodeURIComponent(key)); }
  catch (ex) { if (mine === turn) main.innerHTML = back + `<p class="msg err" role="alert">${esc(ex.message)}</p>`; return; }
  if (mine !== turn) return;
  let page = 0;
  main.innerHTML = back + `<div class="head"><div><h1>${esc(s.title)}</h1><p class="muted">This sheet is remembered for this deck. Print at 100% size.</p></div>
    <div class="actions"><button type="button" data-custom>Add custom cards</button>${/^\d+$/.test(key) ? `<button type="button" class="plain" data-reload>Reset to deck list</button>` : ""}<button type="button" class="plain" data-clear>Clear</button></div></div>
    ${s.note ? `<p class="msg err">${esc(s.note)}</p>` : ""}<div class="work even"><section class="card"><h2>Cards</h2><ul class="list qtys" id="qtys"></ul></section>
    <section class="card"><h2>Preview</h2><div class="row" style="justify-content:space-between"><span class="seg">${[["a4", "A4"], ["letter", "Letter"]].map(([k, t]) => `<button type="button" data-paper="${k}" aria-pressed="${s.paper === k}">${t}</button>`).join("")}</span><span class="sum" id="sum" role="status"></span></div>
    <div id="sheet"></div><p class="small muted">Two-sided cards print their back as an extra card.</p><div class="actions"><button type="button" data-out="pdf">Download PDF</button><button type="button" class="plain" data-out="mpc">MPC Autofill order</button></div></section></div>`;
  const draw = () => {
    const all = s.cards.flatMap(c => Array(c.qty).fill(c)), pages = Math.max(Math.ceil(all.length / 9), 1);
    page = Math.min(page, pages - 1);
    $("#sum").textContent = `${all.length} cards on ${all.length ? pages : 0} pages`;
    $("#sheet").innerHTML = `<div class="sheet ${s.paper}">${Array.from({ length: 9 }, (_, i) => { const c = all[page * 9 + i]; return `<div>${!c ? "" : c.img ? `<img src="${esc(c.img)}" alt="${esc(c.name)}">` : `<span class="small">${esc(c.name)}</span>`}</div>`; }).join("")}</div>
      ${pages > 1 ? `<div class="row" style="justify-content:center"><button type="button" class="small ghost" data-page="-1" ${page ? "" : "disabled"}>Previous</button><span class="small">Page ${page + 1} of ${pages}</span><button type="button" class="small ghost" data-page="1" ${page < pages - 1 ? "" : "disabled"}>Next</button></div>` : ""}`;
    $("#qtys").innerHTML = s.cards.map((c, i) => `<li><span>${esc(c.name)}</span><span class="row" style="flex-wrap:nowrap;align-items:center"><button type="button" class="ghost" data-q="${i}" data-n="-1" aria-label="One less ${esc(c.name)}">&minus;</button><b>${c.qty}</b><button type="button" class="ghost" data-q="${i}" data-n="1" aria-label="One more ${esc(c.name)}">+</button></span></li>`).join("") || `<li class="muted">The sheet is empty. Add custom cards, or pick a deck.</li>`;
  };
  // Only what the player touched is sent over what was saved, so the other cards keep following the deck.
  const put = () => sheetSaving = sheetSaving.then(() => api("proxies/" + key, "PUT", { paper: s.paper, qty: s.saved })).catch(ex => toast(ex.message));
  const set = (c, n) => { c.qty = s.saved[c.key] = n; };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.paper) { s.paper = d.paper; $$("[data-paper]").forEach(x => x.setAttribute("aria-pressed", x === b)); draw(); put(); }
    if (d.q) { const c = s.cards[d.q]; set(c, Math.min(Math.max(c.qty + +d.n, 0), 99)); draw(); put(); $(`[data-q="${d.q}"][data-n="${d.n}"]`)?.focus(); }
    if (d.page) { page += +d.page; draw(); }
    if ("clear" in d) { s.cards.forEach(c => set(c, 0)); draw(); put(); }
    if ("reload" in d) { s.saved = {}; put().then(() => viewSheet(key)); }
    if ("custom" in d) { target = key; proxyTab = "custom"; location.hash = "#/proxies"; }
    if (d.out) download(b, d.out);
  };
  const download = async (button, format) => {
    button.disabled = true; toast("Making the file, this can take a minute");
    try {
      await sheetSaving;
      const r = await fetch(`/api/proxies/${key}/order`, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ format }) });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `The portal answered ${r.status}.`);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob()); a.download = format === "pdf" ? "proxies.pdf" : "mpc-order.zip";
      a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      toast("Downloaded");
    } catch (ex) { toast(ex.message); }
    button.disabled = false;
  };
  draw();
}
