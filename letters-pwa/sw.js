// Service worker for Letters.
//
// Prefix-agnostic: PREFIX resolves to "/" when served directly on :8400 and
// "/letters/" when served behind the Tailscale Funnel. Code + markup are
// network-first so a deploy is never masked by a stale cache; content-stable
// assets (icons, manifest) are cache-first.
const CACHE_VERSION = "letters-v4";
const PREFIX = new URL("./", self.location).pathname; // "/" or "/letters/"

const PRECACHE = [
  PREFIX + "static/icon-192.png",
  PREFIX + "static/icon-512.png",
  PREFIX + "static/icon-192-maskable.png",
  PREFIX + "static/icon-512-maskable.png",
  PREFIX + "manifest.json",
];

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches
      .open(CACHE_VERSION)
      .then((cache) =>
        cache.addAll(PRECACHE.map((u) => new Request(u, { cache: "reload" })))
      )
      .catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE_VERSION).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

function isCodeOrShell(request, url) {
  return (
    request.mode === "navigate" ||
    url.pathname.endsWith(".js") ||
    url.pathname.endsWith(".css") ||
    url.pathname === PREFIX ||
    url.pathname === PREFIX.slice(0, -1)
  );
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET") return;

  // API traffic never touches the cache.
  if (url.pathname.startsWith(PREFIX + "api/")) return;

  if (isCodeOrShell(e.request, url)) {
    e.respondWith(
      fetch(e.request)
        .then((response) => {
          const copy = response.clone();
          caches.open(CACHE_VERSION).then((c) => c.put(e.request, copy));
          return response;
        })
        .catch(() =>
          caches.match(e.request).then(
            (cached) =>
              cached ||
              caches.match(PREFIX) ||
              new Response("Offline", { status: 503, statusText: "Offline" })
          )
        )
    );
    return;
  }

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

self.addEventListener("message", (e) => {
  if (e.data !== "clear-cache") return;
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.map((k) => caches.delete(k)))));
});
