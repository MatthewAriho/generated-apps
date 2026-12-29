import "./styles/family.css";
import "./styles/themes.css";
import "./styles/style.css";
import { initRouter, navigate, type Route, type RouteName } from "./router";
import { $, ACT, closeLayer, endSnack, icon } from "./family";
import { sendUnsent } from "./unsent";
import { drawLogin } from "./pages/Login";
import { drawLibrary } from "./pages/Library";
import { drawReader } from "./pages/Reader";
import { drawDiscover } from "./pages/Search";
import { drawStats } from "./pages/Analytics";
import { drawSettings } from "./pages/Settings";
import { drawSocial } from "./pages/Social";
import { drawHighlights } from "./pages/Highlights";

const SCREENS: Record<RouteName, (route: Route) => void> = {
  login: drawLogin, library: drawLibrary, reader: drawReader, search: drawDiscover,
  analytics: drawStats, settings: drawSettings, social: drawSocial, highlights: drawHighlights,
};
const TABS: [RouteName, string, string][] = [
  ["library", "Library", "books"], ["search", "Discover", "compass"], ["highlights", "Highlights", "mark"],
  ["social", "Social", "people"], ["analytics", "Stats", "bars"],
];

let shown: RouteName | null = null;
let cameFrom: RouteName | null = null;

initRouter((route) => {
  // An open book saves its place and stops its clock on this.
  document.dispatchEvent(new CustomEvent("page:leave"));
  cameFrom = shown;
  shown = route.name;
  const nav = $("#nav")!;
  nav.hidden = !TABS.some(([name]) => name === route.name);
  nav.innerHTML = TABS.map(([name, label, i]) =>
    `<button type="button" data-act="tab" data-v="${name}"${name === route.name ? ' aria-current="page"' : ""}>${icon(i, 23)}${label}</button>`).join("");
  $("#snack")!.className = nav.hidden ? "low" : "";
  if (route.name === "login") endSnack();
  SCREENS[route.name](route);
});

ACT.tab = (el) => {
  if (el.dataset.v === shown) $("#body")?.scrollTo({ top: 0, behavior: "smooth" });
  else navigate(`/${el.dataset.v}`);
};
ACT.settings = () => navigate("/settings");
/** Back from a page on top of the tabs: to where it was opened, or the library if it was opened directly. */
ACT.leave = () => { if (cameFrom && cameFrom !== "login") history.back(); else navigate("/library"); };
ACT.read = async (el) => { const id = el.dataset.id; await closeLayer(); navigate(`/reader/${id}`); };

// Reading done without a connection goes when there is one.
sendUnsent();
addEventListener("online", () => void sendUnsent());

// Register the service worker and pick up new versions. A new worker takes over
// at once, but the open page keeps the old code until it reloads, and reopening
// an installed app from the switcher doesn't reload it: so reload once, here.
if ("serviceWorker" in navigator) {
  const hadController = !!navigator.serviceWorker.controller;
  let refreshing = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (refreshing || !hadController) return; // the first install has nothing stale to replace
    refreshing = true;
    window.location.reload();
  });
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/bookworm/sw.js").then((reg) => {
      reg.update().catch(() => {});
    }).catch(() => {});
  });
}
