// Progressive enhancement over the server-rendered forms: every page works without this file.
'use strict';
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
function el(tag, props = {}, ...kids) {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids);
  return n;
}
const parse = text => new DOMParser().parseFromString(text, 'text/html');
const post = form => fetch(form.getAttribute('action'), { method: 'POST', body: new URLSearchParams(new FormData(form)) });
function say(kind, text) {
  let box = $('#say');
  if (!box) { box = el('div', { id: 'say' }); box.setAttribute('role', 'status'); $('main').prepend(box); }
  box.className = 'msg ' + kind;
  box.textContent = text;
  box.scrollIntoView({ block: 'nearest' });
}

// copy buttons beside addresses
for (const code of $$('[data-copy] code')) {
  const b = el('button', { type: 'button', className: 'plain', textContent: 'Copy' });
  b.setAttribute('aria-live', 'polite');
  b.onclick = async () => {
    try { await navigator.clipboard.writeText(code.textContent); b.textContent = 'Copied'; }
    catch { getSelection().selectAllChildren(code); b.textContent = 'Press Ctrl+C'; }
    setTimeout(() => { b.textContent = 'Copy'; }, 2000);
  };
  code.after(b);
}

document.addEventListener('submit', e => {
  const q = e.submitter?.dataset.confirm;
  if (q && !confirm(q)) e.preventDefault();
});

// filter a long list by its words
for (const box of $$('[data-filter]')) {
  const items = () => $$(box.dataset.filter);
  if (items().length < 7) continue;
  const input = el('input', { type: 'search', placeholder: box.dataset.placeholder || 'Filter' });
  input.setAttribute('aria-label', input.placeholder);
  const none = el('p', { className: 'muted', hidden: true, textContent: 'Nothing matches that.' });
  input.oninput = () => {
    const want = input.value.trim().toLowerCase();
    let shown = 0;
    for (const item of items()) shown += !(item.hidden = !item.textContent.toLowerCase().includes(want));
    none.hidden = shown > 0;
  };
  box.append(input, none);
}

// Moxfield sync: start it, then watch the status line until it changes
const sync = $('form[action="/moxfield/sync"]');
if (sync) sync.onsubmit = async e => {
  e.preventDefault();
  const button = $('button', sync), line = $('[data-sync]'), before = line.textContent;
  button.disabled = true;
  try {
    const started = $('.msg', parse(await (await post(sync)).text()));
    if (!started?.classList.contains('ok')) throw new Error(started?.textContent || 'The sync did not start.');
    line.textContent = 'Syncing your decks…';
    for (let i = 0; i < 40; i++) {
      await new Promise(r => setTimeout(r, 3000));
      const now = $('[data-sync]', parse(await (await fetch('/')).text()))?.textContent;
      if (now && now !== before) { line.textContent = now; button.disabled = false; return; }
    }
    line.textContent = 'Still syncing. Reload this page in a minute.';
  } catch (ex) { line.textContent = ex.message; }
  button.disabled = false;
};

// card name suggestions, from Scryfall
const name = $('input[data-autocomplete]');
if (name) {
  const list = el('datalist', { id: 'names' });
  name.after(list);
  name.setAttribute('list', 'names');
  name.autocomplete = 'off';
  let timer;
  name.addEventListener('input', e => {
    clearTimeout(timer);
    // picking a suggestion searches at once
    if ((!e.inputType || e.inputType === 'insertReplacementText') && $$('option', list).some(o => o.value === name.value))
      return name.form.requestSubmit();
    if (name.value.trim().length < 2) return;
    timer = setTimeout(async () => {
      try {
        const r = await fetch('https://api.scryfall.com/cards/autocomplete?q=' + encodeURIComponent(name.value));
        list.replaceChildren(...(await r.json()).data.map(value => el('option', { value })));
      } catch { /* typing the whole name still works */ }
    }, 200);
  });
}

