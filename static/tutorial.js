/* Abre o tutorial. A jornada em si (tour.js + tour.css, uns 60 KB) só é baixada quando alguém toca no botão,
   ou quando o dedo/mouse se aproxima dele; as demais páginas não pagam por isso. */
(() => {
  "use strict";
  const dialog = document.querySelector("#welcome-tour");
  if (!dialog || typeof dialog.showModal !== "function") return;
  let loading = null;

  function load() {
    if (window.BibliaTour) return Promise.resolve(window.BibliaTour);
    if (loading) return loading;
    loading = new Promise((resolve, reject) => {
      const css = Object.assign(document.createElement("link"), {rel:"stylesheet", href:dialog.dataset.style});
      const js = Object.assign(document.createElement("script"), {src:dialog.dataset.script, async:true});
      let pending = 2;
      const arrived = () => { if (--pending === 0) window.BibliaTour ? resolve(window.BibliaTour) : reject(new Error("tour")); };
      css.onload = arrived; js.onload = arrived;
      css.onerror = js.onerror = () => { loading = null; reject(new Error("tour")); };
      document.head.append(css, js);
    });
    return loading;
  }

  for (const button of document.querySelectorAll("[data-replay-tutorial]")) {
    button.hidden = false;
    for (const type of ["pointerenter", "touchstart", "focus"]) button.addEventListener(type, () => { load().catch(() => {}); }, {once:true, passive:true});
    button.addEventListener("click", () => {
      const menu = button.closest("details"); if (menu) menu.removeAttribute("open");
      load().then(tour => tour.open(button)).catch(() => {
        button.title = "Não consegui abrir o tutorial agora. Tente de novo.";
      });
    });
  }
})();
