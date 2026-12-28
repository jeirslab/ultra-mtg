// The Collection tab: the player's imported collections and the cards in them (portal/owned.py).
const own = { text: "", type: "", colors: "", max_mv: "", collection: "" };
async function viewOwned() {
  const mine = turn;
  let page = 1, seq = 0, timer = 0, reading = false;
  main.innerHTML = `<div class="head"><div><h1>Collection</h1><p class="muted" id="own-count" role="status">Loading&hellip;</p></div></div>
    <section class="card" id="owned"></section>
    <section id="own-cards" aria-label="Cards" hidden><div class="filters"><div class="span2"><label for="oq">Name or rules text</label><input type="search" id="oq" data-own="text" value="${esc(own.text)}"></div>
      <div><label for="ot">Type</label><select id="ot" data-own="type"><option value="">Any type</option>${[...KINDS.map(k => k[0]).filter(Boolean), "Battle"].map(t => `<option ${t === own.type ? "selected" : ""}>${t}</option>`).join("")}</select></div>
      <div><label for="om">Highest mana value</label><input type="number" id="om" data-own="max_mv" min="0" max="99" value="${esc(own.max_mv)}"></div>
      <div><label for="oc">Collection</label><select id="oc" data-own="collection"></select></div>
      <div class="span2" role="group" aria-labelledby="ok"><span class="label" id="ok">Fits a deck in these colours</span><span class="seg">${[..."WUBRGC"].map(k => `<button type="button" data-color="${k}" aria-pressed="${own.colors.includes(k)}" aria-label="${k === "C" ? "Colourless" : COLOR[k]}">${sym(k)}</button>`).join("")}</span></div>
      <div class="end"><button type="button" class="small ghost" data-reset>Reset filters</button></div></div>
    <ul class="cards own-grid" id="own-out"></ul><p class="actions"><button type="button" class="plain" data-more hidden>Show more</button></p></section>`;

  async function cards(more) {
    const n = ++seq;
    page = more ? page + 1 : 1;
    const got = await api("owned/cards?" + new URLSearchParams({ ...own, page }));
    if (mine !== turn || n !== seq) return;
    $("#own-count").textContent = `${got.total.toLocaleString()} different ${got.total === 1 ? "card" : "cards"}, ${got.copies.toLocaleString()} ${got.copies === 1 ? "copy" : "copies"}`;
    const html = got.cards.map(c => `<li><a href="${esc(cardLink(c.name))}"><img class="pic" src="${esc(c.img)}" alt="${esc(c.name)}" loading="lazy"><span class="own-n">${c.owned}<span class="vh"> owned</span></span></a></li>`).join("");
    if (more) $("#own-out").insertAdjacentHTML("beforeend", html);
    else $("#own-out").innerHTML = html || `<li class="none">No card matches. Clear a filter to see more.</li>`;
    $("[data-more]").hidden = page >= got.pages;
  }
  const show = more => cards(more).catch(ex => { if (mine === turn) toast(ex.message); });

  // What the server is doing with a collection right now, asked every second; the list is drawn again when a read ends.
  const feed = p => `<ol>${p.steps.map((s, i) => {
    const last = i === p.steps.length - 1, n = s.total ? `${s.done.toLocaleString()} of ${s.total.toLocaleString()}` : "";
    return `<li${last ? ' aria-current="step"' : ""}><span>${esc(s.text)}</span><span class="muted">${last ? n : "Done"}</span>${last ? `<progress aria-label="${esc(s.text)}" max="${s.total || 1}"${s.total ? ` value="${s.done}"` : ""}></progress>` : ""}</li>`;
  }).join("")}</ol>${p.latest.length ? `<p class="small muted">Latest cards</p><ul class="own-latest">${p.latest.map(c => `<li><img src="${esc(c.img)}" alt="${esc(c.name)}" title="${esc(c.name)}"></li>`).join("")}</ul>` : ""}<p class="small muted">${p.seconds} s so far. You can leave this page; it carries on.</p>`;
  async function watch() {
    const { progress } = await api("owned/progress");
    if (mine !== turn) return;
    const boxes = $$("[data-feed]");
    if (boxes.some(b => !progress[b.dataset.feed])) return draw();
    for (const b of boxes) b.innerHTML = feed(progress[b.dataset.feed]);
    later();
  }
  const later = () => { clearTimeout(watch.t); watch.t = setTimeout(() => mine === turn && watch().catch(later), 1000); };

  // The list of collections.
  async function draw() {
    const { collections: all } = await api("owned");
    if (mine !== turn) return;
    if (!$("#own-list")) $("#owned").innerHTML = `<h2>Your imported collections</h2><div id="own-list"></div>
      <details id="own-add" ${all.length ? "" : "open"}><summary>Add a collection</summary><p class="small">Paste the link of a public Moxfield collection, a single Moxfield binder or an Archidekt collection. It is a copy to read: change it on its site, then sync. Only you see it.</p>
      <form><label for="own-link">Collection link</label><input type="url" id="own-link" name="link" required placeholder="https://moxfield.com/collection/...">
      <label class="check"><input type="checkbox" name="printed"> Print owned: I have these cards on paper</label><button>Add collection</button></form></details>`;
    $("#own-list").innerHTML = all.length ? `<ul class="list">${all.map(c => `<li><span><b><a href="${esc(c.link)}" target="_blank" rel="noreferrer">${esc(c.name)}</a></b><span class="small muted" role="status">${SITE[c.site]}. ${c.running ? "Reading it&hellip;" : esc(c.message)}${c.synced ? ` Synced ${esc(when(c.synced))}.` : ""}</span><br><label class="check"><input type="checkbox" data-printed="${c.id}" ${c.printed ? "checked" : ""}> Print owned</label></span>
      <span class="dk-acts"><button type="button" class="small ghost" data-coll="${c.id}" data-do="sync" aria-label="Sync ${esc(c.name)}" ${c.running ? "disabled" : ""}>Sync</button><button type="button" class="small ghost" data-coll="${c.id}" data-do="remove" data-name="${esc(c.name)}" aria-label="Remove ${esc(c.name)}">Remove</button></span>${c.running ? `<div class="own-feed" data-feed="${c.id}"></div>` : ""}</li>`).join("")}</ul>` : `<p class="muted">None yet. Once one is here, your decks show which of their cards you have.</p>`;
    const full = all.filter(c => c.cards), printed = full.some(c => c.printed), before = own.collection;
    if (!full.some(c => c.id === own.collection)) own.collection = printed ? "" : full[0]?.id || "";
    if (!own.collection && !printed) own.collection = full[0]?.id || "";
    $("#oc").innerHTML = (printed ? `<option value="">All print owned</option>` : "") + full.map(c => `<option value="${c.id}" ${c.id === own.collection ? "selected" : ""}>${esc(c.name)}</option>`).join("");
    $("#own-cards").hidden = !full.length;
    if (!full.length) $("#own-count").textContent = all.some(c => c.running) ? "Your cards show here once the collection is read." : "No cards here yet.";
    const running = all.some(c => c.running), fresh = !draw.done || (reading && !running) || before !== own.collection;
    draw.done = true; reading = running;
    for (const c of all) if (draw.was?.includes(c.id) && !c.running) toast(`${c.name}: ${c.message}`);
    draw.was = all.filter(c => c.running).map(c => c.id);
    if (running) watch().catch(later);
    if (full.length && fresh) show();
  }
  // id: a read just asked for; one that failed at once is over before the list is drawn, and still gets its notice.
  const again = (r, id) => { toast(r.message); draw.done = false; if (id) draw.was = [...draw.was || [], id]; return draw(); };
  main.onclick = e => {
    const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
    if ("more" in d) return show(true);
    if ("reset" in d) { Object.assign(own, { text: "", type: "", colors: "", max_mv: "" }); return viewOwned().then(() => $("#oq")?.focus()); }
    if (d.color) {  // colourless stands alone
      const on = own.colors.includes(d.color);
      own.colors = d.color === "C" ? (on ? "" : "C") : on ? own.colors.replace(d.color, "") : own.colors.replace("C", "") + d.color;
      $$("[data-color]").forEach(x => x.setAttribute("aria-pressed", own.colors.includes(x.dataset.color)));
      return show();
    }
    if (d.coll) {
      if (d.do === "remove" && !confirm(`Remove ${d.name} from ultra-mtg? Nothing changes on its site.`)) return;
      b.disabled = true;
      api(`owned/${d.coll}${d.do === "sync" ? "/sync" : ""}`, d.do === "sync" ? "POST" : "DELETE", {}).then(r => again(r, d.do === "sync" && d.coll)).catch(ex => { toast(ex.message); b.disabled = false; });
    }
  };
  main.oninput = e => {
    const t = e.target, k = t.dataset.own;
    if (t.dataset.printed) return api("owned/" + t.dataset.printed, "PUT", { printed: t.checked }).then(r => again(r), ex => { t.checked = !t.checked; toast(ex.message); });
    if (!k || !t.checkValidity()) return;
    own[k] = t.value; clearTimeout(timer); timer = setTimeout(show, t.type === "search" ? 300 : 0);
  };
  main.onsubmit = e => {
    e.preventDefault(); const f = e.target, go = $("button", f); go.disabled = true;
    api("owned", "POST", { link: f.elements.link.value.trim(), printed: f.elements.printed.checked }).then(r => { f.reset(); $("#own-add").open = false; return again(r, r.id); }).catch(ex => toast(ex.message)).finally(() => go.disabled = false);
  };
  await draw();
}
