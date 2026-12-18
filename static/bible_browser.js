/* A edição funciona com links normais. Quando há JavaScript, substituímos
   somente a abertura do livro para preservar o cenário, a fonte e o foco. */
(() => {
  "use strict";
  const reader = document.querySelector("[data-book-reader]");
  if (!reader) return;
  const smallScreen = window.matchMedia("(max-width:760px)");
  let turning;

  const hinge = reader.querySelector("[data-cover-opening]");
  if (hinge) {
    function waitForImprint(imprint) {
      // A Render pode entregar a página a uma aba em segundo plano. Começamos
      // a contar o tempo para ler o título quando ele entra no campo de visão.
      // No celular o título pode ficar abaixo da dobra; basta a capa aparecer.
      return new Promise(resolve => {
        let inView = !("IntersectionObserver" in window);
        const observer = inView ? null : new IntersectionObserver(([entry]) => {
          inView = entry.isIntersecting;
          check();
        });
        function check() {
          if (hinge.isConnected && (document.hidden || !inView)) return;
          observer?.disconnect();
          document.removeEventListener("visibilitychange", check);
          document.removeEventListener("bible:opened", check);
          smallScreen.removeEventListener("change", check);
          resolve();
        }
        document.addEventListener("visibilitychange", check);
        document.addEventListener("bible:opened", check);
        smallScreen.addEventListener("change", check);
        observer?.observe(imprint);
        check();
      });
    }
    async function waitForCover() {
      const cover = hinge.querySelector(".book-intro");
      // Também no celular a capa espera a aba visível e a primeira pintura.
      // Antes, a rotação começava junto com o carregamento e, num aparelho
      // mais lento, terminava antes de a página aparecer.
      await waitForImprint(smallScreen.matches ? cover : cover.querySelector(".cover-imprint"));
      // Dois quadros dão ao navegador uma pintura da capa ainda fechada.
      if (hinge.isConnected)
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      hinge.setAttribute("data-cover-visible", "");
      // No desktop a primeira folha gira junto com a capa. No celular gira
      // só o couro. Se a tela mudar durante a abertura, o CSS pode cancelar
      // uma animação e iniciar a outra; esperamos a que estiver em exibição.
      while (hinge.isConnected) {
        const motion = [hinge, cover].flatMap(node => node.getAnimations())
          .filter(animation => animation.playState !== "finished" && animation.playState !== "idle");
        if (!motion.length) break;
        await Promise.allSettled(motion.map(animation => animation.finished));
      }
      // Nem o toque para rolar nem um cronômetro cortam a rotação. A folha
      // impressa conserva sua superfície depois de assentar na mesa.
      hinge.removeAttribute("data-cover-opening");
      document.dispatchEvent(new Event("bible:cover-opened"));
    }
    waitForCover();
  }

  // As duas faces em movimento são decorativas. A folha nova já pode receber
  // foco e ser lida por leitores de tela durante a passagem da animação.
  function turnPaper(oldDesk, newDesk, direction) {
    if (!direction) return;
    window.dispatchEvent(new CustomEvent("biblia:sound", {detail: "page"}));
    const mobile = smallScreen.matches;
    const forward = direction === "next";
    const face = oldDesk.querySelector(mobile ? ".leaf-current" : forward ? ".recto" : ".verso");
    const reverse = newDesk.querySelector(mobile ? ".leaf-current" : forward ? ".verso" : ".recto");
    if (!face || !reverse) return;
    const sheet = document.createElement("div");
    sheet.className = "turning-sheet " + (forward ? "turn-next" : "turn-previous");
    sheet.inert = true;
    sheet.setAttribute("aria-hidden","true");
    for (const [page, side] of [[face,"front"],[reverse,"back"]]) {
      const copy = page.cloneNode(true);
      copy.className = "volume-page page-facsimile " + side;
      copy.removeAttribute("data-page-number");
      copy.querySelectorAll("[id]").forEach(node => node.removeAttribute("id"));
      copy.querySelectorAll(".verse-tools").forEach(node => node.remove());
      sheet.append(copy);
    }
    newDesk.querySelector(".volume-sheets").append(sheet);
    sheet.addEventListener("animationend", event => {if (event.target === sheet) sheet.remove();});
    // Também liberamos as cópias se a aba deixou de exibir a animação.
    setTimeout(() => sheet.remove(), 850);
  }

  // A navegação por setas também funciona para quem lê com teclado. Quando
  // um seletor, menu ou formulário tem o foco, as setas mantêm sua função.
  // Modo foco: esconde cabeçalho, abas, carrinho, índice e rodapé e aumenta a letra; o narrador continua.
  // Onde o navegador deixa, também entra em tela cheia (o mesmo jeito da sala de oração). Esc sai.
  const root = document.documentElement;
  const focusButton = reader.querySelector("[data-focus-toggle]");
  const focusKey = "biblia.foco.v1";
  function setFocus(on) {
    root.classList.toggle("reading-focus", on);
    focusButton.setAttribute("aria-pressed", String(on));
    focusButton.querySelector("[data-focus-label]").textContent = on ? "Sair do foco" : "Foco";
    try { on ? sessionStorage.setItem(focusKey, "1") : sessionStorage.removeItem(focusKey); } catch (error) { /* aba privada */ }
    if (on && document.documentElement.requestFullscreen && !document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(() => {});
    } else if (!on && document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    }
  }
  if (focusButton) {
    focusButton.hidden = false;
    focusButton.addEventListener("click", () => setFocus(!root.classList.contains("reading-focus")));
    // Esc dentro da tela cheia só sai dela: o foco sai junto, para a pessoa não ficar presa sem o menu.
    document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && root.classList.contains("reading-focus")) setFocus(false); });
    // Marcações abrem o índice, que o foco esconde: sai do foco antes, para não ficar só o fundo escuro na tela.
    document.addEventListener("bible:show-notes", () => { if (root.classList.contains("reading-focus")) setFocus(false); });
    try { if (sessionStorage.getItem(focusKey)) { root.classList.add("reading-focus"); focusButton.setAttribute("aria-pressed", "true"); focusButton.querySelector("[data-focus-label]").textContent = "Sair do foco"; } } catch (error) { /* aba privada */ }
  }

  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      const open = reader.querySelector(".scripture-tools details[open]");
      if (open) { open.open = false; open.querySelector("summary").focus(); return; }
      if (focusButton && root.classList.contains("reading-focus") && !document.querySelector("dialog[open]")) { setFocus(false); focusButton.focus(); }
      return;
    }
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
        event.target.closest("#indice-biblico,input,select,textarea,button,[contenteditable=true]") ||
        document.querySelector("dialog[open],.mobile-nav[open],.scripture-tools details[open],.bible-index.drawer-open")) return;
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    const direction = event.key === "ArrowRight" ? "next" : "previous";
    const layout = smallScreen.matches ? "single" : "double";
    const link = reader.querySelector('.leaf-' + layout + '[data-book-turn="' + direction + '"]');
    if (link) { event.preventDefault(); link.click(); }
  });

  async function openBook(url, direction) {
    if (turning) turning.abort();
    const controller = new AbortController();
    turning = controller;
    const oldDesk = reader.querySelector("[data-book-desk]");
    oldDesk.setAttribute("aria-busy", "true");
    try {
      const activeChapter = oldDesk.dataset.openBook + "/" + oldDesk.dataset.openChapter;
      const response = await fetch(url, {signal:controller.signal, headers:{Accept:"text/html","X-Bible-Chapter":activeChapter}});
      if (!response.ok) throw new Error("Falha ao virar a página");
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const newDesk = page.querySelector("[data-book-desk]");
      const newIndex = page.querySelector(".bible-tree");
      if (controller.signal.aborted) return;
      if (!newDesk) throw new Error("Leitor indisponível");
      const sameChapter = activeChapter === newDesk.dataset.openBook + "/" + newDesk.dataset.openChapter;
      if (!sameChapter && !newIndex) throw new Error("Índice indisponível");
      // O índice acompanha o livro e o capítulo novos. O seletor tipográfico
      // permanece no DOM para continuar ligado às preferências do leitor.
      oldDesk.replaceWith(newDesk);
      document.title = newDesk.dataset.pageTitle;
      if (location.href !== url.href) history.pushState({biblia:true}, "", url.href);
      document.dispatchEvent(new CustomEvent("bible:opened", {detail:{tree:newIndex,previousBook:oldDesk.dataset.openBook,previousChapter:oldDesk.dataset.openChapter}}));

      const cover = newDesk.querySelector(".volume-cover");
      if (direction) {
        cover.dataset.turn = direction;
        newDesk.dataset.turn = direction;
        turnPaper(oldDesk, newDesk, direction);
      }
      const focus = direction ? cover : newDesk.querySelector('[aria-current="location"]') || cover;
      if (focus) {
        focus.focus({preventScroll:true});
        const top = focus.getBoundingClientRect().top;
        if (top < -24 || top > window.innerHeight - 80)
          focus.scrollIntoView({block:"start", behavior:"smooth"});
      }
    } catch (error) {
      // A navegação convencional ainda pode recuperar uma resposta se a
      // conexão do fetch foi interrompida. Cliques substituídos só terminam.
      if (!controller.signal.aborted) location.assign(url.href);
    } finally {
      if (turning === controller) { turning = null; oldDesk.removeAttribute("aria-busy"); }
    }
  }

  // O narrador pede páginas por aqui para manter a animação e o som de virar.
  document.addEventListener("bible:go", event => openBook(new URL(event.detail.url, location.origin), event.detail.direction));

  reader.addEventListener("click", event => {
    const link = event.target.closest("a[data-book-turn],a[data-select-passage],a[data-tree-go]");
    if (!link || event.defaultPrevented || event.button !== 0 || event.altKey ||
        event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    // Arrastar para selecionar texto deve abrir espaço para o marca-texto.
    // Também cancelamos a navegação nativa do link no fim desse gesto.
    if (link.matches(".scripture-verses [data-select-passage]") && window.getSelection()?.toString().trim()) return;
    openBook(new URL(link.href), link.dataset.bookTurn);
  });
  // Um gesto horizontal vira uma folha no celular. O eixo vertical e o gesto
  // de pinça continuam livres para rolar e ampliar passagens longas.
  let finger;
  reader.addEventListener("touchstart", event => {
    finger = null;
    if (!smallScreen.matches || event.touches.length !== 1 || !event.target.closest(".volume-page") ||
        event.target.closest(".verse-tools") || document.getSelection()?.toString()) return;
    const point = event.touches[0];
    if (point.clientX > 24 && point.clientX < innerWidth - 24) finger = {x:point.clientX,y:point.clientY};
  }, {passive:true});
  reader.addEventListener("touchcancel", () => { finger = null; }, {passive:true});
  reader.addEventListener("touchend", event => {
    if (!finger || event.touches.length) return;
    const point = event.changedTouches[0];
    const dx = point.clientX - finger.x, dy = point.clientY - finger.y;
    finger = null;
    if (Math.abs(dx) < 62 || Math.abs(dx) < Math.abs(dy)*1.8 || document.getSelection()?.toString()) return;
    const direction = dx < 0 ? "next" : "previous";
    const target = reader.querySelector('.leaf-single[data-book-turn="' + direction + '"]');
    if (target) {
      if (event.cancelable) event.preventDefault();
      openBook(new URL(target.href), direction);
    }
  }, {passive:false});
  // Folheador: a barra de páginas vira várias folhas de uma vez enquanto é arrastada, mostra onde se está (livro, capítulo,
  // página) e só abre a página escolhida quando a pessoa solta. O mapa de capítulos (uns 8 KB) é baixado na primeira vez.
  let pageMap = null, mapLoading = null;
  function loadMap(url) {
    if (pageMap) return Promise.resolve(pageMap);
    return mapLoading || (mapLoading = fetch(url, {credentials: "same-origin"}).then(r => r.json()).then(data => {
      const flat = []; let start = 1;
      for (const [code, name, chapters] of data.books) for (const [chapter, count] of chapters) { flat.push({code, name, chapter, start, count}); start += count; }
      return (pageMap = {total: data.total, flat});
    }).catch(() => { mapLoading = null; return null; }));
  }
  function locatePage(map, page) {
    let lo = 0, hi = map.flat.length - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (map.flat[mid].start <= page) lo = mid; else hi = mid - 1; }
    const entry = map.flat[lo];
    return {...entry, local: page - entry.start + 1};
  }
  const flickMotion = !window.matchMedia("(prefers-reduced-motion:reduce)").matches;
  const scrub = {timer: 0, pointer: false, last: 0, lastSpawn: 0, lastSound: 0, lastChapter: ""};
  function showScrub() { reader.querySelectorAll("[data-page-scrub]").forEach(box => { box.hidden = false; }); }
  showScrub();
  document.addEventListener("bible:opened", showScrub);

  function flickSheet(desk, direction) {
    if (!flickMotion) return;
    const sheets = desk.querySelector(".volume-sheets");
    if (!sheets || sheets.querySelectorAll(".flick-sheet").length > 5) return;
    const sheet = document.createElement("i");
    sheet.className = "flick-sheet flick-" + direction;
    sheet.setAttribute("aria-hidden", "true");
    sheets.append(sheet);
    sheet.addEventListener("animationend", () => sheet.remove());
    setTimeout(() => sheet.remove(), 700);
  }
  function paintScrub(input) {
    const box = input.closest("[data-page-scrub]"), page = Number(input.value), total = Number(input.max);
    const bubble = box.querySelector(".scrub-bubble");
    box.style.setProperty("--p", String((page - 1) / Math.max(1, total - 1)));
    const where = pageMap ? locatePage(pageMap, page) : null;
    bubble.querySelector("b").textContent = where ? where.name + " " + where.chapter : "Página " + page;
    bubble.querySelector("small").textContent = where ? "Página " + page.toLocaleString("pt-BR") + " de " + total.toLocaleString("pt-BR") : "";
    input.setAttribute("aria-valuetext", where ? "Página " + page + ", " + where.name + " " + where.chapter : "Página " + page);
    return where;
  }
  async function commitScrub(box) {
    const input = box.querySelector("input"), page = Number(input.value), from = Number(box.dataset.current);
    if (page === from) return;
    const map = await loadMap(box.dataset.mapUrl);
    if (!map || Number(input.value) !== page) return;
    const where = locatePage(map, page);
    const url = new URL("/biblia/" + where.code + "/" + where.chapter + (where.local > 1 ? "?folha=" + where.local : ""), location.origin);
    box.classList.remove("on");
    openBook(url, scrubMotion(page > from));
  }
  // Na barra, a folha acompanha o dedo: arrastar para a direita (rumo ao Apocalipse) leva a folha da esquerda
  // para a direita, e arrastar para a esquerda a leva da direita para a esquerda. É o contrário do gesto na
  // página, onde puxar a folha da direita para a esquerda avança, como num livro de verdade.
  function scrubMotion(towardEnd) {
    return towardEnd ? "previous" : "next";
  }
  reader.addEventListener("pointerdown", event => {
    const input = event.target.closest("[data-page-scrub] input"); if (!input) return;
    scrub.pointer = true; loadMap(input.closest("[data-page-scrub]").dataset.mapUrl);
    input.closest("[data-page-scrub]").classList.add("on");
  });
  addEventListener("pointerup", () => { scrub.pointer = false; });
  reader.addEventListener("focusin", event => {
    const input = event.target.closest("[data-page-scrub] input"); if (!input) return;
    loadMap(input.closest("[data-page-scrub]").dataset.mapUrl); paintScrub(input);
  });
  reader.addEventListener("input", event => {
    const input = event.target.closest("[data-page-scrub] input"); if (!input) return;
    const box = input.closest("[data-page-scrub]"), page = Number(input.value);
    box.classList.add("on");
    const where = paintScrub(input), key = where ? where.code + where.chapter : "";
    const direction = scrubMotion(page >= (scrub.last || Number(box.dataset.current)));
    scrub.last = page;
    const now = performance.now();
    if (now - scrub.lastSpawn > 70) { scrub.lastSpawn = now; flickSheet(box.closest("[data-book-desk]"), direction); }
    // Um tique de papel a cada folha que passa, sem metralhar: mais espaçado quando se arrasta rápido.
    if (now - scrub.lastSound > (key !== scrub.lastChapter ? 55 : 110)) { scrub.lastSound = now; scrub.lastChapter = key; window.dispatchEvent(new CustomEvent("biblia:sound", {detail: "flick"})); }
    clearTimeout(scrub.timer);
    if (!scrub.pointer) scrub.timer = setTimeout(() => commitScrub(box), 600);     // teclado: espera parar de teclar
  });
  reader.addEventListener("change", event => {
    const input = event.target.closest("[data-page-scrub] input"); if (!input) return;
    clearTimeout(scrub.timer);
    commitScrub(input.closest("[data-page-scrub]"));
  });
  reader.addEventListener("focusout", event => {
    const box = event.target.closest("[data-page-scrub]"); if (box && !scrub.pointer) box.classList.remove("on");
  });
  addEventListener("pointerup", () => { setTimeout(() => reader.querySelectorAll("[data-page-scrub].on").forEach(box => { if (!box.contains(document.activeElement)) box.classList.remove("on"); }), 900); });

  // O botão Voltar restaura inclusive os controles nativos e o verso marcado.
  window.addEventListener("popstate", () => location.reload());

  // Um único menu aberto por vez deixa o leitor com espaço no celular.
  document.addEventListener("click", event => {
    reader.querySelectorAll(".scripture-tools details[open]").forEach(details => {
      if (!details.contains(event.target)) details.open = false;
    });
  });

})();
