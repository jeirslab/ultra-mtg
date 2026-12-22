// Custom cards: editor, collection, community. Still SAMPLE data (phase 2a).
/* ── picker: scrollable list, type-ahead, custom entries ── */
const mine = { types: [], subtypes: [], sets: [], keywords: [] };   // "saved to your account"
function picker({ title, kind, options, selected, multi, done }) {
  let at = 0, shown = [];
  const chosen = new Set(selected);
  dlg.className = "";
  dlg.innerHTML = `<h2 id="pt">${esc(title)}</h2>
    <input type="text" role="combobox" aria-expanded="true" aria-controls="opts" aria-labelledby="pt" placeholder="Type to search or add your own" autocomplete="off" maxlength="40">
    <ul class="opts" id="opts" role="listbox" aria-multiselectable="${!!multi}" aria-label="${esc(title)}"></ul>
    <p class="small muted">Custom entries are saved to your account for next time.</p>
    <div class="actions"><button type="button" data-done>Done</button></div>`;
  const q = $("input", dlg), ul = $("ul", dlg);
  const all = () => [...options.map(o => Array.isArray(o) ? o : [o, ""]), ...mine[kind].map(o => [o, "yours"])];
  const draw = () => {
    const s = q.value.trim().toLowerCase();
    shown = all().filter(([v, d]) => (v + " " + d).toLowerCase().includes(s)).sort((a, b) => b[0].toLowerCase().startsWith(s) - a[0].toLowerCase().startsWith(s));
    if (s && !all().some(([v]) => v.toLowerCase() === s)) shown.push([q.value.trim(), "add as custom", true]);
    at = Math.min(at, Math.max(shown.length - 1, 0));
    ul.innerHTML = shown.map(([v, d], i) => `<li role="option" id="o${i}" data-i="${i}" class="${i === at ? "at" : ""}" aria-selected="${chosen.has(v)}"><span>${chosen.has(v) ? "\u2713 " : ""}${esc(v)}</span><span class="muted small">${esc(d)}</span></li>`).join("");
    q.setAttribute("aria-activedescendant", shown.length ? "o" + at : "");
    $("#o" + at, ul)?.scrollIntoView({ block: "nearest" });
  };
  const finish = () => { dlg.close(); done([...chosen]); };
  const pick = i => {
    const [v, , isNew] = shown[i] || []; if (!v) return;
    if (isNew) { mine[kind].push(v); toast(`"${v}" saved to your account (preview)`); q.value = ""; }
    if (multi) { chosen.has(v) ? chosen.delete(v) : chosen.add(v); at = i; draw(); } else { chosen.clear(); chosen.add(v); finish(); }
  };
  q.oninput = () => { at = 0; draw(); };
  q.onkeydown = e => {
    if (e.key === "ArrowDown") at = Math.min(at + 1, shown.length - 1);
    else if (e.key === "ArrowUp") at = Math.max(at - 1, 0);
    else if (e.key === "Enter") { e.preventDefault(); return pick(at); }
    else return;
    e.preventDefault(); draw();
  };
  ul.onclick = e => { const li = e.target.closest("li"); if (li) pick(+li.dataset.i); };
  $("[data-done]", dlg).onclick = finish;
  draw(); dlg.showModal(); q.focus();
}

/* ── editor ── */
const blank = () => ({ name: "", cost: "", types: ["Creature"], subs: [], keywords: [], reminders: false, text: "", flavor: "", set: "CMG", pt: "", border: "black", holo: false, art: "", zoom: 1, x: 0, y: 0, creator: D.me });
let draft = blank(), locked = null, more = false, ai = null;
const log = [];
const load = (c, lock = null) => { draft = { ...blank(), ...structuredClone(c) }; locked = lock; location.hash === "#/custom" ? route() : location.hash = "#/custom"; };
const loadOfficial = o => load({ name: o.name, cost: o.cost, type: o.type, types: o.type.split(" \u2014 ")[0].split(" "), subs: (o.type.split(" \u2014 ")[1] || "").split(" ").filter(Boolean),
  text: o.text, flavor: o.flavor, set: o.set, pt: o.pt, art: o.art, artist: o.artist, colors: o.colors, variantOf: o.name }, o);

