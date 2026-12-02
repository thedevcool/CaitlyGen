/* Umi Pop: a little match-3 to play while a video renders. Swap two neighbours to line up 3 or more.
   Lines of 4 clear their whole row or column; lines of 5 clear every tile of that kind. No ads, no lives, no timer. */
(() => {
  const N = 8, KINDS = ['coral', 'gold', 'mint', 'pink', 'sky', 'lilac'];
  const BEST = 'cg-pop-best';
  const store = { get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } },
                  set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} } };
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const wait = ms => new Promise(r => setTimeout(r, reduce ? Math.min(ms, 60) : ms));
  const CHEERS = ['', '', 'Nice!', 'Sweet!', 'Combo!', 'On fire!', 'Wow!', 'Unstoppable!'];

  let root, boardEl, grid, score, busy, sel, audio, muted = store.get('cg-pop-muted') === '1', onReady = null;

  // ---- sound: a soft pop that climbs with the combo
  function pop(level) {
    if (muted) return;
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      const t = audio.currentTime, o = audio.createOscillator(), g = audio.createGain();
      o.type = 'sine'; o.frequency.setValueAtTime(420 + level * 90, t); o.frequency.exponentialRampToValueAtTime(880 + level * 120, t + 0.09);
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.18, t + 0.01); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.18);
      o.connect(g); g.connect(audio.destination); o.start(t); o.stop(t + 0.2);
    } catch (e) {}
  }

  const rnd = () => Math.floor(Math.random() * KINDS.length);
  function place(cell, r, c) { cell.r = r; cell.c = c; cell.el.style.transform = `translate(${c * 100}%, ${r * 100}%)`; }
  function make(kind, r, c, fromRow) {
    const el = document.createElement('button');
    el.type = 'button'; el.className = `pp-t k-${KINDS[kind]}`; el.setAttribute('aria-label', KINDS[kind]);
    el.innerHTML = '<i></i>';
    const cell = { k: kind, el };
    boardEl.appendChild(el);
    if (fromRow !== undefined) { el.style.transition = 'none'; place(cell, fromRow, c); el.getBoundingClientRect(); el.style.transition = ''; }
    place(cell, r, c);
    return cell;
  }

  // ---- matching
  function findMatches() {
    const hit = new Set(), bonus = [];
    const scan = (get, horizontal) => {
      for (let a = 0; a < N; a++) {
        let run = 1;
        for (let b = 1; b <= N; b++) {
          const same = b < N && get(a, b) && get(a, b - 1) && get(a, b).k === get(a, b - 1).k;
          if (same) { run++; continue; }
          if (run >= 3) {
            const cells = []; for (let x = b - run; x < b; x++) cells.push(get(a, x));
            cells.forEach(cell => hit.add(cell));
            if (run >= 4) bonus.push({ run, horizontal, cells, k: cells[0].k });
          }
          run = 1;
        }
      }
    };
    scan((r, c) => grid[r][c], true);
    scan((c, r) => grid[r][c], false);
    // bonuses: 4 in a line clears its row/column, 5 clears every tile of that kind
    for (const b of bonus) {
      if (b.run >= 5) grid.flat().forEach(cell => cell && cell.k === b.k && hit.add(cell));
      else { const { r, c } = b.cells[0]; for (let i = 0; i < N; i++) hit.add(b.horizontal ? grid[r][i] : grid[i][c]); }
    }
    hit.delete(undefined); hit.delete(null);
    return { hit, bonus: bonus.length };
  }

  function hasMove() {
    const swap = (a, b) => { const t = grid[a.r][a.c]; grid[a.r][a.c] = grid[b.r][b.c]; grid[b.r][b.c] = t; };
    for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) {
      for (const [dr, dc] of [[0, 1], [1, 0]]) {
        const r2 = r + dr, c2 = c + dc; if (r2 >= N || c2 >= N) continue;
        swap({ r, c }, { r: r2, c: c2 });
        const ok = findMatches().hit.size > 0;
        swap({ r, c }, { r: r2, c: c2 });
        if (ok) return true;
      }
    }
    return false;
  }

  function fresh() {
    boardEl.innerHTML = ''; grid = [];
    for (let r = 0; r < N; r++) {
      grid.push([]);
      for (let c = 0; c < N; c++) {
        let k; do { k = rnd(); } while ((c >= 2 && grid[r][c - 1].k === k && grid[r][c - 2].k === k) || (r >= 2 && grid[r - 1][c].k === k && grid[r - 2][c].k === k));
        grid[r].push(make(k, r, c, r - N));
      }
    }
    if (!hasMove()) fresh();
  }

  function say(text, big) {
    const s = root.querySelector('.pp-say');
    s.textContent = text; s.classList.remove('go', 'big'); s.getBoundingClientRect(); s.classList.add('go'); if (big) s.classList.add('big');
    const u = root.querySelector('.pp-umi'); u.classList.remove('cheer'); u.getBoundingClientRect(); u.classList.add('cheer');
  }
  function setScore(n) {
    score = n; root.querySelector('.pp-score b').textContent = score.toLocaleString();
    const best = +(store.get(BEST) || 0);
    if (score > best) { store.set(BEST, String(score)); root.querySelector('.pp-best b').textContent = score.toLocaleString(); }
  }

  async function resolve() {
    let combo = 0;
    for (;;) {
      const { hit, bonus } = findMatches();
      if (!hit.size) break;
      combo++;
      pop(combo);
      if (combo >= 2 || bonus) say(bonus ? (hit.size >= 12 ? 'Mega pop!' : 'Big pop!') : CHEERS[Math.min(combo, CHEERS.length - 1)], bonus > 0);
      hit.forEach(cell => cell.el.classList.add('pop'));
      setScore(score + hit.size * 10 * combo);
      await wait(230);
      hit.forEach(cell => { cell.el.remove(); grid[cell.r][cell.c] = null; });
      // gravity, then refill from above
      for (let c = 0; c < N; c++) {
        let write = N - 1;
        for (let r = N - 1; r >= 0; r--) if (grid[r][c]) { const cell = grid[r][c]; grid[r][c] = null; grid[write][c] = cell; place(cell, write, c); write--; }
        for (let r = write, k = 1; r >= 0; r--, k++) grid[r][c] = make(rnd(), r, c, -k);
      }
      await wait(300);
    }
    if (!hasMove()) { say('Shuffling…'); await wait(500); fresh(); await wait(400); }
  }

  async function trySwap(a, b) {
    if (busy || !a || !b || Math.abs(a.r - b.r) + Math.abs(a.c - b.c) !== 1) return;
    busy = true; select(null);
    const swap = () => { const ar = a.r, ac = a.c; grid[b.r][b.c] = a; grid[ar][ac] = b; place(a, b.r, b.c); place(b, ar, ac); };
    swap(); await wait(190);
    if (findMatches().hit.size) await resolve();
    else { a.el.classList.add('no'); b.el.classList.add('no'); swap(); await wait(220); a.el.classList.remove('no'); b.el.classList.remove('no'); }
    busy = false;
  }
  function select(cell) {
    if (sel) sel.el.classList.remove('sel');
    sel = cell; if (sel) sel.el.classList.add('sel');
  }
  const cellOf = el => { for (const row of grid) for (const cell of row) if (cell && cell.el === el) return cell; return null; };

  // tap one then a neighbour, or swipe from a tile
  function wire() {
    let start = null;
    boardEl.addEventListener('pointerdown', e => {
      const t = e.target.closest('.pp-t'); if (!t || busy) return;
      start = { cell: cellOf(t), x: e.clientX, y: e.clientY, moved: false };
    });
    boardEl.addEventListener('pointermove', e => {
      if (!start || start.moved) return;
      const dx = e.clientX - start.x, dy = e.clientY - start.y, min = boardEl.clientWidth / N / 3;
      if (Math.max(Math.abs(dx), Math.abs(dy)) < min) return;
      start.moved = true;
      const { r, c } = start.cell, [dr, dc] = Math.abs(dx) > Math.abs(dy) ? [0, Math.sign(dx)] : [Math.sign(dy), 0];
      if (grid[r + dr] && grid[r + dr][c + dc]) trySwap(start.cell, grid[r + dr][c + dc]);
    });
    addEventListener('pointerup', () => {
      if (start && !start.moved && start.cell) {
        if (sel && sel !== start.cell && Math.abs(sel.r - start.cell.r) + Math.abs(sel.c - start.cell.c) === 1) trySwap(sel, start.cell);
        else select(sel === start.cell ? null : start.cell);
      }
      start = null;
    });
  }

  function open() {
    if (root) return;
    root = document.createElement('div');
    root.id = 'cg-pop'; root.setAttribute('role', 'dialog'); root.setAttribute('aria-modal', 'true'); root.setAttribute('aria-label', 'Umi Pop');
    root.innerHTML = `
      <header class="pp-top">
        <button type="button" class="pp-x" aria-label="Back to my video">✕</button>
        <div class="pp-title"><b>Umi Pop</b><small class="pp-status">${statusText}</small></div>
        <button type="button" class="pp-mute${muted ? ' off' : ''}" aria-label="Sound">♪</button>
      </header>
      <div class="pp-scores"><span class="pp-score">Score <b>0</b></span><span class="pp-best">Best <b>${(+(store.get(BEST) || 0)).toLocaleString()}</b></span></div>
      <div class="pp-umi-row"><div class="pp-umi" aria-hidden="true"><i class="arm l"></i><i class="arm r"></i><span class="b"><i class="e l"></i><i class="e r"></i><i class="k l"></i><i class="k r"></i><i class="m"></i></span></div>
        <p class="pp-say" aria-live="polite"></p></div>
      <div class="pp-board"></div>
      <p class="pp-help">Swap two neighbours to line up 3 of a kind. 4 in a line clears the row, 5 clears every tile like it.</p>
      <div class="pp-ready" hidden><span>✦ Your video is ready</span><button type="button" class="btn sm">Watch it <span class="arrow">→</span></button></div>`;
    document.body.appendChild(root); document.body.classList.add('pop-open');
    boardEl = root.querySelector('.pp-board');
    root.querySelector('.pp-x').onclick = close;
    root.querySelector('.pp-mute').onclick = e => { muted = !muted; store.set('cg-pop-muted', muted ? '1' : '0'); e.currentTarget.classList.toggle('off', muted); };
    root.querySelector('.pp-ready button').onclick = () => { close(); onReady && onReady(); };
    score = 0; busy = false; sel = null;
    fresh(); wire();
    requestAnimationFrame(() => root.classList.add('in'));
    setTimeout(() => root && say('Let’s play!'), 500);
    if (readyNow) ready();
  }
  function close() {
    if (!root) return;
    const r = root; root = null; r.classList.remove('in');
    document.body.classList.remove('pop-open');
    setTimeout(() => r.remove(), 300);
    if (readyNow && onReady) onReady();
  }

  // the job page tells the game how the render is going
  let statusText = 'Your video is on its way', readyNow = false;
  function status(text) { statusText = text; if (root) root.querySelector('.pp-status').textContent = text; }
  function ready(cb) {
    if (cb) onReady = cb;
    if (readyNow && root && !root.querySelector('.pp-ready').hidden) return;
    readyNow = true;
    if (!root) return;
    status('Your video is ready');
    root.querySelector('.pp-ready').hidden = false;
    say('Your video’s ready!', true);
  }

  window.CaitlyGame = { open, close, status, ready, isOpen: () => !!root };
  // /?pop=1 (from What's new): just play
  if (new URLSearchParams(location.search).has('pop')) addEventListener('load', () => (window.cgReady || Promise.resolve()).then(() => {
    const u = new URL(location.href); u.searchParams.delete('pop'); history.replaceState(null, '', u.pathname + u.search + u.hash);
    setTimeout(open, 300);
  }));
})();
