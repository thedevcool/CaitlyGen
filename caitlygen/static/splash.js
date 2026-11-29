/* Opening screen: Umi bounces while the studio checks that everything is running, then fades to the app. */
(() => {
  const root = document.documentElement;
  const splash = document.getElementById('cg-splash');
  const finish = () => { if (window.cgReadyDone) window.cgReadyDone(); };
  if (!splash || !root.classList.contains('cg-splash-on')) { if (splash) splash.remove(); return finish(); }
  splash.style.animation = 'none';  // the script is running: no need for the CSS failsafe

  const $ = id => document.getElementById(id);
  const line = $('sp-line'), list = $('sp-checks'), bar = $('sp-bar'), go = $('sp-go');
  const started = performance.now();
  const MIN_MS = 3200;   // a few full bounces: long enough to enjoy Umi, short enough not to be in the way
  const WAIT_MS = 7000;  // give up waiting for the server after this
  const wait = ms => new Promise(r => setTimeout(r, ms));

  const PLACEHOLDER = ['Studio', 'Video engine', 'Editing tools', 'Your library', 'Script writer', 'Voice & lips', 'Credit'];
  list.innerHTML = PLACEHOLDER.map(l => `<li class="wait"><span class="ic"></span><span>${l}</span></li>`).join('');

  const lines = ['Waking up the studio…', 'Warming up the video engine…', 'Opening your library…', 'Checking your credit…'];
  let li = 0;
  const cycle = setInterval(() => { li = (li + 1) % lines.length; line.textContent = lines[li]; }, 1100);
  let progress = 8;
  const creep = setInterval(() => { progress = Math.min(70, progress + 6); bar.style.width = progress + '%'; }, 250);

  const pageLoaded = new Promise(r => (document.readyState === 'complete' ? r() : addEventListener('load', r, { once: true })));
  const check = Promise.race([
    fetch('/api/ready', { cache: 'no-store', credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(r => (r.ok ? r.json() : Promise.reject(new Error('status ' + r.status)))),
    wait(WAIT_MS).then(() => Promise.reject(new Error('timeout'))),
  ]).catch(() => null);

  const reveal = async () => {
    clearInterval(cycle); clearInterval(creep);
    try { sessionStorage.setItem('cg-booted', '1'); } catch (e) {}
    if (/[?&]splash=1/.test(location.search)) {
      const u = new URL(location.href); u.searchParams.delete('splash'); history.replaceState(null, '', u.pathname + u.search + u.hash);
    }
    splash.classList.add('out');
    root.classList.add('cg-reveal');
    root.classList.remove('cg-splash-on');
    await wait(560);
    splash.remove();
    finish();
    setTimeout(() => root.classList.remove('cg-reveal'), 800);
  };

  (async () => {
    const res = await check;
    await pageLoaded;
    const elapsed = performance.now() - started;
    if (elapsed < 1400) await wait(1400 - elapsed);  // let Umi bounce a bit before ticking
    clearInterval(cycle);

    if (!res || !Array.isArray(res.checks)) {
      // Offline, or the server didn't answer in time: say so, and let the person carry on.
      splash.classList.add('trouble');
      line.textContent = navigator.onLine === false ? "You're offline. I'll show what I can." : "The studio is slow to answer. You can carry on.";
      list.querySelectorAll('li').forEach(el => { el.className = 'warn'; el.querySelector('.ic').textContent = '·'; });
      bar.style.width = '100%';
      go.hidden = false; go.focus({ preventScroll: true });
      go.onclick = reveal;
      return;
    }

    list.innerHTML = res.checks.map(c => `<li class="wait" title="${(c.note || '').replace(/"/g, '&quot;')}"><span class="ic"></span><span>${c.label}</span></li>`).join('');
    const items = [...list.children];
    for (let i = 0; i < res.checks.length; i++) {
      const c = res.checks[i], el = items[i];
      el.className = c.level;
      el.querySelector('.ic').textContent = c.level === 'ok' ? '✓' : c.level === 'warn' ? '–' : '!';
      bar.style.width = Math.round(70 + 30 * (i + 1) / res.checks.length) + '%';
      line.textContent = c.level === 'bad' ? `${c.label}: ${c.note}` : `${c.label} ${c.level === 'ok' ? 'ready' : '· ' + c.note}`;
      await wait(220);
    }

    bar.style.width = '100%';
    const bad = res.checks.filter(c => c.level === 'bad');
    if (bad.length) {
      splash.classList.add('trouble');
      line.textContent = bad.length === 1 ? `${bad[0].label} ${bad[0].note}.` : `${bad.length} things need attention on the server.`;
      go.hidden = false; go.focus({ preventScroll: true });
      go.onclick = reveal;
      return;
    }
    const warns = res.checks.filter(c => c.level === 'warn').length;
    splash.classList.add('done');
    line.textContent = warns ? `Ready! ${warns} thing${warns > 1 ? 's' : ''} still to set up.` : 'All set!';
    const elapsed2 = performance.now() - started;
    await wait(Math.max(warns ? 1300 : 1000, MIN_MS - elapsed2));
    reveal();
  })();
})();