const addCost = (s, d) => {
  let list = costSyms(draft.cost);
  if (s === "generic" || s === "0") {                       // generic mana is one number, not repeated pips
    const n = list.find(isNum);
    list = list.filter(x => x !== n);
    const v = s === "0" ? (n === "0" || d < 0 ? null : 0) : Math.min(Math.max((+n || 0) + d, 0), 20) || null;
    if (v !== null) list.unshift(String(v));
  } else if (d > 0) list.push(s);
  else { const i = list.lastIndexOf(s); if (i >= 0) list.splice(i, 1); }
  if (list.length > 12) return toast("That is plenty of mana: 12 symbols at most");
  const rank = x => /^[XYZ]$/.test(x) ? 0 : isNum(x) ? 1 : 2 + "CSWUBRG".indexOf(x.replace(/^2\//, "")[0]);
  draft.cost = list.sort((a, b) => rank(a) - rank(b)).map(x => `{${x}}`).join("");
};

// Every symbol Scryfall says can appear in a cost, grouped by what it is.
const COMMON = ["W", "U", "B", "R", "G", "C", "X"];
const GROUPS = (() => {
  const rest = SYMBOLS.filter(x => x.cost && !isNum(x.s) && !COMMON.includes(x.s)).map(x => x.s);
  const take = test => rest.splice(0, rest.length, ...rest.filter(s => !test(s))) && SYMBOLS.filter(x => x.cost && test(x.s) && !isNum(x.s) && !COMMON.includes(x.s)).map(x => x.s);
  const g = [["Variable and snow", take(s => /^[YZS]$/.test(s))], ["Hybrid", take(s => /^[WUBRGC]\/[WUBRG]$/.test(s))], ["Two generic or one colour", take(s => /^2\//.test(s))], ["Phyrexian (pay life)", take(s => /\/P$/.test(s))]];
  return [...g, ["Unusual", rest]];
})();

function trayHTML() {
  const list = costSyms(draft.cost), generic = list.find(isNum);
  const b = s => {
    const g = s === "generic", n = g ? +(generic || 0) : s === "0" ? +(generic === "0") : list.filter(x => x === s).length;
    return `<button type="button" class="${n ? "on" : ""}" data-sym="${s}" title="${esc(g ? "Generic mana" : symName(s))}" aria-label="${esc(g ? "Generic mana" : symName(s))}, ${n} in cost. Press to add, minus to remove."><img src="${symURL(g ? String(n || 1) : s)}" alt="">${n > 1 && !g ? `<span class="n">${n}</span>` : ""}</button>`;
  };
  return `<div class="tray ${more ? "all" : ""}" role="group" aria-label="Mana cost: click adds, right-click removes">${["0", "generic", ...COMMON].map(b).join("")}
    <button type="button" class="word" data-more aria-expanded="${more}">${more ? "Fewer" : "All symbols"}</button>
    <button type="button" class="word" data-less ${list.length ? "" : "disabled"} aria-label="Remove the last mana symbol">Undo</button>
    ${more ? GROUPS.map(([t, l]) => `<span class="group">${t}</span>${l.map(b).join("")}`).join("") : ""}</div>`;
}

function editorCard() {
  const c = draft, dis = locked ? "disabled" : "";
  const bg = c.frameImg ? `style="background-image:url('${esc(c.frameImg)}');background-position:${c.frameX ?? 50}% ${c.frameY ?? 50}%"` : "";
  const art = c.art
    ? `<img class="pic-art" src="${esc(c.art)}" alt="Card art" draggable="false" style="transform:translate(${c.x}%,${c.y}%) scale(${c.zoom})">
       ${locked ? "" : `<div class="art-pan" tabindex="0" role="application" aria-label="Card art. Drag or use arrow keys to move, plus and minus to zoom."></div>
       <div class="art-tools"><input type="range" min="1" max="3" step="0.05" value="${c.zoom}" aria-label="Zoom art" data-k="zoom"><label><input type="checkbox" data-k="holo" ${c.holo ? "checked" : ""}> Holo</label><button type="button" data-upload>Replace</button></div>`}`
    : `<div class="art-empty"><button type="button" data-upload>Upload image</button><button type="button" class="ghost" data-sample>Use sample art</button><span>JPEG or PNG, centred for you</span></div>`;
  const creature = c.types.includes("Creature") || c.subs.includes("Vehicle");
  return `<div class="mc" ${pins(c)} data-frame="${frameOf(c)}" data-border="${c.border}"><div class="mc-in" ${bg}>
    <div class="mc-bar"><textarea class="mc-name" rows="1" data-k="name" aria-label="Card name" placeholder="Name your card" maxlength="80">${esc(c.name)}</textarea><span class="mc-cost" aria-label="Current cost">${costSyms(c.cost).map(sym).join("")}</span></div>
    ${locked ? "" : `<div class="tray-slot">${trayHTML()}</div>`}
    <div class="mc-art ${c.holo ? "holo" : ""}">${art}</div><div class="mc-space"></div>
    <div class="mc-bar mc-type"><button type="button" class="field" data-pick="types" aria-label="Card types" ${dis}>${esc(c.types.join(" ") || "Type")}</button><span>&mdash;</span>
      <button type="button" class="field" data-pick="subtypes" aria-label="Subtypes" ${dis}>${esc(c.subs.join(" ") || "Subtype")}</button>
      <button type="button" class="field mc-set" data-pick="sets" aria-label="Set code" ${dis}>${esc(c.set || "SET")}</button></div>
    <div class="mc-rules">
      ${locked ? `<p class="oracle" ${alias(c) ? "" : "hidden"}>${esc(c.variantOf)}</p>` : ""}
      ${locked ? "" : `<div class="kw"><button type="button" class="field" data-pick="keywords" aria-label="Keyword abilities">${!c.keywords.length ? `<span class="muted-kw">+ keyword</span>` : c.reminders ? c.keywords.map(k => `<span>${esc(k)}${reminder(k)}</span>`).join("") : esc(c.keywords.join(", "))}</button><label><input type="checkbox" data-k="reminders" ${c.reminders ? "checked" : ""}> Reminder text</label></div>`}
      <textarea data-k="text" aria-label="Rules text" placeholder="Rules text" rows="2" maxlength="600" ${dis}>${esc(c.text)}</textarea>
      <textarea class="fl" data-k="flavor" aria-label="Flavour text" placeholder="Flavour text" rows="1" maxlength="300">${esc(c.flavor)}</textarea></div>
    <div class="mc-foot"><span>${esc(c.artist || "")}</span>${creature ? `<input class="pt" data-k="pt" aria-label="Power and toughness" placeholder="P/T" value="${esc(c.pt)}" maxlength="7" ${dis}>` : ""}</div>
  </div></div>`;
}

function underHTML() {
  if (locked) return `<div class="locked"><p><b>Renamed variant of ${esc(locked.name)}.</b> The rules treat it as the original, so only the name and flavour text can change.</p></div>
    <div class="actions"><button type="button" data-save>Save variant</button><button type="button" class="plain" data-new>Start a blank card</button></div>`;
  return `<div class="row"><span class="small muted">Frame</span><span class="seg"><button type="button" data-frame-pick="" aria-pressed="${!draft.frame && !draft.frameImg}">Auto</button></span><div class="swatches">${D.frames.map(f => `<button type="button" class="mc-sw" data-frame="${f}" data-frame-pick="${f}" aria-pressed="${!draft.frameImg && draft.frame === f}" aria-label="${f} frame" title="${f}"></button>`).join("")}</div>
      <button type="button" class="small ghost" data-frame-upload>Upload background</button></div>
    ${draft.frameImg ? `<div class="row"><label class="grow">Background left to right<input type="range" min="0" max="100" data-k="frameX" value="${draft.frameX ?? 50}"></label><label class="grow">Background top to bottom<input type="range" min="0" max="100" data-k="frameY" value="${draft.frameY ?? 50}"></label></div>` : ""}
    <div class="row"><span class="small muted">Border</span><span class="seg">${["black", "white", "borderless"].map(b => `<button type="button" data-border-pick="${b}" aria-pressed="${draft.border === b}">${b}</button>`).join("")}</span></div>
    <div class="actions"><button type="button" data-save>Save card</button><button type="button" class="plain" data-new>New blank card</button><button type="button" class="plain" data-official>Load an official card</button></div>`;
}

const IDEAS = [2, 4, 9, 10, 6, 11];
function chatHTML() {
  if (!ai) return `<h2>Card maker</h2><p>Connect your own AI and ask it for card ideas. It can read your collection and add cards to it.</p>
    <div class="actions">${["Grok", "ChatGPT", "Claude"].map(n => `<button type="button" class="plain" data-connect="${n}">Connect ${n}</button>`).join("")}</div>
    <p class="small muted">No account? The house image maker stays as a fallback when it is switched on.</p>`;
  return `<div class="row" style="justify-content:space-between"><h2 style="margin:0">Card maker</h2><span class="small"><span class="tag">${ai} connected</span> <button type="button" class="small ghost" data-disconnect>Disconnect</button></span></div>
    <div class="log" aria-live="polite">${log.map(m => `<p class="${m.you ? "you" : ""}">${esc(m.text)}</p>${m.ideas ? `<div class="ideas">${m.ideas.map(i => `<button type="button" class="open" data-idea="${i}" aria-label="Open ${esc(oneLine(D.custom[i]?.name || ""))} in the editor">${D.custom[i] ? cardHTML(D.custom[i]) : ""}</button>`).join("")}</div>` : ""}`).join("")}</div>
    <div class="actions"><button type="button" class="small ghost" data-ask="Suggest a card">Suggest a card</button><button type="button" class="small ghost" data-ask="Make three cards for our playgroup">Make three</button><button type="button" class="small ghost" data-ask="Review my collection">Review my collection</button></div>
    <form><input type="text" aria-label="Message to ${ai}" placeholder="A goblin who is always late..." maxlength="300"><button>Send</button></form>`;
}
function ask(text) {
  log.push({ you: true, text });
  if (/review/i.test(text)) log.push({ text: `Sample reply: you have ${D.custom.filter(c => c.creator === D.me).length} cards, mostly green, white and blue. No red yet. Want a red one?` });
  else if (/three|several|many/i.test(text)) log.push({ text: "Sample reply: here are three. Pick one to open it on the card.", ideas: IDEAS.slice(0, 3) });
  else log.push({ text: "Sample reply: how about this one? Open it to tweak it.", ideas: [IDEAS[log.length % IDEAS.length]] });
}

function upload(then) {
  const i = document.createElement("input"); i.type = "file"; i.accept = "image/jpeg,image/png";
  i.onchange = () => { const f = i.files[0]; if (!f) return; if (!/^image\/(jpeg|png)$/.test(f.type)) return toast("Choose a JPEG or PNG"); then(URL.createObjectURL(f)); };
  i.click();
}

function viewEditor() {
  main.innerHTML = subnav("#/custom") + preview("/custom", "the current custom cards page") + `<div class="editor"><section aria-label="Card editor"><h1 class="skip">Card editor</h1><div id="cardbox"></div>
    <p class="small muted" style="margin:.5rem 0 0">Click anywhere on the card to edit. Right-click a mana symbol (or press minus) to take one off.</p><div class="under" id="under"></div></section>
    <aside class="card chat" id="chat" aria-label="Card maker chat"></aside></div>`;
  const box = $("#cardbox"), under = $("#under"), chat = $("#chat");
  const draw = focus => { box.innerHTML = editorCard(); under.innerHTML = underHTML(); if (focus) $(focus, main)?.focus({ preventScroll: true }); };
  const drawChat = () => { chat.innerHTML = chatHTML(); const l = $(".log", chat); if (l) l.scrollTop = l.scrollHeight; };
  const symbol = (btn, d) => { const s = btn.dataset.sym; addCost(s, d); draw(`[data-sym="${s}"]`); };
  const moveArt = (dx, dy, dz = 0) => {
    draft.zoom = Math.min(Math.max(draft.zoom + dz, 1), 3);
    const lim = (draft.zoom - 1) * 50 + 15;
    draft.x = Math.min(Math.max(draft.x + dx, -lim), lim); draft.y = Math.min(Math.max(draft.y + dy, -lim), lim);
    $(".pic-art", box).style.transform = `translate(${draft.x}%,${draft.y}%) scale(${draft.zoom})`;
    const r = $("[data-k=zoom]", box); if (r) r.value = draft.zoom;
  };
  box.oncontextmenu = e => { const b = e.target.closest("[data-sym]"); if (b) { e.preventDefault(); symbol(b, -1); } };
  box.onkeydown = e => {
    const b = e.target.closest("[data-sym]");
    if (b && ["-", "Delete", "Backspace"].includes(e.key)) { e.preventDefault(); return symbol(b, -1); }
    if (e.target.classList.contains("art-pan")) {
      const m = { ArrowLeft: [-2, 0], ArrowRight: [2, 0], ArrowUp: [0, -2], ArrowDown: [0, 2], "+": [0, 0, .1], "=": [0, 0, .1], "-": [0, 0, -.1] }[e.key];
      if (m) { e.preventDefault(); moveArt(...m); }
    }
  };
  box.onpointerdown = e => {
    const p = e.target.closest(".art-pan"); if (!p) return;
    p.setPointerCapture(e.pointerId);
    let x = e.clientX, y = e.clientY;
    p.onpointermove = ev => { moveArt((ev.clientX - x) / p.clientWidth * 100, (ev.clientY - y) / p.clientHeight * 100); x = ev.clientX; y = ev.clientY; };
    p.onpointerup = p.onpointercancel = () => p.onpointermove = null;
  };
  main.oninput = e => {
    const k = e.target.dataset.k; if (!k) return;
    draft[k] = e.target.type === "checkbox" ? e.target.checked : ["zoom", "frameX", "frameY"].includes(k) ? +e.target.value : e.target.value;
    if (k === "zoom") return moveArt(0, 0);
    if (k === "holo") $(".mc-art", box).classList.toggle("holo", draft.holo);
    if (k === "reminders") draw("[data-k=reminders]");
    if (k === "name" && locked) $(".oracle", box).hidden = !alias(draft);
    if (["name", "text", "flavor"].includes(k)) fit($(".mc-rules", box));
    if (k === "frameX" || k === "frameY") $(".mc-in", box).style.backgroundPosition = `${draft.frameX ?? 50}% ${draft.frameY ?? 50}%`;
  };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b || !main.contains(b)) return;
    const d = b.dataset;
    if (d.sym) return symbol(b, 1);
    if ("more" in d) { more = !more; return draw("[data-more]"); }
    if ("less" in d) { draft.cost = draft.cost.replace(/\{[^}]*\}$/, ""); return draw("[data-less]"); }
    if ("upload" in d) return upload(u => { Object.assign(draft, { art: u, artist: "Your upload", zoom: 1, x: 0, y: 0 }); draw(".art-pan"); });
    if ("sample" in d) { Object.assign(draft, { art: OFFICIAL[9].art, artist: OFFICIAL[9].artist, zoom: 1, x: 0, y: 0 }); return draw(".art-pan"); }
    if (d.pick) {
      const [title, options, key, multi] = { types: ["Card types", D.types, "types", true], subtypes: ["Subtypes", D.subtypes, "subs", true], sets: ["Set code", D.sets, "set", false], keywords: ["Keyword abilities", Object.keys(D.keywords), "keywords", true] }[d.pick];
      return picker({ title, kind: d.pick, options, multi, selected: multi ? draft[key] : [draft[key]], done: v => { draft[key] = multi ? v : v[0]; delete draft.type; draw(`[data-pick="${d.pick}"]`); } });
    }
    if (d.framePick !== undefined) { draft.frame = d.framePick; delete draft.frameImg; return draw(`[data-frame-pick="${d.framePick}"]`); }
    if ("frameUpload" in d) return upload(u => { draft.frameImg = u; draw("[data-k=frameX]"); });
    if (d.borderPick) { draft.border = d.borderPick; return draw(`[data-border-pick="${d.borderPick}"]`); }
    if ("new" in d) { draft = blank(); locked = null; return draw("textarea.mc-name"); }
    if ("official" in d) return officialPicker();
    if ("save" in d) {
      if (!draft.name.trim()) { $("textarea.mc-name", box).focus(); return toast("Name the card first"); }
      const c = { ...structuredClone(draft), id: draft.id ?? Date.now(), creator: D.me, variantOf: locked?.name, created: draft.created ?? Date.now(), updated: Date.now() };
      const i = D.custom.findIndex(x => x.id === c.id); i < 0 ? D.custom.unshift(c) : D.custom[i] = c;
      draft.id = c.id; return toast("Added to My collection. Preview: gone when you reload.");
    }
    if (d.connect) { ai = d.connect; log.length = 0; log.push({ text: `${ai} connected (pretend). What shall we make?` }); return drawChat(); }
    if ("disconnect" in d) { ai = null; return drawChat(); }
    if (d.ask) { ask(d.ask); return drawChat(); }
    if (d.idea) { const c = D.custom[d.idea]; draft = { ...blank(), ...structuredClone(c), id: undefined, created: undefined, creator: D.me }; locked = c.variantOf ? OFFICIAL.find(o => o.name === c.variantOf) : null; draw("textarea.mc-name"); return toast("Loaded on the card as a new draft"); }
  };
  chat.onsubmit = e => { e.preventDefault(); const v = $("input", chat).value.trim(); if (v) { ask(v); drawChat(); $("input", chat).focus(); } };
  draw(); drawChat();
}

function officialPicker() {
  dlg.className = "wide-dlg";
  dlg.innerHTML = `<h2>Load an official card</h2><label for="oq">Card name</label><input type="search" id="oq" autocomplete="off">
    <ul class="cards" style="margin-top:1rem"></ul><p class="small muted">Sample of ${OFFICIAL.length} cards. The real one searches all of Scryfall.</p>
    <div class="actions"><button type="button" class="plain" data-close>Cancel</button></div>`;
  const ul = $("ul", dlg), q = $("#oq", dlg);
  const draw = () => ul.innerHTML = OFFICIAL.map((o, i) => o.name.toLowerCase().includes(q.value.toLowerCase()) ? `<li><button type="button" class="open" data-o="${i}"><img class="pic" src="${o.img}" alt="${esc(o.name)}" loading="lazy"></button></li>` : "").join("") || "<li>No card by that name in the sample.</li>";
  q.oninput = draw;
  dlg.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if ("close" in b.dataset) dlg.close();
    if (b.dataset.o) { dlg.close(); loadOfficial(OFFICIAL[b.dataset.o]); }
  };
  draw(); dlg.showModal(); q.focus();
}
dlg.addEventListener("close", () => dlg.onclick = null);

const subnav = here => `<nav class="sub" aria-label="Custom cards">${[["#/custom", "Editor"], ["#/collection", "My collection"], ["#/community", "Community"]].map(([h, t]) => `<a href="${h}" ${h === here ? 'aria-current="page"' : ""}>${t}</a>`).join("")}</nav>`;

/* ── collection ── */
const fresh = () => ({ q: "", colors: [], type: "", sort: "name", dir: 1 });
const col = { view: "grid", ...fresh() };
const inColors = (c, want) => { const k = colorsOf(c); return !want.length || want.some(w => w === "C" ? !k.length : w === "M" ? k.length > 1 : k.includes(w)); };
const SORT = { name: c => oneLine(c.name).toLowerCase(), type: c => typeLine(c), mv: mvOf, set: c => c.set, color: c => colorsOf(c).join("") };
const hasType = (c, t) => !t || typeLine(c).includes(t);
const colorSeg = (attr, on) => `<span class="seg">${[..."WUBRG"].map(k => `<button type="button" ${attr}="${k}" aria-pressed="${on(k)}" aria-label="${symName(k)}">${sym(k)}</button>`).join("")}</span>`;
const typeSelect = (id, v) => `<select id="${id}"><option value="">Any type</option>${D.types.slice(3).map(t => `<option ${t === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;

function viewCollection() {
  main.innerHTML = subnav("#/collection") + preview("/custom", "the current custom cards page") + `<div class="head"><div><h1>My collection</h1><p class="muted" id="count" role="status"></p></div>
    <div class="actions"><span class="seg">${["grid", "table"].map(v => `<button type="button" data-view="${v}" aria-pressed="${col.view === v}">${v === "grid" ? "Grid" : "Table"}</button>`).join("")}</span>
    <button type="button" class="small ghost" data-official>Rename an official card</button><a class="button small" href="#/custom">New card</a></div></div>
    <div class="filters"><div><label for="cq">Name or text</label><input type="search" id="cq" value="${esc(col.q)}"></div><div><label for="ct">Type</label>${typeSelect("ct", col.type)}</div>
    <div class="span2"><label>Colour (pick any)</label><span class="seg">${[..."WUBRGC", "M"].map(k => `<button type="button" data-color="${k}" aria-pressed="${col.colors.includes(k)}" aria-label="${k === "M" ? "multicolour" : k === "C" ? "colourless" : symName(k)}">${k === "M" ? "Multi" : sym(k)}</button>`).join("")}</span></div><div><label for="cs">Sort by</label><select id="cs">${Object.keys(SORT).map(k => `<option value="${k}" ${k === col.sort ? "selected" : ""}>${{ mv: "Mana value", name: "Name", type: "Type", set: "Set", color: "Colour" }[k]}</option>`).join("")}</select></div><div class="end"><button type="button" class="small ghost" data-reset>Reset filters</button></div></div>
    <div id="out"></div>`;
  const out = $("#out");
  const rows = () => D.custom.filter(c => c.creator === D.me && (c.name + c.text).toLowerCase().includes(col.q.toLowerCase()) && hasType(c, col.type) && inColors(c, col.colors))
    .sort((a, b) => (SORT[col.sort](a) > SORT[col.sort](b) ? 1 : -1) * col.dir);
  const actions = c => `<button type="button" class="small ghost" data-edit="${c.id}">Edit</button> <button type="button" class="small ghost" data-del="${c.id}">Delete</button>`;
  const draw = () => {
    const r = rows(); $("#count").textContent = `${r.length} of ${D.custom.filter(c => c.creator === D.me).length} cards`;
    const th = (k, t) => `<th aria-sort="${col.sort === k ? (col.dir > 0 ? "ascending" : "descending") : "none"}"><button type="button" data-sort="${k}">${t}${col.sort === k ? (col.dir > 0 ? " \u25b2" : " \u25bc") : ""}</button></th>`;
    out.innerHTML = !r.length ? `<p>Nothing matches. Clear a filter, or <a href="#/custom">make a card</a>.</p>` : col.view === "grid"
      ? `<ul class="cards">${r.map(c => `<li><button type="button" class="open" data-edit="${c.id}" aria-label="Edit ${esc(oneLine(c.name))}">${cardHTML(c)}</button><p>${c.variantOf ? `Variant of ${esc(c.variantOf)} ` : ""}${actions(c)}</p></li>`).join("")}</ul>`
      : `<div class="card scroll"><table><tr><th></th>${th("name", "Name")}${th("type", "Type")}${th("color", "Cost")}${th("mv", "MV")}${th("set", "Set")}<th></th></tr>${r.map(c => `<tr><td>${c.art ? `<img class="thumb" src="${esc(c.art)}" alt="">` : ""}</td><td><b>${esc(oneLine(c.name))}</b></td><td>${esc(typeLine(c))}</td><td>${costSyms(c.cost).map(sym).join("")}</td><td>${mvOf(c)}</td><td>${esc(c.set)}</td><td style="white-space:nowrap">${actions(c)}</td></tr>`).join("")}</table></div>`;
  };
  main.oninput = e => { const k = { cq: "q", ct: "type", cs: "sort" }[e.target.id]; if (k) { col[k] = e.target.value; draw(); } };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.view) { col.view = d.view; $$("[data-view]").forEach(x => x.setAttribute("aria-pressed", x.dataset.view === d.view)); draw(); }
    if (d.color) { col.colors = col.colors.includes(d.color) ? col.colors.filter(x => x !== d.color) : [...col.colors, d.color]; b.setAttribute("aria-pressed", col.colors.includes(d.color)); draw(); }
    if ("reset" in d) { Object.assign(col, fresh()); viewCollection(); $("[data-reset]").focus(); }
    if (d.sort) { col.dir = col.sort === d.sort ? -col.dir : 1; col.sort = d.sort; $("#cs").value = d.sort; draw(); $(`[data-sort="${d.sort}"]`).focus(); }
    if (d.edit) { const c = D.custom.find(c => c.id == d.edit); load(c, c.variantOf ? OFFICIAL.find(o => o.name === c.variantOf) : null); }
    if (d.del) { const i = D.custom.findIndex(c => c.id == d.del); if (confirm(`Delete ${oneLine(D.custom[i].name)}? (preview: comes back on reload)`)) { D.custom.splice(i, 1); draw(); } }
    if ("official" in d) officialPicker();
  };
  draw();
}

