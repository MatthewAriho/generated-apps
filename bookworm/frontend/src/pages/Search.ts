import { search as searchApi, analytics as analyticsApi, bookshelf as bookshelfApi,
         type SearchResult, type ReadingProfile, type BookshelfResult, ApiError } from "../api";
import { showToast } from "./toast";
import { navigate } from "../router";

export function renderSearch(): string {
  return `
    <div class="page-header">
      <div>
        <h1 class="page-title">Discover</h1>
        <p class="page-subtitle">Find your next read</p>
      </div>
    </div>

    <!-- Two very different sources: Prowlarr grabs a release directly, Bookshelf
         adds the book to a managed library and searches on your behalf. -->
    <div class="tabs" id="source-tabs">
      <button class="tab active" data-source="prowlarr">Prowlarr</button>
      <button class="tab" data-source="bookshelf">Bookshelf</button>
    </div>

    <div style="display:flex;gap:0.75rem;margin-bottom:1rem">
      <input
        type="search"
        id="search-input"
        class="input"
        placeholder="Search for a book title or author…"
        style="flex:1"
      />
      <button class="btn btn-primary" id="search-btn">Search</button>
    </div>

    <div id="bookshelf-bar" style="display:none;margin-bottom:1rem">
      <div style="display:flex;align-items:center;gap:0.75rem;flex-wrap:wrap">
        <span id="bookshelf-status" style="font-size:0.8rem;color:var(--muted)">Checking Bookshelf…</span>
        <button class="btn btn-secondary btn-sm" id="bookshelf-queue-btn">Show queue</button>
      </div>
      <div id="bookshelf-queue"></div>
    </div>

    <div id="search-results"></div>

    <!-- Recommendations section (loaded async) -->
    <div id="recommendations-section"></div>
  `;
}

function escapeHtmlText(s: string): string {
  return s.replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] as string));
}

