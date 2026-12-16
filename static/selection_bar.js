/* Barra única de ações para o que a pessoa seleciona na Bíblia: grifar, anotar, estudar com IA,
   ouvir, compartilhar em imagem e favoritar. Vale para um versículo tocado ou para texto selecionado.
   Convidados veem as mesmas ações; as que salvam levam ao login e voltam para cá. */
(() => {
  "use strict";
  const bar = document.querySelector("[data-sel-bar]");
  if (!bar) return;
  const logged = bar.dataset.logged === "true";
  const refLabel = bar.querySelector("[data-sel-ref]");
  const toast = (message, error = false) => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message, error}}));
  const passages = () => Array.from(document.querySelectorAll("[data-select-passage][data-note-book]")).filter(a => !a.closest(".turning-sheet") && a.getClientRects().length);
  const insideVerses = node => (node && (node.nodeType === Node.TEXT_NODE ? node.parentElement : node))?.closest(".scripture-verses");
  let target = null, noteSelection = null, audio = null;

  const verseText = link => { const c = link.cloneNode(true); c.querySelectorAll("sup,.verse-tools").forEach(n => n.remove()); return c.textContent.replace(/\s+/g, " ").trim(); };
  const info = link => ({book: link.dataset.noteBook, name: link.dataset.noteBookName, chapter: Number(link.dataset.noteChapter),
    start: Number(link.dataset.noteStart), end: Number(link.dataset.noteEnd), id: link.dataset.verseId, text: verseText(link)});
  const label = t => t.name + " " + t.chapter + ":" + t.start + (t.end > t.start ? "–" + t.end : "");

  function fromSelection() {
    const selection = getSelection();
    if (!selection?.rangeCount || selection.isCollapsed) return null;
    const range = selection.getRangeAt(0);
    if (!insideVerses(range.startContainer) || !insideVerses(range.endContainer)) return null;
    const hit = passages().filter(link => range.intersectsNode(link));
    if (!hit.length) return null;
    const list = hit.map(info);
    if (!list.every(t => t.book === list[0].book && t.chapter === list[0].chapter)) return null;
    const first = list[0], last = list.at(-1);
    return {book: first.book, name: first.name, chapter: first.chapter, start: first.start, end: last.end, id: first.id,
      text: selection.toString().replace(/\s+/g, " ").trim() || list.map(t => t.text).join(" "), partial: true};
  }
  function fromVerse() {
    const link = document.querySelector(".bible-selected [data-select-passage]");
    return link ? info(link) : null;
  }
  function refresh() {
    const next = fromSelection() || fromVerse();
    if (!next || document.querySelector("dialog[open]")) { hide(); return; }
    target = next;
    refLabel.textContent = label(next);
    bar.hidden = false;
    document.documentElement.classList.add("sel-open");
  }
  function hide() {
    bar.hidden = true; target = null;
    document.documentElement.classList.remove("sel-open");
    stopAudio();
  }
  let frame = 0;
  const queue = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; refresh(); }); };
  document.addEventListener("selectionchange", queue);
  document.addEventListener("bible:opened", queue);
  window.addEventListener("bible:selection", event => { noteSelection = event.detail || null; });
  document.addEventListener("click", event => { if (event.target.closest("[data-select-passage]")) setTimeout(queue, 60); });
  document.addEventListener("keydown", event => { if (event.key === "Escape" && !bar.hidden && !document.querySelector("dialog[open],details[open]")) { getSelection()?.removeAllRanges(); hide(); } });
  bar.addEventListener("pointerdown", event => event.preventDefault());      // não desfaz a seleção ao tocar nos botões
  queue();

  const needLogin = () => { toast("Entre para guardar isso na sua conta."); location.assign(bar.dataset.login + "?next=" + encodeURIComponent(location.pathname + location.search)); };
  const uuid = () => crypto.randomUUID ? crypto.randomUUID()
    : "xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx".replace(/x/g, () => Math.floor(Math.random() * 16).toString(16));
  const stopAudio = () => {
    if (audio) { audio.pause(); audio = null; }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    bar.querySelector('[data-sel="listen"]').setAttribute("aria-pressed", "false");
  };
  window.addEventListener("biblia:background", stopAudio);

  const actions = {
    async highlight() {
      if (!logged) return needLogin();
      const sel = noteSelection && noteSelection.book === target.book && noteSelection.chapter === target.chapter ? noteSelection : null;
      const payload = {book: target.book, chapter: target.chapter, start_verse: target.start, end_verse: target.end, color: "gold",
        title: "", body: "", request_id: uuid(),
        start_offset: sel && sel.start_offset != null ? sel.start_offset : null, end_offset: sel && sel.end_offset != null ? sel.end_offset : null};
      const response = await fetch(bar.dataset.notes, {method: "POST", headers: {"Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": bar.dataset.csrf}, body: JSON.stringify(payload)});
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw Error(result.message || "Não foi possível grifar.");
      document.dispatchEvent(new Event("bible:notes-changed"));
      getSelection()?.removeAllRanges();
      toast(label(target) + " grifado.");
    },
    note() {
      if (!logged) return needLogin();
      const button = document.querySelector("[data-note-selection]");
      if (noteSelection && button && !button.disabled) { button.click(); return; }
      document.querySelector(".bible-selected [data-note-create]")?.click();
    },
    study() {
      location.assign(bar.dataset.study.replace(/0$/, target.id));
    },
    async listen() {
      const button = bar.querySelector('[data-sel="listen"]');
      if (button.getAttribute("aria-pressed") === "true") { stopAudio(); return; }
      stopAudio(); button.setAttribute("aria-pressed", "true");
      const device = () => {
        if (!("speechSynthesis" in window)) { toast("A leitura em voz alta não está disponível agora.", true); stopAudio(); return; }
        const speech = new SpeechSynthesisUtterance(target.text + ". " + label(target));
        speech.lang = "pt-BR"; speech.onend = () => button.setAttribute("aria-pressed", "false");
        speechSynthesis.speak(speech);
      };
      if (target.start !== target.end || target.partial || !target.id) { device(); return; }
      audio = new Audio(bar.dataset.voice + "?parts=verso&verse=" + encodeURIComponent(target.id));
      audio.addEventListener("ended", () => button.setAttribute("aria-pressed", "false"));
      audio.addEventListener("error", () => { audio = null; device(); }, {once: true});
      try { await audio.play(); } catch { audio = null; device(); }
    },
    async image() {
      if (!window.BibliaVerseCard) return toast("O cartão ainda está carregando. Tente de novo.", true);
      const reference = label(target), blob = await window.BibliaVerseCard(target.text, reference);
      const file = new File([blob], reference.replace(/[^\p{L}\p{N}]+/gu, "-") + ".png", {type: "image/png"});
      if (navigator.canShare?.({files: [file]})) {
        try { await navigator.share({files: [file], title: reference}); return; } catch (error) { if (error.name === "AbortError") return; }
      }
      const link = Object.assign(document.createElement("a"), {href: URL.createObjectURL(file), download: file.name});
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 4000);
      toast("Imagem de " + reference + " salva.");
    },
    async favorite() {
      if (!logged) return needLogin();
      const body = new FormData(); body.append("csrf_token", bar.dataset.csrf);
      const response = await fetch(bar.dataset.favorite.replace(/0$/, target.id), {method: "POST", body, headers: {Accept: "application/json"}});
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.saved) throw Error(result.message || "Não foi possível favoritar.");
      toast(result.message);
    },
    close() { getSelection()?.removeAllRanges(); hide(); },
  };
  bar.addEventListener("click", async event => {
    const button = event.target.closest("[data-sel]");
    if (!button || !target && button.dataset.sel !== "close") return;
    button.setAttribute("aria-busy", "true");
    try { await actions[button.dataset.sel](); }
    catch (error) { toast(error instanceof TypeError ? "Não foi possível conectar. Tente novamente." : error.message, true); }
    finally { button.removeAttribute("aria-busy"); }
  });
})();
