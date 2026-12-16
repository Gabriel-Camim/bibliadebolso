/* A leitura acontece mesmo sem JavaScript. Acrescentamos a data local e o
   compartilhamento apenas quando os recursos do navegador estão disponíveis. */
(() => {
  "use strict";
  const dateline = document.querySelector("[data-reading-dateline]");
  const today = new Date();
  const date = dateline.querySelector("time");
  // Montamos o atributo em hora local para não mostrar o dia seguinte à noite.
  date.dateTime = [today.getFullYear(), today.getMonth() + 1, today.getDate()]
    .map(part => String(part).padStart(2, "0")).join("-");
  date.textContent = new Intl.DateTimeFormat("pt-BR", {
    weekday: "long", day: "numeric", month: "long"
  }).format(today);
  dateline.hidden = false;

  const button = document.querySelector("[data-share-verse]");
  const fallback = document.querySelector("[data-share-fallback]");
  const field = fallback.querySelector("textarea");
  const draw = document.querySelector("#draw");
  const verseElement = document.querySelector("#verse-text");
  // A tipografia automática dá mais espaço a um versículo extenso. Os
  // controles de tamanho escolhidos pelo leitor sempre têm precedência.
  const verseObserver = new MutationObserver(() => {
    verseElement.toggleAttribute("data-long", verseElement.textContent.trim().length > 240);
  });
  verseObserver.observe(verseElement, {childList: true, characterData: true, subtree: true});
  button.hidden = false;

  button.addEventListener("click", async () => {
    // O sorteio atualiza o link da Bíblia junto com o texto. Ler os dois no
    // clique evita compartilhar o primeiro versículo depois de sortear outro.
    const reference = document.querySelector("#verse-reference").textContent.trim();
    const verse = verseElement.textContent.trim();
    const path = document.querySelector("#bible-link").pathname;
    const url = new URL(path, button.dataset.publicOrigin || window.location.origin).href;
    const text = verse + "\n— " + reference;
    const content = text + "\n\n" + url;
    fallback.hidden = true;
    if (typeof navigator.share === "function") {
      try {
        await navigator.share({title: reference + " · Bíblia de Bolso", text, url});
        return;
      } catch (error) {
        // Fechar o menu de compartilhamento é uma escolha da pessoa.
        if (error.name === "AbortError") return;
      }
    }
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(content);
        window.dispatchEvent(new CustomEvent("site:toast", {
          detail: {message: reference + " e o link foram copiados."}
        }));
        return;
      } catch {
        // Alguns navegadores embarcados permitem selecionar e copiar à mão.
      }
    }
    field.value = content;
    fallback.hidden = false;
    field.focus();
    field.select();
  });

  fallback.querySelector("[data-close-share]").addEventListener("click", () => {
    fallback.hidden = true;
    button.focus();
  });
  draw.addEventListener("click", () => { fallback.hidden = true; });

  // Salvar como imagem: desenha o versículo num cartão 1080×1350 com as cores
  // do tema atual. Em celulares abre o menu de compartilhar; no computador baixa o PNG.
  const imageButton = document.querySelector("[data-share-image]");
  if (imageButton && document.createElement("canvas").getContext) {
    imageButton.hidden = false;
    const render = (verse, reference) => window.BibliaVerseCard(verse, reference);
    imageButton.addEventListener("click", async () => {
      const reference = document.querySelector("#verse-reference").textContent.trim();
      const verse = verseElement.textContent.trim();
      imageButton.setAttribute("aria-busy", "true");
      try {
        const blob = await render(verse, reference);
        const file = new File([blob], reference.replace(/[^\p{L}\p{N}]+/gu, "-") + ".png", {type: "image/png"});
        if (navigator.canShare?.({files: [file]})) {
          try { await navigator.share({files: [file], title: reference}); return; }
          catch (error) { if (error.name === "AbortError") return; }
        }
        const link = Object.assign(document.createElement("a"), {href: URL.createObjectURL(file), download: file.name});
        document.body.append(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(link.href), 4000);
        window.dispatchEvent(new CustomEvent("site:toast", {detail: {message: "Imagem de " + reference + " salva."}}));
      } finally { imageButton.removeAttribute("aria-busy"); }
    });
  }

  // Mais ações: copiar, WhatsApp e ouvir só o versículo. Sempre leem o versículo que está na tela agora.
  const current = () => ({
    reference: document.querySelector("#verse-reference").textContent.trim(),
    verse: verseElement.textContent.trim(),
    url: new URL(document.querySelector("#bible-link").pathname, button.dataset.publicOrigin || window.location.origin).href
  });
  const toast = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));
  const copyButton = document.querySelector("[data-verse-copy]");
  if (copyButton && navigator.clipboard?.writeText) {
    copyButton.hidden = false;
    copyButton.addEventListener("click", async () => {
      const c = current();
      try { await navigator.clipboard.writeText(c.verse + "\n— " + c.reference); toast(c.reference + " copiado."); }
      catch { toast("Não consegui copiar. Use Compartilhar."); }
    });
  }
  document.querySelector("[data-verse-whatsapp]")?.addEventListener("click", () => {
    const c = current();
    const text = "“" + c.verse + "”\n— " + c.reference + "\n\n" + c.url;
    window.open("https://wa.me/?text=" + encodeURIComponent(text), "_blank", "noopener");
  });
  const listenButton = document.querySelector("[data-verse-listen]");
  if (listenButton) {
    listenButton.hidden = false;
    let audio = null;
    const stop = () => {
      if (audio) { audio.pause(); audio.removeAttribute("src"); audio.load(); audio = null; }
      if ("speechSynthesis" in window) speechSynthesis.cancel();
      listenButton.setAttribute("aria-pressed", "false");
      listenButton.querySelector("span").textContent = "Ouvir";
    };
    window.addEventListener("biblia:background", stop);        // aba em segundo plano: a leitura em voz alta para
    const device = text => {
      if (!("speechSynthesis" in window)) { toast("A leitura em voz alta não está disponível agora."); stop(); return; }
      const speech = new SpeechSynthesisUtterance(text);
      speech.lang = "pt-BR"; speech.rate = .92; speech.onend = speech.onerror = stop;
      speechSynthesis.speak(speech);
    };
    // 1) narração pronta do capítulo, só o trecho do versículo; 2) voz gerada (/api/voz/fluxo); 3) voz do aparelho.
    const narrationBase = (listenButton.dataset.narration || "").replace(/\/$/, "");
    let narrationIndex = null;
    const pad = n => String(n).padStart(3, "0");
    async function narratedSegment() {
      const box = verseElement;
      if (!narrationBase || !box.dataset.book) return null;
      try {
        if (!narrationIndex) narrationIndex = await fetch(narrationBase + "/index.json").then(r => r.ok ? r.json() : Promise.reject());
        const book = box.dataset.book, chapter = box.dataset.chapter, start = Number(box.dataset.start);
        if (!(narrationIndex[book] && narrationIndex[book][chapter])) return null;
        const base = narrationBase + "/" + book + "/" + pad(chapter);
        const meta = await fetch(base + ".json").then(r => r.ok ? r.json() : Promise.reject());
        const marks = meta.v || [];
        const at = marks.findIndex(m => m[0] === start);
        if (at < 0) return null;
        const from = marks[at][1], to = marks[at + 1] ? marks[at + 1][1] : meta.d;
        return {src: base + ".mp3", from, to};
      } catch { return null; }
    }
    listenButton.addEventListener("click", async () => {
      if (listenButton.getAttribute("aria-pressed") === "true") { stop(); return; }
      const c = current();
      listenButton.setAttribute("aria-pressed", "true");
      listenButton.querySelector("span").textContent = "Parar";
      const verseAtClick = verseElement.dataset.start + verseElement.dataset.chapter + verseElement.dataset.book;
      const piece = await narratedSegment();
      if (listenButton.getAttribute("aria-pressed") !== "true" || verseAtClick !== verseElement.dataset.start + verseElement.dataset.chapter + verseElement.dataset.book) return;
      if (piece) {
        audio = new Audio(piece.src);
        audio.addEventListener("loadedmetadata", () => { audio.currentTime = piece.from; }, {once: true});
        audio.addEventListener("timeupdate", () => { if (audio && audio.currentTime >= piece.to - .05) stop(); });
        audio.onended = stop;
        try { await audio.play(); return; } catch { if (audio) { audio.pause(); audio = null; } }
      }
      const id = document.querySelector("#study-link").pathname.split("/").pop();
      audio = new Audio("/api/voz/fluxo?parts=verso&verse=" + encodeURIComponent(id));
      audio.onended = stop;
      try { await audio.play(); } catch { if (audio) { stop(); listenButton.setAttribute("aria-pressed", "true"); device(c.verse + ". " + c.reference); } }
    });
    document.addEventListener("verse:changed", stop);
  }

  // Um toque fora dos ajustes ou Escape devolve a área de leitura à passagem.
  const settings = document.querySelector(".folio-appearance");
  document.addEventListener("click", event => {
    if (settings.open && !settings.contains(event.target)) settings.open = false;
  });
  settings.addEventListener("keydown", event => {
    if (event.key === "Escape" && settings.open) {
      settings.open = false;
      settings.querySelector("summary").focus();
    }
  });

  // Janela com as demais ações do versículo.
  const options = document.getElementById("options-panel");
  document.querySelector("[data-open-options]")?.addEventListener("click", () => options.showModal());
  options.addEventListener("click", event => {
    const box = options.getBoundingClientRect();
    const outside = event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
    if (event.target.closest("[data-dismiss]") || outside) options.close();
  });
})();
