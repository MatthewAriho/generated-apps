// Service worker.
//
// Cache strategy is per-resource-type, NOT cache-first for everything. The old
// version cached the HTML shell, app.js and style.css cache-first, which meant a
// deploy was invisible until CACHE_VERSION happened to be bumped — and even then
// it often stayed stale, because `cache.addAll()` reads through the browser's
// normal HTTP cache and would happily re-populate the new SW cache with the OLD
// files it already had. Bumping the version looked like it should work and
// didn't. Hence `cache: "reload"` below, which forces those fetches to the
// network.
//
// Now: code and markup are network-first (fresh whenever online, cached copy
// when not), and only static assets that change name when they change content
// are cache-first.
const CACHE_VERSION = "cinequeue-v14";
// The other apps share this address, so their caches show up here too.
const OURS = "cinequeue-";

// Only genuinely static assets are pre-cached. The shell and code are fetched
// fresh, so they can't be served stale after a deploy.
const PRECACHE = [
  "/cinequeue/static/icon-192.png?v=2",
  "/cinequeue/static/icon-512.png?v=2",
  "/cinequeue/static/icon-192-maskable.png?v=2",
  "/cinequeue/static/icon-512-maskable.png?v=2",
  "/cinequeue/manifest.json",
  "/cinequeue/static/fonts/hanken-grotesk-latin-wght-normal.woff2",
];

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches.open(CACHE_VERSION).then((cache) =>
      // `cache: "reload"` bypasses the HTTP cache. Without it a "new" version
      // can be populated entirely from stale bytes.
      cache.addAll(PRECACHE.map((u) => new Request(u, { cache: "reload" })))
    )
  );
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k.startsWith(OURS) && k !== CACHE_VERSION).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

function isCodeOrShell(request, url) {
  return (
    request.mode === "navigate" ||
    url.pathname.endsWith(".js") ||
    url.pathname.endsWith(".css") ||
    url.pathname === "/cinequeue/" ||
    url.pathname === "/cinequeue"
  );
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET") return;

  // API traffic never touches the cache, so bugs stay visible in the Network tab.
  if (url.pathname.startsWith("/cinequeue/api/")) return;

  if (isCodeOrShell(e.request, url)) {
    // Network-first: always current when online, still works offline.
    e.respondWith(
      fetch(e.request)
        .then((response) => {
          // An error page must not replace the last good copy.
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((c) => c.put(e.request, copy));
          }
          return response;
        })
        .catch(async () =>
          (await caches.match(e.request)) ||
          (e.request.mode === "navigate" && (await caches.match("/cinequeue/"))) ||
          new Response("Offline", { status: 503, statusText: "Offline" })
        )
    );
    return;
  }

  // Icons, manifest and posters: cache-first is fine, they rarely change.
  e.respondWith(
    caches.match(e.request).then(
      (cached) =>
        cached ||
        fetch(e.request).then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((c) => c.put(e.request, copy));
          }
          return response;
        })
    )
  );
});

// Escape hatch for a worker that has gone stale. The Settings screen posts this
// before unregistering, so a wedged cache can be cleared from inside the app
// rather than by clearing browser data.
self.addEventListener("message", (e) => {
  if (e.data !== "clear-cache") return;
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k.startsWith(OURS)).map((k) => caches.delete(k)))));
});
