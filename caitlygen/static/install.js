/* Umi's "put me on your Home Screen" guide.
   Works out the device and browser by itself and shows the right steps:
   iPhone/iPad (Safari, or Chrome/Edge/Firefox on iOS), Android (one-tap Install when the browser allows it,
   otherwise Chrome / Samsung Internet / Firefox steps), and desktop. Hidden once CaitlyGen runs as an app. */
(() => {
  const ua = navigator.userAgent || '';
  const store = {
    get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} },
  };

  function platform() {
    const iPadOS = /Macintosh/.test(ua) && navigator.maxTouchPoints > 1;
    const ios = /iPhone|iPad|iPod/.test(ua) || iPadOS;
    const android = /Android/.test(ua);
    let browser = 'other';
    if (ios) browser = /CriOS/.test(ua) ? 'chrome' : /FxiOS/.test(ua) ? 'firefox' : /EdgiOS/.test(ua) ? 'edge' : /Safari/.test(ua) ? 'safari' : 'other';
    else if (/SamsungBrowser/.test(ua)) browser = 'samsung';
    else if (/Firefox/.test(ua)) browser = 'firefox';
    else if (/Edg\//.test(ua)) browser = 'edge';
    else if (/OPR\//.test(ua)) browser = 'opera';
    else if (/Chrome/.test(ua)) browser = 'chrome';
    else if (/Safari/.test(ua)) browser = 'safari';
    return { os: ios ? (iPadOS || /iPad/.test(ua) ? 'ipad' : 'iphone') : android ? 'android' : 'desktop', browser };
  }
  const installed = () => matchMedia('(display-mode: standalone)').matches || matchMedia('(display-mode: minimal-ui)').matches
    || navigator.standalone === true;

  let deferred = null;  // Android/desktop Chrome's own install prompt, when offered
  addEventListener('beforeinstallprompt', e => { e.preventDefault(); deferred = e; refresh(); });
  addEventListener('appinstalled', () => { deferred = null; close(); toast('Yay! You’ll find me on your Home Screen now.'); store.set('cg-installed', '1'); refresh(); });

  // ---------- little illustrations
  const SHARE = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 15V3m0 0L7.5 7.5M12 3l4.5 4.5"/><path d="M8 10H6a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7a2 2 0 0 0-2-2h-2"/></svg>';
  const PLUS = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="5"/><path d="M12 8v8M8 12h8"/></svg>';
  const DOTS = '<b style="font-size:22px;line-height:1;letter-spacing:-2px">⋮</b>';
  const art = {
    safariBar: `<div class="ig-art"><div class="ig-bar"><span class="ig-url">caitlygen…</span><span class="ig-btn ig-ping">${SHARE}</span><span class="ig-btn">⋯</span></div></div>`,
    shareSheet: `<div class="ig-art"><div class="ig-sheet"><div class="ig-row">Copy</div><div class="ig-row">Add to Favourites</div>
                 <div class="ig-row ig-hi">Add to Home Screen <span>${PLUS}</span></div><div class="ig-row">Find on Page</div></div></div>`,
    addBtn: `<div class="ig-art"><div class="ig-confirm"><span>Cancel</span><b>Add to Home Screen</b><span class="ig-ping ig-strong">Add</span>
             <div class="ig-app"><i class="ig-icon"></i><span>CaitlyGen</span></div></div></div>`,
    home: `<div class="ig-art"><div class="ig-home">${'<i></i>'.repeat(7)}<i class="ig-icon ig-pop"></i></div></div>`,
    chromeMenu: `<div class="ig-art"><div class="ig-bar"><span class="ig-url">caitlygen…</span><span class="ig-btn ig-ping">${DOTS}</span></div>
                 <div class="ig-menu"><div class="ig-row">New tab</div><div class="ig-row">Bookmarks</div><div class="ig-row ig-hi">Add to Home screen</div><div class="ig-row">Settings</div></div></div>`,
    samsungMenu: `<div class="ig-art"><div class="ig-bar ig-bottom"><span class="ig-btn">‹</span><span class="ig-btn">›</span><span class="ig-btn ig-ping">≡</span></div>
                 <div class="ig-menu"><div class="ig-row ig-hi">Add page to → Home screen</div><div class="ig-row">Bookmarks</div></div></div>`,
  };

  function steps(p) {
    const name = { safari: 'Safari', chrome: 'Chrome', firefox: 'Firefox', edge: 'Edge', samsung: 'Samsung Internet', opera: 'Opera' }[p.browser] || 'your browser';
    if (p.os === 'iphone' || p.os === 'ipad') {
      const where = p.browser === 'safari'
        ? (p.os === 'ipad' ? 'at the top right' : 'in the bar at the bottom (if you don’t see it, tap ⋯ first)')
        : 'in the address bar or menu';
      return {
        title: `Put me on your ${p.os === 'ipad' ? 'iPad' : 'iPhone'} Home Screen`,
        lead: `Three taps in ${name}, and I open like an app: full screen, no browser bars.`,
        list: [
          { art: art.safariBar, text: `Tap <b>Share</b> ${SHARE} ${where}.` },
          { art: art.shareSheet, text: 'Scroll down and tap <b>Add to Home Screen</b>.' },
          { art: art.addBtn, text: 'Tap <b>Add</b>. That’s it!' },
          { art: art.home, text: 'Open me from your Home Screen from now on.' },
        ],
        note: p.browser === 'safari' ? '' : 'Don’t see “Add to Home Screen”? Open this page in Safari and try there.',
      };
    }
    if (p.os === 'android') {
      if (deferred) return { title: 'Install me on your phone', lead: 'One tap and I live on your Home Screen like any other app.', button: true, list: [{ art: art.home, text: 'I’ll appear on your Home Screen and in your app list.' }] };
      if (p.browser === 'samsung') return { title: 'Put me on your Home Screen', lead: 'In Samsung Internet:', list: [
        { art: art.samsungMenu, text: 'Tap the menu <b>≡</b> at the bottom, then <b>Add page to</b> → <b>Home screen</b>.' },
        { art: art.home, text: 'Tap <b>Add</b>, and open me from your Home Screen.' }] };
      if (p.browser === 'firefox') return { title: 'Put me on your Home Screen', lead: 'In Firefox:', list: [
        { art: art.chromeMenu, text: 'Tap <b>⋮</b>, then <b>Install</b> (or <b>Add to Home screen</b>).' },
        { art: art.home, text: 'Confirm, and open me from your Home Screen.' }] };
      return { title: 'Put me on your Home Screen', lead: `In ${name}:`, list: [
        { art: art.chromeMenu, text: `Tap <b>⋮</b> at the top right, then <b>Add to Home screen</b> or <b>Install app</b>.` },
        { art: art.home, text: 'Tap <b>Install</b>, and open me from your Home Screen.' }] };
    }
    if (deferred) return { title: 'Install CaitlyGen on this computer', lead: 'I’ll get my own window and a spot in your apps.', button: true, list: [] };
    if (p.browser === 'safari') return { title: 'Add CaitlyGen to your Dock', lead: 'In Safari on a Mac:', list: [{ art: '', text: 'Choose <b>File</b> → <b>Add to Dock</b>.' }] };
    return { title: 'Install CaitlyGen', lead: 'Look for the install icon at the right end of the address bar, or open the browser menu and choose <b>Install</b>. On your phone it’s even nicer: open this page there and tap <b>Install</b> in the top bar.', list: [] };
  }

  // ---------- the sheet
  let sheet = null;
  function open() {
    close();
    const p = platform();
    if (installed()) return toast('You’re already using me as an app!');
    const s = steps(p);
    sheet = document.createElement('div');
    sheet.id = 'cg-install-sheet';
    sheet.innerHTML = `<div class="ig-dim"></div><section class="ig-card" role="dialog" aria-modal="true" aria-label="${s.title}">
      <div class="umi-row"><div class="umi wave" aria-hidden="true"><div class="umi-body"><i class="eye l"></i><i class="eye r"></i><i class="blush l"></i><i class="blush r"></i><i class="mouth"></i></div><i class="arm"></i></div><span class="umi-name">Umi</span>
        <button type="button" class="icon-btn ig-x" aria-label="Close">✕</button></div>
      <h3>${s.title}</h3><p class="ig-lead">${s.lead}</p>
      ${s.button ? '<button type="button" class="btn ig-go">Install CaitlyGen <span class="arrow">→</span></button>' : ''}
      <ol class="ig-steps">${s.list.map((st, i) => `<li style="animation-delay:${0.12 + i * 0.12}s">${st.art}<p><span class="ig-n">${i + 1}</span><span class="ig-t">${st.text}</span></p></li>`).join('')}</ol>
      ${s.note ? `<p class="ig-note">${s.note}</p>` : ''}
      <button type="button" class="ig-later">Maybe later</button>
    </section>`;
    document.body.appendChild(sheet);
    requestAnimationFrame(() => sheet.classList.add('in'));
    const go = sheet.querySelector('.ig-go');
    if (go) go.onclick = async () => {
      if (!deferred) return;
      deferred.prompt();
      const choice = await deferred.userChoice.catch(() => ({}));
      deferred = null;
      if (choice && choice.outcome === 'accepted') { close(); toast('Installing… find me on your Home Screen in a moment!'); }
      refresh();
    };
    sheet.querySelector('.ig-x').onclick = close;
    sheet.querySelector('.ig-dim').onclick = close;
    sheet.querySelector('.ig-later').onclick = () => { store.set('cg-install-later', String(Date.now())); close(); };
    store.set('cg-install-seen', String(Date.now()));
  }
  function close() {
    if (!sheet) return;
    const s = sheet; sheet = null; s.classList.remove('in'); setTimeout(() => s.remove(), 260);
  }
  document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });

  function toast(msg) {
    const t = document.createElement('div');
    t.className = 'ig-toast';
    t.innerHTML = `<div class="umi cheer" aria-hidden="true"><div class="umi-body"><i class="eye l"></i><i class="eye r"></i><i class="blush l"></i><i class="blush r"></i><i class="mouth"></i></div></div><span>${msg}</span>`;
    document.body.appendChild(t);
    requestAnimationFrame(() => t.classList.add('in'));
    setTimeout(() => { t.classList.remove('in'); setTimeout(() => t.remove(), 300); }, 4200);
  }

  // A gentle nudge from Umi on a phone: second visit onwards, not more than every two weeks.
  function nudge() {
    const p = platform();
    if (document.body.classList.contains('intro-open')) return setTimeout(nudge, 4000);  // after the intro
    if (installed() || p.os === 'desktop' || document.body.classList.contains('touring') || location.pathname === '/login') return;
    const visits = +(store.get('cg-visits') || 0);
    const later = +(store.get('cg-install-later') || 0), seen = +(store.get('cg-install-seen') || 0);
    if (visits < 2 || Date.now() - Math.max(later, seen) < 14 * 864e5) return;
    const n = document.createElement('div');
    n.className = 'ig-toast ig-nudge';
    n.innerHTML = `<div class="umi wave" aria-hidden="true"><div class="umi-body"><i class="eye l"></i><i class="eye r"></i><i class="blush l"></i><i class="blush r"></i><i class="mouth"></i></div><i class="arm"></i></div>
      <span>Want me on your Home Screen? I open like an app.</span><button type="button" class="btn sm">Show me</button><button type="button" class="icon-btn" aria-label="Not now">✕</button>`;
    document.body.appendChild(n);
    document.body.classList.add('nudging');
    requestAnimationFrame(() => n.classList.add('in'));
    const bye = () => { document.body.classList.remove('nudging'); n.classList.remove('in'); setTimeout(() => n.remove(), 300); };
    n.querySelector('.btn').onclick = () => { bye(); open(); };
    n.querySelector('.icon-btn').onclick = () => { store.set('cg-install-later', String(Date.now())); bye(); };
  }

  // the Install button in the top bar: shown wherever installing makes sense
  function refresh() {
    const b = document.getElementById('cg-install');
    if (!b) return;
    const p = platform();
    b.hidden = installed() || (p.os === 'desktop' && !deferred);
  }

  window.CaitlyInstall = { open, platform, installed };
  addEventListener('load', () => {
    if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
    store.set('cg-visits', String(+(store.get('cg-visits') || 0) + (sessionStorage.getItem('cg-counted') ? 0 : 1)));
    try { sessionStorage.setItem('cg-counted', '1'); } catch (e) {}
    const b = document.getElementById('cg-install');
    if (b) b.onclick = open;
    refresh();
    (window.cgReady || Promise.resolve()).then(() => window.cgGiftDoneP).then(() => {  // after the opening screen (and the gift)
      if (new URLSearchParams(location.search).get('install')) { history.replaceState(null, '', location.pathname); return open(); }
      setTimeout(nudge, 2500);
    });
  });
})();