document.addEventListener("page:mounted", (e: Event) => {
  const route = (e as CustomEvent).detail;
  if (route?.name !== "search") return;

  const input = document.getElementById("search-input") as HTMLInputElement;
  const btn = document.getElementById("search-btn") as HTMLButtonElement;
  const results = document.getElementById("search-results")!;
  let source: "prowlarr" | "bookshelf" = "prowlarr";

  const esc = (s: string) => s.replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] as string));

  function renderBookshelfResults(items: BookshelfResult[], el: HTMLElement): void {
    if (!items.length) {
      el.innerHTML = `<div class="empty-state"><div class="empty-state-icon">🔍</div>
        <h3>No matches</h3><p>The catalogue had nothing for that.</p></div>`;
      return;
    }
    el.innerHTML = items.slice(0, 25).map(r => `
      <div class="search-result-item">
        ${r.cover_url ? `<img src="${esc(r.cover_url)}" alt="" loading="lazy" referrerpolicy="no-referrer"
             onerror="this.style.display='none'"
             style="width:56px;height:84px;object-fit:cover;border-radius:4px;flex-shrink:0" />` : ""}
        <div style="flex:1;min-width:0">
          ${r.hardcover_url
            ? `<a href="${esc(r.hardcover_url)}" target="_blank" rel="noopener noreferrer"
                  class="bookshelf-title-link" title="View on Hardcover">${esc(r.title ?? "Untitled")}</a>`
            : `<div style="font-weight:600;color:var(--text)">${esc(r.title ?? "Untitled")}</div>`}
          <div style="font-size:0.8rem;color:var(--muted)">
            ${esc(r.author ?? "Unknown author")}${r.year ? ` · ${esc(r.year)}` : ""}
            ${r.rating ? ` · ★ ${r.rating.toFixed(1)}` : ""}
          </div>
          ${r.overview ? `<div style="font-size:0.78rem;color:var(--muted);margin-top:0.35rem;
             display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden">
             ${esc(r.overview)}</div>` : ""}
        </div>
        <button class="btn ${r.added ? "btn-secondary" : "btn-primary"} btn-sm bookshelf-add"
                data-id="${esc(r.foreign_book_id ?? "")}"
                ${r.added || !r.foreign_book_id ? "disabled" : ""}
                title="${r.added ? "Already tracked by Bookshelf — a file still has to be downloaded before it appears in your Library" : "Add to Bookshelf and search for a release"}">
          ${r.added ? "Tracked" : "Add"}
        </button>
      </div>`).join("");

    el.querySelectorAll(".bookshelf-add").forEach(b => {
      b.addEventListener("click", async () => {
        const button = b as HTMLButtonElement;
        const id = button.dataset.id;
        if (!id) return;
        button.disabled = true;
        button.textContent = "Adding…";
        try {
          await bookshelfApi.add(id);
          button.textContent = "Added";
          showToast("Added to Bookshelf — it'll search for a release", "success");
        } catch (err) {
          button.disabled = false;
          button.textContent = "Add";
          showToast(err instanceof Error ? err.message : "Couldn't add to Bookshelf", "error");
        }
      });
    });
  }

  async function refreshBookshelfStatus(): Promise<void> {
    const el = document.getElementById("bookshelf-status");
    if (!el) return;
    try {
      const s = await bookshelfApi.status();
      if (!s.configured) {
        el.textContent = "Bookshelf not configured — no API key found";
        el.style.color = "var(--accent)";
      } else if (!s.reachable) {
        el.textContent = `Bookshelf unreachable at ${s.url}: ${s.error ?? "unknown error"}`;
        el.style.color = "var(--accent)";
      } else {
        el.textContent = `Connected to ${s.app_name ?? "Bookshelf"} ${s.version ?? ""}`.trim();
        el.style.color = "var(--muted)";
      }
    } catch {
      el.textContent = "Couldn't check Bookshelf status";
      el.style.color = "var(--accent)";
    }
  }

  document.getElementById("bookshelf-queue-btn")?.addEventListener("click", async () => {
    const box = document.getElementById("bookshelf-queue");
    if (!box) return;
    box.innerHTML = `<div class="loading-center"><div class="spinner"></div></div>`;
    try {
      const { queue } = await bookshelfApi.queue();
      box.innerHTML = queue.length
        ? queue.map(q => `
            <div class="search-result-item">
              <div style="flex:1;min-width:0">
                <div style="color:var(--text);font-size:0.85rem">${esc(q.title ?? "Unknown")}</div>
                <div style="font-size:0.75rem;color:var(--muted)">
                  ${esc(q.status ?? "")} · ${q.progress}%${q.error ? ` · ${esc(q.error)}` : ""}
                </div>
              </div>
            </div>`).join("")
        : `<p style="font-size:0.8rem;color:var(--muted);margin-top:0.5rem">Queue is empty.</p>`;
    } catch (err) {
      box.innerHTML = `<div class="form-error">${
        err instanceof Error ? err.message : "Couldn't load queue"}</div>`;
    }
  });

  document.querySelectorAll("#source-tabs .tab").forEach(tab => {
    tab.addEventListener("click", () => {
      document.querySelectorAll("#source-tabs .tab").forEach(t => t.classList.remove("active"));
      tab.classList.add("active");
      source = (tab as HTMLElement).dataset.source as "prowlarr" | "bookshelf";
      const bar = document.getElementById("bookshelf-bar");
      if (bar) bar.style.display = source === "bookshelf" ? "block" : "none";
      results.innerHTML = "";
      const box = document.getElementById("bookshelf-queue");
      if (box) box.innerHTML = "";
      if (source === "bookshelf") refreshBookshelfStatus();
    });
  });

  async function doSearch(): Promise<void> {
    const q = input.value.trim();
    if (!q) return;

    btn.disabled = true;
    btn.textContent = "Searching…";
    results.innerHTML = `<div class="loading-center"><div class="spinner"></div></div>`;

    if (source === "bookshelf") {
      try {
        const data = await bookshelfApi.search(q);
        renderBookshelfResults(data.results, results);
      } catch (err) {
        results.innerHTML = `<div class="form-error">${
          err instanceof Error ? err.message : "Bookshelf search failed"}</div>`;
      } finally {
        btn.disabled = false;
        btn.textContent = "Search";
      }
      return;
    }

    try {
      const data = await searchApi.prowlarr(q);
      renderResults(data.results, results);
    } catch (err) {
      if (err instanceof ApiError && err.status === 502) {
        // A 502 means the backend couldn't talk to Prowlarr — which is usually
        // an unreachable URL, NOT missing config. Claiming "not configured"
        // unconditionally sent debugging down the wrong path once already, so
        // show whatever the backend actually reported.
        const detail = (err.message || "").replace(/^Prowlarr error:\s*/, "").trim();
        results.innerHTML = `
          <div class="empty-state">
            <div class="empty-state-icon">🔌</div>
            <h3>Can't reach Prowlarr</h3>
            <p>${detail ? escapeHtmlText(detail) : "The server got no response from Prowlarr."}</p>
            <p style="font-size:0.8rem;opacity:0.8">
              Check <code>PROWLARR_URL</code> is reachable <em>from the API container</em>
              — a Tailscale (100.x) address won't resolve there; use the LAN address.
              Current settings are shown in <a href="#/settings" style="color:var(--accent)">Settings</a>.
            </p>
          </div>`;
      } else {
        results.innerHTML = `<div class="form-error">${err instanceof Error ? err.message : "Search failed"}</div>`;
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Search";
    }
  }

  btn.addEventListener("click", doSearch);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") doSearch();
  });

  // Load recommendations
  loadRecommendations(input);
});

