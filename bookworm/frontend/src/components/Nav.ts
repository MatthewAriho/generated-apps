import { clearToken, getUsername } from "../auth";
import { navigate } from "../router";

export function renderNav(): string {
  const username = getUsername() ?? "User";
  const initial = username.charAt(0).toUpperCase();
  const currentHash = window.location.hash.replace(/^#\/?/, "");

  // Icons let six destinations fit the mobile bottom bar legibly — labels alone
  // were already cramped at five on a Pixel-class screen.
  const links = [
    { path: "library",    label: "Library",    icon: "📚" },
    { path: "search",     label: "Discover",   icon: "🔍" },
    { path: "highlights", label: "Highlights", icon: "🖍️" },
    { path: "social",     label: "Social",     icon: "👥" },
    { path: "analytics",  label: "Analytics",  icon: "📊" },
    { path: "settings",   label: "Settings",   icon: "⚙️" },
  ];

  const linkHtml = links
    .map(({ path, label, icon }) => {
      const active = currentHash === path || (currentHash === "" && path === "library") ? " active" : "";
      return `<button class="nav-link${active}" data-nav="${path}" aria-label="${label}">` +
        `<span class="nav-icon" aria-hidden="true">${icon}</span>` +
        `<span class="nav-label">${label}</span></button>`;
    })
    .join("");

  return `
    <nav class="nav">
      <div class="nav-logo">
        <span>📚</span> Bookworm
      </div>
      <div class="nav-links">
        ${linkHtml}
      </div>
      <div class="nav-user">
        <div class="nav-avatar">${initial}</div>
        <span>${username}</span>
        <button class="btn-logout" id="nav-logout">Logout</button>
      </div>
    </nav>
  `;
}

// Boot nav event listeners after DOM mount
document.addEventListener("page:mounted", () => {
  document.querySelectorAll("[data-nav]").forEach((el) => {
    el.addEventListener("click", () => {
      const path = (el as HTMLElement).dataset.nav!;
      navigate(`/${path}`);
    });
  });

  document.getElementById("nav-logout")?.addEventListener("click", () => {
    clearToken();
    navigate("/login");
  });
});
