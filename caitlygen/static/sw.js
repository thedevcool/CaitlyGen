/* CaitlyGen service worker: makes the app installable, starts fast, and shows a friendly page offline.
   It never caches your videos, uploads or anything private: only the app's own look (styles, scripts, icons). */
const VERSION = 'cg-v4';
const SHELL = ['/offline', '/static/studio.css', '/static/tour.js', '/static/chat.js', '/static/install.js', '/static/splash.js', '/static/intro.js',
               '/static/icon-192.png', '/static/icon-512.png', '/manifest.webmanifest'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  // pages: always fresh from the server; a friendly page if there's no connection
  if (req.mode === 'navigate') {
    e.respondWith(fetch(req).catch(() => caches.match('/offline')));
    return;
  }
  // the app's own styles, scripts and icons: fast from cache, refreshed in the background
  if (url.pathname.startsWith('/static/')) {
    e.respondWith(caches.open(VERSION).then(async c => {
      // exact version first (pages ask for ?v=N, so an update always fetches the new file);
      // any older copy is only a fallback when there's no connection
      const hit = await c.match(req);
      const fresh = fetch(req).then(r => { if (r.ok) c.put(req, r.clone()); return r; });
      if (hit) { fresh.catch(() => {}); return hit; }
      return fresh.catch(async () => (await c.match(req, { ignoreSearch: true })) || Response.error());
    }));
  }
  // everything else (videos, images, API) goes straight to the network
});
