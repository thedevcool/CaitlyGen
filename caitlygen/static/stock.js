/* Free library: search free photo/video sites, preview, then use one (product, cutaway, background) or download it.
   Inside a picker (embed) it hands the saved item back to the page that opened it. */
(() => {
  const C = window.SK || {};
  const $ = s => document.querySelector(s);
  const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const form = $('#sk-form'), results = $('#sk-results'), notes = $('#sk-notes'), more = $('#sk-more');
  const sheet = $('#sk-sheet'), msg = $('#sk-msg');
  const NAMES = { pexels: 'Pexels', pixabay: 'Pixabay', unsplash: 'Unsplash', openverse: 'Openverse', wikimedia: 'Wikimedia', mock: 'Test library', own: 'Your phone', link: 'Link' };
  let page = 1, busy = false, current = null;
  const svg = d => `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const ICONS = {
    product: svg('<path d="M3 7.5 12 3l9 4.5v9L12 21l-9-4.5z"/><path d="M3 7.5 12 12l9-4.5M12 12v9"/>'),
    shot: svg('<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M10 9.5v5l4.5-2.5z" fill="currentColor"/>'),
    download: svg('<path d="M12 4v11m0 0-4.5-4.5M12 15l4.5-4.5"/><path d="M5 19h14"/>'),
    remove: svg('<path d="M4 7h16M9 7V5h6v2M7 7l1 12h8l1-12"/>'),
    presenter: svg('<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>'),
  };

  const opts = () => {
    const f = new FormData(form);
    return { q: (f.get('q') || '').trim(), kind: f.get('kind') || 'photo', source: f.get('source') || 'all', portrait: f.get('portrait') ? 'true' : 'false' };
  };

  async function search(reset) {
    const o = opts();
    if (!o.q || busy) return;
    busy = true;
    if (reset) { page = 1; results.innerHTML = skeleton(); notes.innerHTML = ''; }
    more.hidden = true;
    try {
      const r = await fetch('/api/stock/search?' + new URLSearchParams({ ...o, page }));
      const d = await r.json();
      if (reset) results.innerHTML = '';
      d.items.forEach(it => results.appendChild(tile(it)));
      notes.innerHTML = Object.entries(d.notes || {}).map(([s, t]) => `<p class="note small">${esc(t)}</p>`).join('');
      if (reset && !d.items.length) results.innerHTML = `<p class="muted sk-empty">Nothing found for “${esc(o.q)}”. Try simpler words, or switch ${o.kind === 'video' ? 'to photos' : 'to videos'}.</p>`;
      more.hidden = !d.more || !d.items.length;
      if (!C.embed) history.replaceState(null, '', '/stock?' + new URLSearchParams({ q: o.q, kind: o.kind }));
    } catch (e) {
      notes.innerHTML = '<p class="note small">The search didn’t go through. Check your connection and try again.</p>';
      if (reset) results.innerHTML = '';
    }
    busy = false;
  }
  const skeleton = () => Array.from({ length: 6 }, () => '<div class="sk-tile ghost"></div>').join('');

  function tile(it) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'sk-tile';
    b.innerHTML = `<img src="${esc(it.thumb)}" alt="${esc(it.title)}" loading="lazy" referrerpolicy="no-referrer">`
      + (it.kind === 'video' ? `<span class="sk-dur">▶${it.duration ? ` ${Math.round(it.duration)}s` : ''}</span>` : '')
      + `<span class="sk-src">${esc(NAMES[it.source] || it.source)}</span>` + (it.saved ? '<span class="sk-have">Saved</span>' : '');
    b.onclick = () => open(it);
    return b;
  }

  // ---- the sheet: preview + what to do with it
  function open(it) {
    current = it; msg.textContent = '';
    const src = it.asset ? `/stock/file/${it.asset}`
      : (it.kind === 'video' && it.source === 'wikimedia' ? `/api/stock/preview?ref=${encodeURIComponent(it.ref)}` : it.preview);  // WebM → MP4, for iPhones
    $('#sk-view').innerHTML = it.kind === 'video'
      ? `<video src="${esc(src)}" poster="${esc(it.asset ? `/stock/file/${it.asset}?poster=1` : it.thumb)}" muted loop autoplay playsinline controls></video>`
      : `<img src="${esc(src || it.thumb)}" alt="" referrerpolicy="no-referrer">`;
    $('#sk-title').textContent = it.title || (it.kind === 'video' ? 'Video' : 'Photo');
    const by = it.credit || `${it.kind === 'video' ? 'Video' : 'Photo'} by ${it.author || 'unknown'} on ${NAMES[it.source] || it.source}`;
    $('#sk-by').innerHTML = `${esc(by)} · ${it.license_url ? `<a href="${esc(it.license_url)}" target="_blank" rel="noopener">${esc(it.license)}</a>` : esc(it.license || '')}`
      + (it.page_url ? ` · <a href="${esc(it.page_url)}" target="_blank" rel="noopener">See it there</a>` : '');
    const need = $('#sk-need');
    need.hidden = !it.credit_needed;
    if (it.credit_needed) {
      need.innerHTML = `This one asks for a credit when you post: <q>${esc(it.attribution || by)}</q> <button type="button" class="linkish small" id="sk-copy">Copy</button>`;
      need.querySelector('#sk-copy').onclick = () => navigator.clipboard && navigator.clipboard.writeText(it.attribution || by).then(() => { msg.textContent = 'Credit copied: paste it in your caption.'; });
    }
    const acts = [['product', 'Use as the product', 'Your video cuts to it as the product'],
                  ['shot', 'Use as a cutaway', 'Between your lines, or as the background behind you']];
    // a video page already has its presenter; everywhere else, a made-up person in this look can be one
    if (!C.job) acts.push(['presenter', 'Make a presenter like this', 'A made-up person in this look for Add yourself, about $0.05']);
    if (!C.embed) acts.push(['download', 'Download', 'Save it to your phone or computer']);
    if (it.asset && !C.embed) acts.push(['remove', 'Remove from library', '']);
    $('#sk-actions').innerHTML = acts.map(([a, label, hint], i) => a === 'remove'
      ? `<button type="button" class="sk-remove" data-a="remove">${ICONS.remove}<span>${esc(label)}</span></button>`
      : `<button type="button" class="sk-opt${i ? '' : ' main'}" data-a="${a}"><span class="sk-ic" aria-hidden="true">${ICONS[a]}</span>`
        + `<span class="sk-tx"><b>${esc(label)}</b>${hint ? `<small>${esc(hint)}</small>` : ''}</span><span class="sk-go" aria-hidden="true">→</span></button>`).join('');
    $('#sk-actions').querySelectorAll('[data-a]').forEach(b => b.onclick = () => act(b.dataset.a));
    if (sheet.showModal) sheet.showModal(); else sheet.setAttribute('open', '');
  }

  async function ensureSaved() {
    if (current.asset) return current.asset;
    setBusy(true);
    msg.textContent = `Getting it from ${NAMES[current.source] || 'the site'}…` + (current.kind === 'video' ? ' Videos take about 20 seconds.' : '');
    try {
      const r = await fetch('/api/stock/save', { method: 'POST', body: new URLSearchParams({ ref: current.ref }) });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || 'That didn’t work. Try another one.');
      current.asset = d.id; current.credit = d.credit; current.seconds = d.seconds;
      return d.id;
    } finally { setBusy(false); }
  }
  const setBusy = on => sheet.querySelectorAll('button').forEach(b => { if (!b.closest('.sk-sheet-top')) b.disabled = on; });

  async function act(a) {
    try {
      if (a === 'remove') {
        await fetch(`/stock/${current.asset}/delete`, { method: 'POST' });
        document.querySelector(`.sk-tile[data-asset="${current.asset}"]`)?.remove();
        sheet.close(); return;
      }
      if (a === 'presenter') return makePresenter();
      const id = await ensureSaved();
      if (a === 'download') {
        const link = document.createElement('a'); link.href = `/stock/file/${id}?download=1`; link.download = ''; document.body.appendChild(link); link.click(); link.remove();
        msg.textContent = 'Downloading. It’s also saved in your library below.'; return;
      }
      const use = a === 'product' ? 'product' : 'shot';
      if (C.embed) {  // hand it back to the page that opened the picker
        parent.postMessage({ cg: 'stock', action: 'picked', use, asset: { id, kind: current.kind, title: current.title, credit_needed: !!current.credit_needed, credit: current.credit || '' } }, location.origin);
        msg.textContent = 'Added.'; return;
      }
      location.href = `/?stock=${encodeURIComponent(id + ':' + use)}#composer`;
    } catch (e) { msg.textContent = e.message; }
  }

  // a new, made-up presenter in this shot's look (the real person in it never speaks her ad)
  async function makePresenter() {
    const box = $('#sk-actions');
    box.querySelectorAll('button').forEach(x => x.disabled = true);
    msg.textContent = 'Umi is looking at the style…';
    let prompt = '', price = 0.04;
    try {
      const body = new URLSearchParams(current.asset ? { asset_id: current.asset } : { ref: current.ref });
      const r = await fetch('/api/stock/look', { method: 'POST', body });
      const d = await r.json(); if (!r.ok) throw new Error(d.detail || 'That didn’t work.');
      prompt = d.prompt; price = d.price || price;
    } catch (e) { msg.textContent = e.message; box.querySelectorAll('button').forEach(x => x.disabled = false); return; }
    msg.textContent = '';
    box.innerHTML = `<div class="mk-pres"><label class="field-label" for="mk-prompt">Your new presenter (a made-up person, edit freely)</label>
      <textarea id="mk-prompt" class="input" rows="4">${esc(prompt)}</textarea>
      <button type="button" class="sk-opt main" id="mk-go"><span class="sk-ic" aria-hidden="true">${ICONS.presenter}</span>
        <span class="sk-tx"><b>Make my presenter</b><small>About $${price.toFixed(2)} · ready in about 20 seconds</small></span><span class="sk-go" aria-hidden="true">→</span></button></div>`;
    $('#mk-go').onclick = async () => {
      const go = $('#mk-go'); go.disabled = true;
      msg.textContent = 'Making your presenter… about 20 seconds.';
      const f = new FormData();
      f.append('kind', 'presenter'); f.append('prompt', $('#mk-prompt').value); f.append('quality', 'best'); f.append('count', '1');
      try {
        const r = await fetch('/images', { method: 'POST', body: f, headers: { Accept: 'application/json' } });
        const d = await r.json(); if (!r.ok) throw new Error(d.detail || 'It didn’t start.');
        const id = d.ids[0];
        for (let k = 0; k < 60; k++) {
          await new Promise(z => setTimeout(z, 3000));
          const st = (await (await fetch('/api/images?ids=' + id)).json())[id] || {};
          if (st.status === 'failed') throw new Error(st.error || 'The presenter didn’t come out. Try again.');
          if (st.status === 'done') {
            if (C.embed) { parent.postMessage({ cg: 'stock', action: 'picked', use: 'presenter', asset: { imageId: id } }, location.origin); return; }
            location.href = `/?me=${encodeURIComponent(id)}#composer`; return;
          }
        }
        throw new Error('Still making it. It will be in Images when it’s done.');
      } catch (e) { msg.textContent = e.message; go.disabled = false; }
    };
  }

  const addJob = $('#sk-addjob');
  if (addJob) addJob.onclick = async () => {
    try {
      const id = await ensureSaved(), job = $('#sk-job').value;
      const r = await fetch(`/jobs/${job}/stock`, { method: 'POST', body: new URLSearchParams({ asset_id: id, use: 'shot' }) });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || 'Couldn’t add it.');
      msg.innerHTML = `Added as shot ${d.index + 1}. <a href="/jobs/${esc(job)}#script">Open the video</a> and pick it for a line, or as the background in Edit.`;
    } catch (e) { msg.textContent = e.message; }
  };

  // ---- from elsewhere: a pasted link, or a file from her phone
  const elseMsg = $('#sk-else-msg');
  function added(a) {
    elseMsg.textContent = '';
    const it = { asset: a.id, kind: a.kind, title: a.title, credit: a.credit, license: a.license, page_url: a.page_url,
                 seconds: a.seconds, credit_needed: a.credit_needed, thumb: `/stock/file/${a.id}?poster=1` };
    const grid = document.querySelector('#sk-saved .sk-grid'), box = $('#sk-saved');
    if (grid && !grid.querySelector(`[data-asset="${a.id}"]`)) {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'sk-tile saved'; b.dataset.asset = a.id;
      b.innerHTML = `<img src="/stock/file/${a.id}?poster=1" alt="">` + (a.kind === 'video' ? `<span class="sk-dur">▶ ${Math.round(a.seconds || 0)}s</span>` : '');
      b.onclick = () => open(it); grid.prepend(b); box.hidden = false;
    }
    open(it);
  }
  $('#sk-link').addEventListener('submit', async e => {
    e.preventDefault();
    const url = e.target.url.value.trim(); if (!url) return;
    elseMsg.textContent = 'Getting it… videos take about 20 seconds.';
    try {
      const r = await fetch('/api/stock/link', { method: 'POST', body: new URLSearchParams({ url }) });
      const d = await r.json(); if (!r.ok) throw new Error(d.detail || 'That link didn’t work.');
      e.target.url.value = ''; added(d);
    } catch (err) { elseMsg.textContent = err.message; }
  });
  $('#sk-file').addEventListener('change', async e => {
    const f = e.target.files[0]; if (!f) return;
    elseMsg.textContent = `Adding ${f.name}… ` + (f.type.startsWith('video') ? 'a video takes a little while.' : '');
    const body = new FormData(); body.append('file', f);
    try {
      const r = await fetch('/api/stock/upload', { method: 'POST', body });
      const d = await r.json(); if (!r.ok) throw new Error(d.detail || 'That file didn’t work.');
      added(d);
    } catch (err) { elseMsg.textContent = err.message; }
    e.target.value = '';
  });

  // saved items open the same sheet
  document.querySelectorAll('.sk-tile.saved').forEach(b => b.onclick = () => open({
    asset: b.dataset.asset, kind: b.dataset.kind, title: b.dataset.title, credit: b.dataset.credit, license: b.dataset.license,
    page_url: b.dataset.page, seconds: +b.dataset.seconds, credit_needed: b.dataset.creditNeeded === '1', thumb: `/stock/file/${b.dataset.asset}?poster=1`,
  }));

  form.addEventListener('submit', e => { e.preventDefault(); search(true); });
  form.querySelectorAll('[name=kind], [name=source], [name=portrait]').forEach(x => x.addEventListener('change', () => search(true)));
  form.querySelectorAll('.chip[data-q]').forEach(c => c.onclick = () => { $('#sk-q').value = c.dataset.q; search(true); });
  more.onclick = () => { page++; search(false); };
  const close = $('#sk-close');
  if (close) close.onclick = () => parent.postMessage({ cg: 'stock', action: 'close' }, location.origin);
  sheet.addEventListener('close', () => { const v = sheet.querySelector('video'); if (v) v.pause(); });
  if ($('#sk-q').value) search(true);
  else if (C.embed) $('#sk-q').focus();
})();
