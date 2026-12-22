// UI only. State lives in this tab's memory; a reload starts over. No requests besides Scryfall images.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const main = $("#main"), dlg = $("#dlg");
const D = DATA;

const SYM = Object.fromEntries(SYMBOLS.map(x => [x.s, x]));
const symURL = s => SYM[s]?.svg || `https://svgs.scryfall.io/card-symbols/${encodeURIComponent(s.replace(/\//g, ""))}.svg`;
const symName = s => (SYM[s]?.en || s).replace(/\.$/, "");
const sym = s => `<img class="sym" src="${symURL(s)}" alt="{${esc(s)}}">`;
const isNum = s => /^\d+$/.test(s) && +s <= 20;                  // plain generic mana: one counter, not a button each
const rich = t => esc(t).replace(/\{([^}]{1,5})\}/g, (_, s) => sym(s));
const costSyms = cost => [...(cost || "").matchAll(/\{([^}]+)\}/g)].map(m => m[1]);
const colorsOf = c => c.colors || [..."WUBRG"].filter(k => costSyms(c.cost).some(s => SYM[s]?.colors.includes(k)));
const mvOf = c => c.mv ?? costSyms(c.cost).reduce((n, s) => n + (SYM[s]?.mv || 0), 0);
const typeLine = c => c.type || [c.types.join(" "), c.subs.join(" ")].filter(Boolean).join(" \u2014 ");
const frameOf = c => { if (c.frame) return c.frame; const t = typeLine(c), k = colorsOf(c); return k.length > 1 ? "Gold" : k[0] || (t.includes("Land") ? "Land" : "Artifact"); };
const oneLine = s => s.replace(/\n/g, " ");
const reminder = k => D.keywords[k] ? ` <i class="rem">(${rich(D.keywords[k])})</i>` : "";
const kwLine = c => !c.keywords?.length ? "" : c.reminders ? c.keywords.map(k => `<p>${esc(k)}${reminder(k)}</p>`).join("") : `<p>${esc(c.keywords.join(", "))}</p>`;

function toast(text) {
  const t = $("#toast"); t.textContent = text; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => t.hidden = true, 3500);
}
const nope = what => toast(`Mockup: ${what}`);

const PIN = { W: "#f3ead0", U: "#1c6fb5", B: "#2b2730", R: "#c4351f", G: "#1d6b3c" };
const pins = c => { const k = colorsOf(c); return !c.frame && k.length === 2 && !typeLine(c).includes("Land") ? `style="--pin:linear-gradient(90deg,${PIN[k[0]]} 35%,${PIN[k[1]]} 65%)"` : ""; };
const alias = c => c.variantOf && oneLine(c.name).trim() !== c.variantOf;

// One renderer for every place a custom card appears.
function cardHTML(c) {
  const bg = c.frameImg ? `style="background-image:url('${esc(c.frameImg)}');background-position:${c.frameX ?? 50}% ${c.frameY ?? 50}%"` : "";
  const art = c.art ? `<img class="pic-art" src="${esc(c.art)}" alt="" loading="lazy" style="transform:translate(${c.x || 0}%,${c.y || 0}%) scale(${c.zoom || 1})">` : "";
  return `<div class="mc" ${pins(c)} data-frame="${frameOf(c)}" data-border="${c.border || "black"}" role="img" aria-label="${esc(oneLine(c.name) || "Unnamed card")}, ${esc(typeLine(c))}"><div class="mc-in" ${bg}>
    <div class="mc-bar"><span class="mc-name">${esc(c.name)}</span><span class="mc-cost">${costSyms(c.cost).map(sym).join("")}</span></div>
    <div class="mc-art ${c.holo ? "holo" : ""}">${art}</div><div class="mc-space"></div>
    <div class="mc-bar mc-type"><span>${esc(typeLine(c))}</span><span class="mc-set">${esc(c.set)}</span></div>
    <div class="mc-rules">${alias(c) ? `<p class="oracle">${esc(c.variantOf)}</p>` : ""}${kwLine(c)}${c.text ? `<p>${rich(c.text)}</p>` : ""}${c.flavor ? `<p class="fl">${esc(c.flavor)}</p>` : ""}</div>
    <div class="mc-foot"><span>${esc(c.artist || "")}</span>${c.pt ? `<span class="mc-pt">${esc(c.pt)}</span>` : ""}</div>
  </div></div>`;
}

