// Only anonymous, preloaded Next assets and the clean field page can be replayed.
self.addEventListener("install", event => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  const field = new URL(self.registration.scope).pathname;
  if (request.method !== "GET" || url.origin !== self.location.origin || request.headers.has("Authorization")) return;
  const html = request.mode === "navigate" && url.pathname === field && !url.search;
  if (!html && !url.pathname.startsWith("/_next/static/")) return;
  event.respondWith((async () => {
    const cache = await caches.open("survey-shell-v1:" + field);
    try { return await fetch(request); }
    catch (err) {
      const hit = await cache.match(url.href,{ignoreVary:true});
      if (hit) return hit;
      throw err;
    }
  })());
});