// art picker: large preview, and saving without leaving the page
const prints = $('[data-prints]');
if (prints) {
  const narrow = matchMedia('(max-width: 52rem)');
  const big = img => img.src.replace('/small/', '/large/');
  const side = $('.preview.side'), sideImg = el('img', { className: 'pic' }), sideText = el('p', { className: 'muted small' });
  side?.append(sideImg, sideText);
  const show = img => { sideImg.src = big(img); sideImg.alt = sideText.textContent = img.alt; };
  const dialogImg = el('img', { className: 'pic' }), dialogText = el('p');
  const use = el('button', { type: 'button', textContent: 'Use this art' });
  const close = el('button', { type: 'button', textContent: 'Close', className: 'plain' });
  const dialog = el('dialog', {}, dialogImg, dialogText, el('div', { className: 'actions' }, use, close));
  dialog.setAttribute('aria-label', 'Printing preview');
  document.body.append(dialog);
  close.onclick = () => dialog.close();
  let picked;
  use.onclick = () => { dialog.close(); picked.requestSubmit(); };
  for (const img of $$('img', prints)) {
    const zoom = el('button', { type: 'button', className: 'zoom' });
    zoom.setAttribute('aria-label', 'Look closer: ' + img.alt);
    img.replaceWith(zoom);
    zoom.append(img);
    zoom.onmouseenter = zoom.onfocus = () => show(img);
    zoom.onclick = () => {
      if (!narrow.matches) return show(img);
      picked = img.closest('form');
      dialogImg.src = big(img);
      dialogImg.alt = dialogText.textContent = img.alt;
      use.hidden = img.closest('li').classList.contains('current');
      dialog.showModal();
    };
  }
  const first = $('li.current img', prints) || $('img', prints);
  if (first) show(first);
  prints.addEventListener('submit', async e => {
    e.preventDefault();
    const form = e.target;
    try {
      const page = parse(await (await post(form)).text()), msg = $('.msg', page);
      if (!msg) throw new Error();
      say(msg.classList.contains('ok') ? 'ok' : 'err', msg.textContent);
      if (!msg.classList.contains('ok')) return;
      for (const li of $$('li', prints)) li.classList.toggle('current', li.contains(form));
      $('#picks').replaceWith($('#picks', page));
    } catch { say('err', 'That did not save. Reload the page and try again.'); }
  });
}

// proxy printing: what is in the deck, before you make it
const deck = $('textarea[name=list]');
if (deck) {
  const form = deck.form, out = $('#deck-preview'), sum = el('p', { className: 'sum' });
  const grid = el('ul', { className: 'deck' }), note = el('p', { className: 'muted small' });
  sum.setAttribute('role', 'status');
  out.append(el('h2', { textContent: 'In this order' }), sum, note, grid);
  const own = JSON.parse($('#own-cards')?.textContent || '{}');
  const found = new Map();
  let mine = {}, timer, turn = 0;
  const choices = fetch('/web/art-choices.json').then(r => r.json()).then(c => { mine = c.names; }).catch(() => {});
  const LINE = /^(?:SB:\s*)?(?:(\d{1,3})\s*[xX]?\s+)?(.+?)(?:\s+\(([A-Za-z0-9]{2,6})\)(?:\s+(\S{1,10}))?)?(?:\s+\*\w\*)?$/;
  const HEADERS = ['deck', 'commander', 'sideboard', 'mainboard', 'companion', 'maybeboard', 'main', 'side', 'tokens'];
  function cards() {
    const list = [];
    for (let line of deck.value.split('\n')) {
      line = line.trim().replace(/\s+/g, ' ');
      if (!line || line.startsWith('//') || line.startsWith('#') || HEADERS.includes(line.replace(/:+$/, '').toLowerCase())) continue;
      const [, qty, card, set, number] = LINE.exec(line);
      if (+(qty ?? 1)) list.push({ qty: +(qty ?? 1), name: card, key: card.toLowerCase(),
        id: number ? { set: set.toLowerCase(), collector_number: number } : { name: card.split(' // ')[0] },
        ref: number ? set.toLowerCase() + '/' + number : card.toLowerCase() });
    }
    return list;
  }
  const picture = c => mine[c.key]?.front.replace('/large/', '/small/') || own[c.key] || found.get(c.ref);
  function draw(list) {
    const total = list.reduce((n, c) => n + c.qty, 0);
    sum.textContent = total ? `${total} card${total > 1 ? 's' : ''}, ${Math.ceil(total / 9)} PDF page${total > 9 ? 's' : ''} of nine` : 'No cards yet.';
    note.textContent = total > 612 ? 'One order holds 612 cards at most. Cut the list down.'
      : total ? 'Two-sided cards add a page slot for the back.' : 'Paste a list or load a deck to see it here.';
    grid.replaceChildren(...list.map(c => {
      const url = picture(c);
      const face = url ? el('img', { className: 'pic', src: url, alt: c.name, loading: 'lazy' })
        : el('div', { className: 'blank', textContent: found.has(c.ref) ? `${c.name}: no picture found` : c.name });
      return el('li', { title: c.name }, face, el('span', { className: 'qty', textContent: '×' + c.qty }));
    }));
  }
  async function look() {
    const mineTurn = ++turn;
    await choices;
    const list = cards().slice(0, 300);
    draw(list);
    const ask = list.filter(c => !picture(c) && !found.has(c.ref));
    for (let i = 0; i < ask.length && mineTurn === turn; i += 75) {
      const batch = ask.slice(i, i + 75);
      try {
        const r = await fetch('https://api.scryfall.com/cards/collection', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ identifiers: batch.map(c => c.id) }) });
        if (!r.ok) return;
        for (const p of (await r.json()).data) {
          const url = (p.image_uris || p.card_faces?.[0].image_uris)?.small;
          if (!url) continue;
          found.set(`${p.set}/${p.collector_number}`, url);
          for (const n of [p.name, ...(p.card_faces || []).map(f => f.name)]) found.set(n.toLowerCase(), url);
        }
        for (const c of batch) if (!found.has(c.ref)) found.set(c.ref, undefined);
      } catch { return; }  // the order itself is checked by the server
      draw(list);
      await new Promise(r => setTimeout(r, 550));
    }
  }
  deck.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(look, 700); });
  look();
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const data = new URLSearchParams(new FormData(form));
    data.set('format', e.submitter?.value || 'pdf');
    const buttons = $$('button', form), started = Date.now(), text = el('span');
    const wait = el('p', { className: 'progress' }, el('span', { className: 'spin' }), text);
    const tick = () => { text.textContent = `Making your file… ${Math.round((Date.now() - started) / 1000)} s. A whole deck takes up to a minute.`; };
    wait.setAttribute('role', 'status');
    tick();
    const clock = setInterval(tick, 1000);
    buttons.forEach(b => { b.disabled = true; });
    form.append(wait);
    try {
      const r = await fetch(form.getAttribute('action'), { method: 'POST', body: data });
      const file = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '');
      if (!r.ok || !file) throw new Error($('.msg', parse(await r.text()))?.textContent || 'The file was not made. Try again.');
      const a = el('a', { href: URL.createObjectURL(await r.blob()), download: file[1] });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      say('ok', `${file[1]} is in your downloads.`);
    } catch (ex) { say('err', ex.message); }
    clearInterval(clock);
    wait.remove();
    buttons.forEach(b => { b.disabled = false; });
  });
}