/* ── shrink-to-fit rules text ── */
function fit(el) {
  if (!el?.clientHeight) return;
  for (let s = 4.1; s >= 2; s -= .15) { el.style.fontSize = s + "cqw"; if (el.scrollHeight <= el.clientHeight + 1) return; }
}
const fitAll = () => $$(".mc-rules").forEach(fit);
new MutationObserver(() => { cancelAnimationFrame(fitAll.f); fitAll.f = requestAnimationFrame(fitAll); }).observe(document.body, { childList: true, subtree: true });
document.fonts.ready.then(fitAll);
addEventListener("resize", fitAll);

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
    if (isNew) { mine[kind].push(v); toast(`"${v}" saved to your account (mockup)`); q.value = ""; }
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
      draft.id = c.id; return toast("Added to My collection. Mockup: gone when you reload.");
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
  main.innerHTML = subnav("#/collection") + `<div class="head"><div><h1>My collection</h1><p class="muted" id="count" role="status"></p></div>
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
    if (d.del) { const i = D.custom.findIndex(c => c.id == d.del); if (confirm(`Delete ${oneLine(D.custom[i].name)}? (mockup: comes back on reload)`)) { D.custom.splice(i, 1); draw(); } }
    if ("official" in d) officialPicker();
  };
  draw();
}

/* ── community ── */
const com = { q: "", text: "", type: "", colors: [], mode: "any", op: "=", mv: "", set: "", creator: "", sort: "new" };
function viewCommunity() {
  const opt = (list, v, any) => `<option value="">${any}</option>${list.map(x => `<option ${x === v ? "selected" : ""}>${esc(x)}</option>`).join("")}`;
  const sel = (id, pairs, v) => `<select id="${id}" aria-label="${id}">${pairs.map(([a, b]) => `<option value="${a}" ${a === v ? "selected" : ""}>${b}</option>`).join("")}</select>`;
  main.innerHTML = subnav("#/community") + `<div class="head"><div><h1>Community cards</h1><p class="muted" id="count" role="status"></p></div></div>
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
    if (a === "copy") { D.custom.unshift({ ...structuredClone(c), id: Date.now(), creator: D.me }); toast("Copied to My collection (mockup)"); }
    if (a === "proxy") { addCustom([c.id], "custom"); toast("On the custom cards proxy sheet"); }
  };
  dlg.showModal();
}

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
  if (key) return viewSheet(key);
  main.innerHTML = `<h1>Proxy printing</h1><p class="lead">Pick a deck or some custom cards. Each deck keeps its own sheet.</p>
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
  main.innerHTML = `<p><a href="#/proxies">All decks</a></p><div class="head"><div><h1>${esc(s.title)}</h1><p class="muted">This sheet is remembered for this deck. Print at 100% size.</p></div>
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
    if (d.out) nope(s.qty.size ? "nothing is generated" : "the sheet is empty");
  };
  draw();
}

/* ── simple screens ── */
const copyLine = v => `<div class="copy"><code>${esc(v)}</code><button type="button" class="plain" data-copy="${esc(v)}">Copy</button></div>`;
const wire = () => main.onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.copy) navigator.clipboard?.writeText(b.dataset.copy).then(() => toast("Copied"), () => toast("Select the text to copy it"));
  else if (b.dataset.say) nope(b.dataset.say);
};
const me = { avatar: "", mox: "ultra-bot", conn: { Grok: false, ChatGPT: false, Claude: false }, tab: "Claude",
  groups: [{ name: "Closeted Magical Gays", members: ["ultra-bot", "Kel", "Sam", "Dani", "Rowan"] }, { name: "Thursday pauper", members: ["ultra-bot", "Sam"] }],
  share: { results: true, replays: false, cards: true, decks: false } };

