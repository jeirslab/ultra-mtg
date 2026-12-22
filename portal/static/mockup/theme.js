// Runs before paint: the saved theme and logo, or the system's theme.
(() => {
  let t, m;
  try { t = localStorage.getItem("um-theme"); m = localStorage.getItem("um-mark2"); } catch {}
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  if (/^[abc]$/.test(m)) {
    document.documentElement.dataset.mark = m;
    const f = document.getElementById("favicon"); if (f) f.href = `/mockup/mark-${m}.svg`;
  }
  addEventListener("DOMContentLoaded", () => {
    const b = document.getElementById("theme"); if (!b) return;
    const dark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light")) === "dark";
    const label = () => { b.textContent = dark() ? "Light" : "Dark"; b.setAttribute("aria-label", `Switch to ${dark() ? "light" : "dark"} mode`); };
    b.onclick = () => { const v = dark() ? "light" : "dark"; document.documentElement.dataset.theme = v; try { localStorage.setItem("um-theme", v); } catch {} label(); };
    label();
  });
})();