// custom card upload: see the card before it goes up
const add = $('form[data-card]');
if (add) {
  const out = $('#card-preview'), img = el('img', { className: 'made', alt: 'Your card image', hidden: true });
  const empty = el('p', { className: 'muted', textContent: 'Choose an image to see your card here.' });
  const title = el('h3'), type = el('p'), rules = el('p', { className: 'muted' });
  rules.style.whiteSpace = 'pre-line';
  out.append(el('h2', { textContent: 'Preview' }), empty, img, title, type, rules);
  const v = n => add.elements[n].value.trim();
  const draw = () => {
    title.textContent = [v('name') || 'Unnamed card', v('mana_cost')].join(' ').trim();
    type.textContent = [v('type_line'), v('pt')].join(' ').trim();
    rules.textContent = v('text');
  };
  add.addEventListener('input', draw);
  add.elements.image.addEventListener('change', () => {
    const file = add.elements.image.files[0];
    URL.revokeObjectURL(img.src);
    if (file) img.src = URL.createObjectURL(file);
    img.hidden = !file;
    empty.hidden = !!file;
  });
  draw();
}
// refuse a file the server would refuse, before it is sent
for (const input of $$('input[type=file][data-max]')) input.addEventListener('change', () => {
  const mb = input.dataset.max / 1048576;
  input.setCustomValidity(input.files[0]?.size > input.dataset.max ? `That file is over ${mb} MiB.` : '');
  input.reportValidity();
});

// card maker: show that it is working while the two AIs do
document.addEventListener('submit', async e => {
  const form = e.target;
  if (!form.matches('form[data-slow]') || e.defaultPrevented) return;
  e.preventDefault();
  const button = e.submitter || $('button', form), started = Date.now(), text = el('span');
  const wait = el('p', { className: 'progress' }, el('span', { className: 'spin' }), text);
  const tick = () => { text.textContent = `Writing and painting your card… ${Math.round((Date.now() - started) / 1000)} s. It takes a minute or two; keep this page open.`; };
  wait.setAttribute('role', 'status');
  tick();
  const clock = setInterval(tick, 1000);
  button.disabled = true;
  form.append(wait);
  try {
    const page = parse(await (await post(form)).text()), msg = $('.msg', page);
    if (!msg) throw new Error();
    if (msg.classList.contains('ok')) {
      $('#maker').replaceWith($('#maker', page));
      say('ok', msg.textContent);
      $('#draft')?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    } else say('err', msg.textContent);
  } catch { say('err', 'The card maker did not answer. Try again.'); }
  clearInterval(clock);
  wait.remove();
  button.disabled = false;
});
