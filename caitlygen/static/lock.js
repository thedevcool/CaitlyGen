/* While any popup is open, the page behind it stays put (iOS needs the fixed-body trick), and tapping
   outside a pop-up sheet closes it. Covers dialogs, the gift, intro, game, picker, install guide and,
   on phones, the chat sheet. */
(function () {
  var y = 0, locked = false, b = document.body;
  function want() {
    if (document.querySelector('dialog[open]') || document.getElementById('cg-install-sheet')) return true;
    if (/\b(gift-open|pop-open|pick-open|intro-open)\b/.test(b.className)) return true;
    var chat = document.getElementById('cg-chat');
    return innerWidth < 700 && !!chat && !chat.hidden;
  }
  function sync() {
    var w = want();
    if (w === locked) return;
    locked = w;
    if (w) {
      y = scrollY;
      b.style.position = 'fixed'; b.style.top = -y + 'px'; b.style.left = '0'; b.style.right = '0'; b.style.width = '100%';
    } else {
      b.style.position = b.style.top = b.style.left = b.style.right = b.style.width = '';
      scrollTo(0, y);
    }
  }
  new MutationObserver(sync).observe(b, { attributes: true, attributeFilter: ['class'], childList: true });
  new MutationObserver(sync).observe(document.documentElement, { subtree: true, attributes: true, attributeFilter: ['open', 'hidden'] });
  // tap the dimmed area around a sheet to close it
  document.addEventListener('click', function (e) {
    var d = e.target;
    if (!d || d.tagName !== 'DIALOG' || !d.open) return;
    var r = d.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) d.close();
  });
})();
