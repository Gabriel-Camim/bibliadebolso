// Cache só de arquivos estáticos. Páginas com conta, carrinho e pedidos nunca são guardadas.
const VERSION = "v1-{{ config.get('ASSET_VERSION', '1') }}";
const STATIC = "estatico-" + VERSION;
const FALLBACK = "/offline";
self.addEventListener("install", event => {
  event.waitUntil(caches.open(STATIC).then(cache => cache.addAll([FALLBACK, "/static/favicon.svg"])).then(() => self.skipWaiting()));
});
self.addEventListener("activate", event => {
  // A busca da página começa junto com o despertar do service worker, sem esperar por ele.
  event.waitUntil(Promise.all([
    self.registration.navigationPreload ? self.registration.navigationPreload.enable() : null,
    caches.keys().then(keys => Promise.all(keys.filter(k => k !== STATIC).map(k => caches.delete(k))))
  ]).then(() => self.clients.claim()));
});
self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith("/static/audio/") || url.pathname.startsWith("/biblia/audio/")) return;      // áudio usa pedidos parciais (Range): o navegador cuida do cache
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(caches.match(request).then(hit => hit || fetch(request).then(response => {
      if (response.ok) { const copy = response.clone(); caches.open(STATIC).then(cache => cache.put(request, copy)); }
      return response;
    })));
    return;
  }
  if (request.mode === "navigate") {
    event.respondWith((event.preloadResponse || Promise.resolve()).then(early => early || fetch(request)).catch(() => caches.match(FALLBACK)));
  }
});
