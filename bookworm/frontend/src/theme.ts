import { paintStatusBar } from "./family";

export type AppTheme = "dark" | "midnight" | "ocean" | "forest" | "ember" | "lavender" | "light" | "cream";

/** Their colours are in styles/themes.css. */
export const APP_THEMES: { id: AppTheme; label: string }[] = [
  { id: "dark", label: "Dark (OLED)" }, { id: "midnight", label: "Midnight" },
  { id: "ocean", label: "Ocean" }, { id: "forest", label: "Forest" },
  { id: "ember", label: "Ember" }, { id: "lavender", label: "Lavender" },
  { id: "light", label: "Light" }, { id: "cream", label: "Cream" },
];

const STORAGE_KEY = "bookworm_app_theme";

export function getAppTheme(): AppTheme {
  const saved = localStorage.getItem(STORAGE_KEY);
  return APP_THEMES.find((t) => t.id === saved)?.id ?? "midnight";
}

export function setAppTheme(theme: AppTheme): void {
  localStorage.setItem(STORAGE_KEY, theme);
  document.documentElement.dataset.theme = theme;
  paintStatusBar();
}
