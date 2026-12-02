/* CaitlyGen feature intro: a few slides you swipe through the first time you open the app.
   Replay any time from the ? button (Watch the intro) or /?intro=1. */
(() => {
  const SEEN = 'cg-intro-seen';
  const params = new URLSearchParams(location.search);
  const seen = (() => { try { return !!localStorage.getItem(SEEN); } catch (e) { return true; } })();
  const onLogin = location.pathname === '/login';
  // Decided now, before the tour's own start-up code runs: the intro goes first, the tour waits.
  window.cgIntroWillShow = !onLogin && (params.has('intro') || (!seen && !params.has('tour') && !params.has('install')));

  const umi = (mood = '') => `<div class="ix-umi ${mood}" aria-hidden="true"><i class="arm l"></i><i class="arm r"></i><div class="b">
    <i class="e l"></i><i class="e r"></i><i class="k l"></i><i class="k r"></i><i class="m"></i></div></div>`;

  const SLIDES = [
    { kicker: 'Welcome', title: 'Hi, I’m <em>Umi!</em>', text: 'Welcome to CaitlyGen, your own little studio for short video ads. Swipe and I’ll show you what you can do.',
      art: `<div class="ix-art a-hello">${umi('wave')}<span class="spark s1">✦</span><span class="spark s2">✦</span><span class="spark s3">✦</span></div>` },
    { kicker: 'Studio', title: 'Say it <em>roughly.</em>', text: 'Add a clip of yourself (or a photo), drop in your product photos, and type or say the idea however it comes out.',
      art: `<div class="ix-art a-studio"><div class="ix-tile you"><i class="play"></i><b>You · 15s</b></div>
        <div class="ix-tile p p1"></div><div class="ix-tile p p2"></div>
        <div class="pill rec"><i class="dot"></i><span class="wv"><i></i><i></i><i></i><i></i><i></i><i></i><i></i></span>0:09</div></div>` },
    { kicker: 'Script', title: 'It writes. <em>You shape.</em>', text: 'You get a script to edit line by line. Pick the shot for each line, drag scenes around, add transitions, stickers and sounds.',
      art: `<div class="ix-art a-script"><div class="tl"><b></b><b class="pp"></b><b></b><b class="pp q"></b></div>
        <div class="card lines"><p><span>01</span>Dry skin? Don’t scroll yet.</p><p><span>02</span>I found the softest fix…</p><p><span>03</span>Meet GLOW.</p></div>
        <div class="chips"><span>⇢ Slide</span><span>★ Sticker</span><span>♪ Whoosh</span></div></div>` },
    { kicker: 'Edit & Director', title: 'Edit like a pro. <em>Or just ask.</em>', text: 'Captions, looks, pace, music, green screen. Or tell the Director what you want in plain words and it edits for you.',
      art: `<div class="ix-art a-director"><div class="bub me">Punchier hook, 20 seconds</div><div class="bub dots">•••</div>
        <div class="bub dir">Done ✦ New hook, karaoke captions.</div><div class="chips"><span>Aa Karaoke</span><span>◐ Warm</span><span>▣ Green screen</span></div></div>` },
    { kicker: 'Render', title: 'Render. <em>Go rest.</em>', text: 'Tap render and close the app. Voice, lip-sync and editing happen on the server, and you get an email when it’s ready.',
      art: `<div class="ix-art a-render"><div class="ix-steps"><i></i><i></i><i></i><i></i><i></i></div>
        <div class="lbl"><span>Script</span><span>Voice</span><span>Lips</span><span>Edit</span><span>Ready</span></div>
        <div class="notif"><span class="ic"></span><div><b>CaitlyGen · now</b><span>Your video is ready ✉</span></div></div></div>` },
    { kicker: 'Library', title: 'Every take, <em>kept.</em>', text: 'Every render is saved as a version, and every scene as its own clip. Download one, or everything as a ZIP.',
      art: `<div class="ix-art a-library"><div class="v"><b>v2</b><span>latest</span></div><div class="v old"><b>v1</b></div>
        <div class="grid"><i></i><i class="p"></i><i></i><i class="p q"></i></div><div class="pill zip">⇩ Video + scenes .zip</div></div>` },
    { kicker: 'Images & research', title: 'Shots you <em>never filmed.</em>', text: 'Make a presenter, put your product in a new scene, or let CaitlyGen research your product online for better scripts.',
      art: `<div class="ix-art a-images"><div class="ph a"></div><div class="ph b"></div><span class="spark s1">✦</span><span class="spark s2">✦</span>
        <div class="pill ok">✓ Researched online</div></div>` },
    { kicker: 'Free library', title: 'Millions of shots, <em>free.</em>', text: 'Search free photos and videos from Pexels, Pixabay and Openverse. Use them as your product, as cutaways between your lines, or as the background behind you.',
      art: `<div class="ix-art a-free"><div class="fr f1"></div><div class="fr f2"><i class="play"></i></div><div class="fr f3"></div><div class="pill ok">✓ Free to use</div></div>` },
    { kicker: 'Learning', title: 'Smarter. <em>Cheaper.</em>', text: 'I learn your style from every edit and rating. My little apprentice takes over jobs as it proves itself, so each video costs less.',
      art: `<div class="ix-art a-learn"><div class="ix-stage"><span>Watching</span><span>Trial</span><span>Trusted</span></div>
        <div class="saved"><small>saved so far</small><b>$1.45</b></div><div class="down">↓ cheaper every video</div></div>` },
    { kicker: 'Credit', title: 'Prepaid. <em>No surprises.</em>', text: 'fal.ai and Anthropic each have their own pot. Nothing runs past your balance, and I email you at 50%, 25% and 10%.',
      art: `<div class="ix-art a-credit"><div class="ix-ring r1"><svg viewBox="0 0 80 80"><circle cx="40" cy="40" r="34"/><circle class="f" cx="40" cy="40" r="34"/></svg><b>fal.ai</b></div>
        <div class="ix-ring r2"><svg viewBox="0 0 80 80"><circle cx="40" cy="40" r="34"/><circle class="f" cx="40" cy="40" r="34"/></svg><b>Anthropic</b></div>
        <div class="pill mail">✉ 25% left</div></div>` },
    { kicker: 'Anywhere', title: 'Your pocket <em>studio.</em>', text: 'Put me on your Home Screen to open me like an app. Stuck? Tap the chat bubble and ask me anything.',
      art: `<div class="ix-art a-app"><div class="home"><i></i><i></i><i></i><i class="me"></i><i></i><i></i></div>
        <div class="bub me">How do I add music?</div><div class="bub um">Edit → Music, pick a mood ♪</div></div>`,
      last: true },
  ];

  let root = null, track = null, idx = 0, lastFocus = null;

  function build() {
    root = document.createElement('div');
    root.id = 'cg-intro';
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', 'Welcome to CaitlyGen');
    root.innerHTML = `<div class="ix-shell">
      <div class="ix-top"><span class="ix-count" aria-live="polite"></span><button type="button" class="ix-skip">Skip</button></div>
      <div class="ix-track" tabindex="0">${SLIDES.map((s, i) => `<section class="ix-slide" data-i="${i}" aria-roledescription="slide" aria-label="${i + 1} of ${SLIDES.length}">
        ${s.art}<div class="ix-copy"><p class="ix-kicker">${s.kicker}</p><h2>${s.title}</h2><p class="ix-text">${s.text}</p>
        ${s.last ? `<div class="ix-cta"><button type="button" class="btn ix-go">Start creating <span class="arrow">→</span></button>
          <button type="button" class="btn ghost ix-tour">Show me around</button>
          <button type="button" class="ix-install link">Put CaitlyGen on my Home Screen</button></div>` : ''}</div></section>`).join('')}</div>
      <div class="ix-foot"><button type="button" class="icon-btn ix-prev" aria-label="Back">←</button>
        <div class="ix-dots" role="tablist">${SLIDES.map((_, i) => `<button type="button" role="tab" aria-label="Slide ${i + 1}" data-i="${i}"></button>`).join('')}</div>
        <button type="button" class="btn ix-next">Next <span class="arrow">→</span></button></div></div>`;
    document.body.appendChild(root);
    track = root.querySelector('.ix-track');

    // swipe = native scroll-snap; the active slide follows the scroll position
    let raf = 0;
    track.addEventListener('scroll', () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => set(Math.round(track.scrollLeft / track.clientWidth), false)); }, { passive: true });
    root.querySelector('.ix-next').onclick = () => (idx < SLIDES.length - 1 ? go(idx + 1) : close('done'));
    root.querySelector('.ix-prev').onclick = () => go(idx - 1);
    root.querySelector('.ix-skip').onclick = () => close('skip');
    root.querySelectorAll('.ix-dots button').forEach(b => { b.onclick = () => go(+b.dataset.i); });
    root.querySelector('.ix-go').onclick = () => close('done');
    root.querySelector('.ix-tour').onclick = () => { close('tour'); setTimeout(() => window.CaitlyTour && window.CaitlyTour.startMain(), 380); };
    const inst = root.querySelector('.ix-install');
    if (!window.CaitlyInstall || window.CaitlyInstall.installed()) inst.hidden = true;
    else inst.onclick = () => { close('done'); setTimeout(() => window.CaitlyInstall.open(), 380); };
    root.addEventListener('keydown', e => {
      if (e.key === 'ArrowRight') { e.preventDefault(); go(idx + 1); }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); go(idx - 1); }
      else if (e.key === 'Escape') close('skip');
      else if (e.key === 'Tab') {  // keep focus inside the intro
        const f = [...root.querySelectorAll('button:not([hidden])')].filter(b => b.offsetParent !== null);
        if (!f.length) return;
        if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
        else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
      }
    });
  }

  function set(i, scroll = true) {
    i = Math.max(0, Math.min(SLIDES.length - 1, i));
    if (scroll) track.scrollTo({ left: i * track.clientWidth, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    if (i === idx && root.querySelector('.ix-slide.on')) return;
    idx = i;
    root.querySelectorAll('.ix-slide').forEach((s, k) => s.classList.toggle('on', k === i));
    root.querySelectorAll('.ix-dots button').forEach((b, k) => { b.classList.toggle('on', k === i); b.setAttribute('aria-selected', k === i ? 'true' : 'false'); });
    root.querySelector('.ix-count').textContent = `${i + 1} / ${SLIDES.length}`;
    root.querySelector('.ix-prev').style.visibility = i === 0 ? 'hidden' : 'visible';
    const next = root.querySelector('.ix-next');
    next.innerHTML = i === SLIDES.length - 1 ? 'Done <span class="arrow">✓</span>' : 'Next <span class="arrow">→</span>';
    root.classList.toggle('at-end', i === SLIDES.length - 1);
  }
  const go = i => set(i, true);

  function open(at = 0) {
    if (root) return;
    lastFocus = document.activeElement;
    build();
    document.body.classList.add('intro-open');
    idx = -1;
    requestAnimationFrame(() => { root.classList.add('in'); track.scrollLeft = at * track.clientWidth; set(at, false); root.querySelector('.ix-next').focus({ preventScroll: true }); });
  }

  function close(how) {
    if (!root) return;
    try { localStorage.setItem(SEEN, String(Date.now())); } catch (e) {}
    // Finishing or skipping the intro counts as having been welcomed: the guided tour then only runs when asked for.
    if (how !== 'tour') { try { localStorage.setItem('cg-tour-seen-main', JSON.stringify('intro')); } catch (e) {} }
    // the intro already covers everything: today's "what's new" isn't new to a newcomer
    try { if (window.CG_NEWS_ID) localStorage.setItem('cg-news-seen', JSON.stringify(window.CG_NEWS_ID)); } catch (e) {}
    const r = root; root = null; track = null;
    r.classList.remove('in'); r.classList.add('out');
    document.body.classList.remove('intro-open');
    window.cgIntroWillShow = false;
    setTimeout(() => r.remove(), 360);
    if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
    if (params.has('intro')) { const u = new URL(location.href); u.searchParams.delete('intro'); history.replaceState(null, '', u.pathname + u.search + u.hash); }
  }

  // The ? button: choose between the intro and the step-by-step tour.
  function menu(anchor) {
    const old = document.getElementById('cg-help-menu');
    if (old) { old.remove(); return; }
    const m = document.createElement('div');
    m.id = 'cg-help-menu';
    m.setAttribute('role', 'menu');
    m.innerHTML = `<button type="button" role="menuitem" data-a="intro"><b>✦ Watch the intro</b><small>What CaitlyGen can do, in a few swipes</small></button>
      <button type="button" role="menuitem" data-a="tour"><b>? Tour with Umi</b><small>Step by step, on this page</small></button>`
      + `<button type="button" role="menuitem" data-a="news"><b>✦ What’s new</b><small>The latest things Umi learned to do</small></button>`
      + (window.CaitlyGift ? `<button type="button" role="menuitem" data-a="gift"><b>🎁 Birthday surprise</b><small>Open your gift again</small></button>` : '');
    document.body.appendChild(m);
    const r = anchor.getBoundingClientRect();
    m.style.top = `${r.bottom + 8}px`;
    m.style.right = `${Math.max(12, innerWidth - r.right)}px`;
    requestAnimationFrame(() => m.classList.add('in'));
    const bye = () => { m.remove(); removeEventListener('pointerdown', away, true); };
    const away = e => { if (!m.contains(e.target) && e.target !== anchor) bye(); };
    addEventListener('pointerdown', away, true);
    m.addEventListener('keydown', e => { if (e.key === 'Escape') { bye(); anchor.focus(); } });
    m.querySelector('[data-a=intro]').onclick = () => { bye(); open(0); };
    const g = m.querySelector('[data-a=gift]'); if (g) g.onclick = () => { bye(); window.CaitlyGift.open(); };
    m.querySelector('[data-a=news]').onclick = () => { bye(); window.CaitlyTour && window.CaitlyTour.news(); };
    m.querySelector('[data-a=tour]').onclick = () => { bye(); window.CaitlyTour && window.CaitlyTour.start(); };
    m.querySelector('button').focus({ preventScroll: true });
  }

  window.CaitlyIntro = { open, close, menu, willShow: () => !!window.cgIntroWillShow };

  addEventListener('load', () => (window.cgReady || Promise.resolve()).then(() => window.cgGiftDoneP).then(() => {
    if (window.cgIntroWillShow) setTimeout(() => open(0), 450);
  }));
})();