async function loadRecommendations(searchInput: HTMLInputElement): Promise<void> {
  const section = document.getElementById("recommendations-section");
  if (!section) return;

  try {
    const profile = await analyticsApi.profile();
    let html = "";

    // Genre suggestions as quick-search chips
    if (profile.search_suggestions.length > 0) {
      const chips = profile.search_suggestions
        .map((g) => `<button class="genre-chip" data-genre="${escapeHtml(g)}">${escapeHtml(g)}</button>`)
        .join("");
      html += `
        <div class="discover-section">
          <h3 class="discover-title">Your Top Genres</h3>
          <div class="genre-chips">${chips}</div>
        </div>`;
    }

    // Book recommendations from backlog
    if (profile.recommendations.length > 0) {
      const cards = profile.recommendations
        .map((r) => {
          const cover = r.cover_url
            ? `<img class="rec-cover" src="${r.cover_url}" alt="" />`
            : `<div class="rec-cover-placeholder">📖</div>`;
          return `
            <div class="rec-card" data-book-id="${r.book_id}">
              ${cover}
              <div class="rec-info">
                <div class="rec-title">${escapeHtml(r.title)}</div>
                <div class="rec-author">${escapeHtml(r.author ?? "Unknown")}</div>
                <div class="rec-reason">${escapeHtml(r.reason)}</div>
              </div>
            </div>`;
        })
        .join("");
      html += `
        <div class="discover-section">
          <h3 class="discover-title">Recommended from Your Library</h3>
          <div class="rec-grid">${cards}</div>
        </div>`;
    }

    // Reading profile summary
    if (profile.books_finished > 0) {
      html += `
        <div class="discover-section">
          <h3 class="discover-title">Your Reading Profile</h3>
          <div class="profile-stats">
            <div class="profile-stat"><span class="profile-stat-value">${profile.books_finished}</span> books finished</div>
            <div class="profile-stat"><span class="profile-stat-value">${profile.total_hours_read}h</span> total reading</div>
            ${profile.avg_days_per_book > 0 ? `<div class="profile-stat"><span class="profile-stat-value">${profile.avg_days_per_book}</span> days/book avg</div>` : ""}
          </div>
        </div>`;
    }

    if (html) {
      section.innerHTML = html;

      // Genre chip clicks trigger search
      section.querySelectorAll(".genre-chip").forEach((chip) => {
        chip.addEventListener("click", () => {
          searchInput.value = (chip as HTMLElement).dataset.genre ?? "";
          document.getElementById("search-btn")?.click();
        });
      });

      // Rec card clicks navigate to reader
      section.querySelectorAll(".rec-card[data-book-id]").forEach((card) => {
        card.addEventListener("click", () => {
          navigate(`/reader/${(card as HTMLElement).dataset.bookId}`);
        });
      });
    }
  } catch {
    // Profile endpoint not available or no data — silently skip
  }
}

function renderResults(items: SearchResult[], container: HTMLElement): void {
  if (!items || items.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <div class="empty-state-icon">🔍</div>
        <h3>No results found</h3>
        <p>Try a different search query.</p>
      </div>`;
    return;
  }

  const html = items
    .map((item) => {
      const size = item.size ? formatBytes(item.size) : "?";
      const seeders = item.seeders ?? 0;
      const seederColor = seeders > 5 ? "#50c878" : seeders > 0 ? "#ffa03c" : "var(--muted)";

      return `
      <div class="search-result-item">
        <div style="flex:1;min-width:0">
          <div class="search-result-title">${escapeHtml(item.title)}</div>
          <div class="search-result-meta">
            <span>📡 ${escapeHtml(item.indexer ?? "Unknown")}</span>
            <span>💾 ${size}</span>
            <span style="color:${seederColor}">↑ ${seeders} seeders</span>
            ${item.publish_date ? `<span>📅 ${new Date(item.publish_date).toLocaleDateString()}</span>` : ""}
          </div>
        </div>
        <button
          class="btn btn-primary btn-sm"
          data-guid="${escapeHtml(item.guid ?? "")}"
          data-indexer-id="${item.indexer_id ?? 0}"
        >
          Download
        </button>
      </div>`;
    })
    .join("");

  container.innerHTML = `<div class="search-results">${html}</div>`;

  container.querySelectorAll("[data-guid]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const guid = (btn as HTMLElement).dataset.guid!;
      const indexerId = parseInt((btn as HTMLElement).dataset.indexerId ?? "0");
      (btn as HTMLButtonElement).disabled = true;
      (btn as HTMLButtonElement).textContent = "Adding…";
      try {
        await searchApi.download(guid, indexerId);
        showToast("Added to download queue", "success");
        (btn as HTMLButtonElement).textContent = "Queued ✓";
      } catch (err) {
        showToast(err instanceof Error ? err.message : "Download failed", "error");
        (btn as HTMLButtonElement).disabled = false;
        (btn as HTMLButtonElement).textContent = "Download";
      }
    });
  });
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1073741824) return `${(bytes / 1048576).toFixed(1)} MB`;
  return `${(bytes / 1073741824).toFixed(2)} GB`;
}

function escapeHtml(str: string): string {
  return str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
