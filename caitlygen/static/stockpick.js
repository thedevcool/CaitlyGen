/* Opens the free library (Pexels, Pixabay, Openverse) as a full-screen picker over the current page,
   so nothing typed or uploaded here is lost. onPick(use, asset) is called for each item chosen. */
(() => {
  let box = null, handler = null;
  function close() { if (!box) return; box.classList.remove('in'); const b = box; box = null; document.body.classList.remove('pick-open'); setTimeout(() => b.remove(), 250); }
  addEventListener('message', e => {
    if (e.origin !== location.origin || !e.data || e.data.cg !== 'stock' || !box) return;
    if (e.data.action === 'close') return close();
    if (e.data.action === 'picked') { handler && handler(e.data.use, e.data.asset); close(); }
  });
  addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
  window.CaitlyStock = {
    pick(opts, onPick) {
      if (box) return;
      handler = onPick;
      box = document.createElement('div');
      box.id = 'cg-stockpick'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', 'Free photos and videos');
      const q = new URLSearchParams({ embed: '1', ...(opts.job ? { job: opts.job } : {}), ...(opts.kind ? { kind: opts.kind } : {}), ...(opts.q ? { q: opts.q } : {}) });
      box.innerHTML = `<iframe src="/stock?${q}" title="Free photos and videos"></iframe>`;
      document.body.appendChild(box); document.body.classList.add('pick-open');
      requestAnimationFrame(() => box && box.classList.add('in'));
    },
    close,
  };
})();
