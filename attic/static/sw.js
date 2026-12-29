// Named after the deploy, so `activate` clears older ones. The server fills in
// BUILD_ID (service_worker in main.py); this file never changes on the NAS.
const BUILD_ID = "dev";
// Attic has an address of its own (port 8443), but the name is kept clear as in the others.
const OURS = "attic-";
const CACHE_NAME = OURS + BUILD_ID;
const PREFIX = "/attic";
const PRECACHE = [PREFIX + "/manifest.json", PREFIX + "/static/icon-192.png?v=1",
  PREFIX + "/static/fonts/hanken-grotesk-latin-wght-normal.woff2"];

self.addEventListener("install", (e) => {
  // `reload` goes past the browser's own cache, which may still hold old files.
  e.waitUntil(caches.open(CACHE_NAME).then((cache) =>
    Promise.allSettled(PRECACHE.map((u) => cache.add(new Request(u, { cache: "reload" }))))));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  // The page reloads itself when this takes over (index.html).
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k.startsWith(OURS) && k !== CACHE_NAME).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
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

// Files shared from another app come as a form. They wait here, named so that the
// clean-up above leaves them alone, until the page has asked what to do with them.
async function takeIn(request) {
  const files = (await request.formData()).getAll("files").filter((f) => f.size);
  await caches.delete("shared-with-attic");
  const inbox = await caches.open("shared-with-attic");
  await Promise.all(files.map((f, n) => inbox.put(`${PREFIX}/shared/${n}`, new Response(f, { headers: { "X-Name": encodeURIComponent(f.name) } }))));
  return Response.redirect(PREFIX + "/#shared", 303);
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method === "POST" && url.pathname === PREFIX + "/share") return e.respondWith(takeIn(e.request));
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

// Notifications. Tapping one only opens a screen: nothing can be moved from here.
self.addEventListener("push", (e) => {
  let x = {};
  try { x = e.data.json(); } catch {}
  e.waitUntil(self.registration.showNotification(x.title || "Attic", {
    body: x.body || "", tag: x.tag, data: x.link || "home", icon: PREFIX + "/static/icon-192.png?v=1" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const link = String(e.notification.data).replace(/[^\w-]/g, "");
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((all) => {
    const open = all.find((c) => new URL(c.url).pathname.startsWith(PREFIX + "/"));
    if (!open) return self.clients.openWindow(PREFIX + "/#" + link);
    open.postMessage({ link });
    return open.focus();
  }));
});
