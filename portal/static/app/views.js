// Home, play, decks, help, settings (real data), and the router.
const copyLine = v => `<div class="copy"><code>${esc(v)}</code><button type="button" class="plain" data-copy="${esc(v)}">Copy</button></div>`;
const wire = () => main.onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.copy) navigator.clipboard?.writeText(b.dataset.copy).then(() => toast("Copied"), () => toast("Select the text to copy it"));
  else if (b.dataset.say) nope(b.dataset.say);
};
const svg = d => `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="currentColor"><path d="${d}"/></svg>`;
const SEARCH = svg("M6.5 1a5.5 5.5 0 0 1 4.4 8.8l4 4-1.1 1.1-4-4A5.5 5.5 0 1 1 6.5 1Zm0 1.5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z");
const HERO = "https://cards.scryfall.io/art_crop/front/7/0/702c4781-670b-49ae-b511-90ed119841b0.jpg";  // Shivan Dragon
const when = iso => { const d = Math.floor((Date.now() - Date.parse(iso.replace(" ", "T"))) / 864e5); return d < 1 ? "today" : d < 2 ? "yesterday" : d < 30 ? `${d} days ago` : iso.slice(0, 10); };
const allDecks = async () => { const d = await api("decks"); return { ...d, all: [...d.cockatrice, ...d.synced].sort((a, b) => !!a.creator - !!b.creator) }; };  // the player's own first
const SITE = { moxfield: "Moxfield", archidekt: "Archidekt" };
const cardLink = name => "#/card/" + encodeURIComponent(name);
// How much of a deck the player owns; pointing at it shows those cards (ownedPreview).
const ownedOf = d => !d.owned?.of ? "" : d.group ? `<span class="own">${d.owned.owned} of ${d.owned.of} in your collection</span>` : `<button type="button" class="own" data-owned="${d.id}" aria-expanded="false">${d.owned.owned} of ${d.owned.of} in your collection</button>`;
let turn = 0;                                                   // a view that answers late must not overwrite the next one

function results(title, items, empty) {
  dlg.className = "wide-dlg";
  dlg.innerHTML = `<h2>${esc(title)}</h2>${items.length ? items.join("") : `<p>${esc(empty)}</p>`}<div class="actions"><button type="button" class="plain" data-close>Close</button></div>`;
  dlg.onclick = e => { if (e.target.closest("[data-close]")) dlg.close(); };
  dlg.showModal();
}

// The home search: one box over every source, a chip per source (LAB-58). Each answers a list of <li> or throws.
const deckLi = (href, name, by, attrs = "") => `<li><span><a href="${esc(href)}" ${attrs}>${esc(name)}</a>${by ? ` <span class="muted small">${by}</span>` : ""}</span></li>`;
const SEARCHES = {
  async mine(v) {
    return (await allDecks()).all.filter(d => d.name.toLowerCase().includes(v.toLowerCase())).slice(0, 30).map(d => deckLi("#/decks/" + d.id, d.name, d.creator ? `by ${esc(d.creator)}` : ""));
  },
  async friends(v) {
    return (await api("groups/decks?q=" + encodeURIComponent(v))).decks.map(d => `<li><span class="row" style="align-items:center">${face(d.who, d.avatar)}<span><b>${esc(d.name)}</b> <span class="muted small">${esc(d.who)}</span></span></span><button type="button" class="small ghost" data-fdeck="${d.group}/${d.id}">View deck</button></li>`);
  },
  moxfield: v => sites("moxfield", v),
  archidekt: v => sites("archidekt", v),
  async cards(v) {
    const r = await fetch("https://api.scryfall.com/cards/search?q=" + encodeURIComponent(v), { referrerPolicy: "no-referrer" }).catch(() => ({}));
    if (r.status === 404) return [];
    if (!r.ok) throw new Error("Scryfall did not answer.");
    return (await r.json()).data.slice(0, 12).map(c => `<li><a href="${esc(cardLink(c.name))}"><img class="pic" src="${esc((c.image_uris || c.card_faces?.[0].image_uris)?.normal)}" alt="${esc(c.name)}" loading="lazy"></a></li>`);
  },
  async custom(v) {
    return (await api("cards?q=" + encodeURIComponent(v))).cards.slice(0, 12).map(c => `<li><a href="#/community" aria-label="${esc(oneLine(c.name))}, in community cards">${cardHTML(c)}</a><p class="small">by ${esc(c.creator)}</p></li>`);
  },
  // Groups are invite-only: your own are all a search may show (agreed with LAB-60, whose group page is #/groups/<id>).
  async groups(v) {
    return (await api("groups")).groups.filter(g => g.name.toLowerCase().includes(v.toLowerCase())).map(g => deckLi("#/groups/" + g.id, g.name, `${g.members.length} member${g.members.length === 1 ? "" : "s"}`));
  },
  async brewers(v) {
    return (await api("brewers?q=" + encodeURIComponent(v))).brewers.map(b => `<li><span class="row" style="align-items:center">${face(b.name, b.avatar)}<b>${esc(b.name)}</b></span></li>`);
  },
};
const sites = async (site, v) => (await api(`decks/search?site=${site}&q=${encodeURIComponent(v)}`)).decks.slice(0, 10)
  .map(d => deckLi(d.link, d.name, `by ${esc(d.by)}${d.format ? `, ${esc(d.format)}` : ""}${d.bracket ? `, bracket ${d.bracket}` : ""}`, 'target="_blank" rel="noreferrer"'));
// [key, chip, heading, list class]; cards show as pictures, the rest as lines.
const SOURCES = [["mine", "My decks", "Your decks", "list"], ["friends", "Friends' decks", "Decks your friends share", "list"],
  ["moxfield", "Moxfield", "Moxfield decks", "list"], ["archidekt", "Archidekt", "Archidekt decks", "list"],
  ["cards", "Cards", "Cards on Scryfall", "cards"], ["custom", "Custom cards", "Community custom cards", "cards"],
  ["groups", "Groups", "Your groups", "list"], ["brewers", "Brewers", "Brewers", "list"]];
const searchIn = new Set(JSON.parse(localStorage.getItem("searchIn") || "null") || SOURCES.map(s => s[0]));

async function findAll(v) {
  if (!v) return toast("Type something to search for first");
  const on = SOURCES.filter(s => searchIn.has(s[0]));
  if (!on.length) return toast("Pick at least one place to search");
  dlg.className = "wide-dlg";
  const body = on.map(([k, , h]) => `<section aria-labelledby="sr-${k}"><h3 id="sr-${k}">${h}</h3><div id="sr-${k}-out"><p class="muted small">Searching&hellip;</p></div></section>`).join("");
  dlg.innerHTML = `<h2>Search: ${esc(v)}</h2>${body}<div class="actions"><button type="button" class="plain" data-close>Close</button></div>`;
  dlg.onclick = e => {
    if (e.target.closest("[data-close]")) return dlg.close();
    const f = e.target.closest("[data-fdeck]")?.dataset.fdeck;
    if (f) api(`groups/${f.replace("/", "/decks/")}`).then(k => results(k.name, [`<ul class="list">${k.cards.map(c => `<li><span>${c.qty} ${esc(c.name)}</span></li>`).join("")}</ul>`], "No cards."), ex => toast(ex.message));
    if (e.target.closest('a[href^="#"]')) dlg.close();
  };
  dlg.showModal();
  await Promise.all(on.map(async ([k, , , cls]) => {
    const out = $(`#sr-${k}-out`, dlg);
    try { const items = await SEARCHES[k](v); if (out) out.innerHTML = items.length ? `<ul class="${cls}">${items.join("")}</ul>` : `<p class="muted small">Nothing here.</p>`; }
    catch (ex) { if (out) out.innerHTML = `<p class="small">${esc(ex.message)}</p>`; }
  }));
}

const feed = { kind: "", group: 0 };
const ago = s => { const [n, unit] = s < 3600 ? [Math.floor(s / 60), "minute"] : s < 86400 ? [Math.floor(s / 3600), "hour"] : [Math.floor(s / 86400), "day"];
  return n < 1 ? "just now" : n === 1 && unit === "day" ? "yesterday" : `${n} ${unit}${n > 1 ? "s" : ""} ago`; };
