// Every app here shares one address, and so one cache store: touch only our own.
const CACHE_NAME = "bookworm-1788118755";
const STATIC_ASSETS = ["/bookworm/", "/bookworm/index.html"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS.map((u) => new Request(u, { cache: "reload" }))))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k.startsWith("bookworm-") && k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

// Listen for cache-clear message from the app
self.addEventListener("message", (event) => {
  if (event.data === "clear-cache") {
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k.startsWith("bookworm-")).map((k) => caches.delete(k)))
    ).then(() => {
      self.clients.matchAll().then((clients) =>
        clients.forEach((c) => c.postMessage("cache-cleared"))
      );
    });
  }
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);

  // Network-first for API calls
  if (url.pathname.startsWith("/bookworm/api/") || url.pathname.startsWith("/bookworm/covers/")) {
    event.respondWith(
      fetch(event.request).catch(() => caches.match(event.request))
    );
    return;
  }

  // Network-first for everything whose name stays the same when it changes: the page,
  // the manifest and the icons. "no-cache" goes past what the browser itself kept.
  if (event.request.mode === "navigate" || event.request.destination === "document"
      || (url.origin === self.location.origin && !url.pathname.startsWith("/bookworm/assets/") && event.request.method === "GET")) {
    event.respondWith(
      fetch(event.request.url, { cache: "no-cache", redirect: "manual" }).then((response) => {
        if (response.ok) {
          const clone = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return response;
      }).catch(() => caches.match(event.request))
    );
    return;
  }

  // Cache-first for hashed static assets (JS/CSS bundles), fallback to network
  event.respondWith(
    caches.match(event.request).then(
      (cached) => cached || fetch(event.request).then((response) => {
        if (response.ok && event.request.method === "GET") {
          const clone = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return response;
      })
    )
  );
});
