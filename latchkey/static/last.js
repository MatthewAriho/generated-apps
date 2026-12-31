if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/latchkey/sw.js").then((reg) => {
    // Check for a new worker on every load, not just when the browser
    // feels like it. Without this a deploy can sit unnoticed for a day.
    reg.update().catch(() => {});
  }).catch(() => {});
  // A new worker taking over means the code on this page is now stale.
  // Reload once: guarded, and not on the very first install, when there
  // was no older worker and nothing on the page is out of date.
  let reloading = !navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (reloading) { reloading = false; return; }
    // Not while it's unlocked or you're typing: when the app is next opened.
    const now = () => { if (!busy()) { reloading = true; window.location.reload(); } };
    now();
    document.addEventListener("visibilitychange", () => { if (!reloading) now(); });
  });
}
