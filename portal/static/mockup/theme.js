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
    const label = () => { b.innerHTML = `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="currentColor"><path d="${dark()
      ? "M8 4.500a3.500 3.500 0 1 1 0 7 3.500 3.500 0 0 1 0-7ZM7 0h2v3H7Zm0 13h2v3H7ZM0 7h3v2H0Zm13 0h3v2h-3ZM1.600 3 3 1.600l2.100 2.100-1.400 1.400ZM10.900 12.300l1.400-1.400 2.100 2.100-1.400 1.400ZM13 1.600 14.400 3l-2.100 2.100-1.400-1.400ZM3.700 10.900l1.400 1.400L3 14.400 1.600 13Z"
      : "M7 1a7 7 0 1 0 8 9A6 6 0 0 1 7 1Z"}"/></svg>`; b.setAttribute("aria-label", `Switch to ${dark() ? "light" : "dark"} mode`); };
    b.onclick = () => { const v = dark() ? "light" : "dark"; document.documentElement.dataset.theme = v; try { localStorage.setItem("um-theme", v); } catch {} label(); };
    label();
  });
})();
