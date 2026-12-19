// Sino de avisos ao lado da conta. Ao abrir: busca os avisos recentes e zera o número (marca como lidos).
(() => {
  const menu = document.querySelector("[data-notif]");
  if (!menu) return;
  const body = menu.querySelector("[data-notif-body]");
  const csrf = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  let loaded = false;
  async function load() {
    try {
      const r = await fetch(menu.dataset.src, {credentials: "same-origin", headers: {Accept: "text/html"}});
      if (!r.ok) throw Error();
      body.innerHTML = await r.text();       // fragmento do próprio servidor, com o texto já escapado pelo Jinja
      loaded = true;
    } catch { /* fica o link para a página de avisos */ }
    const badge = menu.querySelector("[data-notif-badge]");
    if (badge) {
      fetch(menu.dataset.read, {method: "POST", credentials: "same-origin", headers: {"X-CSRF-Token": csrf()}}).then(r => {
        if (!r.ok) return;
        badge.remove();
        menu.querySelector("summary").setAttribute("aria-label", "Avisos");
        document.querySelectorAll(".tab-badge, .cm-nav .cm-badge, .cm-tabs .cm-badge").forEach(b => { if (b.closest('a[href$="/comunidade/avisos"], a[href$="/comunidade"]')) b.remove(); });
      }).catch(() => {});
    }
  }
  menu.addEventListener("toggle", () => {
    if (!menu.open) return;
    document.querySelectorAll("details[open]").forEach(d => { if (d !== menu && d.classList.contains("site-menu")) d.open = false; });
    if (!loaded) load();
  });
  document.addEventListener("click", e => { if (menu.open && !menu.contains(e.target)) menu.open = false; });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && menu.open) { menu.open = false; menu.querySelector("summary").focus(); } });
})();