function picture(src, name) {
  dlg.className = "";
  dlg.innerHTML = `<img class="pic" src="${esc(src)}" alt="${esc(name)}"><div class="actions"><button type="button" class="plain">Close</button></div>`;
  dlg.onclick = e => { if (e.target.closest("button")) dlg.close(); };
  dlg.showModal();
}
// A group's feed in #feed, with its own clicks: open a card, view a deck, filter by kind. A replay is a download.
const FEED_KINDS = [["", "All"], ["games", "Games"], ["cards", "Cards"], ["decks", "Decks"]];
const kindsBar = () => `<span class="seg">${FEED_KINDS.map(([k, t]) => `<button type="button" data-kind="${k}" aria-pressed="${feed.kind === k}">${t}</button>`).join("")}</span>`;
// One feed event as a tile (LAB-68), on the home page and the group pages: a picture on the left, and a deck or card tile opens it.
const GAME = svg("M2 1h4l6 6 1.5-1.5 1 1-2 2 2.5 2.5-2 2L10.5 10.5l-2 2-1-1L9 10 3 4V1Zm1.5 1.5v1L9 9.5l.5-.5-6-6.5Z");
const feedItem = (f, i) => {
  const say = `${f.who} ${f.text}${f.detail ? `: ${f.detail}` : ""}${f.card ? `: ${f.card}` : ""}`;
  const [pic, open] = f.kind === "decks" ? [`<p class="art" data-cover="${f.deck}"></p>`, `<a class="open-tile" href="#/decks/${feed.group}.${f.deck}" aria-label="Open the deck: ${esc(say)}"></a>`]
    : f.card ? [`<p class="art"><img class="pic" src="${esc(f.img)}" alt="" loading="lazy"></p>`, `<button type="button" class="open-tile" data-pic="${i}" aria-label="Open the card: ${esc(say)}"></button>`]
    : [`<p class="art icon">${GAME}</p>`, ""];
  return `<li class="card feed-tile feed-${f.kind}">${pic}<div class="what"><p class="who">${face(f.who, f.avatar)}<span><b>${esc(f.who)}</b> ${esc(f.text)} <span class="muted small">${ago(f.age)}</span></span></p>
      ${f.detail ? `<p class="small">${esc(f.detail)}</p>` : ""}${f.card ? `<p class="small"><b>${esc(f.card)}</b></p>` : ""}
      ${f.replay ? `<a class="button small ghost" href="/api/groups/${feed.group}/replays/${f.replay}" download="cockatrice-game-${f.replay}.cor" title="Opens in desktop Cockatrice: File, Watch replay. It shows every hand.">Download replay</a>` : ""}</div>${open}</li>`;
};
// Deck art and colours into every [data-cover] on the page; fetched once a view, it waits for Scryfall after a restart.
let covers = null;
const paintCovers = () => (covers ||= api("decks/covers").then(c => c.covers, () => ({}))).then(found => {
  for (const el of $$("[data-cover]")) {
    const c = found[el.dataset.cover], art = el.classList.contains("art") ? el : $(".art", el);
    if (!c || $("img", art)) continue;
    if (c.art) art.insertAdjacentHTML("afterbegin", `<img src="${esc(c.art)}" alt="" loading="lazy">`);
    const dots = $(".colors", art); if (dots) dots.innerHTML = [...c.colors].map(sym).join("");
  }
});
function showFeed(events, empty) {
  let items = []; covers = null;  // a deck saved since the last view gets its art
  const draw = () => {
    items = events.filter(f => !feed.kind || f.kind === feed.kind);
    $("#feed").innerHTML = items.map(feedItem).join("") || `<li class="card"><span>${empty}</span></li>`;
    paintCovers();
  };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if (d.pic) picture(items[d.pic].img, items[d.pic].card);
    if (d.kind !== undefined) { feed.kind = d.kind; $$("[data-kind]").forEach(x => x.setAttribute("aria-pressed", x === b)); draw(); }
  };
  draw();
}
const memberList = g => `<ul class="list">${g.members.map(m => `<li><span class="row" style="align-items:center">${face(m.name, m.avatar)}<b>${esc(m.name)}</b></span></li>`).join("")}</ul>`;
async function viewHome() {
  const mine = turn;
  main.innerHTML = `<section class="hero" style="--art:url('${HERO}')" aria-label="Search"><div>
      <h1><span class="mark" aria-hidden="true"></span>ultra-mtg</h1><p class="tagline">Decks, custom cards and games for your playgroup</p>
      <form id="find" role="search"><span class="find">${SEARCH}<input type="search" id="findq" aria-label="Search decks, cards, groups and brewers" placeholder="Search decks, cards, groups"></span>
      <fieldset><legend>In:</legend>${SOURCES.map(([k, t]) => `<label><input type="checkbox" name="in" value="${k}" ${searchIn.has(k) ? "checked" : ""}><span>${t}</span></label>`).join("")}</fieldset></form>
      ${ME.repoUrl ? `<p class="news"><a href="${esc(ME.repoUrl)}/releases/latest" target="_blank" rel="noopener" aria-label="What changed in the latest release${ME.release ? `, ${esc(ME.release)}` : ""}"><span class="new">NEW</span>${ME.release ? ` ${esc(ME.release)}` : ""}</a></p>` : ""}</div></section>
    <div class="wrap"><h2>Hi ${esc(ME.name)}, pull up a chair.</h2>
    ${ME.cockatrice ? "" : `<p class="msg err">Make your Cockatrice account before you sit down at a table: <a href="#/settings">account settings</a>.</p>`}
    <div class="actions" style="margin-bottom:1.5rem"><a class="button" href="#/play">Play a game</a><a class="button plain" href="#/custom">Make a card</a><a class="button plain" href="#/decks">Your decks</a></div>
    <div class="work"><section><div class="head"><h2 style="margin:0">What your friends have been up to</h2>${kindsBar()}</div><ul class="feed" id="feed"><li class="card">Loading&hellip;</li></ul></section>
    <aside class="card" id="side"></aside></div></div>`;
  let groups = [];
  main.onsubmit = e => {
    e.preventDefault(); findAll($("#findq").value.trim()).catch(ex => toast(ex.message));
  };
  $("#find").onchange = e => { if (e.target.name !== "in") return; e.target.checked ? searchIn.add(e.target.value) : searchIn.delete(e.target.value); localStorage.setItem("searchIn", JSON.stringify([...searchIn])); };
  const show = async () => {
    const g = groups.find(g => g.id === feed.group) || groups[0], id = feed.group = g?.id || 0;
    $("#side").innerHTML = (g ? `<label for="fg" style="margin-top:0">Friend group</label><select id="fg">${groups.map(x => `<option value="${x.id}" ${x === g ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>
      <p class="small"><a href="#/groups/${g.id}">Open the group's page</a></p>${memberList(g)}`
      : `<p class="small">Friend groups decide whose games, cards and decks you see.</p>`) + `<p class="small"><a href="#/settings">Manage groups and what you share</a></p>`;
    const found = g ? (await api(`groups/${id}/feed`)).events : [];
    if (mine !== turn || feed.group !== id) return;
    showFeed(found, groups.length ? "Nothing from this group yet. <a href=\"#/settings\">Invite friends from settings</a>." : "You are in no friend group yet. <a href=\"#/settings\">Start one in settings</a>, or open a friend's invite link.");
  };
  main.oninput = e => { if (e.target.id === "fg") { feed.group = +e.target.value; show().catch(ex => toast(ex.message)); } };
  const found = await api("groups");
  if (mine !== turn) return;
  groups = found.groups;
  await show();
}

// [link, picture, name, one line, switched on, shown when it is not]
const tile = ([href, img, name, text, on = true, off = "Not switched on here"]) => `<li><${on ? `a href="${href}"` : "div"} class="tile" style="--img:url('/app/img/${img}.webp')"><span class="tile-in"><b>${name}</b><span>${on ? text : off}</span></span></${on ? "a" : "div"}></li>`;
function viewPlay() {
  main.innerHTML = `<h1>Play</h1><p class="lead">Each game opens in its own tab, so this page stays here.</p>
    ${ME.cockatrice ? "" : `<p class="msg err">You need a Cockatrice account first: <a href="#/settings">make one in settings</a>.</p>`}<div id="cv-open"></div><ul class="tiles">${[
      ["/web/", "webatrice", "Webatrice", "Play friends the Cockatrice way: you move the cards and agree on the rules."],
      ["/forge/", "forge", "Forge", "Play friends or the computer with the rules done for you. Good on a phone.", ME.forge],
      ["/ai/", "grimorio", "Grimorio", "Build and tune a deck, then play it alone against the computer.", ME.ai],
      ["#/convoke", "convoke", "Convoke", "Play with your paper cards over webcam. Friends without a webcam can join with a decklist."],
      ["#/connect", "ai", "Connect your AI", "Let Claude, ChatGPT or Grok build and test decks with you, or play against you."],
      ["#/help", "cockatrice", "Desktop Cockatrice", "Prefer the classic app? Set it up once and join this server."]].map(tile).join("")}</ul>
    ${ME.forge ? `<p class="small muted"><span id="fg-now" role="status"></span> Forge has one shared table, takes about 15 seconds to start, and shows everyone at it the group's decks. <button type="button" class="small ghost" id="fg-stop" hidden>Close the table</button></p>
    <section class="card" id="fg-test"><h2>Test a deck</h2><p>The computer plays your Commander deck against others and counts the wins. It plays simply, so read the result as a hint.</p><div id="fg-form"></div><div id="fg-result" aria-live="polite"></div></section>` : ""}`;
  if (ME.forge) forgeTable().catch(ex => toast(ex.message));
  const mine = turn;
  api("convoke").then(({ tables }) => { if (mine === turn && tables.length) $("#cv-open").innerHTML = `<section class="card" style="margin-bottom:1.5rem"><h2>Open tables on Convoke</h2>${tableList(tables)}</section>`; }, ex => toast(ex.message));
}
const tableList = tables => `<ul class="list">${tables.map(t => `<li><span class="row" style="align-items:center">${face(t.name, t.avatar)}<span><b>${t.you ? "Your table" : esc(t.name) + "'s table"}</b><span class="small muted">opened ${ago(t.age)}</span></span></span>
  <span class="row"><a class="button small" href="${esc(t.url)}" target="_blank" rel="noopener noreferrer" aria-label="${t.you ? "Open your table" : `Join ${esc(t.name)}'s table`}">${t.you ? "Open" : "Join"}</a>${t.you ? `<a class="button small ghost" href="#/convoke">Manage</a>` : ""}</span></li>`).join("")}</ul>`;
async function viewConvoke() {
  const mine = turn, { tables, decks } = await api("convoke");
  if (mine !== turn) return;
  const own = tables.find(t => t.you), others = tables.filter(t => !t.you);
  main.innerHTML = `<h1>Convoke</h1><p class="lead">Play with your paper cards over webcam, up to 8 players. It runs in the browser and is free.</p>
    ${others.length ? `<section class="card" style="margin-bottom:1.5rem"><h2>Join a friend</h2>${tableList(others)}</section>` : ""}<div class="work even">
    <section class="card"><h2>Host a game</h2><p><b>1.</b> Make the game on Convoke. It is a separate site, so sign in there with Google, Microsoft or your email the first time, then choose Create Game. Keep it private unless strangers are welcome.</p>
      <a class="button" href="https://convoke.games/en/lobby?create=commander" target="_blank" rel="noopener noreferrer">New game on Convoke</a>
      <form id="cv-form"><label for="cv-url"><b>2.</b> Paste the game's link</label><input type="url" id="cv-url" required placeholder="https://convoke.games/en/play/..." value="${esc(own?.url)}">
      <p class="small muted">Everyone who can sign in here sees your table and can open the link. It comes off the list after 6 hours, or when you take it down. If the game has a password, tell your friends.</p>
      <div class="row"><button>${own ? "Change the link" : "Show my table"}</button>${own ? `<button type="button" class="plain" id="cv-off">Take it down</button>` : ""}</div></form></section>
    <section class="card"><h2>Bring your deck</h2><p>Convoke reads a deck from its Moxfield or Archidekt link. Copy yours here and paste it into your game's decklist import. Without a webcam, you play that decklist on screen.</p>
      ${decks.length ? `<label for="cv-deck">Your deck</label><select id="cv-deck">${decks.map(d => `<option value="${esc(d.url)}">${esc(d.name)}</option>`).join("")}</select><div class="actions"><button type="button" id="cv-copy">Copy the deck's link</button></div>
      <p class="small muted">Only synced decks are listed. Convoke gets the deck as it is on its site, without edits you made only here.</p>` : `<p class="muted">None of your decks are synced yet. <a href="#/decks">Add one from a link</a>.</p>`}</section></div>`;
  const send = async (method, body) => {
    try { toast((await api("convoke", method, body)).message); if (mine === turn) await route(); } catch (ex) { toast(ex.message); }
  };
  main.onsubmit = e => { e.preventDefault(); send("POST", { url: $("#cv-url").value }); };
  main.onclick = e => {
    if (e.target.id === "cv-off") send("DELETE", {});
    if (e.target.id === "cv-copy") navigator.clipboard?.writeText($("#cv-deck").value).then(() => toast("Copied"), () => toast("The browser did not allow copying"));
  };
}
function forgeResult(t) {
  if (!t) return "";
  const n = t.results.length, won = t.results.filter(g => g.winner === 0).length, drawn = t.results.filter(g => g.winner === null).length;
  const turns = n ? Math.round(t.results.reduce((s, g) => s + g.turns, 0) / n) : 0;
  const state = { waiting: "Waiting for another test to finish.", running: `Playing game ${Math.min(n + 1, t.games)} of ${t.games}.`, done: "Finished.", failed: `Stopped after ${n} of ${t.games} games. Try again, or tell an admin.` }[t.state];
  return `<h3 style="margin-top:1rem">${esc(t.deck)}</h3><p class="small muted">${t.opponents.length ? `Against ${esc(t.opponents.join(", "))}. ` : ""}${state}</p>
    ${n ? `<p><b>${won} won, ${n - won - drawn} lost${drawn ? `, ${drawn} drawn` : ""}.</b> A game took ${turns} turns on average, counting every player's.</p>` : ""}`;
}
async function forgeTable() {
  const mine = turn, { all } = await allDecks();
  if (mine !== turn) return;
  const own = all.filter(d => d.format === "Commander"), options = own.map(d => `<option value="${d.id}">${esc(d.name)}${d.creator ? ` (${esc(d.creator)})` : ""}</option>`).join("");
  $("#fg-form").innerHTML = own.length ? `<form><label for="fg-deck">Your deck</label><select id="fg-deck">${options}</select>
    <label for="fg-opp">Against</label><select id="fg-opp"><option value="1">A random precon</option><option value="3">Three random precons</option>${options}</select>
    <label for="fg-games">Games</label><select id="fg-games"><option>5</option><option>10</option><option>20</option></select><button>Start the test</button></form>`
    : `<p class="muted">Save a Commander deck on the server first, in <a href="#/decks">Decks</a>.</p>`;
  const show = async () => {
    const now = await api("forge");
    if (mine !== turn) return "";
    $("#fg-now").textContent = !now.running ? "" : now.players ? `The Forge table is open, ${now.players} connected.` : "The Forge table is open, nobody connected.";
    $("#fg-stop").hidden = !now.running;
    $("#fg-result").innerHTML = forgeResult(now.test);
    const busy = ["waiting", "running"].includes(now.test?.state), go = $("#fg-form button");
    if (go) go.disabled = busy;
    return busy;
  };
  const follow = async () => { while (await show()) await new Promise(r => setTimeout(r, 4000)); };
  main.onsubmit = async e => {
    e.preventDefault();
    // The two precon choices are the only values that are not a deck's id, and sit first in the list.
    const pick = $("#fg-opp"), opponents = pick.selectedIndex < 2 ? Array(+pick.value).fill(null) : [+pick.value];
    $("#fg-form button").disabled = true;
    try { await api("forge/tests", "POST", { deck: +$("#fg-deck").value, opponents, games: +$("#fg-games").value }); await follow(); }
    catch (ex) { toast(ex.message); const go = $("#fg-form button"); if (go) go.disabled = false; }
  };
  $("#fg-stop").onclick = async () => {
    if (!confirm("Close the Forge table? A game in progress ends for everyone.")) return;
    try { toast((await api("forge/stop", "POST", {})).message); await show(); } catch (ex) { toast(ex.message); }
  };
  await follow();
}

// Our own type icons, in the order that decides which group a card with two types lands in.
const KINDS = [
  ["Planeswalker", "Planeswalkers", "M8 1l2 5 4-3-2 8-4 4-4-4-2-8 4 3Z"],
  ["Creature", "Creatures", "M3 2c3 3 4 7 3 12-2-4-3-8-3-12Zm5 0c3 3 4 7 3 12-2-4-3-8-3-12Zm5 1c2 2 2 5 1 8-1-3-1-5-1-8Z"],
  ["Sorcery", "Sorceries", "M8 1c1 4 5 5 5 9a5 5 0 0 1-10 0c0-2 1-3 2-4 0 2 1 3 2 3-1-3 0-6 1-8Z"],
  ["Instant", "Instants", "M9 1 3 9h4l-1 6 7-9H9Z"],
  ["Artifact", "Artifacts", "M3 2h10c0 4-2 6-4 6.5V12h3v2H4v-2h3V8.500C5 8 3 6 3 2Z"],
  ["Enchantment", "Enchantments", "M8 1l1.800 5.200L15 8l-5.200 1.800L8 15l-1.800-5.200L1 8l5.200-1.800Z"],
  ["Land", "Lands", "M1 14 6 4l3 5 2-3 4 8Z"],
  ["", "Other", "M3 3h10v10H3Z"],
];
const kindOf = c => KINDS.find(([t]) => c.type.includes(t));
const COLOR = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green" };
const deckView = { view: "text", group: "type", sort: "name" };

const bracket = d => d.bracket ? `<span class="pill">Bracket ${d.bracket}${d.bracketEstimated ? " (est.)" : ""}</span>` : "";

// A deck as a tile: its commander's art, then what there is to know before opening it. Art and colours arrive later (covers).
const deckHref = d => `#/decks/${d.group ? d.group + "." : ""}${d.id}`;  // a friend's deck is asked for through the group
const deckTile = (d, href = deckHref(d)) => `<li class="card deck-tile" data-cover="${d.id}"><p class="art"><span class="colors"></span></p><div>
  <h3><a href="${href}">${esc(d.name)}</a></h3>${d.who ? `<p class="who small">${face(d.who, d.avatar)}${esc(d.who)}</p>` : ""}
  <p class="pills">${d.format ? `<span class="pill plain">${esc(d.format)}</span>` : ""}${bracket(d)}</p>
  <p class="small muted">${d.cards} cards, edited ${esc(when(d.updated))}</p>${ownedOf(d)}</div></li>`;

async function viewDecks(key) {
  if (key) return viewDeck(key);
  const mine = turn;
  main.innerHTML = `<div class="wrap deck-page"><h1>Decks</h1><p role="status">Loading your decks&hellip;</p></div>`;
  const [decks, friends] = await Promise.all([api("decks"), api("groups/decks").then(d => d.decks, () => [])]);
  if (mine !== turn) return;
  const grid = items => `<ul class="deck-grid">${[...items].sort((a, b) => b.updated.localeCompare(a.updated)).map(d => deckTile(d)).join("")}</ul>`;
  const section = (title, items, more = "") => items.length ? `<section><h2>${title} <span class="muted">${items.length}</span></h2>${more}${grid(items)}</section>` : "";
  const from = test => decks.synced.filter(test);
  const creators = [...new Set(from(d => d.creator).map(d => d.source + ":" + d.creator))].sort((a, b) => a.localeCompare(b));
  main.innerHTML = `<div class="wrap deck-page"><div class="head"><h1>Decks</h1><div class="actions"><a class="button small" href="/web/#/decks">New deck in Webatrice</a><button type="button" class="small ghost" data-add>Add from a link</button>${decks.synced.length ? `<button type="button" class="small ghost" data-sync>Sync all</button>` : ""}</div></div>
    <form id="dk-link" class="card" hidden><label for="dk-url">Link to a Moxfield or Archidekt deck</label><input type="url" id="dk-url" required placeholder="https://moxfield.com/decks/..."><label class="check"><input type="checkbox" id="dk-sync" checked> Keep it in sync with the site</label><button>Add deck</button></form>
    ${decks.cockatrice.length + decks.synced.length ? "" : `<p class="lead">No decks of yours yet. Build one in Webatrice, add one from a link, or set your Moxfield or Archidekt username in <a href="#/settings">settings</a>.</p>`}
    ${section("Your decks", decks.cockatrice)}
    ${Object.entries(SITE).map(([site, name]) => section(`Your ${name} decks`, from(d => d.source === site && !d.creator && !d.followed))).join("")}
    ${section("Decks you follow", from(d => d.followed))}
    ${section("Friends' decks", friends)}
    ${creators.length ? `<section><h2>Creators you subscribe to</h2>${creators.map(k => {
      const [site, creator] = [k.slice(0, k.indexOf(":")), k.slice(k.indexOf(":") + 1)], items = from(d => d.source === site && d.creator === creator && !d.followed);
      return `<details><summary>${esc(creator)} on ${SITE[site]} <span class="muted">${items.length}</span></summary>${grid(items)}</details>`;
    }).join("")}</section>` : ""}
    ${decks.synced.length ? `<p class="small muted">Edits you make to a synced deck are kept. Moxfield can take a while to list a recent edit: open that deck and sync it on its own to get it right away. <a href="#/settings">Profiles and subscriptions</a></p>` : ""}</div>`;
  wireDecks(); const act = main.onclick;
  main.onclick = e => { if (!e.target.closest("[data-add]")) return act(e); const f = $("#dk-link"); f.hidden = !f.hidden; if (!f.hidden) $("#dk-url").focus(); };
  covers = null; await paintCovers();
}

async function viewDeck(key) {
  const mine = turn, [, group, id] = key.match(/^(?:(\d+)\.)?(\d+)$/) || [];
  main.innerHTML = `<div class="wrap deck-page"><p role="status">Loading the deck&hellip;</p></div>`;
  const deck = await api(group ? `groups/${group}/decks/${id}` : `decks/${id || 0}`).catch(ex => {
    if (mine === turn) main.innerHTML = `<div class="wrap deck-page"><p class="msg err" role="alert">${esc(ex.message)}</p><p><a href="#/decks">All decks</a></p></div>`;
  });
  if (!deck || mine !== turn) return;
  document.title = `${deck.name} - ultra-mtg`;
  const cards = deck.cards, main_ = cards.filter(c => !c.side), lead = cards.find(c => c.commander) || main_.find(c => c.img && !c.type.includes("Land"));
  const colors = [..."WUBRG"].filter(x => cards.some(c => c.colors.includes(x)));
  const count = l => l.reduce((n, c) => n + c.qty, 0);
  const opt = (name, label, pairs) => `<label>${label}<select id="dk-${name}">${pairs.map(([v, t]) => `<option value="${v}" ${deckView[name] === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>`;
  main.innerHTML = `<header class="dk-hero" style="--art:url('${esc(lead?.art || "")}')"><div class="wrap">
      <p class="who">${face(deck.who || ME.name, deck.who ? deck.avatar : ME.avatar)}<b>${esc(deck.who || ME.name)}</b></p><h1>${esc(deck.name)}</h1>
      <p class="pills">${[group ? "Shared with your group" : "Private", deck.format, group ? "" : deck.creator ? `By ${deck.creator}` : SITE[deck.source] ? "Synced" : "This server", ...colors.map(x => COLOR[x])].filter(Boolean).map(t => `<span class="pill">${esc(t)}</span>`).join("")}${bracket(deck)}</p>
      <p>${deck.count} cards.${deck.bracketEstimated ? ` Bracket ${deck.bracket} is an estimate: ${esc(deck.bracketWhy)}.` : ""}</p>
      <p class="stats"><span>Updated ${esc(when(deck.updated))}</span></p>${ownedOf(deck)}</div></header>
    <div class="dk-bar"><div class="wrap" role="group" aria-label="Deck actions"><a class="button" href="#/decks">All decks</a>${group ? "" : `<a class="button" href="/web/">Playtest</a><a class="button" href="/web/#/deck/${deck.id}">Open deck editor</a><a class="button" href="#/art/${deck.id}">Card art</a><a class="button" href="#/proxies/${deck.id}">Print proxies</a>${SITE[deck.source] ? `<button type="button" data-sync-deck="${deck.id}">Sync from ${SITE[deck.source]}</button>` : ""}${deck.followed ? `<button type="button" data-unfollow="${deck.id}">Stop syncing</button>` : ""}`}</div></div>
    <div class="wrap">${deck.note ? `<p class="msg err">${esc(deck.note)}</p>` : ""}${ME.forge && cards.some(c => c.custom) ? `<p class="msg">This deck has custom cards (${esc(cards.filter(c => c.custom).map(c => c.name).join(", "))}). Forge and Grimorio have no rules for them, so the deck is only in Webatrice and Cockatrice.</p>` : ""}<div class="head dk-head"><h2>Deck list</h2><div class="dk-opts">${opt("view", "View", [["text", "Text"], ["images", "Images"]])}${opt("group", "Group", [["type", "Type"], ["mv", "Mana value"]])}${opt("sort", "Sort", [["name", "Name"], ["mv", "Mana value"]])}</div></div>
    <div class="dk-body">${lead?.img ? `<figure><img class="pic" src="${esc(lead.img)}" alt="${esc(lead.name)}"><figcaption class="small muted">${lead.commander ? "Commander" : "Cover card"}</figcaption></figure>` : "<figure></figure>"}<div id="dk-list"></div></div>
    ${group ? "" : `<p class="small muted">Editing happens in Webatrice. To build with your own assistant, see <a href="#/connect">Connect your AI</a>.</p>`}</div>
    <div class="dk-foot"><div class="wrap"><span>${deck.count} cards</span>${deck.format ? `<span>${esc(deck.format)}</span>` : ""}
      <ul aria-label="Cards by type">${KINDS.slice(0, -1).map(([t, many, d]) => `<li title="${many}">${svg(d)}<span class="vh">${many} </span>${count(main_.filter(c => kindOf(c)[0] === t))}</li>`).join("")}</ul></div></div>`;
  const short = c => c.owned < c.qty ? `<span class="own-short">${c.owned ? `own ${c.owned}` : "not owned"}</span>` : "";  // undefined without a collection
  const draw = () => {
    const order = (x, y) => (deckView.sort === "mv" && x.mv - y.mv) || x.name.localeCompare(y.name);
    const groups = deckView.group === "type"
      ? KINDS.map(([t, many, d]) => [many, svg(d), main_.filter(c => kindOf(c)[0] === t)])
      : [...new Set(main_.map(c => c.mv))].sort((x, y) => x - y).map(v => [`Mana value ${v}`, "", main_.filter(c => c.mv === v)]);
    groups.push(["Sideboard", "", cards.filter(c => c.side)]);
    $("#dk-list").className = deckView.view === "text" ? "dk-cols" : "dk-imgs";
    $("#dk-list").innerHTML = groups.filter(g => g[2].length).map(([title, icon, l]) => `<section><h3>${icon} ${title} (${count(l)})</h3><ul>${l.sort(order).map(c => `<li>${deckView.view === "text"
      ? `<button type="button" class="dk-row" data-peek="${cards.indexOf(c)}" aria-label="${esc(c.name)}, details"><span>${c.qty}</span><span>${esc(c.name)}</span>${short(c)}<span class="cost">${costSyms(c.cost).map(sym).join("")}</span><span class="caret" aria-hidden="true"></span></button>`
      : `<button type="button" class="zoom" data-peek="${cards.indexOf(c)}">${c.img ? `<img class="pic" src="${esc(c.img)}" alt="${esc(c.name)}" loading="lazy">` : esc(c.name)}${short(c)}</button>`}</li>`).join("")}</ul></section>`).join("");
  };
  wireDecks(); const act = main.onclick;
  main.onclick = e => {
    const n = e.target.closest("button")?.dataset.peek; if (n === undefined) return act(e);
    const c = cards[n];
    if (!c.img) return c.custom ? toast("No picture for that card") : location.hash = cardLink(c.name);
    picture(c.img, c.name);
    if (!c.custom) $(".actions", dlg).insertAdjacentHTML("afterbegin", `<a class="button" href="${esc(cardLink(c.name))}">Open card page</a>`);  // a custom card has none
  };
  main.oninput = e => { const k = e.target.id.slice(3); if (k in deckView) { deckView[k] = e.target.value; draw(); } };
  draw();
}
/* ── the cards of a deck the player owns, shown while pointing at (or pressing) its count ── */
const ownedPreview = (() => {
  const pop = document.createElement("div");
  pop.id = "own-pop"; pop.popover = "auto"; pop.setAttribute("role", "group"); pop.setAttribute("aria-label", "Cards you own");
  let from = null, timer = 0;
  const later = (fn, ms) => { clearTimeout(timer); timer = setTimeout(fn, ms); };
  const place = () => {
    const b = from.getBoundingClientRect(), h = pop.offsetHeight;
    pop.style.left = Math.max(8, Math.min(b.left, innerWidth - pop.offsetWidth - 8)) + "px";
    pop.style.top = (b.bottom + 6 + h > innerHeight && b.top - 6 - h > 0 ? b.top - 6 - h : b.bottom + 6) + "px";
  };
  async function show(button) {
    clearTimeout(timer);
    if (from === button && pop.matches(":popover-open")) return;
    if (pop.matches(":popover-open")) pop.hidePopover();
    from = button; button.after(pop);  // next in the tab order
    button.setAttribute("aria-expanded", "true");
    pop.innerHTML = `<p role="status">Loading&hellip;</p>`;
    pop.showPopover(); place();
    try {
      const { cards } = await api(`decks/${button.dataset.owned}/owned`);
      if (from !== button) return;
      pop.innerHTML = cards.length ? `<ul>${cards.map(c => `<li><a href="${esc(cardLink(c.name))}"><img class="pic" src="${esc(c.img)}" alt="${esc(c.name)}" loading="lazy"><span>${c.owned} owned</span></a></li>`).join("")}</ul>` : `<p>You own none of these cards.</p>`;
    } catch (ex) { pop.innerHTML = `<p>${esc(ex.message)}</p>`; }
    if (pop.matches(":popover-open")) place();
  }
  pop.addEventListener("toggle", e => { if (e.newState === "closed" && from) { from.setAttribute("aria-expanded", "false"); from = null; } });
  const over = e => e.target.closest?.("[data-owned], #own-pop");
  document.addEventListener("pointerover", e => {
    if (e.pointerType !== "mouse") return;
    const at = over(e);
    if (at?.dataset.owned) return later(() => at.isConnected && show(at), 150);
    at ? clearTimeout(timer) : from ? later(() => pop.isConnected && pop.matches(":popover-open") && pop.hidePopover(), 300) : clearTimeout(timer);
  });
  document.addEventListener("click", e => { const b = e.target.closest?.("[data-owned]"); if (b) show(b); });
})();

async function viewCard(arg) {
  const mine = turn;
  main.innerHTML = `<p role="status">Loading the card&hellip;</p>`;
  const c = await api("card?name=" + encodeURIComponent(decodeURIComponent(arg || "")));
  if (mine !== turn) return;
  const n = c.printings.reduce((s, p) => s + p.qty, 0);
  document.title = `${c.name} - ultra-mtg`;
  main.innerHTML = `<h1>${esc(c.name)}</h1><div class="card-page"><div class="faces">${c.faces.filter(f => f.img).map(f => `<img class="pic" src="${esc(f.img)}" alt="${esc(f.name)}">`).join("")}</div><div class="stack">
    <section class="card">${c.faces.map(f => `${c.faces.length > 1 ? `<h2>${esc(f.name)}</h2>` : ""}<p><b>${esc(f.type)}</b> ${costSyms(f.cost).map(sym).join("")}</p>${f.text.split("\n").map(t => `<p>${rich(t)}</p>`).join("")}${f.pt ? `<p><b>${esc(f.pt)}</b></p>` : ""}`).join("")}
      <p class="small"><a href="${esc(c.url)}" target="_blank" rel="noreferrer">Rulings and prices on Scryfall</a></p></section>
    <section class="card"><h2>${n ? `You own ${n}` : "In your collection"}</h2>${n ? `<ul class="cards own-prints">${c.printings.map(p => `<li><img class="pic" src="${esc(p.img)}" alt="${esc(p.name)}, ${esc(p.set.toUpperCase())} ${esc(p.number)}" loading="lazy"><p>${p.qty} &times; ${esc(p.set.toUpperCase())} ${esc(p.number)}${p.finish ? `, ${esc(p.finish)}` : ""}<br>${esc(p.collection)}</p></li>`).join("")}</ul>` : `<p class="muted">None in a collection marked &ldquo;Print owned&rdquo;. <a href="#/collection">Your collections</a></p>`}</section>
    <section class="card"><h2>In your decks</h2>${c.decks.length ? `<ul class="list">${c.decks.map(d => `<li><a href="#/decks/${d.id}">${esc(d.name)}</a><span class="small muted">${d.qty} ${d.qty > 1 ? "copies" : "copy"}</span></li>`).join("")}</ul>` : `<p class="muted">None of them.</p>`}</section></div></div>`;
}

function wireDecks() {
  wire(); const act = main.onclick;
  main.onclick = e => {
    const b = e.target.closest("[data-sync], [data-sync-deck], [data-unfollow]");
    if (!b) return act(e);
    if (b.dataset.unfollow) return deckAction(b, `decks/${b.dataset.unfollow}/unfollow`, {});
    b.dataset.syncDeck ? syncDeck(b) : syncMoxfield(b);
  };
  main.onsubmit = e => {
    e.preventDefault();
    deckAction($("button", e.target), "decks", { link: $("#dk-url").value.trim(), sync: $("#dk-sync").checked });
  };
}
const syncDeck = button => deckAction(button, "moxfield/sync/" + button.dataset.syncDeck, {});
// Do something to one deck, then show it: it has a new id when an edited copy was kept.
async function deckAction(button, path, body) {
  const mine = turn;
  button.disabled = true;
  try {
    const got = await api(path, "POST", body);
    toast(got.message);
    if (mine !== turn) return;
    const to = got.id ? "#/decks/" + got.id : location.hash;
    if (location.hash !== to) location.hash = to; else await route();
  } catch (ex) { toast(ex.message); }
  button.disabled = false;
}
// Start a sync, then watch its status line until it changes and show the view again.
async function syncMoxfield(button) {
  const mine = turn, before = ME.moxfield;
  button.disabled = true;
  try {
    toast((await api("moxfield/sync", "POST", {})).message);
    for (let i = 0; i < 40 && mine === turn; i++) {
      await new Promise(r => setTimeout(r, 3000));
      await loadMe();
      if (ME.moxfield !== before && mine === turn) return route();
    }
  } catch (ex) { toast(ex.message); }
  button.disabled = false;
}

const helpTabs = here => `<nav class="sub" aria-label="Help">${[["#/help", "Desktop setup"], ["#/connect", "Connect your AI"]].map(([h, t]) => `<a href="${h}" ${h === here ? 'aria-current="page"' : ""}>${t}</a>`).join("")}</nav>`;
let mcpTab = "Claude";
const mcpSteps = url => ({
  "Claude": ["In Claude, open Settings, then Connectors, then Add custom connector. Paste this address, then sign in.", url],
  "Claude Code": ["Run this once in a terminal, then sign in from /mcp.", `claude mcp add --transport http ultra-mtg ${url}`],
  "ChatGPT": ["In ChatGPT on the web, open Settings, then Apps and connectors, turn on developer mode, then create a connector with this address and sign in.", url],
  "Codex": ["Run this once in a terminal, then follow the sign-in link.", `codex mcp add ultra-mtg --url ${url}`],
  "Grok": ["In Grok, open grok.com/connectors, choose New Connector, then Custom, and paste this address.", url],
});
// The AI player players run themselves: github.com/jeirslab/ultra-mtg-player.
const PLAYER = "https://github.com/jeirslab/ultra-mtg-player", IMAGE = "ghcr.io/jeirslab/ultra-mtg-player";
const KEYS = {
  "Claude": ["claude", "<code>CLAUDE_CODE_OAUTH_TOKEN</code>, made with <code>claude setup-token</code> from your subscription, or <code>ANTHROPIC_API_KEY</code>"],
  "ChatGPT": ["codex", "<code>OPENAI_API_KEY</code>"],
  "Grok": ["grok", "<code>XAI_API_KEY</code>"],
};
const RUNS = {
  "docker run": ai => [`docker run -it --rm -v ultra-mtg-player:/data ${IMAGE} login ${ai}`, `docker run -d --name ultra-mtg-player --restart on-failure -v ultra-mtg-player:/data ${IMAGE}`],
  "Docker Compose": ai => [`docker compose run --rm player login ${ai}`, "docker compose up -d"],
};
let playerAi = "Claude", playerRun = "docker run";
const seg = (label, name, options, on) => `<div class="seg" role="group" aria-label="${label}">${options.map(k => `<button type="button" data-${name}="${k}" aria-pressed="${on === k}">${k}</button>`).join("")}</div>`;
function viewConnect() {
  const steps = mcpSteps(ME.mcpUrl), [cli, keys] = KEYS[playerAi], [login, start] = RUNS[playerRun](cli);
  main.innerHTML = helpTabs("#/connect") + `<h1>Connect your AI</h1><p class="lead">Use your own subscription with this server.</p><div class="work even">
    <section class="card"><h2>Basic: in your chat app</h2><p>It looks up cards, rules and combos, finds decks on Moxfield and Archidekt, builds and edits your decks and their artwork, makes custom cards${ME.forge ? ", and has the computer test your saved Commander decks" : ""}. It cannot see or touch a game.</p>
      ${seg("Assistant", "mcp", Object.keys(steps), mcpTab)}
      <p style="margin-top:.75rem">${steps[mcpTab][0]}</p>${copyLine(steps[mcpTab][1])}</section>
    <section class="card"><h2>Advanced: an opponent at your table</h2><p>Your AI sits down in a Webatrice or Cockatrice game you host and plays one of your saved decks. It runs on your computer and needs <a href="https://docs.docker.com/get-started/get-docker/">Docker</a>.</p>
      <div class="row">${seg("AI", "pai", Object.keys(KEYS), playerAi)}${seg("Run with", "prun", Object.keys(RUNS), playerRun)}</div>
      ${playerRun === "docker run" ? "" : `<p style="margin-top:.75rem">Get the Compose file, in a folder of its own.</p>${copyLine(`curl -O https://raw.githubusercontent.com/jeirslab/ultra-mtg-player/main/compose.yaml`)}`}
      <p style="margin-top:.75rem">Sign in once, here and to ${playerAi}. Both sign-ins are kept.</p>${copyLine(login)}
      <p style="margin-top:.75rem">Start it.</p>${copyLine(start)}
      <p style="margin-top:.75rem">Host a game with the word <b>AI</b> in its name, a free seat and no password. It joins and gets ready.</p>
      <details><summary>Use a key instead of signing in to ${playerAi}</summary><p class="small">Set ${keys}, with ${playerRun === "docker run" ? "<code>-e NAME=value</code> when you start it" : "a line <code>NAME=value</code> in a file called <code>.env</code> beside the Compose file"}. You still sign in here once: the link is in its log.</p></details>
      <p class="small muted">It gets only the table, never your files. <a href="${PLAYER}#settings">Choose its deck or model</a>.</p></section>
    </div>`;
  wire(); const copy = main.onclick;
  main.onclick = e => {
    const { mcp, pai, prun } = e.target.closest("button")?.dataset ?? {}, now = mcp || pai || prun;
    if (!now) return copy(e);
    if (mcp) mcpTab = mcp; else if (pai) playerAi = pai; else playerRun = prun;
    viewConnect(); $(`[data-${mcp ? "mcp" : pai ? "pai" : "prun"}="${now}"]`).focus();
  };
}
function viewHelp(tab) {
  if (tab === "chat") return location.replace("#/connect");
  // Real screenshots (LAB-28): the Cockatrice site, and desktop Cockatrice 3.0 with this server's addresses.
  const shot = (f, w, h, t) => `<img class="shot" src="/app/img/help-${f}.webp" width="${w}" height="${h}" alt="${t}" loading="lazy">`;
  main.innerHTML = helpTabs("#/help") + `<h1>Desktop Cockatrice</h1><p class="lead">Set it up once. Playing in the browser needs none of this.</p><ol class="steps">
    <li class="card"><h2>Install Cockatrice</h2><p>Get the current release for Windows, macOS or Linux from the <a href="https://cockatrice.github.io/">Cockatrice site</a>.</p>${shot("download", 1100, 700, "The Cockatrice site, with download buttons for Windows, macOS and Linux")}</li>
    <li class="card"><h2>Connect to this server</h2><p>Choose <i>Connect</i>, add a new host, and use port 443 (websocket).</p>${copyLine(ME.playHost)}<p class="small muted">Sign in with your Cockatrice name${ME.cockatrice ? ` <b>${esc(ME.cockatrice)}</b>` : ""} and password. You can change the password in <a href="#/settings">settings</a>.${ME.lanHost ? ` At home, <code>${esc(ME.lanHost)}:4747</code> works too.` : ""}${ME.room ? ` Games are in the <b>${esc(ME.room)}</b> room.` : ""}</p>${shot("connect", 356, 657, `The Connect window: New Host, host ${esc(ME.playHost)}, port 443, and a player name and password`)}</li>
    <li class="card"><h2>Card database</h2><p><i>Help &rarr; Check for Card Updates</i>, then paste this as the download URL.</p>${copyLine(ME.feedUrl)}<p class="small muted">${esc(ME.feedStatus)} New sets appear within a day of MTGJSON. Under <i>Settings &rarr; General</i>, set <i>Check for card database updates on startup</i> to update by itself.</p>${shot("cards", 640, 245, "The card update window with this server's card database as the download URL")}</li>
    <li class="card"><h2>Custom sets</h2><p>In the same card update, set the <i>token</i> download URL to this, so the group's custom cards and their pictures show in your games.</p>${copyLine(ME.tokensUrl)}${shot("tokens", 640, 245, "The tokens step of the card update, with this server's tokens URL")}</li></ol>`;
  wire();
}

const pwFields = (id, current) => `<label for="${id}">${current ? "Current password" : "New password (at least 8 characters)"}</label><input type="password" id="${id}" name="password" autocomplete="${current ? "current-password" : "new-password"}" ${current ? "" : 'minlength="8"'} required>${current ? "" : `<label for="${id}2">Confirm password</label><input type="password" id="${id}2" name="confirm" autocomplete="new-password" minlength="8" required>`}`;
const nameField = (id, v = "") => `<label for="${id}">Cockatrice name</label><input type="text" id="${id}" name="name" value="${esc(v)}" autocomplete="username" maxlength="35" required>`;
function accountCard() {
  // With Authentik as the one password (ME.accountUrl), only linking an older account is done here.
  const link = `<details><summary>I already have a Cockatrice account on this server</summary><form data-f="account/link">${nameField("ln")}${pwFields("p3", true)}<button>Link it</button></form></details>`;
  if (ME.accountUrl) return `<section class="card"><h2>Cockatrice password</h2><p class="small muted">${ME.cockatrice ? `Your Cockatrice name is <b>${esc(ME.cockatrice)}</b>. Its password is the one you sign in here with.` : "Your Cockatrice account is made from your sign-in: change your password once and it appears."}</p><p><a class="button" href="${esc(ME.accountUrl)}">Change password</a></p>${ME.cockatrice ? "" : link}</section>`;
  if (ME.cockatrice) return `<section class="card"><h2>Cockatrice password</h2><p class="small muted">Your Cockatrice name is <b>${esc(ME.cockatrice)}</b>.</p><form data-f="account/password">${pwFields("p1")}<button>Change password</button></form></section>`;
  return `<section class="card"><h2>Make your Cockatrice account</h2><p class="small muted">You need one before you can sit down at a table.</p>
    <form data-f="account/create">${nameField("an", ME.suggestedName)}${pwFields("p1")}<button>Create account</button></form>
    ${link}</section>`;
}
const SHARES = [["results", "Game results"], ["replays", "Replays of your games"], ["cards", "Cards you make"], ["decks", "Decks you make"]];
const inviteLink = token => `${location.origin}/#/join/${token}`;
async function drawGroups() {
  const mine = turn, { groups, share } = await api("groups");
  if (mine !== turn) return;
  const act = (g, what, label) => `<button type="button" class="small ghost" data-group="${g.id}" data-do="${what}" data-name="${esc(g.name)}">${label}</button>`;
  $("#groups").innerHTML = `<h2>Friend groups</h2>
    ${groups.length ? `<ul class="list">${groups.map(g => `<li><span><b><a href="#/groups/${g.id}">${esc(g.name)}</a></b><span class="small muted">${esc(g.members.map(m => m.name).join(", "))}</span></span><span class="actions">
      ${g.invite ? `<button type="button" class="small ghost" data-copy="${esc(inviteLink(g.invite))}">Copy invite link</button>` : ""}
      ${g.owner ? act(g, "invite", "New link") + (g.invite ? act(g, "revoke", "Revoke link") : "") : ""}${act(g, "leave", "Leave")}</span></li>`).join("")}</ul>` : `<p class="muted small">None yet. Make one and send your friends its invite link.</p>`}
    <form data-f="groups"><label for="gn">New group</label><input type="text" id="gn" name="name" maxlength="60" required><button>Create group</button></form>
    <h3 style="margin-top:1rem">What you share with your groups</h3>${SHARES.map(([k, t]) => `<p style="margin:0"><label class="check"><input type="checkbox" data-share="${k}" ${share[k] ? "checked" : ""}> ${t}</label></p>`).join("")}
    <p class="small muted">A replay downloads for desktop Cockatrice (File, Watch replay) and shows every hand once the game is over. Webatrice cannot play replays.</p>`;
}
// #/groups/<id>: the latest games on their own, then the rest; #/groups/<id>/all/<kind>/<page>: everything, paged (LAB-64)
const GROUP_GAMES = 10, GROUP_RECENT = 20, GROUP_PAGE = 50;
async function viewGroup(id) {
  const mine = turn, { groups } = await api("groups");
  if (mine !== turn) return;
  const g = groups.find(x => x.id === +id);
  if (!g) { main.innerHTML = `<h1>Friend group</h1><p class="msg err">That is not one of your groups. <a href="#/home">Go home</a>.</p>`; return; }
  document.title = `${g.name} - ultra-mtg`;
  feed.group = g.id;
  const [, , all, kind = "", page = "0"] = location.hash.slice(2).split("/"), base = `#/groups/${g.id}`;
  if (all === "all") return groupAll(g, mine, FEED_KINDS.some(([k]) => k === kind) ? kind : "", Math.max(0, parseInt(page, 10) || 0));
  main.innerHTML = `<h1>${esc(g.name)}</h1><p class="lead">${g.members.length} ${g.members.length === 1 ? "member" : "members"}. Games, decks and cards of everyone in the group, as each shares them.</p>
    <div class="work"><section><div class="head"><h2 style="margin:0">Recent games</h2><a class="button small ghost" href="${base}/all/games">View all games</a></div><ul class="feed" id="gfeed"><li class="card">Loading&hellip;</li></ul>
    <div class="head" style="margin-top:1.5rem"><h2 style="margin:0">Recent activity</h2>${kindsBar()}</div><ul class="feed" id="feed"><li class="card">Loading&hellip;</li></ul>
    <p><a class="button" href="${base}/all">View all activity</a></p></section>
    <aside class="card"><h2 style="margin-top:0">Members</h2>${memberList(g)}<p class="small"><a href="#/settings">Invite friends and choose what you share</a></p></aside></div>`;
  const [games, { events }] = await Promise.all([api(`groups/${g.id}/feed?kind=games&per=${GROUP_GAMES}`), api(`groups/${g.id}/feed?per=${GROUP_RECENT}`)]);
  if (mine !== turn) return;
  $("#gfeed").innerHTML = games.events.map(feedItem).join("") || `<li class="card"><span>No games yet.</span></li>`;
  showFeed(events, "Nothing from this group yet.");
}
async function groupAll(g, mine, kind, page) {
  const base = `#/groups/${g.id}/all`, at = (k, p) => `${base}/${k}/${p}`;
  feed.kind = "";
  main.innerHTML = `<p class="small"><a href="#/groups/${g.id}">&larr; ${esc(g.name)}</a></p><h1>All activity</h1>
    <div class="row" style="align-items:center;gap:.5rem"><label for="ga-kind" style="margin:0">Show</label><select id="ga-kind" style="width:auto">${FEED_KINDS.map(([k, t]) => `<option value="${k}" ${k === kind ? "selected" : ""}>${t}</option>`).join("")}</select></div>
    <ul class="feed" id="feed"><li class="card">Loading&hellip;</li></ul><div class="actions" id="ga-pages"></div>`;
  main.oninput = e => { if (e.target.id === "ga-kind") location.hash = at(e.target.value, 0); };
  const found = await api(`groups/${g.id}/feed?kind=${kind}&page=${page}&per=${GROUP_PAGE}`);
  if (mine !== turn) return;
  showFeed(found.events, page ? "Nothing further back." : "Nothing from this group yet.");
  $("#ga-pages").innerHTML = (page ? `<a class="button plain" href="${at(kind, page - 1)}">Newer</a>` : "")
    + (found.more ? `<a class="button plain" href="${at(kind, page + 1)}">Older</a>` : "") + `<span class="small muted">Page ${page + 1}</span>`;
}
function viewJoin(token) {
  const mine = turn;
  main.innerHTML = `<h1>Join a friend group</h1><p role="status">Checking the invite&hellip;</p>`;
  return api("groups/join", "POST", { token, preview: true }).then(g => {
    if (mine !== turn) return;
    main.innerHTML = `<h1>Join ${esc(g.name)}</h1><p class="lead">${g.joined ? "You are already in this group." : `${g.members} ${g.members === 1 ? "person is" : "people are"} in it. Members see each other's activity, as far as each shares it in settings.`}</p>
      <div class="actions">${g.joined ? `<a class="button" href="#/home">Go home</a>` : `<button type="button" data-join>Join the group</button><a class="button plain" href="#/home">Not now</a>`}</div>`;
    main.onclick = e => { if (e.target.closest("[data-join]")) api("groups/join", "POST", { token }).then(r => { toast(r.message); location.hash = "#/home"; }, ex => toast(ex.message)); };
  });
}

async function drawSubscriptions() {
  const mine = turn, { subscriptions } = await api("subscriptions");
  if (mine !== turn) return;
  $("#subs").innerHTML = `<h2>Deck subscriptions</h2><p class="small muted">Follow a creator: their 30 most recently updated public decks are kept in your decks, in a folder of their own.</p>
    ${subscriptions.length ? `<ul class="list">${subscriptions.map(s => `<li><span><b>${esc(s.name)}</b><span class="small muted">${SITE[s.site]}, ${s.decks} ${s.decks === 1 ? "deck" : "decks"} here</span></span><button type="button" class="small ghost" data-unsub="${esc(s.name)}" data-site="${s.site}" aria-label="Unsubscribe from ${esc(s.name)}">Unsubscribe</button></li>`).join("")}</ul>` : ""}
    <form data-f="subscriptions"><label for="sub">Username, or a link to their profile</label><input type="text" id="sub" name="name" maxlength="120" required><label for="subsite">Site</label><select id="subsite" name="site">${Object.entries(SITE).map(([k, t]) => `<option value="${k}">${t}</option>`).join("")}</select><button>Subscribe</button></form>`;
}

function viewSettings() {
  main.innerHTML = `<h1>Account settings</h1><p class="lead">Signed in as ${esc(ME.user)}. <a href="${esc(ME.logoutUrl)}">Sign out</a></p><div class="work even"><div class="stack">
    <section class="card"><h2>Profile picture</h2><div class="row" style="align-items:center"><span class="avatar big" ${ME.avatar ? `style="background-image:url('${esc(ME.avatar)}')"` : ""}>${ME.avatar ? "" : esc(ME.name.slice(0, 2))}</span><button type="button" class="plain" data-avatar>Upload picture</button></div><p class="small muted">PNG or JPEG, up to 2 MiB.</p></section>
    <section class="card"><h2>Your Moxfield and Archidekt</h2><form data-f="mox"><label for="mox">Moxfield username</label><input type="text" id="mox" name="moxfield_user" value="${esc(ME.settings.moxfield_user || "")}" maxlength="40"><label for="adk">Archidekt username</label><input type="text" id="adk" name="archidekt_user" value="${esc(ME.settings.archidekt_user || "")}" maxlength="40"><button>Save usernames</button><p class="small muted">Your public decks there are brought in, and synced daily. Leave one empty to stop.</p></form>
      <p class="small" role="status">${esc(ME.moxfield)}</p><button type="button" class="plain" data-sync>Sync now</button></section>
    <section class="card" id="subs"><h2>Deck subscriptions</h2><p role="status">Loading&hellip;</p></section>
    ${accountCard()}
    <section class="card"><h2>Theme</h2><span class="seg" role="group" aria-label="Theme">${["system", "light", "dark"].map(t => `<button type="button" data-theme-pick="${t}" aria-pressed="${getTheme() === t}">${t[0].toUpperCase() + t.slice(1)}</button>`).join("")}</span></section></div>
    <div class="stack"><section class="card" id="groups"><h2>Friend groups</h2><p role="status">Loading&hellip;</p></section>
    <section class="card"><h2>Your AI</h2><p class="small">Connect Claude, Codex or Grok to the deck-building tools: <a href="#/connect">setup in Help</a>.</p></section>
    ${ME.isAdmin ? `<section class="card"><h2>Admin</h2><p><a href="/admin">Manage accounts</a> &middot; <a href="#/bots">Bots</a> &middot; <a href="#/bans">Bans</a></p></section>` : ""}</div></div>`;
  const again = async message => { await loadMe(); route(); toast(message); };
  wire(); const act = main.onclick;
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if ("avatar" in d) {
      const i = document.createElement("input"); i.type = "file"; i.accept = "image/jpeg,image/png";
      i.onchange = () => {
        const f = i.files[0]; if (!f) return;
        if (!/^image\/(jpeg|png)$/.test(f.type) || f.size > 2 << 20) return toast("Choose a PNG or JPEG up to 2 MiB");
        const body = new FormData(); body.append("image", f);
        api("avatar", "POST", body).then(r => again(r.message), ex => toast(ex.message));
      };
      return i.click();
    }
    if ("sync" in d) return syncMoxfield(b);
    if (d.unsub) {
      if (!confirm(`Unsubscribe from ${d.unsub}? Their decks are removed here, except ones you edited.`)) return;
      b.disabled = true;
      return api("subscriptions", "DELETE", { site: d.site, name: d.unsub }).then(r => { toast(r.message); return drawSubscriptions(); }).catch(ex => { toast(ex.message); b.disabled = false; });
    }
    if (d.themePick) { setTheme(d.themePick); $$("[data-theme-pick]").forEach(x => x.setAttribute("aria-pressed", x === b)); return; }
    if (d.group) {
      if (d.do === "leave" && !confirm(`Leave ${d.name}?`)) return;
      return api(`groups/${d.group}/${d.do}`, "POST", {}).then(r => { toast(r.message); return drawGroups(); }).catch(ex => toast(ex.message));
    }
    act(e);
  };
  main.oninput = e => {
    const t = e.target;
    if (!t.dataset.share) return;
    api("groups/share", "PUT", Object.fromEntries($$("[data-share]").map(x => [x.dataset.share, x.checked]))).then(r => toast(r.message), ex => toast(ex.message));
  };
  main.onsubmit = e => {
    e.preventDefault(); const f = e.target.dataset.f, body = Object.fromEntries(new FormData(e.target));
    if (f === "subscriptions") {
      const go = e.target.querySelector("button"); go.disabled = true;
      return api(f, "POST", body).then(r => { toast(r.message); return drawSubscriptions(); }).catch(ex => { toast(ex.message); go.disabled = false; });
    }
    if (f === "groups") return api("groups", "POST", body).then(r => { toast(r.message); return drawGroups(); }).catch(ex => toast(ex.message));
    api(f === "mox" ? "settings" : f, f === "mox" ? "PUT" : "POST", body).then(r => again(r.message), ex => toast(ex.message));
  };
  for (const draw of [drawGroups, drawSubscriptions]) draw().catch(ex => toast(ex.message));
}

async function viewBots() {
  const mine = turn;
  main.innerHTML = `<h1>Bots</h1><p role="status">Loading&hellip;</p>`;
  const { bots, decks } = await api("bots");
  if (mine !== turn) return;
  const owners = [...new Set(decks.map(d => d.owner))];
  const options = owners.map(o => `<optgroup label="${esc(o)}">${decks.filter(d => d.owner === o).map(d => `<option value="${d.id}">${esc(d.name)}</option>`).join("")}</optgroup>`).join("");
  main.innerHTML = `<h1>Bots</h1><p class="lead">Give a bot a deck: any player's, copied to the bot. With a game name, a running bot joins that game and readies up.</p><div class="three">${bots.map((b, i) => `
    <section class="card"><h2>${esc(b.name)}</h2><form data-bot="${esc(b.name)}"><label for="bd${i}">Deck</label><select id="bd${i}" name="deck" required>${options}</select>
      <label for="bg${i}">Game name (optional)</label><input type="text" id="bg${i}" name="game" maxlength="100"><button>Send</button></form>
      ${b.order ? `<p class="small muted">Waiting for the bot: ${esc(b.order.game)} with ${esc(b.order.deck)}.</p>` : ""}</section>`).join("") || "<p>No bots are set up.</p>"}</div>`;
  main.onsubmit = e => {
    e.preventDefault(); const f = e.target;
    api("bots/" + f.dataset.bot, "POST", { deck: +f.elements.deck.value, game: f.elements.game.value })
      .then(r => { toast(r.message); if (f.elements.game.value) route(); }, ex => toast(ex.message));
  };
}

async function viewBans() {
  const mine = turn;
  main.innerHTML = `<h1>Bans</h1><p role="status">Loading&hellip;</p>`;
  const { bans, players } = await api("bans");
  if (mine !== turn) return;
  const day = s => new Date(s * 1000).toLocaleString();
  main.innerHTML = `<h1>Bans</h1><p class="lead">A banned player is disconnected, cannot log in to the server and sees only why in the portal.</p><div class="work even">
    <section class="card"><h2>Ban a player</h2><form><label for="bn">Player</label><select id="bn" name="name" required><option value="">Choose&hellip;</option>${players.map(p => `<option>${esc(p)}</option>`).join("")}</select>
      <label for="bt">For</label><select id="bt" name="minutes">${[["60", "1 hour"], ["1440", "1 day"], ["10080", "1 week"], ["43200", "30 days"], ["0", "Permanently"]].map(([m, t]) => `<option value="${m}">${t}</option>`).join("")}</select>
      <label for="br">Reason (the player sees it)</label><input type="text" id="br" name="reason" maxlength="255" required><button>Ban</button></form></section>
    <section class="card"><h2>Current bans</h2>${bans.length ? `<ul class="list">${bans.map(b => `<li><span><b>${esc(b.name)}</b><span class="small muted">${b.until ? "until " + esc(day(b.until)) : "permanent"} &middot; by ${esc(b.by)} &middot; ${esc(b.reason)}</span></span><button type="button" class="small ghost" data-lift="${esc(b.name)}" aria-label="Lift the ban on ${esc(b.name)}">Lift</button></li>`).join("")}</ul>` : `<p class="muted">Nobody is banned.</p>`}</section></div>`;
  const done = r => { toast(r.message); route(); }, failed = ex => toast(ex.message);
  main.onsubmit = e => {
    e.preventDefault(); const f = e.target.elements;
    if (confirm(`Ban ${f.name.value}?`)) api("bans", "POST", { name: f.name.value, minutes: +f.minutes.value, reason: f.reason.value }).then(done, failed);
  };
  main.onclick = e => {
    const name = e.target.closest("[data-lift]")?.dataset.lift;
    if (name && confirm(`Lift the ban on ${name}?`)) api("bans", "DELETE", { name }).then(done, failed);
  };
}

/* ── router ── */
const VIEWS = { home: viewHome, play: viewPlay, convoke: viewConvoke, decks: viewDecks, custom: viewEditor, collection: viewOwned, "my-cards": viewCollection, community: viewCommunity, proxies: viewProxies, help: viewHelp, connect: viewConnect, settings: viewSettings, card: viewCard, art: viewArt, join: viewJoin, groups: viewGroup, bots: viewBots, bans: viewBans };
const TITLES = { home: "Home", play: "Play", convoke: "Convoke", decks: "Decks", custom: "Card editor", collection: "Collection", "my-cards": "My cards", community: "Community cards", proxies: "Proxies", help: "Help", connect: "Connect your AI", settings: "Settings", card: "Card", art: "Card art", join: "Join a group", groups: "Friend group", bots: "Bots", bans: "Bans" };
async function route() {
  const [first, arg] = location.hash.slice(2).split("/");
  const v = Object.hasOwn(VIEWS, first) ? first : "home";
  turn++;
  main.onclick = main.oninput = main.onsubmit = null;
  if (dlg.open) dlg.close();
  main.dataset.view = v;
  const section = ["my-cards", "community"].includes(v) ? "custom" : v === "connect" ? "help" : v === "convoke" ? "play" : ["card", "art"].includes(v) ? "decks" : v;
  $$(".top nav a, .top .avatar").forEach(a => a.getAttribute("href") === "#/" + section ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  document.title = `${TITLES[v]} - ultra-mtg`;
  try { await VIEWS[v](arg); }
  catch (ex) { main.innerHTML = `<p class="msg err" role="alert">${esc(ex.message)}</p>`; }
}
addEventListener("hashchange", () => { route(); main.focus({ preventScroll: true }); scrollTo(0, 0); });
$("#skip").onclick = e => { e.preventDefault(); main.focus(); };
loadMe().then(() => { route(); showNow(); setInterval(showNow, 15000); }, ex => main.innerHTML = `<p class="msg err" role="alert">${esc(ex.message)}</p>`);
