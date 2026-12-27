// Named after the deploy, so `activate` clears older ones. The server fills in
// BUILD_ID (service_worker in main.py); this file never changes on the NAS.
const BUILD_ID = "dev";
// The other apps share this address, so their caches show up here too.
const OURS = "tally-";
const CACHE_NAME = OURS + BUILD_ID;
const PREFIX = "/tally";
const PRECACHE = [PREFIX + "/manifest.json", PREFIX + "/static/icon-192.png?v=2",
  PREFIX + "/static/fonts/hanken-grotesk-latin-wght-normal.woff2"];

self.addEventListener("install", (e) => {
  // `reload` goes past the browser's own cache, which may still hold old files.
  e.waitUntil(caches.open(CACHE_NAME).then((cache) =>
    Promise.allSettled(PRECACHE.map((u) => cache.add(new Request(u, { cache: "reload" }))))));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  let upgrade = false;
  e.waitUntil(caches.keys()
    .then((keys) => keys.filter((k) => k.startsWith(OURS) && k !== CACHE_NAME))
    .then((old) => { upgrade = old.length > 0; return Promise.all(old.map((k) => caches.delete(k))); })
    .then(() => self.clients.claim())
    // A page saved from an older version doesn't know to reload itself. Not
    // waited for: the reload can't be answered until this has finished.
    .then(() => upgrade && self.clients.matchAll({ type: "window" }))
    .then((pages) => { (pages || []).forEach((c) => c.navigate(c.url).catch(() => {})); }));
});

// "Update the app" in Settings posts this.
self.addEventListener("message", (e) => {
  if (e.data !== "clear-cache") return;
  e.waitUntil(caches.keys().then((keys) =>
    Promise.all(keys.filter((k) => k.startsWith(OURS)).map((k) => caches.delete(k)))));
});

const keep = (request, response) => {
  if (response.ok) {
    const copy = response.clone();
    caches.open(CACHE_NAME).then((c) => c.put(request, copy));
  }
  return response;
};

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  // API: always network, never cache.
  if (e.request.method !== "GET" || url.pathname.startsWith(PREFIX + "/api/")) return;

  // Pages and our un-hashed JS/CSS: network first, so a deploy shows at once.
  // The saved copy is only for when there is no connection. "no-cache" asks the
  // server even if the browser itself kept the file: it kept ones from before
  // the server said not to, and showed the old app for days.
  if (e.request.mode === "navigate" || /\.(js|css)$/.test(url.pathname)) {
    e.respondWith(fetch(e.request.url, { cache: "no-cache", redirect: "manual" }).then((r) => keep(e.request, r)).catch(async () =>
      (await caches.match(e.request)) || (e.request.mode === "navigate" && (await caches.match(PREFIX + "/")))
      || new Response("Offline", { status: 503, statusText: "Offline" })));
    return;
  }

  // Icons and fonts: saved copy first, they never change.
  e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request).then((r) => keep(e.request, r))));
});
