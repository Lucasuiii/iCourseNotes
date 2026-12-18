/* Keep an open reader on one shell version, including while editing annotations. */
importScripts('./sw-assets.js');
const scope = self.registration.scope;
const prefix = 'ics-shell:' + scope + ':';
const current = prefix + self.shellVersion;
const resources = new Set(self.shellFiles.map(path => new URL(path, scope).href));
const index = new URL('index.html', scope).href;

self.addEventListener('install', event => {
  event.waitUntil(caches.open(current).then(cache => cache.addAll(
    [...resources].map(url => new Request(url, { cache: 'reload', credentials: 'omit', redirect: 'error' }))
  )));
});

self.addEventListener('message', event => {
  if (event.data === 'activate-update') event.waitUntil(self.skipWaiting());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith(prefix) && key !== current) await caches.delete(key);
    }
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET' || req.headers.has('Authorization') || req.headers.has('Range')) return;
  const url = new URL(req.url);
  if (req.mode === 'navigate') url.search = '';
  const key = url.href === scope ? index : url.href;
  if (!resources.has(key)) return;
  event.respondWith(caches.open(current).then(async cache => (await cache.match(key)) || fetch(req)));
});
