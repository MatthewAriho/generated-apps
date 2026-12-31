// Before the first paint, so dark mode never flashes white.
(function () {
  var c = localStorage.getItem("latchkey-theme") || "auto";
  document.documentElement.dataset.theme =
    c === "auto" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : c;
})();
