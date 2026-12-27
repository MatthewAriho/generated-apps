import { isAuthenticated } from "./auth";

export type RouteName =
  "login" | "library" | "reader" | "search" | "social" | "analytics" | "highlights" | "settings";
export interface Route { name: RouteName; id?: string }

const NAMES: RouteName[] = ["library", "search", "social", "analytics", "highlights", "settings"];

export function parseHash(hash: string): Route {
  const h = hash.replace(/^#\/?/, "");
  if (h.startsWith("reader/")) return { name: "reader", id: h.slice(7) };
  const name = NAMES.find((n) => n === h);
  return { name: name ?? "login" };
}

export function navigate(path: string): void {
  window.location.hash = path;
}

export function initRouter(show: (route: Route) => void): void {
  const dispatch = () => {
    const route = parseHash(window.location.hash);
    if (route.name !== "login" && !isAuthenticated()) return navigate("/login");
    if (route.name === "login" && isAuthenticated()) return navigate("/library");
    show(route);
  };
  window.addEventListener("hashchange", dispatch);
  dispatch();
}
