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
    const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    const wrap = (ctx, text, width) => {
      const lines = []; let line = "";
      for (const word of text.split(/\s+/)) {
        const test = line ? line + " " + word : word;
        if (line && ctx.measureText(test).width > width) { lines.push(line); line = word; } else line = test;
      }
      if (line) lines.push(line);
      return lines;
    };
    const render = async (verse, reference) => {
      try { await Promise.all([document.fonts.load('500 60px Baskervville'), document.fonts.load('600 30px "DM Sans"')]); } catch {}
      const W = 1080, H = 1350, M = 110;
      const canvas = Object.assign(document.createElement("canvas"), {width: W, height: H});
      const ctx = canvas.getContext("2d");
      const night = document.documentElement.dataset.theme === "night";
      const bg = css(night ? "--bg" : "--surface"), ink = css("--ink"), gold = css("--gold"), forest = css("--forest");
      ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);
      const top = ctx.createLinearGradient(0, 0, 0, 330);
      top.addColorStop(0, forest); top.addColorStop(1, "rgba(0,0,0,0)");
      ctx.globalAlpha = night ? .9 : 1; ctx.fillStyle = top; ctx.fillRect(0, 0, W, 330); ctx.globalAlpha = 1;
      ctx.strokeStyle = gold; ctx.globalAlpha = .55; ctx.lineWidth = 3; ctx.strokeRect(44, 44, W - 88, H - 88); ctx.globalAlpha = 1;
      ctx.fillStyle = css("--on-forest"); ctx.font = '600 28px "DM Sans", sans-serif'; ctx.textAlign = "center";
      if ("letterSpacing" in ctx) ctx.letterSpacing = "6px";
      ctx.fillText("BÍBLIA DE BOLSO", W / 2, 120);
      if ("letterSpacing" in ctx) ctx.letterSpacing = "0px";
      ctx.fillStyle = gold; ctx.globalAlpha = .35; ctx.font = '400 340px Baskervville, Georgia, serif'; ctx.textAlign = "left";
      ctx.fillText("\u201C", M - 20, 560); ctx.globalAlpha = 1;
      let size = 76, lines;
      for (; size >= 38; size -= 2) {
        ctx.font = "500 " + size + "px Baskervville, Georgia, serif";
        lines = wrap(ctx, verse, W - 2 * M);
        if (lines.length * size * 1.3 <= 700) break;
      }
      const block = lines.length * size * 1.3;
      let y = Math.max(430, 330 + (760 - block) / 2 + size);
      ctx.fillStyle = ink; ctx.textAlign = "left";
      for (const line of lines) { ctx.fillText(line, M, y); y += size * 1.3; }
      y += 30;
      ctx.fillStyle = gold; ctx.fillRect(M, y - 14, 70, 3);
      ctx.font = 'italic 500 44px Baskervville, Georgia, serif';
      ctx.fillText(reference, M + 96, y);
      ctx.fillStyle = css("--muted"); ctx.font = '500 26px "DM Sans", sans-serif'; ctx.textAlign = "center";
      ctx.fillText("bibliadebolso.com", W / 2, H - 92);
      return new Promise(resolve => canvas.toBlob(resolve, "image/png"));
    };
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

  // Um toque fora dos ajustes ou Escape devolve a área de leitura à passagem.
  const settings = document.querySelector(".folio .appearance");
  document.addEventListener("click", event => {
    if (settings.open && !settings.contains(event.target)) settings.open = false;
  });
  settings.addEventListener("keydown", event => {
    if (event.key === "Escape" && settings.open) {
      settings.open = false;
      settings.querySelector("summary").focus();
    }
  });
})();
