// Gaveta do menu no celular e atalho Ctrl/⌘ + K para a busca.
(() => {
  const drawer = document.getElementById("a-drawer");
  const open = document.querySelector(".a-open");
  if (drawer && open) {
    open.addEventListener("click", () => drawer.showModal());
    drawer.addEventListener("click", event => {
      if (event.target.closest("button,a,form") || (event.target === drawer && event.clientX > drawer.getBoundingClientRect().right)) {
        // O envio do formulário de saída precisa acontecer antes de a gaveta fechar.
        if (event.target.closest("form")) return;
        drawer.close();
      }
    });
  }
  document.addEventListener("keydown", event => {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k" || event.altKey || event.shiftKey) return;
    const link = document.querySelector(".a-search");
    if (!link) return;
    event.preventDefault();
    window.location.href = link.href;
  });
})();

/* Céu do cartão: consulta /api/ceu a cada minuto e na volta à aba, e deixa o CSS fazer a transição. */
(() => {
  const hero = document.querySelector(".p-hero[data-sky-url]");
  if (!hero) return;
  const figure = hero.querySelector("#illustration"), sun = hero.querySelector(".sun"), moon = hero.querySelector(".moon"), stars = hero.querySelector(".stars");
  const names = {madrugada:"na madrugada", nascer:"ao nascer do sol", manha:"de manhã", tarde:"à tarde", por:"ao pôr do sol", noite:"à noite"};
  async function refresh() {
    try {
      const r = await fetch(hero.dataset.skyUrl, {cache: "no-store", credentials: "omit"});
      if (!r.ok) return;
      const s = await r.json();
      hero.dataset.sky = s.name;
      hero.toggleAttribute("data-dark", s.dark);
      figure.style.setProperty("--sky-p", s.p);
      figure.style.setProperty("--sky-y", s.y + "%");
      figure.setAttribute("aria-label", "Jesus com ovelhas nas colinas, " + names[s.name]);
      sun.dataset.show = s.body === "sol" ? "sol" : "";
      moon.dataset.show = s.body === "lua" ? "lua" : "";
      moon.dataset.phase = s.moon.slug; moon.title = s.moon.name;
      moon.style.setProperty("--lit", s.moon.lit); moon.style.setProperty("--waxing", s.moon.waxing ? 1 : -1);
      stars.toggleAttribute("data-off", !s.stars);
    } catch (e) { /* sem rede: fica o céu da última leitura */ }
  }
  setInterval(refresh, 60000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
})();

/* Continuar de onde parou: guarda o último capítulo aberto (no aparelho, só se o leitor aceitou preferências) e o mostra na página inicial. */
(() => {
  const key = "biblia.continuar.v1";
  const store = document.documentElement.dataset.cookies === "preferences" ? localStorage : sessionStorage;
  try {
    const m = location.pathname.match(/^\/biblia\/([A-Za-z0-9]+)\/(\d+)\/?$/);
    if (m) {
      const label = (document.querySelector("main h1")?.textContent || "").trim().replace(/\s+/g, " ");
      if (label) store.setItem(key, JSON.stringify({url: location.pathname, label: label.slice(0, 60), ts: Date.now()}));
    }
    const box = document.querySelector("[data-continue-read]");
    if (box && !document.querySelector(".p-continue[href*='/trilhas/']")) {
      const saved = JSON.parse(store.getItem(key) || sessionStorage.getItem(key) || "null");
      if (saved && /^\/biblia\//.test(saved.url)) {
        box.querySelector("a").href = saved.url;
        box.querySelector("[data-continue-label]").textContent = saved.label;
        box.hidden = false;
      }
    }
  } catch (e) { /* armazenamento bloqueado: segue sem o atalho */ }
})();
