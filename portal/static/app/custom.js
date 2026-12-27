// Custom cards: editor, collection, community, over portal/cards_api.py, and the card maker chat (portal/card_chat.py).
/* ── Scryfall's catalogs and the player's own entries (/api/catalog) ── */
let CAT = null, mine = { types: [], subtypes: [], sets: [], keywords: [] };   // "saved to your account"
async function loadCatalog() {
  if (CAT) return CAT;
  const d = await api("catalog");
  mine = d.mine;
  if (d.symbols.length) { SYMBOLS.splice(0, SYMBOLS.length, ...d.symbols); Object.assign(SYM, Object.fromEntries(d.symbols.map(x => [x.s, x]))); }
  return CAT = d;
}
const typeOptions = () => [...new Set([...CAT.supertypes, ...CAT.types])];
const subtypeOptions = types => {
  const of = list => [...new Set(list.flatMap(t => CAT.subtypes[t] || []))].sort();
  const some = of(types); return some.length ? some : of(Object.keys(CAT.subtypes));
};

/* ── the card's picture: the shared renderer drawn off screen and captured, so Cockatrice shows what you see ── */
async function renderPNG(card) {
  const host = document.createElement("div");
  host.style.cssText = "position:fixed;left:-10000px;top:0;width:630px";
  host.innerHTML = cardHTML(card);
  document.body.append(host);
  try {
    const el = host.firstElementChild; el.style.boxShadow = "none";
    await Promise.all($$("img", el).map(i => { i.loading = "eager"; return i.decode().catch(() => { throw new Error("A picture on the card did not load. Try again."); }); }));
    await Promise.all(['"Card Name"', '"Card Text"', 'italic 1em "Card Text"', '"Public Sans"'].map(f => document.fonts.load(f.includes("em") ? f : "1em " + f)));
    await document.fonts.ready;
    fit($(".mc-rules", el));
    const opts = { width: 630, height: 880, pixelRatio: 1 };
    await htmlToImage.toBlob(el, opts);                          // WebKit leaves pictures out of its first capture
    let blob = await htmlToImage.toBlob(el, opts);
    if (blob.size > 2 << 20) blob = await (await fetch(await htmlToImage.toJpeg(el, { ...opts, quality: .9, backgroundColor: "#111" }))).blob();
    return blob;
  } finally { host.remove(); }
}

