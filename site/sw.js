// Freshest copy when online, last saved copy when the store has no signal.
const CACHE = 'recall-check-v2';
const SHELL = ['./', 'style.css', 'app.js', 'match.js', 'manifest.webmanifest', 'icon.png', 'data/recalls.json'];

self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys()
  .then(keys => Promise.all(keys.filter(k => k !== CACHE && k !== 'recall-check-reader').map(k => caches.delete(k)))).then(() => self.clients.claim())));

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  // Other sites are left alone: the barcode reader loads more reliably without this in between.
  if (url.origin === location.origin) {
    e.respondWith(fetch(e.request, { cache: 'no-cache' }).then(res => keep(e, res))
      .catch(() => caches.match(e.request, { ignoreSearch: true }).then(hit => hit || Response.error())));
  }
});

function keep(e, res) {
  if (res.ok) {
    const copy = res.clone();
    e.waitUntil(caches.open(CACHE).then(c => c.put(e.request, copy)));
  }
  return res;
}
