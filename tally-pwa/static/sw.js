// Build-stamped cache name — deploy.sh rewrites BUILD_ID each deploy, so
// `activate` wipes every older cache automatically (no hand-bumped v1/v2).
const BUILD_ID = "1797640283";
const CACHE_NAME = "tally-" + BUILD_ID;
const PREFIX = "/tally";
const PRECACHE = [PREFIX + "/", PREFIX + "/manifest.json"];

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches.open(CACHE_NAME).then((cache) => Promise.allSettled(PRECACHE.map((u) => cache.add(u))))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

// Runtime override: app can postMessage("clear-cache") to nuke all caches.
self.addEventListener("message", (e) => {
  if (e.data === "clear-cache") {
    caches.keys()
      .then((keys) => Promise.all(keys.map((k) => caches.delete(k))))
      .then(() => self.clients.matchAll().then((cs) => cs.forEach((c) => c.postMessage("cache-cleared"))));
  }
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);

  // API: always network, never cache.
  if (url.pathname.startsWith(PREFIX + "/api/")) return;

  // HTML navigations AND our non-hashed JS/CSS → network-first, so a redeploy is
  // seen immediately; fall back to cache only when offline. app.js / style.css
  // are FIXED paths (no content hash), so they MUST NOT be cache-first — that was
  // the stale-button bug.
  const isDoc = e.request.mode === "navigate" || e.request.destination === "document"
    || url.pathname === PREFIX + "/" || url.pathname.endsWith("/index.html");
  const isCode = url.pathname.endsWith(".js") || url.pathname.endsWith(".css");
  if (isDoc || isCode) {
    e.respondWith(
      fetch(e.request).then((resp) => {
        if (resp.ok && e.request.method === "GET") {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((c) => c.put(e.request, clone));
        }
        return resp;
      }).catch(() => caches.match(e.request))
    );
    return;
  }

  // Everything else (icons, images) → cache-first; they're static and stable.
  e.respondWith(
    caches.match(e.request).then((cached) => cached || fetch(e.request).then((resp) => {
      if (resp.ok && e.request.method === "GET") {
        const clone = resp.clone();
        caches.open(CACHE_NAME).then((c) => c.put(e.request, clone));
      }
      return resp;
    }))
  );
});