/* ── picker: scrollable list, type-ahead, custom entries ── */
function picker({ title, kind, options, selected, multi, done }) {
  let at = 0, shown = [];
  const chosen = new Set(selected);
  dlg.className = "";
  dlg.innerHTML = `<h2 id="pt">${esc(title)}</h2>
    <input type="text" role="combobox" aria-expanded="true" aria-controls="opts" aria-labelledby="pt" placeholder="Type to search or add your own" autocomplete="off" maxlength="40">
    <ul class="opts" id="opts" role="listbox" aria-multiselectable="${!!multi}" aria-label="${esc(title)}"></ul>
    <p class="small muted">Custom entries are saved to your account for next time.</p>
    <div class="actions"><button type="button" data-done>Done</button>${multi ? `<button type="button" class="plain" data-clear>Clear all</button>` : ""}</div>`;
  const q = $("input", dlg), ul = $("ul", dlg);
  const all = () => {
    const list = [...options.map(o => Array.isArray(o) ? o : [o, ""]), ...mine[kind].map(o => [o, "yours"]), ...[...chosen].filter(Boolean).map(o => [o, ""])];
    return [...new Map(list.reverse().map(o => [o[0], o])).values()].reverse();
  };
  const draw = () => {
    const s = q.value.trim().toLowerCase();
    shown = all().filter(([v, d]) => (v + " " + d).toLowerCase().includes(s)).sort((a, b) => b[0].toLowerCase().startsWith(s) - a[0].toLowerCase().startsWith(s));
    if (s && !all().some(([v]) => v.toLowerCase() === s)) shown.push([q.value.trim(), "add as custom", true]);
    at = Math.min(at, Math.max(shown.length - 1, 0));
    ul.innerHTML = shown.map(([v, d], i) => `<li role="option" id="o${i}" data-i="${i}" class="${i === at ? "at" : ""}" aria-selected="${chosen.has(v)}"><span>${chosen.has(v) ? "\u2713 " : ""}${esc(v)}</span><span class="muted small">${esc(d)}${d === "yours" ? ` <button type="button" class="small ghost" data-forget="${i}" tabindex="-1" aria-label="Delete ${esc(v)} from your list">Delete</button>` : ""}</span></li>`).join("");
    q.setAttribute("aria-activedescendant", shown.length ? "o" + at : "");
    $("#o" + at, ul)?.scrollIntoView({ block: "nearest" });
  };
  const finish = () => { dlg.close(); done([...chosen]); };
  const pick = async i => {
    let [v, , isNew] = shown[i] || []; if (!v) return;
    if (isNew) {
      try { const r = await api("catalog/custom", "POST", { kind, value: v }); v = r.value; toast(r.message); }
      catch (ex) { return toast(ex.message); }
      mine[kind].push(v); q.value = "";
    }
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
  const forget = async i => {
    const v = shown[i][0];
    try { toast((await api("catalog/custom", "DELETE", { kind, value: v })).message); } catch (ex) { return toast(ex.message); }
    mine[kind] = mine[kind].filter(x => x !== v); chosen.delete(v); draw();
  };
  ul.onclick = e => { const f = e.target.closest("[data-forget]"); if (f) return forget(+f.dataset.forget); const li = e.target.closest("li"); if (li) pick(+li.dataset.i); };
  $("[data-done]", dlg).onclick = finish;
  if (multi) $("[data-clear]", dlg).onclick = () => { chosen.clear(); draw(); q.focus(); };
  draw(); dlg.showModal(); q.focus();
}

/* ── set: a code and, for a set of your own, the name everyone sees ── */
function setPicker(now, done) {
  const sets = [...new Map([...mine.sets.map(s => [s, 0]), ...CAT.customSets])].sort();
  dlg.className = "";
  dlg.innerHTML = `<h2>Set</h2><form><label for="sc">Set code (2 to 5 letters or digits)</label><input type="text" id="sc" value="${esc(now)}" maxlength="5" autocomplete="off" required>
    <label for="sn">Set name</label><input type="text" id="sn" maxlength="60" autocomplete="off" placeholder="What the group calls this set">
    <p class="small muted">Pick a set below, or type a new code and name it.</p>
    <ul class="opts" aria-label="Custom sets">${sets.map(([s, n]) => `<li data-set="${esc(s)}"><button type="button" class="small ghost">${esc(s)}</button><span class="muted small">${esc([CAT.setNames[s], `${n} cards`].filter(Boolean).join(", "))}</span></li>`).join("")}</ul>
    <div class="actions"><button>Use this set</button><button type="button" class="plain" data-close>Cancel</button></div></form>`;
  const code = $("#sc", dlg), name = $("#sn", dlg);
  const known = () => { name.value = CAT.setNames[code.value.trim().toUpperCase()] || ""; };
  code.onchange = () => { if (!name.value || Object.values(CAT.setNames).includes(name.value)) known(); };
  dlg.onclick = e => {
    if (e.target.closest("[data-close]")) return dlg.close();
    const li = e.target.closest("[data-set]"); if (li) { code.value = li.dataset.set; known(); }
  };
  $("form", dlg).onsubmit = async e => {
    e.preventDefault();
    try {
      const r = await api("catalog/sets", "POST", { code: code.value, name: name.value });
      if (r.name) CAT.setNames[r.code] = r.name;
      if (!sets.some(([s]) => s === r.code)) mine.sets.push(r.code);
      dlg.close(); toast(r.message); done(r.code);
    } catch (ex) { toast(ex.message); }
  };
  known(); dlg.showModal(); code.select();
}

/* ── editor ── */
const blank = () => ({ name: "", cost: "", types: ["Creature"], subs: [], keywords: [], reminders: false, text: "", flavor: "", set: CAT?.defaultSet || "CSTM", pt: "", border: "black", holo: false, art: "", zoom: 1, x: 0, y: 0 });
let draft = null, locked = null, more = false, chatOn = false, talking = false, maker = false, saving = false;
const log = [];                                                 // {you, text} and Claude's {text, cards}; gone on reload
// A card onto the editor. A renamed official card is locked but for its name and flavour (the server enforces it).
const load = c => { draft = { ...blank(), ...structuredClone(c) }; delete draft.type; delete draft.uploaded; locked = c.variantOf ? { name: c.variantOf } : null; location.hash === "#/custom" ? route() : location.hash = "#/custom"; };
const loadOfficial = o => {
  const face = o.card_faces?.[0] || o, [types, subs = ""] = face.type_line.split(" \u2014 "), images = o.image_uris || face.image_uris || {};
  const name = o.name.split(" // ")[0];
  load({ name, variantOf: name, cost: face.mana_cost || "", types: types.split(" "), subs: subs.split(" ").filter(Boolean), text: face.oracle_text || "",
    flavor: face.flavor_text || "", pt: face.power ? `${face.power}/${face.toughness}` : face.loyalty || face.defense || "", art: images.art_crop || "", artist: face.artist || o.artist || "", colors: face.colors || o.colors || [] });
};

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
const GROUPS = () => {
  const rest = SYMBOLS.filter(x => x.cost && !isNum(x.s) && !COMMON.includes(x.s)).map(x => x.s);
  const take = test => rest.splice(0, rest.length, ...rest.filter(s => !test(s))) && SYMBOLS.filter(x => x.cost && test(x.s) && !isNum(x.s) && !COMMON.includes(x.s)).map(x => x.s);
  const g = [["Variable and snow", take(s => /^[YZS]$/.test(s))], ["Hybrid", take(s => /^[WUBRGC]\/[WUBRG]$/.test(s))], ["Two generic or one colour", take(s => /^2\//.test(s))], ["Phyrexian (pay life)", take(s => /\/P$/.test(s))]];
  return [...g, ["Unusual", rest]];
};

function trayHTML() {
  const list = costSyms(draft.cost), generic = list.find(isNum);
  const b = s => {
    const g = s === "generic", n = g ? +(generic || 0) : s === "0" ? +(generic === "0") : list.filter(x => x === s).length;
    return `<button type="button" class="${n ? "on" : ""}" data-sym="${s}" title="${esc(g ? "Generic mana" : symName(s))}" aria-label="${esc(g ? "Generic mana" : symName(s))}, ${n} in cost. Press to add, minus to remove."><img src="${symURL(g ? String(n || 1) : s)}" alt="">${n > 1 && !g ? `<span class="n">${n}</span>` : ""}</button>`;
  };
  return `<div class="tray ${more ? "all" : ""}" role="group" aria-label="Mana cost: click adds, right-click removes">${["0", "generic", ...COMMON].map(b).join("")}
    <button type="button" class="word" data-more aria-expanded="${more}">${more ? "Fewer" : "All symbols"}</button>
    <button type="button" class="word" data-less ${list.length ? "" : "disabled"} aria-label="Remove the last mana symbol">Undo</button>
    ${more ? GROUPS().map(([t, l]) => `<span class="group">${t}</span>${l.map(b).join("")}`).join("") : ""}</div>`;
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
  const stat = creature || c.pt ? "Power and toughness" : c.types.includes("Planeswalker") ? "Loyalty" : c.types.includes("Battle") ? "Defense" : "";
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
    <div class="mc-foot"><span>${esc(c.artist || "")}</span>${stat ? `<input class="pt" data-k="pt" aria-label="${stat}" placeholder="${stat === "Power and toughness" ? "P/T" : stat}" value="${esc(c.pt)}" maxlength="7" ${dis}>` : ""}</div>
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

function chatHTML() {
  const house = maker ? `<p>Describe a card and the house card maker writes and draws it. Takes a minute or two.</p>
    <form data-house><input type="text" name="prompt" aria-label="Describe your card" placeholder="A goblin who is always late..." maxlength="300" required><button>Make a card</button></form>` : "";
  if (!chatOn) return `<h2>Card maker</h2>${ME.mcpUrl ? `<p>Make cards with your own AI. <a href="#/connect">Connect it</a>, then ask it for a card: it shows you the drawn card, changes what you like, and saves it here.</p>
    <p class="small muted">Try: "Make me a goblin who is always late, and show me the card."</p>` : ""}${house || (ME.mcpUrl ? "" : `<p class="muted">The card maker is switched off right now.</p>`)}`;
  const off = talking ? "disabled" : "";
  return `<h2 style="margin:0">Card maker</h2><p class="small muted" style="margin:0">Claude writes the card, you pick the art. Your messages and your own cards are sent to Claude.</p>
    <div class="log" aria-live="polite">${log.map((m, n) => `<p class="${m.you ? "you" : ""}">${esc(m.text)}</p>${m.cards?.length ? `<div class="ideas">${m.cards.map((c, i) => `<button type="button" class="open" data-idea="${n}.${i}" aria-label="Open ${esc(oneLine(c.name))} in the editor">${cardHTML({ ...blank(), ...c })}</button>`).join("")}</div>` : ""}`).join("")}${talking ? `<p class="muted">Claude is thinking&hellip;</p>` : ""}</div>
    <div class="actions">${["Suggest a card", "Make three cards for our playgroup", "Improve the card I'm editing", "Review my collection"].map(t => `<button type="button" class="small ghost" data-ask="${esc(t)}" ${off}>${esc(t)}</button>`).join("")}</div>
    <form><input type="text" aria-label="Message to Claude" placeholder="A goblin who is always late..." maxlength="1000" autocomplete="off"><button ${off}>Send</button></form>
    ${log.length ? `<button type="button" class="small ghost" data-forget-chat ${off}>Start over</button>` : ""}${house}`;
}

// Phone photos are far over the upload cap, so large pictures are scaled down here first.
async function shrink(file) {
  const bmp = await createImageBitmap(file), k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
  if (k === 1 && file.size <= 2 << 20) return file;
  const c = document.createElement("canvas"); c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
  c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
  return new Promise(done => c.toBlob(done, "image/jpeg", .88));
}
function upload(then) {
  const i = document.createElement("input"); i.type = "file"; i.accept = "image/jpeg,image/png";
  i.onchange = async () => {
    const f = i.files[0]; if (!f) return; if (!/^image\/(jpeg|png)$/.test(f.type)) return toast("Choose a JPEG or PNG");
    try { const body = new FormData(); body.append("image", await shrink(f), "art"); then((await api("cards/art", "POST", body)).url); }
    catch (ex) { toast(ex.message || "That picture could not be read."); }
  };
  i.click();
}

async function viewEditor() {
  const at = turn;
  await loadCatalog();
  if (at !== turn) return;
  draft ||= blank();
  main.innerHTML = subnav("#/custom") + `<div class="editor"><section aria-label="Card editor"><h1 class="skip">Card editor</h1><div id="cardbox"></div>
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
    if ("upload" in d) return upload(u => { Object.assign(draft, { art: u, artist: ME.name, zoom: 1, x: 0, y: 0 }); draw(".art-pan"); });
    if ("sample" in d) return void fetch("https://api.scryfall.com/cards/random?q=" + encodeURIComponent("game:paper -is:digital"), { referrerPolicy: "no-referrer" }).then(r => r.json())
      .then(o => { const f = o.card_faces?.[0] || o; Object.assign(draft, { art: (o.image_uris || f.image_uris).art_crop, artist: f.artist || "", zoom: 1, x: 0, y: 0 }); draw(".art-pan"); })
      .catch(() => toast("Scryfall did not answer."));
    if (d.pick === "sets") return setPicker(draft.set, v => { draft.set = v; draw('[data-pick="sets"]'); });
    if (d.pick) {
      const [title, options, key, multi] = { types: ["Card types", typeOptions(), "types", true], subtypes: ["Subtypes", subtypeOptions(draft.types), "subs", true],
        keywords: ["Keyword abilities", CAT.keywords.length ? CAT.keywords : Object.keys(D.keywords), "keywords", true] }[d.pick];
      return picker({ title, kind: d.pick, options, multi, selected: multi ? draft[key] : [draft[key]], done: v => { draft[key] = multi ? v : v[0]; if (key === "types") v.sort((a, b) => CAT.supertypes.includes(b) - CAT.supertypes.includes(a)); delete draft.type; draw(`[data-pick="${d.pick}"]`); } });
    }
    if (d.framePick !== undefined) { draft.frame = d.framePick; delete draft.frameImg; return draw(`[data-frame-pick="${d.framePick}"]`); }
    if ("frameUpload" in d) return upload(u => { draft.frameImg = u; draw("[data-k=frameX]"); });
    if (d.borderPick) { draft.border = d.borderPick; return draw(`[data-border-pick="${d.borderPick}"]`); }
    if ("new" in d) { draft = blank(); locked = null; return draw("textarea.mc-name"); }
    if ("official" in d) return officialPicker();
    if ("save" in d) {
      if (!draft.name.trim()) { $("textarea.mc-name", box).focus(); return toast("Name the card first"); }
      return save();
    }
    if ("forgetChat" in d) { log.length = 0; return drawChat(); }
    if (d.ask) return ask(d.ask);
    if (d.idea) {
      const [n, i] = d.idea.split("."), idea = log[n].cards[i];
      if ((draft.name.trim() || draft.text.trim()) && !confirm(`Replace the card in the editor with ${oneLine(idea.name)}?`)) return;
      draft = { ...blank(), ...structuredClone(idea), set: draft.set || blank().set }; locked = null; draw("textarea.mc-name");
      return toast("On the card. Add art, change what you like, then save.");
    }
  };
  const save = async () => {
    if (saving) return;
    saving = true; toast("Saving...");
    const card = structuredClone({ ...draft, variantOf: locked?.name });
    try {
      const body = new FormData();
      body.append("image", await renderPNG(card), "card.png");
      body.append("card", JSON.stringify(card));
      const r = await api(card.id && card.mine ? "cards/" + card.id : "cards", "POST", body);
      draft = { ...blank(), ...r.card }; CAT = null; await loadCatalog();
      if (at === turn) draw();
      toast(r.message);
    } catch (ex) { toast(ex.message); }
    finally { saving = false; }
  };
  const ask = async text => {
    if (talking) return;
    talking = true; log.push({ you: true, text }); drawChat();
    try {
      const { name, cost, types, subs, keywords, text: rules, pt, flavor } = draft;
      log.push(await api("cards/chat", "POST", { log, draft: { name, cost, types, subs, keywords, text: rules, pt, flavor } }));
    } catch (ex) { log.pop(); toast(ex.message); talking = false; if (at === turn) { drawChat(); const i = $("form:not([data-house]) input", chat); if (i) i.value = text; } return; }
    talking = false;
    if (at === turn) { drawChat(); $("form:not([data-house]) input", chat)?.focus(); }
  };
  chat.onsubmit = async e => {
    e.preventDefault(); const v = $("input", e.target).value.trim(); if (!v) return;
    if (!("house" in e.target.dataset)) return ask(v);
    const b = $("button", e.target); b.disabled = true; b.textContent = "Making...";
    try {
      const { card } = await api("cards/maker", "POST", { prompt: v });
      if (at !== turn) return;
      draft = { ...blank(), ...card }; locked = null; draw("textarea.mc-name"); toast("On the card. Change what you like, then save.");
    } catch (ex) { toast(ex.message); }
    finally { b.disabled = false; b.textContent = "Make a card"; }
  };
  draw(); drawChat();
  api("cards/chat").then(r => { chatOn = r.available; if (at === turn) drawChat(); }, () => {});
  api("cards/maker").then(r => { maker = r.available; if (at === turn) drawChat(); }, () => {});
}

function officialPicker() {
  dlg.className = "wide-dlg";
  dlg.innerHTML = `<h2>Load an official card</h2><label for="oq">Card name</label><input type="search" id="oq" autocomplete="off">
    <ul class="cards" style="margin-top:1rem"><li>Type a card's name to search Scryfall.</li></ul>
    <div class="actions"><button type="button" class="plain" data-close>Cancel</button></div>`;
  const ul = $("ul", dlg), q = $("#oq", dlg);
  let found = [], timer, seq = 0;
  const search = async () => {
    const v = q.value.trim(), n = ++seq; if (v.length < 2) return;
    try {
      const r = await fetch("https://api.scryfall.com/cards/search?unique=cards&q=" + encodeURIComponent(v), { referrerPolicy: "no-referrer" });
      if (!r.ok && r.status !== 404) throw new Error();
      const data = r.ok ? (await r.json()).data.slice(0, 24) : [];
      if (n !== seq) return;
      found = data;
      ul.innerHTML = found.map((o, i) => `<li><button type="button" class="open" data-o="${i}"><img class="pic" src="${esc((o.image_uris || o.card_faces?.[0].image_uris)?.normal)}" alt="${esc(o.name)}" loading="lazy"></button></li>`).join("") || "<li>No card by that name.</li>";
    } catch { ul.innerHTML = "<li>Scryfall did not answer. Try again.</li>"; }
  };
  q.oninput = () => { clearTimeout(timer); timer = setTimeout(search, 300); };
  dlg.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if ("close" in b.dataset) dlg.close();
    if (b.dataset.o) { dlg.close(); loadOfficial(found[b.dataset.o]); }
  };
  dlg.showModal(); q.focus();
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
const typeSelect = (id, v) => `<select id="${id}"><option value="">Any type</option>${CAT.types.map(t => `<option ${t === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;

async function viewCollection() {
  const at = turn;
  let [{ cards }] = await Promise.all([api("cards/mine"), loadCatalog()]);
  if (at !== turn) return;
  main.innerHTML = subnav("#/collection") + `<div class="head"><div><h1>My collection</h1><p class="muted" id="count" role="status"></p></div>
    <div class="actions"><span class="seg">${["grid", "table"].map(v => `<button type="button" data-view="${v}" aria-pressed="${col.view === v}">${v === "grid" ? "Grid" : "Table"}</button>`).join("")}</span>
    <button type="button" class="small ghost" data-official>Rename an official card</button><a class="button small" href="#/custom">New card</a></div></div>
    <div class="filters"><div><label for="cq">Name or text</label><input type="search" id="cq" value="${esc(col.q)}"></div><div><label for="ct">Type</label>${typeSelect("ct", col.type)}</div>
    <div class="span2"><label>Colour (pick any)</label><span class="seg">${[..."WUBRGC", "M"].map(k => `<button type="button" data-color="${k}" aria-pressed="${col.colors.includes(k)}" aria-label="${k === "M" ? "multicolour" : k === "C" ? "colourless" : symName(k)}">${k === "M" ? "Multi" : sym(k)}</button>`).join("")}</span></div><div><label for="cs">Sort by</label><select id="cs">${Object.keys(SORT).map(k => `<option value="${k}" ${k === col.sort ? "selected" : ""}>${{ mv: "Mana value", name: "Name", type: "Type", set: "Set", color: "Colour" }[k]}</option>`).join("")}</select></div><div class="end"><button type="button" class="small ghost" data-reset>Reset filters</button></div></div>
    <div id="out"></div>`;
  const out = $("#out");
  const rows = () => cards.filter(c => (c.name + c.text).toLowerCase().includes(col.q.toLowerCase()) && hasType(c, col.type) && inColors(c, col.colors))
    .sort((a, b) => (SORT[col.sort](a) > SORT[col.sort](b) ? 1 : -1) * col.dir);
  const actions = c => `${c.hidden ? `<span class="tag off">Hidden</span> ` : ""}<button type="button" class="small ghost" data-edit="${c.id}">Edit</button> <button type="button" class="small ghost" data-del="${c.id}">Delete</button>`;
  const draw = () => {
    const r = rows(); $("#count").textContent = `${r.length} of ${cards.length} cards`;
    const th = (k, t) => `<th aria-sort="${col.sort === k ? (col.dir > 0 ? "ascending" : "descending") : "none"}"><button type="button" data-sort="${k}">${t}${col.sort === k ? (col.dir > 0 ? " \u25b2" : " \u25bc") : ""}</button></th>`;
    out.innerHTML = !r.length ? `<p>Nothing matches. Clear a filter, or <a href="#/custom">make a card</a>.</p>` : col.view === "grid"
      ? `<ul class="cards">${r.map(c => `<li><button type="button" class="open" data-edit="${c.id}" aria-label="Edit ${esc(oneLine(c.name))}">${cardHTML(c)}</button><p>${c.variantOf ? `Variant of ${esc(c.variantOf)} ` : ""}${actions(c)}</p></li>`).join("")}</ul>`
      : `<div class="card scroll"><table><tr><th></th>${th("name", "Name")}${th("type", "Type")}${th("color", "Cost")}${th("mv", "MV")}${th("set", "Set")}<th></th></tr>${r.map(c => `<tr><td>${c.art || c.uploaded ? `<img class="thumb" src="${esc(c.art || c.image)}" alt="">` : ""}</td><td><b>${esc(oneLine(c.name))}</b></td><td>${esc(typeLine(c))}</td><td>${costSyms(c.cost).map(sym).join("")}</td><td>${mvOf(c)}</td><td>${esc(c.set)}</td><td style="white-space:nowrap">${actions(c)}</td></tr>`).join("")}</table></div>`;
  };
  main.oninput = e => { const k = { cq: "q", ct: "type", cs: "sort" }[e.target.id]; if (k) { col[k] = e.target.value; draw(); } };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.view) { col.view = d.view; $$("[data-view]").forEach(x => x.setAttribute("aria-pressed", x.dataset.view === d.view)); draw(); }
    if (d.color) { col.colors = col.colors.includes(d.color) ? col.colors.filter(x => x !== d.color) : [...col.colors, d.color]; b.setAttribute("aria-pressed", col.colors.includes(d.color)); draw(); }
    if ("reset" in d) { Object.assign(col, fresh()); viewCollection().then(() => $("[data-reset]")?.focus()); }
    if (d.sort) { col.dir = col.sort === d.sort ? -col.dir : 1; col.sort = d.sort; $("#cs").value = d.sort; draw(); $(`[data-sort="${d.sort}"]`).focus(); }
    if (d.edit) {
      const c = cards.find(c => c.id === d.edit);
      if (!c.uploaded || confirm("This card is an uploaded picture. Saving it from the editor draws a new one in its place. Continue?")) load(c);
    }
    if (d.del && confirm(`Delete ${oneLine(cards.find(c => c.id === d.del).name)} for everyone?`)) {
      api("cards/" + d.del, "DELETE").then(r => {
        cards = cards.filter(c => c.id !== d.del); if (draft?.id === d.del) delete draft.id;
        toast(r.message); if (at === turn) draw();
      }, ex => toast(ex.message));
    }
    if ("official" in d) officialPicker();
  };
  draw();
}

/* ── community ── */
const com = { q: "", text: "", type: "", colors: "", mode: "any", op: "=", mv: "", set: "", creator: "", sort: "new" };
async function viewCommunity() {
  const at = turn;
  await loadCatalog();
  let data = await api("cards?" + new URLSearchParams(com)), seq = 0, timer;
  if (at !== turn) return;
  const opt = (list, v, any) => `<option value="">${any}</option>${list.map(x => `<option ${x === v ? "selected" : ""}>${esc(x)}</option>`).join("")}`;
  const sel = (id, pairs, v) => `<select id="${id}" aria-label="${id}">${pairs.map(([a, b]) => `<option value="${a}" ${a === v ? "selected" : ""}>${b}</option>`).join("")}</select>`;
  main.innerHTML = subnav("#/community") + `<div class="head"><div><h1>Community cards</h1><p class="muted" id="count" role="status"></p></div></div>
    <div class="filters"><div><label for="q">Card name</label><input type="search" id="q" value="${esc(com.q)}"></div><div><label for="text">Rules text</label><input type="search" id="text" value="${esc(com.text)}"></div>
    <div><label for="type">Type</label>${typeSelect("type", com.type)}</div><div><label>Colours</label>${colorSeg("data-c", k => com.colors.includes(k))}</div>
    <div><label for="mode">Colour match</label>${sel("mode", [["any", "Includes any"], ["all", "Includes all"], ["exact", "Exactly these"]], com.mode)}</div>
    <div><label for="mv">Mana value</label><div class="row" style="flex-wrap:nowrap">${sel("op", [["=", "="], ["<=", "\u2264"], [">=", "\u2265"]], com.op)}<input type="number" id="mv" min="0" max="30" value="${esc(com.mv)}"></div></div>
    <div><label for="set">Set</label><select id="set">${opt(data.sets, com.set, "Any set")}</select></div>
    <div><label for="creator">Made by</label><select id="creator">${opt(data.creators, com.creator, "Anyone")}</select></div>
    <div><label for="sort">Sort by</label>${sel("sort", [["new", "Newest"], ["name", "Name"], ["mv", "Mana value"]], com.sort)}</div></div>
    <ul class="cards" id="out"></ul>`;
  const draw = () => {
    const r = data.cards;
    $("#count").textContent = `${r.length} cards from the group`;
    $("#out").innerHTML = r.map(c => `<li><button type="button" class="open" data-show="${c.id}" aria-label="Open ${esc(oneLine(c.name))}">${cardHTML(c)}</button><p>by ${esc(c.creator)}${c.hidden ? ` <span class="tag off">Hidden</span>` : ""}</p></li>`).join("") || "<li>Nothing matches. Clear a filter.</li>";
  };
  const refresh = async () => {
    const n = ++seq;
    try { const d = await api("cards?" + new URLSearchParams(com)); if (n === seq && at === turn) { data = d; draw(); } }
    catch (ex) { toast(ex.message); }
  };
  main.oninput = e => { if (e.target.id in com) { com[e.target.id] = e.target.value; clearTimeout(timer); timer = setTimeout(refresh, 200); } };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.c) { com.colors = com.colors.includes(d.c) ? com.colors.replace(d.c, "") : com.colors + d.c; b.setAttribute("aria-pressed", com.colors.includes(d.c)); refresh(); }
    if (d.show) detail(data.cards.find(c => c.id === d.show), refresh);
  };
  draw();
}
// Also opens the home feed's sample cards, which have no stored picture and so no admin buttons.
function detail(c, changed) {
  dlg.className = "wide-dlg";
  const admin = c.image && ME.isAdmin;
  dlg.innerHTML = `<div class="detail">${cardHTML(c)}<div><h2>${esc(oneLine(c.name))}</h2><p>${esc(typeLine(c))}<br><span class="muted">Set ${esc(c.set)}, made by ${esc(c.creator)}, mana value ${mvOf(c)}</span></p>
    <p>${rich(c.text)}</p><div class="actions">${c.uploaded ? "" : `<button type="button" data-a="copy">Copy to my collection</button>`}<button type="button" class="plain" data-a="proxy">Add to proxy sheet</button>
    ${admin ? `<button type="button" class="plain" data-a="hide">${c.hidden ? "Unhide" : "Hide"}</button><button type="button" class="plain" data-a="delete">Delete</button>` : ""}<button type="button" class="plain" data-a="close">Close</button></div></div></div>`;
  dlg.onclick = async e => {
    const a = e.target.closest("button")?.dataset.a; if (!a) return;
    if (a === "delete" && !confirm(`Delete ${oneLine(c.name)} for everyone?`)) return;
    dlg.close();
    if (a === "copy") { load({ ...c, id: undefined, mine: false }); toast("On the card. Give your copy its own name, then save."); }
    if (a === "proxy") { if (!D.custom.some(x => x.id === c.id)) D.custom.push(c); addCustom([c.id], "custom"); toast("On the custom cards proxy sheet"); }
    if (a === "hide" || a === "delete") {
      try { toast((await (a === "hide" ? api(`cards/${c.id}/hidden`, "POST", { hidden: !c.hidden }) : api("cards/" + c.id, "DELETE"))).message); changed?.(); }
      catch (ex) { toast(ex.message); }
    }
  };
  dlg.showModal();
}
