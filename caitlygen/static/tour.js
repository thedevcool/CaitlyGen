/* CaitlyGen guided tour: spotlight + animated cards, across pages, replayable from the ? button. */
(() => {
  const KEY = 'cg-tour', SEEN = 'cg-tour-seen-';
  // What's new: bump NEWS_ID (and the 'news' steps below) with each update; Umi shows it once, then it lives under ?.
  const NEWS_ID = '2026-12-02c', NEWS_SEEN = 'cg-news-seen';
  window.CG_NEWS_ID = NEWS_ID;
  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
    del(k) { try { localStorage.removeItem(k); } catch (e) {} },
  };

  // Small animated illustrations for steps that describe screens you haven't reached yet.
  const ART = {
    hello: `<div class="art art-hello"><span class="mk"></span><i></i><i></i><i></i></div>`,
    script: `<div class="art art-script"><div class="tl"><b></b><b class="p"></b><b></b><b class="p"></b><b></b></div>
             <div class="ln"><em>01</em><span style="--w:78%"></span></div><div class="ln"><em>02</em><span style="--w:62%"></span></div>
             <div class="ln"><em>03</em><span style="--w:70%"></span></div></div>`,
    edit: `<div class="art art-edit"><div class="ph"><div class="cap"><b>WAIT,</b> LOOK AT</div><div class="bar"></div><div class="stk">✦</div></div>
           <div class="sw"><i></i><i></i><i></i><i></i></div></div>`,
    director: `<div class="art art-director"><p class="u">Punchier hook, 20s, then render</p><p class="d">Done: new hook, cut to 20s. Rendering now.</p></div>`,
    render: `<div class="art art-render"><div class="st"><span>Script</span><span>Voice</span><span>Lips</span><span>Edit</span><span>Ready</span></div>
             <div class="pb"><i></i></div><div class="env">✉</div></div>`,
    done: `<div class="art art-hello"><span class="mk"></span><i></i><i></i><i></i></div>`,
  };

  const TOURS = {
    main: [
      { path: '/', art: 'hello', mood: 'wave', title: 'Hi, I’m Umi!', body: "Welcome to CaitlyGen, your own studio for short video ads. I’ll show you around: two minutes and you’ll know everything. Call me back any time with the <b>?</b> button." },
      { path: '/', sel: ['#you'], title: 'Start with you', body: 'Add a 10–60 second video of yourself talking to the camera, or a photo. A video looks most real and costs least.' },
      { path: '/', sel: ['.rec-now'], title: 'Or film it right now', body: 'On your phone this opens the front camera, and the clip drops straight into the frame.' },
      { path: '/', sel: ['.free-lib-btn'], title: 'Free photos & videos', body: 'Millions of free shots from Pexels, Pixabay and Openverse. Use one as your product, as a cutaway between your lines, or as the background behind you. The row under it suggests a few to start.' },
      { path: '/', sel: ['#thumbs'], title: 'Your products', body: 'Add up to 6 product photos. They become the cutaways while you keep talking. You can also pick them from your Images gallery.' },
      { path: '/', sel: ['#brief'], title: 'Say it roughly', body: 'Describe the ad however it comes out: who it is for, what is special, how to end. No need to be polished.' },
      { path: '/', sel: ['#rec'], title: 'Rather talk than type?', body: 'Record a voice note instead. It is transcribed and used as your brief.' },
      { path: '/', sel: ['#project-sel'], title: 'Keep it organised', body: 'Put the video in a project, like “Shea butter launch”. Every version and scene stays together in the Library.' },
      { path: '/', sel: ['label.switch:has(input[name=research])'], title: 'Let it do the homework', body: 'With research on, it looks your product up online for facts, reviews and hook ideas before writing. About $0.20.' },
      { path: '/', sel: ['#go'], title: 'Write the script', body: 'About $0.10. Nothing is rendered until you approve, and you get an email when the script is ready.' },
      { path: '/', art: 'script', title: 'Your script, your way', body: 'Next you see your script. Rewrite any line, choose <b>You</b> or a product photo for each shot, and drag shots on the timeline to reorder them. Add transitions, stickers and sound effects per line.' },
      { path: '/', art: 'edit', title: 'Edit like a pro', body: 'The <b>Edit</b> panel has caption styles, colour looks, pace, hook title and end card, punch-in zooms, green screen and music. Changing only these later re-exports for free.' },
      { path: '/', art: 'director', title: 'Or just tell the Director', body: 'Type what you want in plain words and the Director changes the script and edit for you. It can even start the render.' },
      { path: '/', art: 'render', title: 'Render, then go rest', body: 'Watch it go Script → Voice → Lips → Edit → Ready, or close the page. An email arrives with the link. Every render is kept as a version.' },
      { path: '/library', sel: ['.projects', '.empty'], title: 'Your library', body: 'Projects hold every video, every version and each scene as its own clip. Download one file, a ZIP, or delete what you don’t need.' },
      { path: '/images', sel: ['#gen'], title: 'Make the shots you didn’t film', body: 'Generate a presenter, put your product in a real-life scene, or turn a plain photo into a studio shot. Use them in any video.' },
      { path: '/learning', sel: ['.lessons', '.grid-2 .panel'], title: 'It learns how you sound', body: 'Every script you edit and every video you rate teaches CaitlyGen your style. Read and edit what it learned here.' },
      { path: '/wallet', sel: ['.wallet-hero'], title: 'Your credit, always in view', body: 'Pay once, no subscription. Every cost comes out of this balance, and you get an email as it goes down. Nothing runs if it can’t be covered.' },
      { path: '/wallet', sel: ['#cg-help'], title: 'Stuck? Ask the guide', body: 'This little button opens a free AI guide that knows the whole app and what is on your screen. Ask it anything.' },
      { path: '/wallet', sel: ['#cg-install'], title: 'Keep me on your Home Screen', body: 'Tap <b>Install</b> and I’ll show you exactly how on your phone. I’ll open like a real app, full screen.' },
      { path: '/wallet', sel: ['#cg-tour'], title: 'I’m always here', body: 'Tap <b>?</b> and I’ll walk you through again. On a video page, I’ll show you around that page.' },
      { path: '/wallet', art: 'done', mood: 'cheer', title: 'You’re ready!', body: 'That’s everything. Let’s make your first video together.', cta: { label: 'Make my first video', href: '/' } },
    ],
    news: [
      { path: '/', art: 'hello', mood: 'wave', title: 'What’s new ✦', body: 'Hi again! I’ve added a few things since you last looked. Let me show you, it only takes a moment.' },
      { path: '/', sel: ['.free-lib-btn'], title: 'Free photos & videos', body: 'Millions of free shots from Pexels, Pixabay and Openverse, right inside the app. Use one as your <b>product</b>, as a <b>cutaway</b> between your lines, or as the <b>background</b> behind you. No credit used.' },
      { path: '/', sel: ['#sugg', '.free-lib-btn'], title: 'People ideas', body: 'Free shots of people that fit your idea: use one between your lines, or tap <b>Make a presenter like this</b> for a made-up person in that look who speaks your script. They follow your words once you type your idea.' },
      { path: '/', sel: ['#sugg-p', '#thumbs'], title: 'Product ideas', body: 'Free product shots matched to what you’re selling. Use one <b>as the product</b> to try things out before you have your own photos. ↻ for different ones, <b>More</b> for the full library.' },
      { path: '/', sel: ['.prod-links', '#thumbs'], title: 'Also next to Products', body: 'The <b>Free library</b> link opens it here too. On a video’s Script tab, <b>+ Free photo or video</b> adds one to a video you’re already working on.' },
      { path: '/', sel: ['#cg-help'], title: 'Keep talking to me', body: 'Send me another message while I’m still answering: it waits in line and goes out as soon as I’m done.' },
      { path: '/stock', sel: ['#sk-form'], title: 'More places to search', body: 'One search covers <b>Pixabay</b>, <b>Unsplash</b>, <b>Openverse</b> and <b>Wikimedia Commons</b>: photos and videos, only ones that are free to use in ads. Pick a site from the list to search just that one.' },
      { path: '/stock', sel: ['.sk-else'], title: 'Found it somewhere else?', body: 'Open <b>Pexels</b>, <b>Mixkit</b>, <b>Coverr</b> and more in a new tab. Then <b>paste the link</b> here, or download it and tap <b>Add from your phone</b>. Wikimedia’s WebM videos are turned into MP4 for you.' },
      { path: '/stock', art: 'render', mood: 'cheer', title: 'Umi Pop while you wait', body: 'While a video renders, tap <b>Play Umi Pop</b> on its page for a little match-3 game. I’ll tell you the moment your video is ready. See this again any time: <b>?</b> → <b>What’s new</b>.', cta: { label: 'Try Umi Pop now', href: '/?pop=1' } },
    ],
    job: [
      { sel: ['.jtabs', '.steps'], mood: 'wave', title: 'Umi here, your script is in!', body: 'Everything for this video lives on this page. On phones, these tabs move between the video, script, edit, director and files.' },
      { tab: 'script', sel: ['#timeline'], title: 'The timeline', body: 'Each block is a shot. Drag blocks to reorder. ♪ marks a sound effect, ★ a sticker, and a warm edge a transition.' },
      { tab: 'script', sel: ['#lines .line'], title: 'Edit a line', body: 'Tap the words to rewrite them. Pick <b>You</b> or a product photo for what’s on screen while you say it.' },
      { tab: 'script', sel: ['#lines .fxrow'], title: 'Effects per line', body: 'Transition in, a hold after the line, a sticker and a sound effect. You hear a preview when you pick a sound.' },
      { tab: 'edit', sel: ['#edit .erow'], title: 'The Edit panel', body: 'Captions, look, pace, titles, zooms, green screen and music. Changing only these re-exports for free.' },
      { tab: 'director', sel: ['#director'], title: 'The Director', body: 'Say what you want in your own words, like “punchier hook, 20 seconds, then render”. About $0.03 each.' },
      { tab: 'script', sel: ['#sf'], title: 'Save or render', body: 'This bar shows the length and the real cost right now. It says “free re-export” when nothing new needs making.' },
      { tab: 'video', sel: ['#feedback'], title: 'Rate it', body: 'Tell CaitlyGen what worked, and add views and sales after posting. It learns your style from this.' },
      { tab: 'files', sel: ['.assets'], title: 'Versions and scenes', body: 'Every render is kept. Download any version, each scene as its own clip, or everything as a ZIP.' },
    ],
  };

  // Umi, the tour guide: a small round friend who bobs, blinks and waves.
  function umi(mood = '') {
    return `<div class="umi-row"><div class="umi ${mood}" aria-hidden="true"><div class="umi-body"><i class="eye l"></i><i class="eye r"></i>
      <i class="blush l"></i><i class="blush r"></i><i class="mouth"></i></div><i class="arm"></i></div><span class="umi-name">Umi</span></div>`;
  }
  const $ = (s, r = document) => r.querySelector(s);
  const visible = el => { if (!el) return false; const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'; };
  const find = step => (step.sel || []).map(s => { try { return $(s); } catch (e) { return null; } }).find(visible) || null;
  const pathOK = step => !step.path || step.path === location.pathname;

  let root, hole, card, tourName, i, target, raf;

  function build() {
    root = document.createElement('div'); root.id = 'tour'; root.setAttribute('role', 'dialog'); root.setAttribute('aria-modal', 'true');
    root.innerHTML = `<div class="tour-dim"></div><div class="tour-hole"><span class="tour-ping"></span></div><div class="tour-card" tabindex="-1"></div>`;
    document.body.appendChild(root);
    hole = $('.tour-hole', root); card = $('.tour-card', root);
    addEventListener('resize', place); addEventListener('scroll', place, { passive: true });
    document.addEventListener('keydown', onKey);
  }
  function teardown() {
    removeEventListener('resize', place); removeEventListener('scroll', place);
    document.removeEventListener('keydown', onKey);
    if (root) { root.classList.add('out'); const r = root; setTimeout(() => r.remove(), 280); }
    root = null; document.body.classList.remove('touring'); document.body.style.paddingBottom = '';
  }
  function onKey(e) {
    if (e.key === 'Escape') end(false);
    if (e.key === 'ArrowRight') go(1);
    if (e.key === 'ArrowLeft') go(-1);
  }

  // is it (or something holding it) pinned to the screen, so scrolling won't move it?
  function pinned(el) {
    for (; el && el !== document.body; el = el.parentElement) {
      const pos = getComputedStyle(el).position;
      if (pos === 'fixed' || pos === 'sticky') return true;
    }
    return false;
  }

  function place() {
    if (!root) return;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => {
      const phone = innerWidth < 700;
      const tabbar = phone ? (($('.tabbar') || {}).offsetHeight || 0) : 0;
      if (!target) {  // centred card, no spotlight
        hole.classList.add('none');
        card.classList.remove('sheet', 'sheet-top'); card.style.bottom = '';
        card.classList.add('center'); card.style.left = card.style.top = '';
        return;
      }
      hole.classList.remove('none'); card.classList.remove('center');
      const r = target.getBoundingClientRect(), pad = 8;
      Object.assign(hole.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`, width: `${r.width + pad * 2}px`, height: `${r.height + pad * 2}px` });
      if (phone) {
        card.style.left = ''; card.classList.add('sheet');
        const ch = card.offsetHeight, head = (($('header.top') || {}).offsetHeight || 64);
        // things pinned low on the screen (chat button, save bar) can't scroll: the card goes to the top instead
        const atTop = pinned(target) && r.top > innerHeight / 2;
        card.classList.toggle('sheet-top', atTop);
        if (atTop) { card.style.bottom = ''; card.style.top = `${head + 8}px`; }
        else { card.style.top = ''; card.style.bottom = `${tabbar + 12}px`; }
        // a tall target: light up only the part that isn't under the card
        const cardTop = atTop ? head + 8 : innerHeight - tabbar - 12 - ch, cardBottom = atTop ? head + 8 + ch : innerHeight;
        let t = r.top - pad, bt = r.bottom + pad;
        if (!atTop && bt > cardTop - 8 && t < cardTop - 40) bt = cardTop - 8;
        if (atTop && t < cardBottom + 8 && bt > cardBottom + 40) t = cardBottom + 8;
        Object.assign(hole.style, { top: `${t}px`, height: `${Math.max(0, bt - t)}px` });
        return;
      }
      card.classList.remove('sheet-top');
      card.classList.remove('sheet'); card.style.bottom = '';
      const cw = card.offsetWidth, ch = card.offsetHeight, m = 16;
      let top = r.bottom + 18;
      if (top + ch > innerHeight - m) top = r.top - ch - 18;
      if (top < m) top = Math.min(innerHeight - ch - m, Math.max(m, r.top + 12));
      let left = Math.min(Math.max(m, r.left + r.width / 2 - cw / 2), innerWidth - cw - m);
      card.style.left = `${left}px`; card.style.top = `${top}px`;
    });
  }

  function render(dir = 1) {
    const steps = TOURS[tourName];
    // skip steps whose target isn't on this page (e.g. phone-only buttons on desktop)
    while (i >= 0 && i < steps.length && pathOK(steps[i]) && !steps[i].art) {
      const st = steps[i];
      if (st.tab) { const t = $(`.jtabs [data-go="${st.tab}"]`); if (t && visible(t)) t.click(); }
      if (find(st)) break;
      i += dir;
    }
    if (i < 0) i = 0;
    if (i >= steps.length) return end(true);
    const st = steps[i];
    if (!pathOK(st)) { store.set(KEY, { name: tourName, i }); location.href = st.path; return; }
    store.set(KEY, { name: tourName, i });
    if (!root) build();
    document.body.classList.add('touring');
    target = st.art ? null : find(st);
    const n = steps.length;
    card.classList.remove('in'); void card.offsetWidth;
    card.innerHTML = `
      ${umi(st.mood)}
      ${st.art ? ART[st.art] : ''}
      <div class="tour-progress"><i style="width:${((i + 1) / n) * 100}%"></i></div>
      <p class="tour-step">${i + 1} of ${n}</p>
      <h3>${st.title}</h3><p class="tour-body">${st.body}</p>
      <div class="tour-actions">
        <button type="button" class="tour-skip">${i === n - 1 ? 'Close' : 'Skip tour'}</button>
        <span>${i ? '<button type="button" class="btn ghost sm tour-back">Back</button>' : ''}
        ${st.cta ? `<a class="btn sm" href="${st.cta.href}">${st.cta.label} <span class="arrow">→</span></a>`
                 : `<button type="button" class="btn sm tour-next">${i === n - 1 ? 'Finish' : 'Next'} <span class="arrow">→</span></button>`}</span>
      </div>`;
    card.classList.add('in');
    $('.tour-skip', card).onclick = () => end(false);
    const nx = $('.tour-next', card); if (nx) nx.onclick = () => go(1);
    const bk = $('.tour-back', card); if (bk) bk.onclick = () => go(-1);
    const cta = $('.tour-card a.btn', root); if (cta) cta.onclick = () => end(true);
    if (target) {
      const phone = innerWidth < 700;
      if (phone) { card.classList.add('sheet'); card.classList.remove('center', 'sheet-top'); }
      const tabbar = phone ? (($('.tabbar') || {}).offsetHeight || 0) : 0;
      const ch = card.offsetHeight;
      // room at the end of the page, so anything can scroll up clear of the card
      document.body.style.paddingBottom = phone ? `${ch + tabbar + 48}px` : '';
      const r = target.getBoundingClientRect();
      const head = (($('header.top') || {}).offsetHeight || 64);
      const top = head + 12;
      const free = phone ? innerHeight - tabbar - ch - 24 : innerHeight - 24;  // bottom of the clear space
      if (phone && pinned(target)) {
        // pinned things don't scroll; place() moves the card out of their way
      } else if (phone) {
        // tall targets: show their top; short ones: centre them in the clear space
        const want = r.height >= free - top ? top : top + (free - top - r.height) / 2;
        if (Math.abs(r.top - want) > 6) scrollTo({ top: scrollY + r.top - want, behavior: 'smooth' });
      } else if (r.top < top || r.bottom > innerHeight * 0.85) {
        scrollTo({ top: scrollY + r.top - innerHeight * 0.3, behavior: 'smooth' });
      }
    } else {
      document.body.style.paddingBottom = '';
    }
    place(); setTimeout(place, 380); setTimeout(place, 800);
    (nx || card).focus({ preventScroll: true });
  }

  function go(d) { i += d; render(d); }
  function end(completed) {
    store.del(KEY);
    if (tourName) store.set(SEEN + tourName, completed ? 'done' : 'skipped');
    if (tourName === 'news') { store.set(NEWS_SEEN, NEWS_ID); document.getElementById('cg-tour')?.classList.remove('has-new'); }
    teardown();
  }
  function start(name, from = 0) {
    tourName = name; i = from;
    if (name === 'job') document.querySelectorAll('details.redo').forEach(d => d.open = true);
    if ((name === 'main' || name === 'news') && location.pathname !== '/') { store.set(KEY, { name, i }); location.href = '/'; return; }
    render(1);
  }

  window.CaitlyTour = {
    news: () => start('news'),
    start: name => start(name || (document.querySelector('#lines') ? 'job' : 'main')),
    startMain: () => start('main'),
  };

  // wait for the opening screen (if any) to finish before the tour starts
  addEventListener('load', () => (window.cgReady || Promise.resolve()).then(() => window.cgGiftDoneP).then(() => {
    const btn = $('#cg-tour'); if (btn) btn.onclick = () => (window.CaitlyIntro ? window.CaitlyIntro.menu(btn) : window.CaitlyTour.start());
    const params = new URLSearchParams(location.search);
    const saved = store.get(KEY);
    if (params.get('tour')) { history.replaceState(null, '', location.pathname); return start('main'); }
    if (saved && TOURS[saved.name]) { tourName = saved.name; i = saved.i; if (pathOK(TOURS[tourName][i])) return render(1); }
    if (window.cgIntroWillShow) return;  // the feature intro goes first; it offers the tour at the end
    // What's new: once per update, for someone who has been here before (newcomers get the intro instead)
    const unseenNews = store.get(NEWS_SEEN) !== NEWS_ID;
    const returning = !!(store.get(SEEN + 'main') || localStorage.getItem('cg-intro-seen'));
    if (unseenNews && returning) {
      if (btn) btn.classList.add('has-new');
      if (location.pathname === '/' && !params.get('pop')) return setTimeout(() => start('news'), 700);
    }
    // first time: welcome tour on the Studio page, page tour the first time you open a script
    if (location.pathname === '/' && !store.get(SEEN + 'main')) return setTimeout(() => start('main'), 600);
    if ($('#lines') && !store.get(SEEN + 'job')) setTimeout(() => start('job'), 900);
  }));
})();
