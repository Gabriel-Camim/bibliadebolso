/* Página do cartão do versículo: mostra o cartão "sendo gerado" (1,5 s, ou nada com movimento reduzido),
   troca o fundo sem recarregar e compartilha a própria imagem quando o aparelho aceita arquivos
   (navigator.canShare({files})). Se não aceitar, abre a folha de Compartilhar do site (share_sheet.js). */
(() => {
  const root = document.querySelector("[data-card-gen]");
  if (!root) return;
  const stage = root.querySelector("[data-card-stage]");
  const img = root.querySelector("[data-card-img]");
  const status = root.querySelector("[data-card-status]");
  const download = root.querySelector("[data-card-download]");
  const share = root.querySelector("[data-card-share]");
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const origin = document.body.dataset.publicOrigin || location.origin;
  const STEPS = ["Escolhendo o fundo…", "Ajustando as letras…", "Dando o acabamento…"];
  let run = 0;
  let file = null;
  let fileSrc = "";                              // de qual imagem o arquivo preparado veio

  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  // Funil do cartão (/ademir/metricas): trocou o fundo, baixou, compartilhou. Nunca atrapalha a página.
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const track = (tipo, detalhe = "") => {
    try {
      fetch("/cartao/evento", {method: "POST", keepalive: true, credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-CSRF-Token": csrf()},
        body: JSON.stringify({tipo, detalhe, verso: share.dataset.verse})}).catch(() => {});
    } catch {}
  };
  const loaded = () => new Promise(resolve => {
    if (img.complete && img.naturalWidth) return resolve(true);
    const done = ok => { img.removeEventListener("load", onLoad); img.removeEventListener("error", onError); resolve(ok); };
    const onLoad = () => done(true);
    const onError = () => done(false);
    img.addEventListener("load", onLoad);
    img.addEventListener("error", onError);
  });

  async function prepareFile(src) {
    file = null;
    try {
      const res = await fetch(src, {credentials: "same-origin"});
      if (!res.ok) return;
      const blob = await res.blob();
      if (src === img.getAttribute("src")) {
        file = new File([blob], share.dataset.filename || "cartao.png", {type: "image/png"});
        fileSrc = src;
      }
    } catch {}
  }

  async function generate(total) {
    const mine = ++run;
    const time = reduced ? 0 : total;
    stage.classList.remove("is-ready", "is-busy");
    stage.style.setProperty("--cg-time", time + "ms");
    void stage.offsetWidth;                      // recomeça a barra de progresso
    stage.classList.add("is-busy");
    stage.setAttribute("aria-busy", "true");
    status.textContent = "Gerando seu cartão…";
    if (time) {
      const each = time / (STEPS.length + 1);
      STEPS.forEach((text, i) => setTimeout(() => { if (mine === run) status.textContent = text; }, each * (i + 1)));
    }
    const [ok] = await Promise.all([loaded(), wait(time)]);
    if (mine !== run) return;
    stage.classList.remove("is-busy");
    stage.classList.add("is-ready");
    stage.removeAttribute("aria-busy");
    status.textContent = ok ? "Seu cartão está pronto." : "Não consegui gerar o cartão agora. Tente de novo em instantes.";
    if (ok) prepareFile(img.getAttribute("src"));
  }

  root.querySelectorAll("[data-card-style]").forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    if (link.getAttribute("aria-current") === "true") return;
    root.querySelectorAll("[data-card-style]").forEach(other => other.removeAttribute("aria-current"));
    link.setAttribute("aria-current", "true");
    const slug = link.dataset.cardStyle;
    track("fundo", slug);
    file = null;                                 // o arquivo pronto era do fundo anterior
    fileSrc = "";
    img.src = link.dataset.src;
    download.href = link.dataset.src;
    const page = new URL(location.pathname, location.origin);
    if (slug !== "pergaminho") page.searchParams.set("estilo", slug);
    share.dataset.url = page.pathname + page.search;
    try { history.replaceState(history.state, "", page.pathname + page.search); } catch {}
    // Fundo escolhido lá embaixo: traz o cartão de volta para a tela antes de mostrar a troca
    const box = stage.getBoundingClientRect();
    if (box.top < 0 || box.bottom > innerHeight) stage.scrollIntoView({block: "nearest", behavior: reduced ? "auto" : "smooth"});
    generate(900);
  }));

  download.addEventListener("click", () => track("baixar"));

  function openSheet() {
    const d = share.dataset;
    track("compartilhar", "folha");
    const item = {url: d.url, title: d.title, text: d.text, kind: d.kind, verse: d.verse, message: d.message};
    if (window.shareSheet) return window.shareSheet(item);
    const link = new URL(d.url, origin).href;
    if (navigator.clipboard) navigator.clipboard.writeText(link).then(() => { status.textContent = "Link copiado."; }, () => {});
  }

  share.addEventListener("click", async () => {
    const d = share.dataset;
    const link = new URL(d.url, origin).href;
    // Arquivo já baixado: o compartilhar sai no mesmo toque (alguns navegadores recusam se esperarmos a rede).
    const src = img.getAttribute("src");
    const ready = file && fileSrc === src ? file : null;
    const current = ready || await (async () => { await prepareFile(img.getAttribute("src")); return file; })();
    if (current && navigator.canShare && navigator.share) {
      let can = false;
      try { can = navigator.canShare({files: [current]}); } catch {}
      if (can) {
        track("compartilhar", "arquivo");                     // conta o toque, como na folha do site
        try {
          await navigator.share({files: [current], title: d.title, text: d.message + "\n\n" + link});
          return;
        } catch (error) {
          if (error && error.name === "AbortError") return;     // a pessoa fechou a janela do aparelho
        }
      }
    }
    openSheet();
  });

  generate(1500);
})();
