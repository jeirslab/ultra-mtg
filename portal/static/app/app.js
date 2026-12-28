// Shared by every view: escaping, the API, symbols, the card renderer, the router (end of views.js).
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const main = $("#main"), dlg = $("#dlg");
const D = SAMPLE, OFFICIAL = SAMPLE.official;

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
const nope = what => toast(`Preview: ${what}`);
const preview = (href, what) => `<p class="preview-note">Preview with sample data: nothing here is saved. Use <a href="${href}">${what}</a> for the real thing.</p>`;

const PIN = { W: "#f3ead0", U: "#1c6fb5", B: "#2b2730", R: "#c4351f", G: "#1d6b3c" };
const pins = c => { const k = colorsOf(c); return !c.frame && k.length === 2 && !typeLine(c).includes("Land") ? `style="--pin:linear-gradient(90deg,${PIN[k[0]]} 35%,${PIN[k[1]]} 65%)"` : ""; };
const alias = c => c.variantOf && oneLine(c.name).trim() !== c.variantOf;

// One renderer for every place a custom card appears.
function cardHTML(c) {
  if (c.uploaded) return `<img class="pic" src="${esc(c.image)}" alt="${esc(oneLine(c.name))}">`;  // an uploaded picture is the whole card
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

/* ── the portal's API (portal/api.py): JSON in and out, errors as {error} ── */
async function api(path, method = "GET", body) {
  const form = body instanceof FormData;
  let r;
  try {
    r = await fetch("/api/" + path, { method, credentials: "same-origin", body: body && !form ? JSON.stringify(body) : body,
      headers: body && !form ? { "Content-Type": "application/json" } : {} });
  } catch { throw new Error("The portal did not answer. Reload the page to sign in again."); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `The portal answered ${r.status}.`);
  return d;
}
let ME = null;                                                  // GET /api/me, loaded before the first view
const face = (n, pic) => `<span class="avatar" aria-hidden="true"${pic ? ` style="background-image:url('${esc(pic)}')"` : ""}>${pic ? "" : esc(n.slice(0, 2))}</span>`;
async function loadMe() {
  ME = await api("me");
  const a = $(".top .avatar");
  a.style.backgroundImage = ME.avatar ? `url("${ME.avatar}")` : "";
  a.textContent = ME.avatar ? "" : ME.name.slice(0, 2);
  if (ME.repoUrl) { const c = $("#code"); c.innerHTML = `<a href="${esc(ME.repoUrl)}" target="_blank" rel="noopener">The code on GitHub</a> &middot; <a href="${esc(ME.repoUrl)}/releases">Releases</a>`; c.hidden = false; }
}

/* ── games open in a tab of their own ── */
// One named tab per app: a second click brings that tab back instead of reloading the game in it.
document.addEventListener("click", e => {
  const a = e.target.closest('a[href^="/web/"], a[href^="/ai/"], a[href^="/forge/"]');
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
  const path = a.getAttribute("href"), deck = path.includes("#");
  const tab = deck ? null : window.open("", "ultra-" + path.split("/")[1]);
  if (!tab) { a.target = "_blank"; return; }                     // a deck link, or a blocked pop-up: the browser opens it itself
  e.preventDefault();
  let fresh = false;
  try { fresh = tab.location.href === "about:blank"; } catch { /* the app is open there, on its own hostname */ }
  if (fresh) { tab.document.body.textContent = "Opening\u2026"; tab.location = new URL(path, location.href).href; }
  tab.focus();
});

/* ── what you are doing right now, under the header ── */
async function showNow() {
  if (document.hidden) return;
  const now = await api("now").then(d => d.now, () => null);
  if (!now) return;                                             // a missed answer keeps the last one on screen
  const html = now.map(n => `<span class="now-item"><i aria-hidden="true"></i>${esc(n.text)}${n.href ? ` <a href="${esc(n.href)}">${esc(n.link)}</a>` : ""}</span>`).join("");
  const bar = $("#now");
  if (bar.dataset.html !== html) { bar.dataset.html = html; bar.innerHTML = html; bar.hidden = !html; }
}
addEventListener("focus", showNow);
