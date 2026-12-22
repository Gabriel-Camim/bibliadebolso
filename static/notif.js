// Sino de avisos ao lado da conta. Ao abrir: busca os avisos recentes e zera o número (marca como lidos).
(() => {
  const menu = document.querySelector("[data-notif]");
  if (!menu) return;
  const body = menu.querySelector("[data-notif-body]");
  const csrf = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  let loading = false;
  async function load() {
    if (loading) return;
    loading = true;
    try {
      const r = await fetch(menu.dataset.src, {credentials: "same-origin", headers: {Accept: "text/html"}});
      if (!r.ok || r.redirected) return;
      const html = await r.text();
      if (!menu.open) return;
      body.innerHTML = html;
      const ids = [...body.querySelectorAll("[data-notif-id]")];
      if (!ids.length) return;
      const data = new URLSearchParams(ids.map(row => ["id", row.dataset.notifId]));
      const ack = await fetch(menu.dataset.read, {method: "POST", credentials: "same-origin",
        headers: {"X-CSRF-Token": csrf()}, body: data});
      if (!ack.ok) return;
      const {remaining} = await ack.json();
      if (!Number.isSafeInteger(remaining) || remaining < 0) return;
      const summary = menu.querySelector("summary");
      let badge = menu.querySelector("[data-notif-badge]");
      if (!badge && remaining) {
        badge = document.createElement("span"); badge.className = "notif-badge"; badge.dataset.notifBadge = ""; summary.append(badge);
      }
      const badges = [...document.querySelectorAll(".tab-badge, .cm-nav .cm-badge, .cm-tabs .cm-badge")].filter(b => b.closest('a[href$="/comunidade/avisos"], a[href$="/comunidade"]'));
      if (badge) badges.push(badge);
      badges.forEach(b => { if (remaining) b.textContent = remaining > 99 ? "99+" : String(remaining); else b.remove(); });
      summary.setAttribute("aria-label", remaining ? "Avisos, " + remaining + (remaining === 1 ? " não lido" : " não lidos") : "Avisos");
    } catch { /* mantém o contador; reabrir tenta de novo */ }
    finally { loading = false; }
  }
  menu.addEventListener("toggle", () => {
    if (!menu.open) return;
    document.querySelectorAll("details[open]").forEach(d => { if (d !== menu && d.classList.contains("site-menu")) d.open = false; });
    load();
  });
  document.addEventListener("click", e => { if (menu.open && !menu.contains(e.target)) menu.open = false; });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && menu.open) { menu.open = false; menu.querySelector("summary").focus(); } });
})();
