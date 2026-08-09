import { auth, ApiError } from "../api";
import { showToast } from "./toast";
import { analytics as analyticsApi } from "../api";
import { getAuthHeaders, clearToken } from "../auth";
import { navigate } from "../router";
import { APP_THEMES, getAppTheme, setAppTheme, type AppTheme } from "../theme";
import {
  FONT_CHOICES, DEFAULT_PREFS, DEFAULT_MARGINS,
  loadPrefs, savePrefs, typographyCss, type ReaderPrefs,
} from "../readerPrefs";

export function renderSettings(): string {
  const currentTheme = getAppTheme();
  const themeButtons = APP_THEMES.map((t) => `
    <button class="theme-swatch${t.id === currentTheme ? " active" : ""}" data-app-theme="${t.id}" title="${t.label}">
      <span class="theme-swatch-color" style="background:${t.preview}"></span>
      <span class="theme-swatch-label">${t.label}</span>
    </button>
  `).join("");

  return `
    <div class="page-header">
      <div>
        <h1 class="page-title">Settings</h1>
        <p class="page-subtitle">Account and preferences</p>
      </div>
    </div>

    <!-- Theme -->
    <div class="settings-section">
      <h3>App Theme</h3>
      <div class="theme-grid" id="theme-grid">
        ${themeButtons}
      </div>
    </div>

    <!-- Reading typography (B3) -->
    <div class="settings-section">
      <h3>Reading</h3>
      <p style="font-size:0.85rem;color:var(--muted);margin-bottom:1rem">
        Applies to every book. Changes show in the preview immediately, and in an
        open reader without reopening it.
      </p>

      <div class="type-grid">
        <label class="type-field">
          <span>Font</span>
          <select class="input" id="type-font">
            ${FONT_CHOICES.map(f => `<option value="${f.value.replace(/"/g, "&quot;")}">${f.label}</option>`).join("")}
          </select>
        </label>

        <label class="type-field">
          <span>Text size — <b id="type-size-val">100%</b></span>
          <input type="range" id="type-size" min="60" max="200" step="5" />
        </label>

        <label class="type-field">
          <span>Line spacing — <b id="type-lh-val">1.7</b></span>
          <input type="range" id="type-lh" min="1.0" max="2.6" step="0.05" />
        </label>

        <label class="type-field">
          <span>Paragraph spacing — <b id="type-para-val">0.6em</b></span>
          <input type="range" id="type-para" min="0" max="2" step="0.1" />
        </label>

        <label class="type-field">
          <span>Alignment</span>
          <select class="input" id="type-align">
            <option value="left">Left (ragged right)</option>
            <option value="justify">Justified</option>
          </select>
        </label>

        <label class="type-field">
          <span>Side margins — <b id="type-margin-val">24px</b></span>
          <input type="range" id="type-margin" min="0" max="80" step="2" />
        </label>
      </div>

      <div class="type-preview-wrap">
        <div class="type-preview-label">Preview</div>
        <div class="type-preview" id="type-preview">
          <h4 id="type-preview-h">Chapter One</h4>
          <p>
            A beginning is the time for taking the most delicate care that the balances
            are correct. Every reader knows this, though few can say precisely why the
            page in front of them feels comfortable or exhausting.
          </p>
          <p>
            Line spacing, measure, and alignment do most of the work. Justified text on a
            narrow column opens rivers of white space between words; ragged-right avoids
            them entirely.
          </p>
        </div>
      </div>

      <button class="btn btn-secondary btn-sm" id="type-reset" style="margin-top:0.75rem">
        Reset to defaults
      </button>
    </div>

    <!-- Integrations -->
    <div class="settings-section">
      <h3>Integrations</h3>
      <div id="integrations-info" style="color:var(--muted);font-size:0.875rem">Loading…</div>
    </div>

    <!-- Change password -->
    <div class="settings-section">
      <h3>Change Password</h3>
      <div class="settings-form" id="password-form">
        <div class="input-group">
          <label class="input-label">Current Password</label>
          <input type="password" class="input" id="current-password" placeholder="••••••••" />
        </div>
        <div class="input-group">
          <label class="input-label">New Password</label>
          <input type="password" class="input" id="new-password" placeholder="••••••••" />
        </div>
        <div class="input-group">
          <label class="input-label">Confirm New Password</label>
          <input type="password" class="input" id="confirm-password" placeholder="••••••••" />
        </div>
        <div id="pw-error" class="form-error" style="display:none"></div>
        <button class="btn btn-primary" id="save-password-btn" style="align-self:flex-start">Update Password</button>
      </div>
    </div>

    <!-- Export -->
    <div class="settings-section">
      <h3>Data Export</h3>
      <p style="font-size:0.875rem;color:var(--muted);margin-bottom:1rem">
        Download your reading data as JSON for backup or analysis.
      </p>
      <button class="btn btn-secondary" id="export-btn">Export Reading Data</button>
    </div>

    <!-- App Update -->
    <div class="settings-section">
      <h3>App Update</h3>
      <p style="font-size:0.875rem;color:var(--muted);margin-bottom:1rem">
        If the installed app shows stale content, force-clear the cache and reload.
      </p>
      <button class="btn btn-secondary" id="force-update-btn">Force Update</button>
    </div>

    <!-- Account info -->
    <div class="settings-section">
      <h3>Account</h3>
      <div id="account-info" style="color:var(--muted);font-size:0.875rem">Loading…</div>
      <!-- The nav's avatar/logout block is hidden on mobile (it overflowed the
           bottom bar), so Logout must be reachable from here. -->
      <button class="btn btn-secondary" id="settings-logout-btn" style="margin-top:1rem">Log out</button>
    </div>
  `;
}

document.addEventListener("page:mounted", async (e: Event) => {
  const route = (e as CustomEvent).detail;
  if (route?.name !== "settings") return;
  bootSettings();
});

// ── Reading typography (B3) ────────────────────────────────────────────────
// Edits the same stored prefs the reader uses, so the preview here and the
// book itself can't disagree — savePrefs() also notifies an open reader.
function bootTypography(): void {
  const preview = document.getElementById("type-preview");
  if (!preview) return;

  let prefs: ReaderPrefs = loadPrefs();

  const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T | null;
  const font = $<HTMLSelectElement>("type-font");
  const size = $<HTMLInputElement>("type-size");
  const lh = $<HTMLInputElement>("type-lh");
  const para = $<HTMLInputElement>("type-para");
  const align = $<HTMLSelectElement>("type-align");
  const margin = $<HTMLInputElement>("type-margin");

  function render(): void {
    if (!preview) return;
    preview.setAttribute("style",
      `${typographyCss(prefs)} font-size:${prefs.fontSize}%;` +
      `padding-left:${prefs.margins.left}px; padding-right:${prefs.margins.right}px;`);
    preview.querySelectorAll("p").forEach(p =>
      p.style.marginBottom = `${prefs.paragraphSpacing}em`);
    const setText = (id: string, v: string) => { const e = $(id); if (e) e.textContent = v; };
    setText("type-size-val", `${prefs.fontSize}%`);
    setText("type-lh-val", prefs.lineHeight.toFixed(2));
    setText("type-para-val", `${prefs.paragraphSpacing.toFixed(1)}em`);
    setText("type-margin-val", `${prefs.margins.left}px`);
  }

  function syncControls(): void {
    if (font) font.value = prefs.fontFamily;
    if (size) size.value = String(prefs.fontSize);
    if (lh) lh.value = String(prefs.lineHeight);
    if (para) para.value = String(prefs.paragraphSpacing);
    if (align) align.value = prefs.textAlign;
    if (margin) margin.value = String(prefs.margins.left);
  }

  function commit(patch: Partial<ReaderPrefs>): void {
    prefs = { ...prefs, ...patch };
    render();
    savePrefs(prefs);
  }

  font?.addEventListener("change", () => commit({ fontFamily: font.value }));
  align?.addEventListener("change", () => commit({ textAlign: align.value as ReaderPrefs["textAlign"] }));
  // `input` keeps the preview live while dragging; the write is cheap.
  size?.addEventListener("input", () => commit({ fontSize: Number(size.value) }));
  lh?.addEventListener("input", () => commit({ lineHeight: Number(lh.value) }));
  para?.addEventListener("input", () => commit({ paragraphSpacing: Number(para.value) }));
  margin?.addEventListener("input", () => {
    const v = Number(margin.value);
    // Side margins only — top/bottom stay as set in the reader.
    commit({ margins: { ...prefs.margins, left: v, right: v } });
  });

  $("type-reset")?.addEventListener("click", () => {
    prefs = { ...DEFAULT_PREFS, margins: { ...DEFAULT_MARGINS }, theme: prefs.theme,
              readingMode: prefs.readingMode };
    syncControls();
    render();
    savePrefs(prefs);
    showToast("Reading settings reset", "success");
  });

  syncControls();
  render();
}

async function bootSettings(): Promise<void> {
  bootTypography();

  document.getElementById("settings-logout-btn")?.addEventListener("click", () => {
    clearToken();
    navigate("/login");
  });

  // Theme picker
  document.querySelectorAll("[data-app-theme]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const theme = (btn as HTMLElement).dataset.appTheme as AppTheme;
      setAppTheme(theme);
      document.querySelectorAll("[data-app-theme]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      showToast(`Theme: ${APP_THEMES.find((t) => t.id === theme)?.label}`, "success");
    });
  });

  // Load integrations status
  try {
    const resp = await fetch("/bookworm/api/settings/integrations", { headers: getAuthHeaders() });
    const data = await resp.json();
    const el = document.getElementById("integrations-info")!;
    const prowlarrStatus = data.prowlarr_configured
      ? `<span style="color:#4caf50">✓ Connected</span> — ${escapeHtml(data.prowlarr_url)}`
      : `<span style="color:#e94560">✗ Not configured</span> — set PROWLARR_URL and PROWLARR_API_KEY in .env`;
    el.innerHTML = `
      <table style="border-collapse:collapse;font-size:0.875rem;width:100%">
        <tr>
          <td style="padding:0.5rem 1rem 0.5rem 0;color:var(--muted);white-space:nowrap">Prowlarr</td>
          <td style="color:var(--text)">${prowlarrStatus}</td>
        </tr>
        <tr>
          <td style="padding:0.5rem 1rem 0.5rem 0;color:var(--muted);white-space:nowrap">Readarr</td>
          <td style="color:var(--text)"><a href="http://${window.location.hostname}:${data.readarr_port}" target="_blank" style="color:var(--accent)">Open Readarr :${data.readarr_port}</a></td>
        </tr>
        <tr>
          <td style="padding:0.5rem 1rem 0.5rem 0;color:var(--muted);white-space:nowrap">qBittorrent</td>
          <td style="color:var(--text)"><a href="http://${window.location.hostname}:8090" target="_blank" style="color:var(--accent)">Open qBittorrent :8090</a></td>
        </tr>
      </table>
      <p style="font-size:0.75rem;color:var(--muted);margin-top:0.75rem">Integration settings are configured via .env on the server.</p>`;
  } catch {
    const el = document.getElementById("integrations-info");
    if (el) el.textContent = "Could not load integration status.";
  }

  // Load account info
  try {
    const user = await auth.me();
    const el = document.getElementById("account-info")!;
    el.innerHTML = `
      <table style="border-collapse:collapse;font-size:0.875rem">
        <tr><td style="padding:0.4rem 1rem 0.4rem 0;color:var(--muted)">Username</td><td style="color:var(--text)">${escapeHtml(user.username)}</td></tr>
        <tr><td style="padding:0.4rem 1rem 0.4rem 0;color:var(--muted)">Member since</td><td style="color:var(--text)">${new Date(user.created_at).toLocaleDateString()}</td></tr>
      </table>`;
  } catch {}

  // Password change
  document.getElementById("save-password-btn")?.addEventListener("click", () => {
    const current = (document.getElementById("current-password") as HTMLInputElement).value;
    const next = (document.getElementById("new-password") as HTMLInputElement).value;
    const confirm = (document.getElementById("confirm-password") as HTMLInputElement).value;
    const errEl = document.getElementById("pw-error")!;

    errEl.style.display = "none";
    if (!current || !next) { errEl.textContent = "All fields are required"; errEl.style.display = ""; return; }
    if (next !== confirm) { errEl.textContent = "Passwords do not match"; errEl.style.display = ""; return; }
    if (next.length < 3) { errEl.textContent = "Password must be at least 3 characters"; errEl.style.display = ""; return; }

    showToast("Password change not yet implemented", "info");
  });

  // Force Update
  document.getElementById("force-update-btn")?.addEventListener("click", async () => {
    const btn = document.getElementById("force-update-btn") as HTMLButtonElement;
    btn.disabled = true;
    btn.textContent = "Updating…";
    try {
      // Tell the SW to nuke all caches
      if (navigator.serviceWorker?.controller) {
        navigator.serviceWorker.controller.postMessage("clear-cache");
      }
      // Also clear caches directly (in case SW is unresponsive)
      const keys = await caches.keys();
      await Promise.all(keys.map((k) => caches.delete(k)));
      // Unregister the old SW so the new one installs fresh
      const regs = await navigator.serviceWorker.getRegistrations();
      await Promise.all(regs.map((r) => r.unregister()));
      showToast("Cache cleared — reloading…", "success");
      setTimeout(() => window.location.reload(), 500);
    } catch {
      showToast("Update failed — try clearing browser data", "error");
      btn.disabled = false;
      btn.textContent = "Force Update";
    }
  });

  // Export
  document.getElementById("export-btn")?.addEventListener("click", async () => {
    const btn = document.getElementById("export-btn") as HTMLButtonElement;
    btn.disabled = true;
    btn.textContent = "Exporting…";
    try {
      const [overview, speed, genres, sessions] = await Promise.all([
        analyticsApi.overview(),
        analyticsApi.speed(),
        analyticsApi.genres(),
        analyticsApi.sessions(),
      ]);
      const payload = { exported_at: new Date().toISOString(), overview, speed, genres, sessions };
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `bookworm-export-${new Date().toISOString().split("T")[0]}.json`;
      a.click();
      URL.revokeObjectURL(url);
      showToast("Export downloaded", "success");
    } catch {
      showToast("Export failed", "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Export Reading Data";
    }
  });
}

function escapeHtml(str: string): string {
  if (!str) return "";
  return str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