/* ── community ── */
const com = { q: "", text: "", type: "", colors: [], mode: "any", op: "=", mv: "", set: "", creator: "", sort: "new" };
function viewCommunity() {
  const opt = (list, v, any) => `<option value="">${any}</option>${list.map(x => `<option ${x === v ? "selected" : ""}>${esc(x)}</option>`).join("")}`;
  const sel = (id, pairs, v) => `<select id="${id}" aria-label="${id}">${pairs.map(([a, b]) => `<option value="${a}" ${a === v ? "selected" : ""}>${b}</option>`).join("")}</select>`;
  main.innerHTML = subnav("#/community") + preview("/custom", "the current custom cards page") + `<div class="head"><div><h1>Community cards</h1><p class="muted" id="count" role="status"></p></div></div>
    <div class="filters"><div><label for="q">Card name</label><input type="search" id="q" value="${esc(com.q)}"></div><div><label for="text">Rules text</label><input type="search" id="text" value="${esc(com.text)}"></div>
    <div><label for="type">Type</label>${typeSelect("type", com.type)}</div><div><label>Colours</label>${colorSeg("data-c", k => com.colors.includes(k))}</div>
    <div><label for="mode">Colour match</label>${sel("mode", [["any", "Includes any"], ["all", "Includes all"], ["exact", "Exactly these"]], com.mode)}</div>
    <div><label for="mv">Mana value</label><div class="row" style="flex-wrap:nowrap">${sel("op", [["=", "="], ["<=", "\u2264"], [">=", "\u2265"]], com.op)}<input type="number" id="mv" min="0" max="30" value="${esc(com.mv)}"></div></div>
    <div><label for="set">Set</label><select id="set">${opt([...new Set(D.custom.map(c => c.set))], com.set, "Any set")}</select></div>
    <div><label for="creator">Made by</label><select id="creator">${opt([...new Set(D.custom.map(c => c.creator))], com.creator, "Anyone")}</select></div>
    <div><label for="sort">Sort by</label>${sel("sort", [["new", "Newest"], ["name", "Name"], ["mv", "Mana value"]], com.sort)}</div></div>
    <ul class="cards" id="out"></ul>`;
  const match = c => {
    const k = colorsOf(c), want = com.colors, mv = mvOf(c);
    return c.name.toLowerCase().includes(com.q.toLowerCase()) && (c.text + c.keywords.join(" ")).toLowerCase().includes(com.text.toLowerCase()) && hasType(c, com.type)
      && (!want.length || (com.mode === "any" ? want.some(x => k.includes(x)) : want.every(x => k.includes(x)) && (com.mode === "all" || k.length === want.length)))
      && (com.mv === "" || (com.op === "=" ? mv === +com.mv : com.op === "<=" ? mv <= +com.mv : mv >= +com.mv)) && (!com.set || c.set === com.set) && (!com.creator || c.creator === com.creator);
  };
  const draw = () => {
    const r = D.custom.filter(match);
    if (com.sort !== "new") r.sort((a, b) => SORT[com.sort](a) > SORT[com.sort](b) ? 1 : -1);
    $("#count").textContent = `${r.length} cards from the group`;
    $("#out").innerHTML = r.map(c => `<li><button type="button" class="open" data-show="${c.id}" aria-label="Open ${esc(oneLine(c.name))}">${cardHTML(c)}</button><p>by ${esc(c.creator)}</p></li>`).join("") || "<li>Nothing matches. Clear a filter.</li>";
  };
  main.oninput = e => { if (e.target.id in com) { com[e.target.id] = e.target.value; draw(); } };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.c) { com.colors = com.colors.includes(d.c) ? com.colors.filter(x => x !== d.c) : [...com.colors, d.c]; b.setAttribute("aria-pressed", com.colors.includes(d.c)); draw(); }
    if (d.show) detail(D.custom.find(c => c.id == d.show));
  };
  draw();
}
function detail(c) {
  dlg.className = "wide-dlg";
  dlg.innerHTML = `<div class="detail">${cardHTML(c)}<div><h2>${esc(oneLine(c.name))}</h2><p>${esc(typeLine(c))}<br><span class="muted">Set ${esc(c.set)}, made by ${esc(c.creator)}, mana value ${mvOf(c)}</span></p>
    <p>${rich(c.text)}</p><div class="actions"><button type="button" data-a="copy">Copy to my collection</button><button type="button" class="plain" data-a="proxy">Add to proxy sheet</button><button type="button" class="plain" data-a="close">Close</button></div></div></div>`;
  dlg.onclick = e => {
    const a = e.target.closest("button")?.dataset.a; if (!a) return; dlg.close();
    if (a === "copy") { D.custom.unshift({ ...structuredClone(c), id: Date.now(), creator: D.me }); toast("Copied to My collection (preview)"); }
    if (a === "proxy") { addCustom([c.id], "custom"); toast("On the custom cards proxy sheet"); }
  };
  dlg.showModal();
}
