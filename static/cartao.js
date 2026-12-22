/* Página do cartão do versículo: mostra o cartão "sendo gerado" (1,5 s, ou nada com movimento reduzido), troca o
   fundo e o formato sem recarregar, mostra cada parte quando o versículo ficou em mais de um cartão, e compartilha a
   própria imagem (todas as partes de uma vez) quando o aparelho aceita arquivos (navigator.canShare({files})).
   Se não aceitar, abre a folha de Compartilhar do site (share_sheet.js). */
(() => {
  const root = document.querySelector("[data-card-gen]");
  if (!root) return;
  const stage = root.querySelector("[data-card-stage]");
  const img = root.querySelector("[data-card-img]");
  const status = root.querySelector("[data-card-status]");
  const download = root.querySelector("[data-card-download]");
  const share = root.querySelector("[data-card-share]");
  const partsNav = root.querySelector("[data-card-parts]");
  const partsList = root.querySelector("[data-card-parts-list]");
  const partsCount = root.querySelector("[data-card-parts-count]");
  const short = root.querySelector("[data-card-short]");
  const shortText = root.querySelector("[data-card-short-text]");
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const origin = document.body.dataset.publicOrigin || location.origin;
  const STEPS = ["Escolhendo o fundo…", "Ajustando as letras…", "Dando o acabamento…"];
  const state = {estilo: root.dataset.estilo, formato: root.dataset.formato, parte: 1, partes: Number(root.dataset.partes) || 1,
                 code: root.dataset.code || "", ext: root.dataset.ext || "png",
                 letra: root.dataset.letra || "classica", tamanho: Number(root.dataset.tamanho) || 0, alinhar: root.dataset.alinhar || "centro"};
  const DEFAULTS = {estilo: "pergaminho", formato: "retrato", letra: "classica", tamanho: 0, alinhar: "centro"};
  const choice = () => `${state.estilo}|${state.formato}|${state.letra}|${state.tamanho}|${state.alinhar}`;
  const variation = root.querySelector("[data-card-variation]");
  const variationN = root.querySelector("[data-card-variation-n]");
  const variations = Number(root.dataset.variacoes) || 12;
  const codes = new Map();                       // escolha (fundo|formato|letra|tamanho|alinhamento) -> {código, partes}
  if (state.code) codes.set(choice(), {codigo: state.code, partes: state.partes});
  let run = 0;
  let picking = 0;
  let files = [];
  let filesKey = "";                             // de quais imagens os arquivos preparados vieram

  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  // Funil do cartão (/ademir/metricas): trocou o fundo ou o formato, baixou, compartilhou. Nunca atrapalha a página.
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const track = (tipo, detalhe = "") => {
    try {
      fetch("/cartao/evento", {method: "POST", keepalive: true, credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-CSRF-Token": csrf()},
        body: JSON.stringify({tipo, detalhe, verso: share.dataset.verse})}).catch(() => {});
    } catch {}
  };
  // Com código: a imagem com o endereço curto no rodapé. Sem (robô ou falha): a do gerador, na mesma ordem do
  // verse_card.image_url, para a Cloudflare guardar um endereço só por cartão.
  const src = (parte = state.parte) => state.code
    ? `/c/${state.code}.${state.ext}?parte=${parte}&v=${root.dataset.versao}`
    : `${root.dataset.base}.${state.ext}?estilo=${state.estilo}&formato=${state.formato}&parte=${parte}&v=${root.dataset.versao}`;
  async function recipe() {
    if (!root.dataset.code) return null;         // a página veio sem código (robô): não cria receitas
    const key = choice();
    if (codes.has(key)) return codes.get(key);
    try {
      const res = await fetch("/cartao/receita", {method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-CSRF-Token": csrf()},
        body: JSON.stringify({verso: share.dataset.verse, estilo: state.estilo, formato: state.formato,
                              letra: state.letra, tamanho: state.tamanho, alinhar: state.alinhar})});
      if (!res.ok) return null;
      const data = await res.json();
      const found = {codigo: data.codigo, partes: Number(data.partes) || 1};
      codes.set(key, found);
      return found;
    } catch { return null; }
  }
  const sources = () => Array.from({length: state.partes}, (_, i) => src(i + 1));
  const fileName = parte => {
    let name = root.dataset.name;
    if (state.formato !== "retrato") name += "-" + state.formato;
    if (state.partes > 1) name += `-${parte}de${state.partes}`;
    return name + "." + state.ext;
  };
  const loaded = () => new Promise(resolve => {
    if (img.complete && img.naturalWidth) return resolve(true);
    const done = ok => { img.removeEventListener("load", onLoad); img.removeEventListener("error", onError); resolve(ok); };
    const onLoad = () => done(true);
    const onError = () => done(false);
    img.addEventListener("load", onLoad);
    img.addEventListener("error", onError);
  });

  async function prepareFiles() {
    const list = sources();
    const key = list.join("|");
    if (key === filesKey && files.length) return files;
    try {
      const blobs = await Promise.all(list.map(async url => {
        const res = await fetch(url, {credentials: "same-origin"});
        if (!res.ok) throw new Error("imagem");
        return res.blob();
      }));
      if (key !== sources().join("|")) return [];          // a pessoa trocou o cartão enquanto baixava
      const type = state.ext === "jpg" ? "image/jpeg" : "image/png";
      files = blobs.map((blob, i) => new File([blob], fileName(i + 1), {type}));
      filesKey = key;
    } catch { files = []; filesKey = ""; }
    return files;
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
    status.textContent = !ok ? "Não consegui gerar o cartão agora. Tente de novo em instantes."
      : state.partes > 1 ? `Seus ${state.partes} cartões estão prontos. Compartilhar manda todos.` : "Seu cartão está pronto.";
    if (ok) prepareFiles();
  }

  function renderParts() {
    partsNav.hidden = state.partes < 2;
    partsCount.textContent = state.partes;
    partsList.innerHTML = "";
    for (let i = 1; i <= state.partes; i++) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.className = "cg-part";
      a.href = src(i);
      a.dataset.cardPart = i;
      a.textContent = `${i} de ${state.partes}`;
      if (i === state.parte) a.setAttribute("aria-current", "true");
      li.append(a);
      partsList.append(li);
    }
  }

  async function show(total, newChoice = false) {
    files = [];
    filesKey = "";
    if (newChoice) {
      const mine = ++picking;
      const found = await recipe();
      if (mine !== picking) return;              // outra troca chegou antes da resposta
      state.code = found ? found.codigo : "";
      if (found) {                               // a letra muda quantos cartões o versículo precisa
        state.partes = found.partes;
        state.parte = Math.min(state.parte, state.partes);
      }
      renderParts();
    }
    img.src = src();
    download.href = src();
    download.setAttribute("download", fileName(state.parte));
    const page = new URL(location.pathname, location.origin);
    for (const key of ["estilo", "formato", "letra", "tamanho", "alinhar"]) {
      if (String(state[key]) !== String(DEFAULTS[key])) page.searchParams.set(key, state[key]);
    }
    share.dataset.url = state.code ? `/c/${state.code}` : page.pathname + page.search;
    short.hidden = !state.code;
    if (state.code) shortText.textContent = `bibliadebolso.com/c/${state.code}`;
    try { history.replaceState(history.state, "", page.pathname + page.search); } catch {}
    // Escolha feita lá embaixo: traz o cartão de volta para a tela antes de mostrar a troca
    const box = stage.getBoundingClientRect();
    if (box.top < 0 || box.bottom > innerHeight) stage.scrollIntoView({block: "nearest", behavior: reduced ? "auto" : "smooth"});
    generate(total);
  }

  const pick = (selector, link) => {
    root.querySelectorAll(selector).forEach(other => other.removeAttribute("aria-current"));
    link.setAttribute("aria-current", "true");
  };

  root.querySelectorAll("[data-card-style]").forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    if (link.getAttribute("aria-current") === "true") return;
    pick("[data-card-style]", link);
    chooseStyle(link);
    show(900, true);
  }));

  // Fundo escolhido: guarda o formato do arquivo e mostra "Outra variação" só para os desenhados.
  function chooseStyle(link) {
    state.estilo = link.dataset.cardStyle;
    state.ext = link.dataset.ext || "png";
    track("fundo", state.estilo);
    const drawn = /^([a-z]+)-(\d+)$/.exec(state.estilo);
    variation.hidden = !drawn;
    if (drawn) variationN.textContent = `Variação ${drawn[2]} de ${variations}`;
  }

  root.querySelector("[data-card-next]").addEventListener("click", () => {
    const link = root.querySelector('[data-card-style][aria-current="true"]');
    const drawn = link && /^([a-z]+)-(\d+)$/.exec(link.dataset.cardStyle);
    if (!drawn) return;
    const next = Number(drawn[2]) % variations + 1;
    link.dataset.cardStyle = `${drawn[1]}-${next}`;
    const page = new URL(link.href, location.origin);
    page.searchParams.set("estilo", link.dataset.cardStyle);
    link.href = page.pathname + page.search;
    chooseStyle(link);
    show(700, true);
  });

  root.querySelectorAll("[data-card-format]").forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    if (link.getAttribute("aria-current") === "true") return;
    pick("[data-card-format]", link);
    state.formato = link.dataset.cardFormat;
    state.partes = Number(link.dataset.partes) || 1;
    state.parte = 1;
    stage.style.setProperty("--cg-w", link.dataset.w);
    stage.style.setProperty("--cg-h", link.dataset.h);
    img.width = Number(link.dataset.w);
    img.height = Number(link.dataset.h);
    track("formato", state.formato);
    show(900, true);
  }));

  // Aba Texto: letra, tamanho (A−, automático, A+) e alinhamento.
  const sizeLabel = root.querySelector("[data-card-size-label]");
  const sizeText = n => n === 0 ? "Automático" : n > 0 ? `Maior +${n}` : `Menor ${n}`;
  root.querySelectorAll("[data-card-text]").forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    const field = link.dataset.cardText;
    let value;
    if (field === "tamanho") {
      value = link.dataset.step ? Math.max(-2, Math.min(2, state.tamanho + Number(link.dataset.step))) : 0;
      if (value === state.tamanho) return;
      state.tamanho = value;
      sizeLabel.textContent = sizeText(value);
      if (value === 0) sizeLabel.setAttribute("aria-current", "true"); else sizeLabel.removeAttribute("aria-current");
      root.querySelectorAll('[data-card-text="tamanho"][data-step]').forEach(step => {
        const edge = Number(step.dataset.step) < 0 ? value <= -2 : value >= 2;
        if (edge) step.setAttribute("aria-disabled", "true"); else step.removeAttribute("aria-disabled");
      });
    } else {
      if (link.getAttribute("aria-current") === "true") return;
      value = link.dataset.value;
      state[field] = value;
      pick(`[data-card-text="${field}"]`, link);
    }
    track("texto", `${field}:${value}`);
    show(700, true);
  }));

  // Abas: setas trocam de aba (padrão ARIA de abas); sem JavaScript todas as partes aparecem.
  const tabs = Array.from(root.querySelectorAll("[data-card-tab]"));
  const panels = Array.from(root.querySelectorAll("[data-card-panel]"));
  function selectTab(tab, focus = false) {
    tabs.forEach(other => {
      const on = other === tab;
      other.setAttribute("aria-selected", on ? "true" : "false");
      other.tabIndex = on ? 0 : -1;
    });
    panels.forEach(panel => { panel.hidden = panel.dataset.cardPanel !== tab.dataset.cardTab; });
    if (focus) tab.focus();
  }
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", event => {
      const move = {ArrowRight: 1, ArrowLeft: -1}[event.key];
      if (move) { event.preventDefault(); selectTab(tabs[(i + move + tabs.length) % tabs.length], true); }
      else if (event.key === "Home") { event.preventDefault(); selectTab(tabs[0], true); }
      else if (event.key === "End") { event.preventDefault(); selectTab(tabs[tabs.length - 1], true); }
    });
  });
  if (tabs.length) selectTab(tabs.find(tab => tab.getAttribute("aria-selected") === "true") || tabs[0]);

  partsList.addEventListener("click", event => {
    const link = event.target.closest("[data-card-part]");
    if (!link) return;
    event.preventDefault();
    state.parte = Number(link.dataset.cardPart) || 1;
    pick("[data-card-part]", link);
    show(400);
  });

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
    // Arquivos já baixados: o compartilhar sai no mesmo toque (alguns navegadores recusam se esperarmos a rede).
    const ready = files.length && filesKey === sources().join("|") ? files : await prepareFiles();
    if (ready.length && navigator.canShare && navigator.share) {
      let can = false;
      try { can = navigator.canShare({files: ready}); } catch {}
      if (can) {
        track("compartilhar", "arquivo");                     // conta o toque, como na folha do site
        try {
          await navigator.share({files: ready, title: d.title, text: d.message + "\n\n" + link});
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
