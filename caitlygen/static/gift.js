/* A birthday surprise the first time she opens CaitlyGen: a wrapped gift, unwrapped with a tap.
   Replay any time from the ? button (Birthday surprise) or /?gift=1. */
(() => {
  const cfg = window.CG_GIFT;
  if (!cfg || !cfg.to) return;
  const SEEN = 'cg-gift-seen';
  const params = new URLSearchParams(location.search);
  const seen = (() => { try { return !!localStorage.getItem(SEEN); } catch (e) { return true; } })();
  // decided now, before the intro's start-up code: the gift comes first, the intro waits for it
  window.cgGiftWillShow = location.pathname !== '/login' && (params.has('gift') || !seen);
  const done = new Promise(r => { window.cgGiftDone = r; });
  window.cgGiftDoneP = window.cgGiftWillShow ? done : Promise.resolve();

  const esc = t => String(t || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let root = null, audio = null, muted = false;

  // ---- a little music box: "Happy Birthday" (public domain melody), made in the browser, no files
  function play() {
    if (muted) return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      audio = audio || new AC();
      const ctx = audio, t0 = ctx.currentTime + 0.05;
      const out = ctx.createGain(); out.gain.value = 0.5; out.connect(ctx.destination);
      const echo = ctx.createDelay(); echo.delayTime.value = 0.18;
      const fb = ctx.createGain(); fb.gain.value = 0.25;
      out.connect(echo); echo.connect(fb); fb.connect(echo); echo.connect(ctx.destination);
      const N = { G4: 392, A4: 440, B4: 493.88, C5: 523.25, D5: 587.33, E5: 659.25, F5: 698.46, G5: 783.99 };
      const beat = 0.42;
      const tune = [['G4', .75], ['G4', .25], ['A4', 1], ['G4', 1], ['C5', 1], ['B4', 2],
                    ['G4', .75], ['G4', .25], ['A4', 1], ['G4', 1], ['D5', 1], ['C5', 2],
                    ['G4', .75], ['G4', .25], ['G5', 1], ['E5', 1], ['C5', 1], ['B4', 1], ['A4', 2],
                    ['F5', .75], ['F5', .25], ['E5', 1], ['C5', 1], ['D5', 1], ['C5', 3]];
      let t = t0;
      for (const [n, len] of tune) {
        for (const [mul, vol] of [[1, 0.32], [2, 0.08], [4, 0.025]]) {  // a bell-like music-box tone
          const o = ctx.createOscillator(), g = ctx.createGain();
          o.type = mul === 1 ? 'triangle' : 'sine'; o.frequency.value = N[n] * mul;
          g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(vol, t + 0.01);
          g.gain.exponentialRampToValueAtTime(0.0008, t + Math.max(0.5, len * beat * 1.6));
          o.connect(g); g.connect(out); o.start(t); o.stop(t + len * beat * 1.7 + 0.1);
        }
        t += len * beat;
      }
    } catch (e) { /* no sound is fine */ }
  }
  function stopMusic() { try { if (audio) audio.close(); } catch (e) {} audio = null; }

  // ---- confetti
  function confetti(canvas) {
    if (reduce) return;
    const ctx = canvas.getContext('2d'), dpr = Math.min(2, devicePixelRatio || 1);
    const W = canvas.width = innerWidth * dpr, H = canvas.height = innerHeight * dpr;
    const colours = ['#ffb38a', '#ff5a2e', '#ffd27a', '#ffffff', '#8fe3b0', '#f7a8c4'];
    const bits = Array.from({ length: 170 }, () => ({
      x: W / 2 + (Math.random() - 0.5) * 60 * dpr, y: H * 0.52,
      vx: (Math.random() - 0.5) * 16 * dpr, vy: (-Math.random() * 16 - 6) * dpr,
      s: (4 + Math.random() * 6) * dpr, r: Math.random() * 6, vr: (Math.random() - 0.5) * 0.3,
      c: colours[Math.floor(Math.random() * colours.length)], round: Math.random() < 0.3,
    }));
    const t0 = performance.now();
    (function frame(now) {
      const el = now - t0;
      ctx.clearRect(0, 0, W, H);
      for (const b of bits) {
        b.vy += 0.35 * dpr; b.vx *= 0.99; b.x += b.vx; b.y += b.vy; b.r += b.vr;
        ctx.save(); ctx.translate(b.x, b.y); ctx.rotate(b.r); ctx.fillStyle = b.c;
        ctx.globalAlpha = Math.max(0, 1 - el / 4200);
        if (b.round) { ctx.beginPath(); ctx.arc(0, 0, b.s / 2, 0, 7); ctx.fill(); }
        else ctx.fillRect(-b.s / 2, -b.s / 4, b.s, b.s / 2);
        ctx.restore();
      }
      if (el < 4300) requestAnimationFrame(frame); else ctx.clearRect(0, 0, W, H);
    })(t0);
  }

  function open() {
    if (root) return;
    root = document.createElement('div');
    root.id = 'cg-gift';
    root.setAttribute('role', 'dialog'); root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', `A birthday gift for ${cfg.to}`);
    const msgLines = String(cfg.message || '').split(/\n+/).filter(l => l.trim());
    root.innerHTML = `
      <canvas class="gf-confetti" aria-hidden="true"></canvas>
      <button type="button" class="gf-mute" aria-label="Sound off">♪</button>
      <div class="gf-stage">
        <p class="gf-for">A gift for</p>
        <h1 class="gf-name">${esc(cfg.to)}</h1>
        <button type="button" class="gf-box" aria-label="Open your gift">
          <span class="gf-glow" aria-hidden="true"></span>
          <span class="gf-umi" aria-hidden="true"><i class="arm l"></i><i class="arm r"></i><span class="b"><i class="e l"></i><i class="e r"></i><i class="k l"></i><i class="k r"></i><i class="m"></i></span></span>
          <span class="gf-base" aria-hidden="true"><i class="rib-v"></i></span>
          <span class="gf-lid" aria-hidden="true"><i class="rib-v"></i><i class="bow l"></i><i class="bow r"></i><i class="knot"></i></span>
          <span class="gf-tag" aria-hidden="true">For ${esc(cfg.to)}</span>
        </button>
        <p class="gf-hint">Tap to open</p>
        <div class="gf-card" hidden>
          <p class="gf-kicker">✦ Unwrapped ✦</p>
          <h2>Happy Birthday,<br><em>${esc(cfg.to)}!</em></h2>
          <p class="sr-only">${esc(msgLines.join(' '))}</p>
          <div class="gf-msg" aria-hidden="true">${msgLines.map(() => '<p></p>').join('')}</div>
          <div class="gf-after">
            ${cfg.from ? `<p class="gf-from">With love, <b>${esc(cfg.from)}</b></p>` : ''}
            <p class="gf-note">This is CaitlyGen: your own little studio for short video ads, with Umi to help. Let me show you around.</p>
            <button type="button" class="btn gf-go">Open my studio <span class="arrow">→</span></button>
          </div>
          <p class="gf-skip">Tap to show it all</p>
        </div>
      </div>`;
    document.body.appendChild(root);
    document.body.classList.add('gift-open');
    requestAnimationFrame(() => root.classList.add('in'));
    const box = root.querySelector('.gf-box'), card = root.querySelector('.gf-card');
    const mute = root.querySelector('.gf-mute');
    mute.onclick = () => { muted = !muted; mute.classList.toggle('off', muted); mute.setAttribute('aria-label', muted ? 'Sound on' : 'Sound off'); if (muted) stopMusic(); };
    let opened = false;
    box.onclick = () => {
      if (opened) return;
      opened = true;
      root.classList.add('opening');
      play();
      setTimeout(() => { root.classList.add('opened'); confetti(root.querySelector('.gf-confetti')); }, reduce ? 0 : 650);
      setTimeout(() => { card.hidden = false; requestAnimationFrame(() => card.classList.add('in'));
        setTimeout(() => typeOut(card, msgLines), reduce ? 0 : 900); }, reduce ? 50 : 1900);
    };
    root.querySelector('.gf-go').onclick = close;
  }

  // the message writes itself, line by line, with a soft caret; a tap shows it all at once
  async function typeOut(card, lines) {
    const ps = [...card.querySelectorAll('.gf-msg p')];
    let skip = reduce;
    const finish = () => {
      ps.forEach((p, i) => { p.textContent = lines[i]; p.classList.add('done'); });
      card.classList.add('typed');
      card.removeEventListener('click', onTap);
      setTimeout(() => {
        if (!root) return;
        root.querySelector('.gf-go').focus({ preventScroll: true });
        if (card.getBoundingClientRect().bottom > innerHeight) root.scrollTo({ top: 99999, behavior: reduce ? 'auto' : 'smooth' });
      }, reduce ? 0 : 700);
    };
    const onTap = e => { if (!e.target.closest('.gf-go')) skip = true; };
    card.addEventListener('click', onTap);
    card.classList.add('typing');
    const sleep = ms => new Promise(r => setTimeout(r, ms));
    for (let i = 0; i < ps.length && !skip; i++) {
      const p = ps[i], text = lines[i];
      p.classList.add('on');
      for (let n = 1; n <= text.length && !skip; n++) {
        p.textContent = text.slice(0, n);
        const ch = text[n - 1];
        const r = p.getBoundingClientRect();
        if (root && r.bottom > innerHeight - 24) root.scrollBy({ top: r.bottom - innerHeight + 48 });
        await sleep(/[.,!?…:;]/.test(ch) && text[n] !== '.' ? 240 : 20 + Math.random() * 16);
      }
      if (!root) return;
      p.classList.remove('on'); p.classList.add('done');
      if (!skip) await sleep(450);
    }
    if (root) { card.classList.remove('typing'); finish(); }
  }

  function close() {
    if (!root) return;
    try { localStorage.setItem(SEEN, String(Date.now())); } catch (e) {}
    const r = root; root = null;
    r.classList.add('out');
    document.body.classList.remove('gift-open');
    setTimeout(() => { r.remove(); stopMusic(); }, 600);
    if (params.has('gift')) { const u = new URL(location.href); u.searchParams.delete('gift'); history.replaceState(null, '', u.pathname + u.search + u.hash); }
    window.cgGiftWillShow = false;
    window.cgGiftDone && window.cgGiftDone();
  }

  window.CaitlyGift = { open };
  addEventListener('load', () => (window.cgReady || Promise.resolve()).then(() => {
    if (window.cgGiftWillShow) setTimeout(open, 200);
  }));
})();
