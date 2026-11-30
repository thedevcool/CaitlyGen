/* Umi in the app: a floating chat that knows CaitlyGen and, on Claude, reads her studio and proposes actions she confirms. */
(() => {
  const HKEY = 'cg-chat';
  const load = () => { try { return JSON.parse(localStorage.getItem(HKEY)) || []; } catch (e) { return []; } };
  const save = h => { try { localStorage.setItem(HKEY, JSON.stringify(h.slice(-30))); } catch (e) {} };
  let history = load(), busy = false;
  const queue = [];  // messages sent while Umi is still answering: they wait their turn

  const esc = t => t.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  function md(text) {  // tiny, safe markdown: bold, inline code, relative links, lists, paragraphs
    let h = esc(text.trim());
    h = h.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
    h = h.replace(/\[([^\]]+)\]\((\/[^)\s]*)\)/g, (m, label, href) => href.startsWith('//') ? label : `<a href="${href}">${label}</a>`);
    const out = []; let list = null;
    for (const line of h.split('\n')) {
      const m = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)/);
      if (m) { if (!list) { list = /^\s*\d/.test(line) ? 'ol' : 'ul'; out.push(`<${list}>`); } out.push(`<li>${m[1]}</li>`); continue; }
      if (list) { out.push(`</${list}>`); list = null; }
      if (line.trim()) out.push(`<p>${line}</p>`);
    }
    if (list) out.push(`</${list}>`);
    return out.join('');
  }

  function suggestions() {
    const p = location.pathname, s = [];
    if (document.querySelector('.note')) s.push('Why did this fail and how do I fix it?');
    if (p.startsWith('/jobs/')) s.push('How can I make the hook punchier?', 'What does each tab do?', 'How do I make re-renders free?');
    else if (p === '/') s.push('How do I make my first video?', 'What will a 30s video cost?', 'Video or photo of me: which is better?');
    else if (p.startsWith('/projects') || p === '/library') s.push('How do I download the scenes?', 'Can I move a video to another project?');
    else if (p === '/images') s.push('How do I put my product in a scene?', 'Can I use a generated presenter?');
    else if (p === '/wallet') s.push('How do I top up?', 'Why is my balance different from fal.ai?');
    else if (p === '/learning') s.push('How does the learning work?');
    s.push('How do I install it on my phone?');
    return s.slice(0, 4);
  }

  // ---- widget
  const fab = document.createElement('button');
  fab.id = 'cg-help'; fab.type = 'button'; fab.setAttribute('aria-label', 'Ask the guide');
  fab.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z"/><path d="M19 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/></svg>`;
  if (!localStorage.getItem('cg-chat-opened')) fab.classList.add('hello');

  const panel = document.createElement('section');
  panel.id = 'cg-chat'; panel.setAttribute('aria-label', 'Umi'); panel.hidden = true;
  panel.innerHTML = `
    <header><span class="dmark">✦</span><div><b>Umi</b><small id="cg-model">Your CaitlyGen helper</small></div>
      <button type="button" class="icon-btn" id="cg-tour-from-chat" title="Take the tour">?</button>
      <button type="button" class="icon-btn" id="cg-clear" title="New chat">↺</button>
      <button type="button" class="icon-btn" id="cg-close" title="Close">✕</button></header>
    <div class="cg-msgs" id="cg-msgs" aria-live="polite"></div>
    <div class="cg-sugs" id="cg-sugs"></div>
    <form id="cg-form"><textarea id="cg-in" rows="1" placeholder="Ask Umi anything…" maxlength="1500"></textarea>
      <button class="btn sm" aria-label="Send">→</button></form>`;
  document.body.append(fab, panel);

  const msgs = panel.querySelector('#cg-msgs'), input = panel.querySelector('#cg-in'), sugs = panel.querySelector('#cg-sugs');

  function bubble(role, html) {
    const el = document.createElement('div'); el.className = `cg-m ${role}`; el.innerHTML = html; msgs.appendChild(el);
    msgs.scrollTop = msgs.scrollHeight; return el;
  }
  function paint() {
    msgs.innerHTML = '';
    if (!history.length) bubble('bot', md("Hi, it's Umi! Ask me how to do anything, or about your own videos and the drafts I sent from our chat: I can look them up, and I can get things ready for you to make with one tap.\n\nNew here? [Take the tour](/?tour=1)."));
    history.forEach(m => bubble(m.role === 'user' ? 'me' : 'bot', m.role === 'user' ? `<p>${esc(m.content)}</p>` : md(m.content)));
    sugs.innerHTML = '';
    if (history.length < 2) suggestions().forEach(q => {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'chip'; b.textContent = q;
      b.onclick = () => send(q); sugs.appendChild(b);
    });
  }

  function open() {
    panel.hidden = false; requestAnimationFrame(() => panel.classList.add('in'));
    fab.classList.add('on'); fab.classList.remove('hello');
    try { localStorage.setItem('cg-chat-opened', '1'); } catch (e) {}
    paint(); setTimeout(() => input.focus({ preventScroll: true }), 150);
  }
  function close() { panel.classList.remove('in'); fab.classList.remove('on'); setTimeout(() => { panel.hidden = true; }, 220); }
  fab.onclick = () => (panel.hidden ? open() : close());
  panel.querySelector('#cg-close').onclick = close;
  panel.querySelector('#cg-clear').onclick = () => { history = []; save(history); paint(); };
  panel.querySelector('#cg-tour-from-chat').onclick = () => { close(); window.CaitlyTour && window.CaitlyTour.start(); };
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !panel.hidden) close(); });
  input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = Math.min(120, input.scrollHeight) + 'px'; });
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(input.value); } });
  panel.querySelector('#cg-form').addEventListener('submit', e => { e.preventDefault(); send(input.value); });

  // A card for something Umi proposes: nothing is made (or paid for) until she taps it.
  function actionCard(a) {
    const card = document.createElement('div');
    card.className = 'cg-action';
    if (a.type !== 'image') return card;
    const cost = a.cost < 0.01 ? a.cost.toFixed(3) : a.cost.toFixed(2);
    card.innerHTML = '<div class="cg-action-top"><b>✦ ' + esc(a.label) + (a.count > 1 ? ' × ' + a.count : '') + '</b>'
      + '<span class="faint">about $' + cost + '</span></div>'
      + '<textarea rows="3" aria-label="Prompt">' + esc(a.prompt) + '</textarea>'
      + '<div class="cg-action-row"><button type="button" class="btn sm" data-go>Make it</button><span class="faint small" data-msg></span></div>'
      + '<div class="cg-action-out"></div>';
    const go = card.querySelector('[data-go]'), msg = card.querySelector('[data-msg]'), out = card.querySelector('.cg-action-out');
    const useLink = id => {
      if (a.kind !== 'presenter') return '<a class="linkish small" href="/images">Open in Images</a>';
      const href = '/?' + (a.draft_id ? 'draft=' + encodeURIComponent(a.draft_id) + '&' : '') + 'me=' + encodeURIComponent(id) + '#composer';
      return '<a class="btn sm" href="' + href + '">' + (a.draft_id ? 'Use for the draft' : 'Use as presenter') + '</a>';
    };
    go.onclick = async () => {
      go.disabled = true; msg.textContent = 'Starting…';
      const f = new FormData();
      f.append('kind', a.kind); f.append('prompt', card.querySelector('textarea').value);
      f.append('quality', a.quality); f.append('count', String(a.count));
      try {
        const r = await fetch('/images', { method: 'POST', body: f, headers: { Accept: 'application/json' } });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || 'It didn’t start.');
        msg.textContent = 'Making it… about 20 seconds.';
        const poll = async () => {
          const st = await (await fetch('/api/images?ids=' + d.ids.join(','))).json();
          const done = d.ids.filter(i => st[i] && st[i].status === 'done');
          const failed = d.ids.filter(i => st[i] && st[i].status === 'failed');
          if (done.length + failed.length < d.ids.length) { setTimeout(poll, 3000); return; }
          msg.textContent = failed.length ? failed.length + ' didn’t work: ' + ((st[failed[0]] || {}).error || '') : 'Ready.';
          out.innerHTML = done.map(i => '<figure><img src="/images/' + encodeURIComponent(i) + '.jpg" alt=""><figcaption>' + useLink(i) + '</figcaption></figure>').join('');
          msgs.scrollTop = msgs.scrollHeight;
        };
        setTimeout(poll, 4000);
      } catch (e) { msg.textContent = e.message; go.disabled = false; }
    };
    return card;
  }

  async function send(text, queued) {
    text = (text || '').trim();
    if (!text) return;
    if (!queued) { input.value = ''; input.style.height = 'auto'; sugs.innerHTML = ''; }
    if (busy && !queued) {  // Umi is mid-answer: show it now, send it as soon as she's done
      const q = bubble('me queued', `<p>${esc(text)}</p><small class="cg-queued">Queued · sends when Umi finishes</small>`);
      queue.push({ text, el: q });
      return;
    }
    busy = true;
    history.push({ role: 'user', content: text }); save(history);
    if (queued) { queued.classList.remove('queued'); const t = queued.querySelector('.cg-queued'); if (t) t.remove(); msgs.appendChild(queued); }
    else bubble('me', `<p>${esc(text)}</p>`);
    const el = bubble('bot pending', `<details class="cg-think" hidden><summary>Thinking…</summary><div></div></details><div class="cg-ans"><span class="cg-dots"><i></i><i></i><i></i></span></div>`);
    const think = el.querySelector('.cg-think'), thinkBody = think.querySelector('div'), ans = el.querySelector('.cg-ans');
    let answer = '', reasoning = '', t0 = Date.now(), failed = false;
    try {
      const r = await fetch('/assistant/chat', { method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ messages: history, path: location.pathname }) });
      if (!r.ok || !r.body) throw new Error(`HTTP ${r.status}`);
      const reader = r.body.getReader(), dec = new TextDecoder(); let buf = '';
      for (;;) {
        const { value, done } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let k;
        while ((k = buf.indexOf('\n\n')) >= 0) {
          const line = buf.slice(0, k).replace(/^data:\s*/, ''); buf = buf.slice(k + 2);
          let ev; try { ev = JSON.parse(line); } catch (e) { continue; }
          if (ev.t === 'model') panel.querySelector('#cg-model').textContent = ev.d === 'Claude' ? 'Claude · can read your studio' : `Free · ${ev.d}`;
          if (ev.t === 'action') { try { el.appendChild(actionCard(JSON.parse(ev.d))); } catch (e) {} }
          if (ev.t === 'think') { reasoning += ev.d; think.hidden = false; thinkBody.textContent = reasoning; }
          if (ev.t === 'text') { answer += ev.d; ans.innerHTML = md(answer) || ans.innerHTML; }
          if (ev.t === 'error') { failed = true; ans.innerHTML = `<p class="cg-err">${esc(ev.d)}</p>`; }
          msgs.scrollTop = msgs.scrollHeight;
        }
      }
    } catch (e) { failed = true; ans.innerHTML = '<p class="cg-err">Couldn’t reach the guide. Check your connection and try again.</p>'; }
    el.classList.remove('pending');
    if (reasoning) think.querySelector('summary').textContent = `Thought for ${Math.max(1, Math.round((Date.now() - t0) / 1000))}s`;
    if (!failed && answer.trim()) { history.push({ role: 'assistant', content: answer.trim() }); save(history); }
    else if (!failed) ans.innerHTML = '<p class="cg-err">No answer came back. Try rephrasing.</p>';
    if (failed) { history.pop(); save(history); }
    busy = false;
    const next = queue.shift();
    if (next) send(next.text, next.el);
  }
})();
