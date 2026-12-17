// Nota de estudo por versículo: busca o texto pronto, mostra com efeito de digitação e lê em voz alta.
(() => {
  const SECTIONS = [["contexto", "Contexto"], ["significado", "O que significa"], ["aplicacao", "Para a vida"], ["reflexao", "Para refletir"]];
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const cache = new Map();
  const THINK_MS = 5000;
  const THINK_STEPS = ["Lendo o versículo…", "Buscando o contexto do livro…", "Pensando no que significa…", "Ligando à vida de hoje…", "Escrevendo a nota…"];
  document.querySelectorAll("[data-aic]").forEach(start);

  function start(root) {
    const body = root.querySelector("[data-aic-body]");
    const listen = root.querySelector("[data-aic-listen]");
    const label = root.querySelector("[data-aic-label]");
    let run = 0, audio = null, audioUrl = null, speaking = false;

    function stopVoice() {
      if (audio) { audio.pause(); audio.removeAttribute("src"); audio.load(); audio = null; }
      if (audioUrl) { URL.revokeObjectURL(audioUrl); audioUrl = null; }
      if ("speechSynthesis" in window) speechSynthesis.cancel();
      speaking = false;
      listen.setAttribute("aria-pressed", "false");
      listen.querySelector("span").textContent = "Ouvir";
    }
    const wait = ms => new Promise(r => setTimeout(r, ms));

    async function type(el, text, token) {
      if (reduced) { el.textContent = text; return; }
      const words = text.split(/(\s+)/);
      let shown = "";
      for (const piece of words) {
        if (token !== run) return;
        shown += piece;
        el.textContent = shown;
        if (/\S/.test(piece)) await wait(piece.length > 7 ? 38 : 26);
      }
    }

    async function show(id) {
      const token = ++run;
      stopVoice();
      root.dataset.verseId = id;
      root.querySelectorAll("[data-aic-chat]").forEach(a => { a.href = `/estudar/${id}?voz=1`; });
      // A região é anunciada pelo leitor de tela. Enquanto a nota "pensa" e aparece palavra por palavra,
      // aria-busy segura o anúncio, que sai uma vez só com o texto inteiro.
      body.setAttribute("aria-busy", "true");
      body.innerHTML = '<div class="aic-thinking" data-aic-thinking><i></i><i></i><i></i><span>Lendo o versículo…</span></div>';
      const began = performance.now();
      let data = cache.get(id);
      try {
        if (!data) {
          const response = await fetch(`/api/contexto/${id}`);
          if (!response.ok) throw Error();
          data = await response.json();
          cache.set(id, data);
        }
      } catch { if (token === run) { body.innerHTML = '<p class="aic-error">Não foi possível carregar a nota agora.</p>'; body.setAttribute("aria-busy", "false"); } return; }
      if (token !== run) return;
      // "Pensando": 5 s antes de a nota começar a aparecer, contados desde o clique (a busca já faz parte da espera).
      // Um toque na animação pula a espera.
      const thinkingMs = data.ai ? THINK_MS : 700;
      const note = body.querySelector("[data-aic-thinking] span");
      let skipped = false;
      body.firstElementChild?.addEventListener("click", () => { skipped = true; }, {once: true});
      let step = 0;
      while (!skipped && token === run && performance.now() - began < thinkingMs) {
        if (note && data.ai) note.textContent = THINK_STEPS[Math.min(THINK_STEPS.length - 1, Math.floor((performance.now() - began) / (thinkingMs / THINK_STEPS.length)))];
        await wait(120);
      }
      if (token !== run) return;
      root.dataset.ai = data.ai ? "1" : "0";
      label.textContent = data.ai ? "Nota de estudo" : "Sobre o livro";
      root.querySelector(".aic-tag small").hidden = !data.ai;
      root.querySelector(".aic-foot").hidden = !data.ai;
      body.innerHTML = "";
      if (data.titulo && data.ai) {
        const title = document.createElement("h3"); title.className = "aic-title"; body.append(title);
        await type(title, data.titulo, token);
      }
      const skip = () => { run++; render(data); };
      body.addEventListener("click", skip, {once: true});
      for (const [key, name] of SECTIONS) {
        if (!data[key]) continue;
        const block = document.createElement("div"); block.className = "aic-block";
        const heading = document.createElement("strong"); heading.textContent = data.ai ? name : "";
        const paragraph = document.createElement("p"); paragraph.className = "aic-caret";
        if (data.ai) block.append(heading);
        block.append(paragraph); body.append(block);
        await type(paragraph, data[key], token);
        paragraph.classList.remove("aic-caret");
        if (token !== run) return;
      }
      body.removeEventListener("click", skip);
      body.setAttribute("aria-busy", "false");
    }

    function render(data) {
      body.innerHTML = "";
      body.setAttribute("aria-busy", "false");
      if (data.titulo && data.ai) { const t = document.createElement("h3"); t.className = "aic-title"; t.textContent = data.titulo; body.append(t); }
      for (const [key, name] of SECTIONS) {
        if (!data[key]) continue;
        const block = document.createElement("div"); block.className = "aic-block";
        if (data.ai) { const h = document.createElement("strong"); h.textContent = name; block.append(h); }
        const p = document.createElement("p"); p.textContent = data[key]; block.append(p); body.append(block);
      }
    }

    function browserVoice(text) {
      if (!("speechSynthesis" in window)) return false;
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = "pt-BR"; utterance.rate = 0.95;
      utterance.onend = utterance.onerror = stopVoice;
      if (window.BibliaVoice) window.BibliaVoice.hush();
      speechSynthesis.speak(utterance);
      return true;
    }

    listen.addEventListener("click", async () => {
      if (speaking) { stopVoice(); return; }
      const id = root.dataset.verseId;
      speaking = true;
      listen.setAttribute("aria-pressed", "true");
      listen.querySelector("span").textContent = "Parar";
      try {
        // Em fluxo: o som começa quando chegam os primeiros bytes.
        audio = new Audio("/api/voz/fluxo?verse=" + Number(id));
        if (window.BibliaVoice) window.BibliaVoice(audio, stopVoice);
        audio.onended = stopVoice;
        try { await audio.play(); }
        catch {
          if (!speaking) return;
          const response = await fetch("/api/voz/falar", {method: "POST", headers: {"Content-Type": "application/json", "X-CSRF-Token": root.dataset.token},
                                                         body: JSON.stringify({verse_id: Number(id)})});
          if (!speaking) return;
          if (!response.ok) throw Error(String(response.status));
          const blob = await response.blob();
          if (!speaking) return;
          audioUrl = URL.createObjectURL(blob);
          audio = new Audio(audioUrl);
          if (window.BibliaVoice) window.BibliaVoice(audio, stopVoice);
          audio.onended = stopVoice;
          await audio.play();
        }
      } catch (error) {
        // Sem voz do servidor, usamos a voz do aparelho com o mesmo conteúdo.
        const data = cache.get(id);
        if (!speaking) return;
        const text = data ? [data.reference, data.text, ...(data.ai ? SECTIONS.map(([k]) => data[k]) : [data.contexto])].filter(Boolean).join(". ") : "";
        if (!text || !browserVoice(text)) stopVoice();
        else window.dispatchEvent(new CustomEvent("site:toast", {detail: {message: error && error.message === "401"
          ? "Usando a voz do aparelho. Entre na sua conta para ouvir com a voz natural."
          : "Usando a voz do aparelho. A voz natural está indisponível agora."}}));
      }
    });

    document.addEventListener("verse:changed", event => show(event.detail.id));
    show(root.dataset.verseId);
  }
})();
