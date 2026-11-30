/* "Post it" on a finished video: Claude writes a post per platform, then it's sent or shared. */
(() => {
  const root = document.getElementById('post');
  if (!root) return;
  const job = window.CG_JOB, state = window.CG_SOCIAL || {};
  const $ = s => root.querySelector(s);
  const LABEL = { tiktok: 'TikTok', instagram: 'Instagram', facebook: 'Facebook', whatsapp: 'WhatsApp', x: 'X' };
  const LIMIT = { x: 280, tiktok: 2200, instagram: 2200, facebook: 2200, whatsapp: 1000 };
  const msg = t => { $('#post-msg').textContent = t || ''; };
  const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const chosen = () => [...root.querySelectorAll('.post-chips input:checked')].map(i => ({ key: i.value, mode: i.dataset.mode }));
  const copy = async t => { try { await navigator.clipboard.writeText(t); return true; } catch (e) { return false; } };
  let captions = { ...(state.captions || {}) };

  function render() {
    const list = $('#cap-list');
    const picked = chosen();
    const have = picked.filter(p => captions[p.key]);
    list.innerHTML = have.map(p => {
      const c = captions[p.key];
      const extra = [];
      if (c.first_comment) extra.push(`<div class="cap-extra"><span class="faint">First comment</span> ${esc(c.first_comment)} <button type="button" class="linkish small" data-copy="${esc(c.first_comment)}">Copy</button></div>`);
      if (c.alt_text) extra.push(`<div class="cap-extra"><span class="faint">Alt text</span> ${esc(c.alt_text)}</div>`);
      return `<div class="cap-card" data-key="${p.key}">
        <div class="cap-top"><b>${LABEL[p.key]}</b><span class="faint small">${p.mode === 'drafts' ? 'to your drafts · paste this caption in TikTok' : p.mode === 'share' ? 'shared from your phone' : 'posts directly'}</span></div>
        <textarea class="input cap-text" rows="${p.key === 'x' ? 3 : 6}" maxlength="${LIMIT[p.key]}" aria-label="${LABEL[p.key]} post">${esc(c.text)}</textarea>
        <div class="cap-meta"><span class="cap-count"></span><button type="button" class="linkish small" data-copy-text>Copy</button></div>
        ${extra.join('')}
        <p class="small cap-tip">${c.best_time ? `<span class="faint">Best time:</span> ${esc(c.best_time)}. ` : ''}${c.tip ? esc(c.tip) : ''}</p>
      </div>`;
    }).join('');
    list.querySelectorAll('.cap-card').forEach(card => {
      const ta = card.querySelector('textarea'), cnt = card.querySelector('.cap-count'), key = card.dataset.key;
      const upd = () => { cnt.textContent = `${ta.value.length} / ${LIMIT[key]}`; cnt.classList.toggle('over', ta.value.length > LIMIT[key]); captions[key].text = ta.value; };
      ta.addEventListener('input', upd); upd();
      card.querySelector('[data-copy-text]').onclick = async e => { if (await copy(ta.value)) e.target.textContent = 'Copied'; };
    });
    list.querySelectorAll('[data-copy]').forEach(b => { b.onclick = async () => { if (await copy(b.dataset.copy)) b.textContent = 'Copied'; }; });
    const sendable = have.filter(p => p.mode !== 'share'), shareable = have.filter(p => p.mode === 'share');
    $('#post-actions').hidden = !have.length;
    $('#post-go').hidden = !sendable.length;
    $('#post-go').textContent = sendable.length ? `Send to ${sendable.map(p => LABEL[p.key]).join(', ')}` : '';
    $('#share-go').hidden = !shareable.length;
    $('#share-go').textContent = shareable.length ? `Share to ${shareable.map(p => LABEL[p.key]).join(' / ')}…` : 'Share…';
    const missing = picked.filter(p => !captions[p.key]);
    $('#cap-go').innerHTML = `✦ ${have.length ? 'Rewrite the posts' : 'Write the posts'} <span class="faint small">· about $${root.dataset.price || '0.03'}</span>`;
    if (missing.length && have.length) msg(`Tap “Write the posts” to add ${missing.map(p => LABEL[p.key]).join(', ')}.`);
  }

  async function write() {
    const picked = chosen().map(p => p.key);
    if (!picked.length) return msg('Tick at least one platform.');
    const b = $('#cap-go'); b.disabled = true; msg('Claude is writing the posts…');
    try {
      const r = await fetch(`/jobs/${job}/captions`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ platforms: picked }) });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || 'Something went wrong.');
      captions = { ...captions, ...d.captions };
      msg('Check each post, change anything you like, then send.');
      render();
    } catch (e) { msg(e.message); } finally { b.disabled = false; }
  }

  async function send() {
    const texts = {};
    chosen().filter(p => p.mode !== 'share' && captions[p.key]).forEach(p => { texts[p.key] = captions[p.key].text; });
    if (!Object.keys(texts).length) return;
    const b = $('#post-go'); b.disabled = true; msg('Sending…');
    try {
      const r = await fetch(`/jobs/${job}/post`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ texts }) });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || 'Something went wrong.');
      showStatus(d.posts); poll();
    } catch (e) { msg(e.message); b.disabled = false; }
  }

  async function share() {
    const p = chosen().find(x => x.mode === 'share' && captions[x.key]);
    const text = p ? captions[p.key].text : '';
    const copied = text ? await copy(text) : false;
    msg('Getting the video ready…');
    try {
      const blob = await (await fetch(`/files/${job}/final.mp4`)).blob();
      const file = new File([blob], 'video.mp4', { type: 'video/mp4' });
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], text });
        msg(copied ? 'Shared. The caption is also copied, in case the app drops it: paste it in.' : 'Shared.');
      } else {
        const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'video.mp4'; a.click();
        msg(`${copied ? 'Caption copied. ' : ''}This browser can't share files, so the video is downloading: attach it in WhatsApp or X.`);
      }
    } catch (e) { if (e.name !== 'AbortError') msg('Sharing didn’t work here. Download the video and attach it instead.'); else msg(''); }
  }

  function showStatus(posts) {
    const box = $('#post-status');
    const rows = Object.entries(posts || {});
    box.innerHTML = rows.map(([k, v]) => {
      const st = v.status;
      const icon = st === 'posted' || st === 'drafted' ? '✓' : st === 'failed' ? '!' : '…';
      const what = st === 'posted' ? (v.url ? `Posted · <a class="linkish" href="${esc(v.url)}" target="_blank" rel="noopener">view</a>` : 'Posted')
        : st === 'drafted' ? `In your TikTok drafts <button type="button" class="linkish small" data-copy="${esc(v.text || '')}">Copy caption</button>`
        : st === 'failed' ? `<span class="post-err">${esc(v.error)}</span>` : st === 'posting' ? 'Sending…' : 'Waiting…';
      return `<div class="row-item post-row ${st}"><span><b class="post-ic">${icon}</b> ${LABEL[k] || k}</span><span class="small">${what}</span></div>${st === 'drafted' && v.note ? `<p class="faint small" style="margin:4px 0 8px">${esc(v.note)}</p>` : ''}`;
    }).join('');
    box.querySelectorAll('[data-copy]').forEach(b => { b.onclick = async () => { if (await copy(b.dataset.copy)) b.textContent = 'Copied'; }; });
  }

  let timer = null;
  async function poll() {
    clearTimeout(timer);
    try {
      const d = await (await fetch(`/api/jobs/${job}/social`)).json();
      showStatus(d.posts);
      const busy = Object.values(d.posts || {}).some(v => v.status === 'queued' || v.status === 'posting');
      if (busy) timer = setTimeout(poll, 3000);
      else { msg(''); $('#post-go').disabled = false; }
    } catch (e) { timer = setTimeout(poll, 6000); }
  }

  root.querySelectorAll('.post-chips input').forEach(i => i.addEventListener('change', render));
  $('#cap-go').onclick = write;
  $('#post-go').onclick = send;
  $('#share-go').onclick = share;
  render();
  if (state.posts) { showStatus(state.posts); poll(); }
})();