// Sample activity from friends; a card entry names a sample card.
const FEED = [
  { who: "Kel", kind: "games", when: "2 hours ago", text: "beat you in a Commander game", result: "You lost", detail: "Krenko goblins beat Atraxa superfriends, 11 turns" },
  { who: "Sam", kind: "cards", when: "3 hours ago", text: "made a card", card: "Pigeon of Paradise" },
  { who: "Dani", kind: "games", when: "yesterday", text: "lost to you", result: "You won", detail: "Elves (pauper night) beat Azorius flyers, 8 turns" },
  { who: "Rowan", kind: "decks", when: "yesterday", text: "made a deck", detail: "Host's Hostile Takeover, 100 cards" },
  { who: "Kel", kind: "cards", when: "2 days ago", text: "made a card", card: "Absolutely Not" },
  { who: "Sam", kind: "games", when: "3 days ago", text: "played with you in a four-player game", result: "Rowan won", detail: "Muldrotha value, Krenko goblins and two more, 19 turns" },
  { who: "Rowan", kind: "cards", when: "last week", text: "made a card", card: "Board Wipe Brenda" },
];
const feed = { kind: "", group: 0 };
const face = n => `<span class="avatar" aria-hidden="true">${esc(n.slice(0, 2))}</span>`;
function viewHome() {
  main.innerHTML = `<section class="hero" style="--art:url('${esc(official("Shivan Dragon").art)}')" aria-label="Search"><div>
      <h1><span class="mark" aria-hidden="true"></span>ultra-mtg</h1><p class="tagline">Decks, custom cards and games for your playgroup</p>
      <form id="find" role="search"><fieldset><legend>Search:</legend>${["Decks", "Cards", "Brewers"].map((t, i) => `<label><input type="radio" name="what" value="${t}" ${i ? "" : "checked"}><span>${t}</span></label>`).join("")}</fieldset>
      <span class="find">${SEARCH}<input type="search" id="findq" aria-label="Search decks, cards or brewers" placeholder="Search"></span></form>
      <p class="news"><span class="new">NEW</span> <a href="#/proxies">Proxy sheets for every deck</a></p></div></section>
    <div class="wrap"><h2>Hi ${D.me}, pull up a chair.</h2>
    <div class="actions" style="margin-bottom:1.5rem"><a class="button" href="#/play">Play a game</a><a class="button plain" href="#/custom">Make a card</a><a class="button plain" href="#/decks">Your decks</a></div>
    <div class="work"><section><div class="head"><h2 style="margin:0">What your friends have been up to</h2><span class="seg">${[["", "All"], ["games", "Games"], ["cards", "Cards"], ["decks", "Decks"]].map(([k, t]) => `<button type="button" data-kind="${k}" aria-pressed="${feed.kind === k}">${t}</button>`).join("")}</span></div><ul class="feed" id="feed"></ul></section>
    <aside class="card"><label for="fg" style="margin-top:0">Friend group</label><select id="fg">${me.groups.map((g, i) => `<option value="${i}" ${i === feed.group ? "selected" : ""}>${esc(g.name)}</option>`).join("")}</select>
    <ul class="list" id="who"></ul><p class="small"><a href="#/settings">Manage groups and what you share</a></p></aside></div></div>`;
  main.onsubmit = e => {
    e.preventDefault(); const what = new FormData(e.target).get("what"), v = $("#findq").value.trim(), low = v.toLowerCase();
    if (what === "Decks") {
      const key = Object.entries(DECKS()).flatMap(([from, l]) => l.map((d, i) => [`${from}-${i}`, d.name])).find(([, n]) => n.toLowerCase().includes(low));
      return key ? location.hash = "#/decks/" + key[0] : toast("No deck by that name");
    }
    Object.assign(com, { q: "", text: "", type: "", colors: [], mv: "", set: "", creator: "" });
    if (what === "Cards") com.q = v;
    else if (v) { com.creator = D.custom.find(c => c.creator.toLowerCase().includes(low))?.creator || ""; if (!com.creator) return toast("No brewer by that name"); }
    location.hash = "#/community";
  };
  const draw = () => {
    const members = me.groups[feed.group].members, items = FEED.filter(f => members.includes(f.who) && (!feed.kind || f.kind === feed.kind));
    $("#who").innerHTML = members.map(n => `<li><span class="row" style="align-items:center">${face(n)}<b>${esc(n)}</b></span></li>`).join("");
    $("#feed").innerHTML = items.map(f => { const c = f.card && D.custom.find(c => oneLine(c.name) === f.card); return `<li class="card">${face(f.who)}<div class="what"><p><b>${esc(f.who)}</b> ${esc(f.text)} <span class="muted small">${f.when}</span></p>
      ${f.result ? `<p class="small"><span class="tag ${f.result === "You won" ? "" : "off"}">${f.result}</span> ${esc(f.detail)}</p><button type="button" class="small ghost" data-say="the replay would open in Webatrice">Watch replay</button>` : ""}
      ${f.kind === "decks" ? `<p class="small">${esc(f.detail)}</p><button type="button" class="small ghost" data-say="the deck would open">View deck</button>` : ""}
      ${c ? `<p class="small">${esc(f.card)}</p>` : ""}</div>${c ? `<button type="button" class="open thumbcard" data-show="${c.id}" aria-label="Open ${esc(f.card)}">${cardHTML(c)}</button>` : ""}</li>`; }).join("") || `<li class="card">Nothing from this group yet. Invite friends from <a href="#/settings">settings</a>.</li>`;
  };
  main.oninput = e => { if (e.target.id === "fg") { feed.group = +e.target.value; draw(); } };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.show) detail(D.custom.find(c => c.id == d.show));
    if (d.kind !== undefined) { feed.kind = d.kind; $$("[data-kind]").forEach(x => x.setAttribute("aria-pressed", x === b)); draw(); }
    if (d.say) nope(d.say);
  };
  draw();
}
function viewPlay() {
  main.innerHTML = `<h1>Play</h1><p class="lead">Two ways to play in the browser, or bring the desktop app.</p><div class="three">
    <section class="card"><h2>Webatrice</h2><p>Play your friends in the browser. Nothing to install, and you are signed in already.</p><button type="button" data-say="this would open Webatrice">Play people</button></section>
    <section class="card"><h2>Grimorio</h2><p>Play against the computer. It knows the rules, and your saved server decks are copied over first.</p><button type="button" data-say="this would copy your decks and open Grimorio">Play the AI</button></section>
    <section class="card"><h2>Desktop Cockatrice</h2><p>Prefer the classic app? Set it up once and connect to this server.</p><a class="button plain" href="#/help">Setup steps</a></section></div>`;
  wire();
}
const svg = d => `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="currentColor"><path d="${d}"/></svg>`;
const SEARCH = svg("M6.5 1a5.5 5.5 0 0 1 4.4 8.8l4 4-1.1 1.1-4-4A5.5 5.5 0 1 1 6.5 1Zm0 1.5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z");
// Our own type icons, in the order that decides which group a card with two types lands in.
const KINDS = [
  ["Planeswalker", "Planeswalkers", "M8 1l2 5 4-3-2 8-4 4-4-4-2-8 4 3Z"],
  ["Creature", "Creatures", "M3 2c3 3 4 7 3 12-2-4-3-8-3-12Zm5 0c3 3 4 7 3 12-2-4-3-8-3-12Zm5 1c2 2 2 5 1 8-1-3-1-5-1-8Z"],
  ["Sorcery", "Sorceries", "M8 1c1 4 5 5 5 9a5 5 0 0 1-10 0c0-2 1-3 2-4 0 2 1 3 2 3-1-3 0-6 1-8Z"],
  ["Instant", "Instants", "M9 1 3 9h4l-1 6 7-9H9Z"],
  ["Artifact", "Artifacts", "M3 2h10c0 4-2 6-4 6.5V12h3v2H4v-2h3V8.500C5 8 3 6 3 2Z"],
  ["Enchantment", "Enchantments", "M8 1l1.800 5.200L15 8l-5.200 1.800L8 15l-1.800-5.200L1 8l5.200-1.800Z"],
  ["Land", "Lands", "M1 14 6 4l3 5 2-3 4 8Z"],
];
const deckView = { view: "text", group: "type", sort: "name" };
function viewDecks(key) {
  const k = deckOf(key || "") ? key : "moxfield-0", deck = deckOf(k);
  const cards = deck.list.map(official).filter(Boolean), lead = cards.find(c => c.type.startsWith("Legendary")) || cards[0];
  const kindOf = c => KINDS.find(([t]) => c.type.includes(t));
  const colors = [..."WUBRG"].filter(x => cards.some(c => c.colors.includes(x)));
  const list = (decks, from, extra) => `<ul class="list">${decks.map((d, i) => `<li><span><a class="dk-name" href="#/decks/${from}-${i}" ${k === `${from}-${i}` ? 'aria-current="page"' : ""}>${esc(d.name)}</a><span class="small muted">${d.cards} cards, ${d.when}</span></span><button type="button" class="small ghost" data-say="this would open ${esc(d.name)} in Webatrice's deck editor">${extra}</button></li>`).join("")}</ul>`;
  const opt = (id, label, pairs) => `<label>${label}<select id="dk-${id}">${pairs.map(([v, t]) => `<option value="${v}" ${deckView[id] === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>`;
  main.innerHTML = `<header class="dk-hero" style="--art:url('${esc(lead.art)}')"><div class="wrap">
      <p class="who">${face(D.me)}<b>${D.me}</b></p><h1>${esc(deck.name)}</h1>
      <p class="pills">${["Private", "Commander", k.startsWith("moxfield") ? "Synced" : "This server", ...colors.map(x => ({ W: "White", U: "Blue", B: "Black", R: "Red", G: "Green" })[x])].map(t => `<span class="pill">${esc(t)}</span>`).join("")}</p>
      <p>Sample list: ${cards.length} of ${deck.cards} cards. Built for the kitchen table, not the tournament.</p>
      <p class="stats"><span>${svg("M1 2h14v9H8l-4 4v-4H1Z")} 3 comments</span><span>${svg("M8 14 2 8a3.500 3.500 0 0 1 6-4 3.500 3.500 0 0 1 6 4Z")} 4 likes</span><span>${svg("M8 3c4 0 6 3 7 5-1 2-3 5-7 5S2 10 1 8c1-2 3-5 7-5Zm0 2.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5Z")} 27 views</span><span>Updated ${esc(deck.when.replace("synced ", ""))}</span></p></div></header>
    <div class="dk-bar"><div class="wrap" role="group" aria-label="Deck actions"><button type="button" data-say="this would start a playtest in Webatrice">Playtest</button><button type="button" data-say="this would open Webatrice's deck editor">Open deck editor</button><a class="button" href="#/proxies/${k}">Print proxies</a><button type="button" data-copy="https://ultra-mtg.jeirslab.xyz/decks/sample-${k}">Share</button></div></div>
    <div class="wrap"><div class="head dk-head"><h2>Deck list</h2><div class="dk-opts">${opt("view", "View", [["text", "Text"], ["images", "Images"]])}${opt("group", "Group", [["type", "Type"], ["mv", "Mana value"]])}${opt("sort", "Sort", [["name", "Name"], ["mv", "Mana value"]])}</div></div>
    <div class="dk-body"><figure><img class="pic" src="${esc(lead.img)}" alt="${esc(lead.name)}"><figcaption class="small muted">${lead.type.startsWith("Legendary") ? "Commander" : "Cover card"}</figcaption></figure><div id="dk-list"></div></div>
    <p class="small muted">Editing happens in Webatrice. To build with your own assistant, see <a href="#/help/chat">Help</a>.</p>
    <div class="work even"><section class="card"><h2>Cockatrice decks</h2><p class="small muted">Saved on this server.</p>${list(D.cockatriceDecks, "cockatrice", "Edit")}</section>
    <section class="card"><h2>Moxfield decks</h2><p class="small muted">From the profile <b>${esc(me.mox)}</b>. <a href="#/settings">Change it</a></p>${list(D.moxfieldDecks, "moxfield", "Open copy")}<button type="button" class="plain" data-say="no sync runs">Sync now</button></section></div></div>
    <div class="dk-foot"><div class="wrap"><span>${cards.length} of ${deck.cards} cards</span><span>Commander (sample bracket 2)</span><span>$48.20 sample price</span>
      <ul aria-label="Cards by type">${KINDS.map(([t, many, d]) => `<li title="${many}">${svg(d)}<span class="vh">${many} </span>${cards.filter(c => kindOf(c)?.[0] === t).length}</li>`).join("")}</ul></div></div>`;
  const draw = () => {
    const order = (x, y) => (deckView.sort === "mv" && x.mv - y.mv) || x.name.localeCompare(y.name);
    const groups = deckView.group === "type"
      ? KINDS.map(([t, many, d]) => [many, svg(d), cards.filter(c => kindOf(c)?.[0] === t), cards.filter(c => c.type.includes(t) && kindOf(c)[0] !== t).length])
      : [...new Set(cards.map(c => c.mv))].sort((x, y) => x - y).map(v => [`Mana value ${v}`, "", cards.filter(c => c.mv === v), 0]);
    $("#dk-list").className = deckView.view === "text" ? "dk-cols" : "dk-imgs";
    $("#dk-list").innerHTML = groups.filter(g => g[2].length).map(([title, icon, l, other]) => `<section><h3>${icon} ${title} (${l.length})${other ? ` <span class="muted">+ ${other} other</span>` : ""}</h3><ul>${l.sort(order).map(c => `<li>${deckView.view === "text"
      ? `<button type="button" class="dk-row" data-peek="${esc(c.name)}" aria-label="${esc(c.name)}, details"><span>1</span><span>${esc(c.name)}</span><span class="cost">${costSyms(c.cost).map(sym).join("")}</span><span class="caret" aria-hidden="true"></span></button>`
      : `<button type="button" class="zoom" data-peek="${esc(c.name)}"><img class="pic" src="${esc(c.img)}" alt="${esc(c.name)}" loading="lazy"></button>`}</li>`).join("")}</ul></section>`).join("");
  };
  wire(); const act = main.onclick;
  main.onclick = e => {
    const n = e.target.closest("button")?.dataset.peek; if (!n) return act(e);
    dlg.className = "";
    dlg.innerHTML = `<img class="pic" src="${esc(official(n).img)}" alt="${esc(n)}"><div class="actions"><button type="button" class="plain">Close</button></div>`;
    dlg.onclick = ev => { if (ev.target.closest("button")) dlg.close(); };
    dlg.showModal();
  };
  main.oninput = e => { const id = e.target.id.slice(3); if (id in deckView) { deckView[id] = e.target.value; draw(); } };
  draw();
}
const helpTabs = here => `<nav class="sub" aria-label="Help">${[["#/help", "Desktop setup"], ["#/help/chat", "Connect your chat tools"]].map(([h, t]) => `<a href="${h}" ${h === here ? 'aria-current="page"' : ""}>${t}</a>`).join("")}</nav>`;
function viewChatHelp() {
  main.innerHTML = helpTabs("#/help/chat") + `<h1>Connect your chat tools</h1><p class="lead">Advanced, and optional: let your own assistant see your decks and cards through the ultra-mtg tools (MCP).</p>
    <section class="card" style="max-width:44rem"><div class="seg" role="group" aria-label="Assistant">${Object.keys(MCP).map(k => `<button type="button" data-mcp="${k}" aria-pressed="${me.tab === k}">${k}</button>`).join("")}</div>
    <p style="margin-top:.75rem">${MCP[me.tab][0]}</p>${copyLine(MCP[me.tab][1])}</section>`;
  wire(); const copy = main.onclick;
  main.onclick = e => { const k = e.target.closest("button")?.dataset.mcp; if (k) { me.tab = k; viewChatHelp(); return $(`[data-mcp="${k}"]`).focus(); } copy(e); };
}
function viewHelp(tab) {
  if (tab === "chat") return viewChatHelp();
  const shot = t => `<div class="shot">Screenshot placeholder<br>${t}</div>`;
  main.innerHTML = helpTabs("#/help") + `<h1>Desktop Cockatrice</h1><p class="lead">Set it up once. Playing in the browser needs none of this.</p><ol class="steps">
    <li class="card"><h2>Install Cockatrice</h2><p>Get the current release for Windows, macOS or Linux from the <a href="https://cockatrice.github.io/">Cockatrice site</a>.</p>${shot("the download page")}</li>
    <li class="card"><h2>Connect to this server</h2><p>Choose <i>Connect</i>, add a new host, and use port 443.</p>${copyLine("ultra-mtg-play.jeirslab.xyz")}<p class="small muted">Sign in with your Cockatrice name and password. You can change the password in <a href="#/settings">settings</a>.</p>${shot("the Connect window filled in")}</li>
    <li class="card"><h2>Card database</h2><p><i>Help &rarr; Check for Card Updates</i>, then paste this as the download URL.</p>${copyLine("https://ultra-mtg.jeirslab.xyz/feed/AllPrintings.json.xz")}${shot("the card update window")}</li>
    <li class="card"><h2>Custom sets</h2><p>Add the group's custom cards and their pictures so they show in your games.</p>${copyLine("https://ultra-mtg.jeirslab.xyz/feed/custom.xml")}<p class="small muted">The exact file and address are settled when this screen is built.</p>${shot("Settings, Card Sources")}</li></ol>`;
  wire();
}
const MCP = {
  "Claude": ["In Claude, open Settings, then Connectors, then Add custom connector. Paste this address.", "https://mtg-mcp.jeirslab.xyz/mcp"],
  "Claude Code": ["Run this once in a terminal, then sign in from /mcp.", "claude mcp add --transport http ultra-mtg https://mtg-mcp.jeirslab.xyz/mcp"],
  "Codex": ["Run this once in a terminal, then follow the sign-in link.", "codex mcp add ultra-mtg --url https://mtg-mcp.jeirslab.xyz/mcp"],
  "Grok": ["In Grok, add a custom connector and paste this address.", "https://mtg-mcp.jeirslab.xyz/mcp"],
};
function viewSettings() {
  main.innerHTML = `<h1>Account settings</h1><p class="lead">Signed in as ${D.me}.</p><div class="work even"><div class="stack">
    <section class="card"><h2>Profile picture</h2><div class="row" style="align-items:center"><span class="avatar big" ${me.avatar ? `style="background-image:url('${esc(me.avatar)}')"` : ""}>${me.avatar ? "" : "ub"}</span><button type="button" class="plain" data-avatar>Upload picture</button></div></section>
    <section class="card"><h2>Moxfield</h2><form data-f="mox"><label for="mox">Moxfield username</label><input type="text" id="mox" value="${esc(me.mox)}" maxlength="40"><button>Save username</button><p class="small muted">The decks on your public profile are the ones brought in.</p></form></section>
    <section class="card"><h2>Cockatrice password</h2><form data-f="pw"><label for="p1">New password</label><input type="password" id="p1" autocomplete="off" minlength="8"><button>Change password</button></form></section></div>
    <div class="stack"><section class="card"><h2>Your AI accounts</h2><p class="small muted">Used by the card maker.</p><ul class="list">${Object.entries(me.conn).map(([n, on]) => `<li><span><b>${n}</b><span class="small ${on ? "tag" : "muted"}">${on ? "Connected" : "Not connected"}</span></span><button type="button" class="small ghost" data-conn="${n}">${on ? "Disconnect" : "Connect"}</button></li>`).join("")}</ul></section>
    <section class="card"><h2>Friend groups</h2><p class="small muted">Your home feed shows what people in your groups have been doing.</p>
    <ul class="list">${me.groups.map((g, i) => `<li><span><b>${esc(g.name)}</b><span class="small muted">${esc(g.members.join(", "))}</span></span><span class="row"><button type="button" class="small ghost" data-copy="https://ultra-mtg.jeirslab.xyz/join/sample-${i + 1}">Copy invite link</button><button type="button" class="small ghost" data-leave="${i}" ${me.groups.length > 1 ? "" : "disabled"}>Leave</button></span></li>`).join("")}</ul>
    <form data-f="group" class="row"><label class="grow">New group name<input type="text" id="gn" maxlength="40"></label><button>Create</button></form>
    <form data-f="join" class="row" style="margin-top:.75rem"><label class="grow">Invite link<input type="text" id="gl" maxlength="200" placeholder="https://ultra-mtg.jeirslab.xyz/join/..."></label><button>Join</button></form>
    <h3 style="margin-top:1rem">What you share with your groups</h3>${[["results", "Game results"], ["replays", "Replays of your games"], ["cards", "Cards you make"], ["decks", "Decks you make"]].map(([k, t]) => `<p style="margin:0"><label class="check"><input type="checkbox" data-share="${k}" ${me.share[k] ? "checked" : ""}> ${t}</label></p>`).join("")}</section>
    <section class="card"><h2>Chat tools</h2><p class="small">Connect Claude, Codex or Grok to your decks and cards: <a href="#/help/chat">setup in Help</a>.</p></section></div></div>`;
  wire(); const copy = main.onclick;
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if ("avatar" in d) return upload(u => { me.avatar = u; const a = $(".top .avatar"); a.style.backgroundImage = `url('${u}')`; a.textContent = ""; viewSettings(); });
    if (d.conn) { me.conn[d.conn] = !me.conn[d.conn]; ai = me.conn[d.conn] ? d.conn : null; viewSettings(); return $(`[data-conn="${d.conn}"]`).focus(); }
    if (d.leave) { me.groups.splice(+d.leave, 1); feed.group = 0; return viewSettings(); }
    copy(e);
  };
  main.oninput = e => { const k = e.target.dataset.share; if (k) me.share[k] = e.target.checked; };
  main.onsubmit = e => {
    e.preventDefault(); const f = e.target.dataset.f;
    if (f === "mox") me.mox = $("#mox").value.trim();
    if (f === "group" || f === "join") {
      const v = $(f === "group" ? "#gn" : "#gl").value.trim();
      if (!v) return toast(f === "group" ? "Name the group first" : "Paste an invite link first");
      me.groups.push(f === "group" ? { name: v, members: [D.me] } : { name: "Friday night (sample)", members: [D.me, "Kel", "Dani"] });
      viewSettings(); return toast(f === "group" ? "Group created (mockup)" : "Joined (mockup)");
    }
    nope("nothing is saved");
  };
}

const VIEWS = { home: viewHome, play: viewPlay, decks: viewDecks, custom: viewEditor, collection: viewCollection, community: viewCommunity, proxies: viewProxies, help: viewHelp, settings: viewSettings };
const TITLES = { home: "Home", play: "Play", decks: "Decks", custom: "Card editor", collection: "My collection", community: "Community cards", proxies: "Proxies", help: "Help", settings: "Settings" };
function route() {
  const [first, arg] = location.hash.slice(2).split("/");
  const v = Object.hasOwn(VIEWS, first) ? first : "home";
  main.onclick = main.oninput = main.onsubmit = null;
  if (dlg.open) dlg.close();
  main.dataset.view = v;
  const section = ["collection", "community"].includes(v) ? "custom" : v;
  $$(".top nav a, .top .avatar").forEach(a => a.getAttribute("href") === "#/" + section ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  document.title = `${TITLES[v]} - ultra-mtg mockup`;
  VIEWS[v](arg);
}
addEventListener("hashchange", () => { route(); main.focus({ preventScroll: true }); scrollTo(0, 0); });
$("#skip").onclick = e => { e.preventDefault(); main.focus(); };
route();
