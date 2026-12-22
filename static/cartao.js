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
                 letra: root.dataset.letra || "classica", tamanho: Number(root.dataset.tamanho) || 0, alinhar: root.dataset.alinhar || "centro",
                 cor: root.dataset.cor || "auto", marca: root.dataset.marca || "dourado",
                 destaque: (root.dataset.destaque || "").split(",").filter(Boolean).map(Number), assinatura: root.dataset.assinatura || "",
                 ate: root.dataset.ate || ""};
  const DEFAULTS = {estilo: "pergaminho", formato: "retrato", letra: "classica", tamanho: 0, alinhar: "centro", cor: "auto",
                    marca: "dourado", destaque: "", assinatura: "", ate: ""};
  const FIELDS = ["estilo", "formato", "letra", "tamanho", "alinhar", "cor", "destaque", "marca", "assinatura", "ate"];
  const value = key => key === "destaque" ? state.destaque.join(",") : String(state[key]);
  const choice = () => FIELDS.map(value).join("|");
  const variation = root.querySelector("[data-card-variation]");
  const variationN = root.querySelector("[data-card-variation-n]");
  const variations = Number(root.dataset.variacoes) || 12;
  const codes = new Map();                       // escolha (fundo|formato|letra|tamanho|alinhamento) -> {código, partes}
  // A escolha com que a página abriu não entra no cache: ao voltar a ela, a receita vem de novo do servidor (o mesmo
  // código) junto com as cores legíveis daquele fundo.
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
                              letra: state.letra, tamanho: state.tamanho, alinhar: state.alinhar, cor: state.cor,
                              destaque: state.destaque, marca: state.marca, assinatura: state.assinatura, ate: state.ate})});
      if (!res.ok) return null;
      const data = await res.json();
      const found = {codigo: data.codigo, partes: Number(data.partes) || 1, cores: data.cores || [], escondidas: data.escondidas || [],
                     assinatura: data.assinatura || ""};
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

  const photoOn = () => Boolean(root.cardPhoto && root.cardPhoto.active);

  async function prepareFiles() {
    if (photoOn()) return root.cardPhoto.files();          // cartão com a foto da pessoa: montado aqui no aparelho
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
      : (status.dataset.note ? status.dataset.note + " " : "") +
        (state.partes > 1 ? `Seus ${state.partes} cartões estão prontos. Compartilhar manda todos.` : "Seu cartão está pronto.");
    status.dataset.note = "";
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
        if (Array.isArray(found.cores)) renderColors(found.cores, found.escondidas || []);
        if (found.assinatura !== state.assinatura) {
          status.dataset.note = state.assinatura ? "Tirei da assinatura o que parecia link ou telefone." : "";
        }
      }
      renderParts();
    }
    if (photoOn()) {
      await root.cardPhoto.refresh();
    } else {
      img.src = src();
      download.href = src();
      download.setAttribute("download", fileName(state.parte));
    }
    const page = new URL(location.pathname, location.origin);
    for (const key of FIELDS) {
      if (value(key) !== String(DEFAULTS[key])) page.searchParams.set(key, value(key));
    }
    if (!state.destaque.length) page.searchParams.delete("marca");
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
    if (link.getAttribute("aria-current") === "true" && !photoOn()) return;
    pick("[data-card-style]", link);
    chooseStyle(link);
    show(900, true);
  }));

  // Fundo escolhido: guarda o formato do arquivo e mostra "Outra variação" só para os desenhados.
  function chooseStyle(link) {
    if (photoOn()) root.cardPhoto.off(false);
    state.estilo = link.dataset.cardStyle;
    state.ext = link.dataset.ext || "png";
    track("fundo", state.estilo);
    const credit = root.querySelector("[data-card-credit]");
    if (credit) {
      credit.hidden = !link.dataset.credit;
      credit.querySelector("[data-card-credit-text]").textContent = link.dataset.credit || "";
    }
    const drawn = /^(?!arte-)([a-z]+)-(\d+)$/.exec(state.estilo);       // arte do acervo não tem variação
    variation.hidden = !drawn;
    if (drawn) variationN.textContent = `Variação ${drawn[2]} de ${variations}`;
  }

  root.querySelector("[data-card-next]").addEventListener("click", () => {
    const link = root.querySelector('[data-card-style][aria-current="true"]');
    const drawn = link && /^(?!arte-)([a-z]+)-(\d+)$/.exec(link.dataset.cardStyle);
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
  root.addEventListener("click", event => {
    const link = event.target.closest("[data-card-text]");
    if (!link || !root.contains(link)) return;
    event.preventDefault();
    if (link.getAttribute("aria-disabled") === "true") return;
    const field = link.dataset.cardText;
    let picked;
    if (field === "tamanho") {
      picked = link.dataset.step ? Math.max(-2, Math.min(2, state.tamanho + Number(link.dataset.step))) : 0;
      if (picked === state.tamanho) return;
      state.tamanho = picked;
      sizeLabel.textContent = sizeText(picked);
      if (picked === 0) sizeLabel.setAttribute("aria-current", "true"); else sizeLabel.removeAttribute("aria-current");
      root.querySelectorAll('[data-card-text="tamanho"][data-step]').forEach(step => {
        const edge = Number(step.dataset.step) < 0 ? picked <= -2 : picked >= 2;
        if (edge) step.setAttribute("aria-disabled", "true"); else step.removeAttribute("aria-disabled");
      });
    } else {
      if (link.getAttribute("aria-current") === "true") return;
      picked = link.dataset.value;
      state[field] = picked;
      pick(`[data-card-text="${field}"]`, link);
    }
    track("texto", `${field}:${picked}`);
    show(700, true);
  });

  // Destaque: até N palavras; o estilo do destaque aparece quando há alguma.
  const maxMarks = Number(root.dataset.maxDestaques) || 3;
  const marks = root.querySelector("[data-card-marks]");
  const wordLinks = Array.from(root.querySelectorAll("[data-card-word]"));
  const paintWords = () => {
    wordLinks.forEach(link => {
      const on = state.destaque.includes(Number(link.dataset.cardWord));
      link.setAttribute("aria-pressed", on ? "true" : "false");
      if (!on && state.destaque.length >= maxMarks) link.setAttribute("aria-disabled", "true"); else link.removeAttribute("aria-disabled");
    });
    if (marks) marks.hidden = !state.destaque.length;
  };
  wordLinks.forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    const n = Number(link.dataset.cardWord);
    if (state.destaque.includes(n)) state.destaque = state.destaque.filter(x => x !== n);
    else if (state.destaque.length < maxMarks) state.destaque = [...state.destaque, n].sort((a, b) => a - b);
    else return;
    paintWords();
    track("texto", "destaque:on");
    show(600, true);
  }));

  // Cor da letra: a lista muda com o fundo (só as cores legíveis nele).
  const colorList = root.querySelector("[data-card-colors]");
  const hiddenColors = root.querySelector("[data-card-hidden-colors]");
  function renderColors(cores, escondidas) {
    if (!colorList) return;
    const pageUrl = slug => { const u = new URL(location.href); u.searchParams.set("cor", slug); return u.pathname + u.search; };
    colorList.querySelectorAll("li + li").forEach(li => li.remove());
    for (const c of cores) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = pageUrl(c.slug);
      a.rel = "nofollow";
      a.dataset.cardText = "cor";
      a.dataset.value = c.slug;
      const dot = document.createElement("span");
      dot.className = "cg-dot";
      dot.style.setProperty("--dot", c.hex);
      dot.setAttribute("aria-hidden", "true");
      const ratio = document.createElement("small");
      ratio.textContent = `${String(c.ratio.toFixed(1)).replace(".", ",")} : 1`;
      a.append(dot, `${c.nome} `, ratio);
      li.append(a);
      colorList.append(li);
    }
    const current = colorList.querySelector(`[data-value="${state.cor}"]`) || colorList.querySelector('[data-value="auto"]');
    colorList.querySelectorAll("a").forEach(a => a.removeAttribute("aria-current"));
    current.setAttribute("aria-current", "true");
    if (hiddenColors) {
      hiddenColors.hidden = !escondidas.length;
      hiddenColors.textContent = escondidas.length ? `Escondidas neste fundo: ${escondidas.join(", ")}.` : "";
    }
  }

  // Assinatura: aplica sozinha quando a pessoa para de digitar (o botão só aparece sem JavaScript).
  const signForm = root.querySelector("[data-card-sign]");
  const signInput = root.querySelector("[data-card-sign-input]");
  const signCount = root.querySelector("[data-card-sign-count]");
  let signTimer = 0;
  let signTracked = false;
  const applySign = () => {
    clearTimeout(signTimer);
    const typed = signInput.value.replace(/\s+/g, " ").trim();
    if (typed === state.assinatura) return;
    state.assinatura = typed;
    if (!signTracked && typed) { track("texto", "assinatura:on"); signTracked = true; }
    show(500, true);
  };
  if (signInput) {
    signInput.addEventListener("input", () => {
      signCount.textContent = `${signInput.value.length} de ${signInput.maxLength}`;
      clearTimeout(signTimer);
      signTimer = setTimeout(applySign, 900);
    });
    signInput.addEventListener("blur", applySign);
    signForm.addEventListener("submit", event => { event.preventDefault(); applySign(); });
  }

  // Aba Trecho: o texto muda, então a página recarrega, levando as escolhas feitas aqui (não as da primeira carga).
  // As palavras destacadas ficam de fora, porque as posições mudam com o texto.
  root.querySelectorAll("[data-card-ate]").forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    const url = new URL(location.pathname, location.origin);
    for (const key of FIELDS) {
      if (["destaque", "marca", "ate"].includes(key)) continue;
      if (value(key) !== String(DEFAULTS[key])) url.searchParams.set(key, value(key));
    }
    if (link.dataset.cardAte) url.searchParams.set("ate", link.dataset.cardAte);
    location.assign(url.pathname + url.search + "#trecho");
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
  // #trecho (a aba Trecho recarrega a página com o novo texto) abre direto na aba certa.
  const fromHash = tabs.find(tab => location.hash === "#" + tab.dataset.cardTab);
  if (tabs.length) selectTab(fromHash || tabs.find(tab => tab.getAttribute("aria-selected") === "true") || tabs[0]);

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

  // Guardar como modelo: manda a escolha atual (não o que a página tinha ao abrir).
  const modelForm = root.querySelector("[data-card-model-form]");
  const modelList = root.querySelector("[data-card-model-list]");
  function paintModels(list) {
    if (!modelList) return;
    modelList.innerHTML = "";
    for (const m of list) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      const url = new URL(location.pathname, location.origin);
      Object.entries(m.query).forEach(([key, val]) => url.searchParams.set(key, val));
      if (state.ate) url.searchParams.set("ate", state.ate);
      a.href = url.pathname + url.search;
      a.rel = "nofollow";
      a.textContent = m.nome;
      const form = document.createElement("form");
      form.method = "post";
      form.action = `/cartao/modelos/${m.id}/apagar`;
      form.dataset.cardModelDelete = "";
      const token = document.createElement("input");
      token.type = "hidden"; token.name = "csrf_token"; token.value = csrf();
      const button = document.createElement("button");
      button.type = "submit"; button.className = "link-quiet"; button.textContent = "Apagar";
      button.setAttribute("aria-label", `Apagar o modelo ${m.nome}`);
      form.append(token, button);
      li.append(a, form);
      modelList.append(li);
    }
    modelList.hidden = !list.length;
  }
  async function postModels(url, body) {
    const res = await fetch(url, {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-CSRF-Token": csrf()}, body: JSON.stringify(body)});
    if (!res.ok) throw new Error("modelo");
    return res.json();
  }
  if (modelForm) {
    modelForm.addEventListener("submit", async event => {
      event.preventDefault();
      const name = modelForm.querySelector('input[name="nome"]');
      const body = {nome: name.value};
      for (const key of ["estilo", "formato", "letra", "tamanho", "alinhar", "cor", "assinatura"]) body[key] = state[key];
      try {
        const data = await postModels(modelForm.action, body);
        paintModels(data.modelos);
        name.value = "";
        status.textContent = "Modelo guardado. Ele aparece aqui em qualquer versículo.";
      } catch { status.textContent = "Não consegui guardar o modelo agora. Tente de novo em instantes."; }
    });
  }
  if (modelList) {
    modelList.addEventListener("submit", async event => {
      const form = event.target.closest("[data-card-model-delete]");
      if (!form) return;
      event.preventDefault();
      try { paintModels((await postModels(form.action, {})).modelos); }
      catch { status.textContent = "Não consegui apagar o modelo agora."; }
    });
  }

  // Para o cartao-foto.js: o estado, o código atual e como refazer o cartão.
  root.cardApi = {state, track, fileName, show, generate, versao: root.dataset.versao, download, img,
                  boxes: JSON.parse(root.dataset.boxes || "{}")};
  root.dispatchEvent(new CustomEvent("card:ready"));

  generate(1500);
})();
