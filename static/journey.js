/* Jornada: ouvir, copiar, marcar leitura, quiz e memorização.
   Tudo funciona sem JavaScript como leitura. O JS acrescenta a interação. */
(() => {
  "use strict";
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const toast = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));
  const post = (url, body, raw = false) => fetch(url, {
    method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf()},
    body: JSON.stringify(body)
  }).then(r => { if (raw) return r; if (!r.ok) throw new Error(r.status); return r.json(); });
  const el = (tag, attrs = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), attrs);
    for (const kid of kids) node.append(kid);
    return node;
  };
  const norm = s => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]/g, "");
  const seeded = seed => { let x = seed || 1; return () => (x = (x * 1664525 + 1013904223) % 4294967296) / 4294967296; };

  // Ouvir: voz neural do servidor (ElevenLabs/OpenAI). Se ela estiver indisponível, usa a voz do aparelho.
  const speakButtons = [...document.querySelectorAll("[data-speak]")];
  let playing = null;   // {button, audio, url}
  const stopSpeaking = () => {
    if (playing) {
      if (playing.audio) { playing.audio.pause(); playing.audio.removeAttribute("src"); playing.audio.load(); }
      if (playing.url) URL.revokeObjectURL(playing.url);
      playing.button.setAttribute("aria-pressed", "false");
      playing = null;
    }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    speakButtons.forEach(b => b.setAttribute("aria-pressed", "false"));
  };
  const deviceVoice = (button, text, needsLogin) => {
    if (!("speechSynthesis" in window)) { toast("A leitura em voz alta não está disponível agora."); return; }
    const speech = new SpeechSynthesisUtterance(text);
    speech.lang = "pt-BR"; speech.rate = .92;
    const voice = speechSynthesis.getVoices().find(v => v.lang === "pt-BR");
    if (voice) speech.voice = voice;
    speech.onend = speech.onerror = stopSpeaking;
    button.setAttribute("aria-pressed", "true");
    playing = {button};
    if (window.BibliaVoice) window.BibliaVoice.hush();
    speechSynthesis.speak(speech);
    // 401: visitante sem conta só ouve o que já está gravado; a voz natural nova pede a conta.
    toast(needsLogin ? "Usando a voz do aparelho. Entre na sua conta para ouvir com a voz natural."
                     : "Usando a voz do aparelho. A voz natural está indisponível agora.");
  };
  speakButtons.forEach(button => {
    button.hidden = false;
    // Versículo com narração gravada: já busca o trecho para tocar na hora do toque.
    const narration = () => button.dataset.speakVerse && window.verseNarration ? window.verseNarration(button.dataset.speakVerse) : null;
    narration();
    button.addEventListener("click", async () => {
      if (button.getAttribute("aria-pressed") === "true") { stopSpeaking(); return; }
      stopSpeaking();
      button.setAttribute("aria-pressed", "true");
      playing = {button};
      const text = [...document.querySelectorAll(button.dataset.speak)].map(n => n.textContent.trim()).join(". ");
      const entry = narration();
      const clip = entry ? (entry.done ? entry.clip : await entry.promise) : null;
      if (!playing || playing.button !== button) return;
      if (clip) {
        const audio = window.verseClipAudio(clip, stopSpeaking);
        playing.audio = audio;
        try { await audio.play(); return; }
        catch { if (!playing || playing.button !== button) return; audio.pause(); playing.audio = null; }
      }
      try {
        if (!button.dataset.speakToken) throw new Error("sem texto assinado");
        // O áudio começa a tocar assim que chegam os primeiros bytes (GET em fluxo): sem esperar o arquivo inteiro.
        const audio = new Audio("/api/voz/fluxo?t=" + encodeURIComponent(button.dataset.speakToken));
        if (window.BibliaVoice) window.BibliaVoice(audio, stopSpeaking);
        playing.audio = audio;
        audio.onended = stopSpeaking;
        try { await audio.play(); }
        catch (error) {
          if (!playing || playing.button !== button) return;
          // Alguns navegadores (iOS) não tocam fluxo sem tamanho: cai no modo de arquivo inteiro.
          const response = await post("/api/voz/texto", {token: button.dataset.speakToken}, true);
          if (!response.ok) throw new Error(String(response.status));
          const blob = await response.blob();
          if (!playing || playing.button !== button) return;
          playing.url = URL.createObjectURL(blob);
          playing.audio = new Audio(playing.url);
          if (window.BibliaVoice) window.BibliaVoice(playing.audio, stopSpeaking);
          playing.audio.onended = stopSpeaking;
          await playing.audio.play();
        }
        audio.onerror = () => { if (playing && playing.button === button && audio.currentTime === 0) { stopSpeaking(); deviceVoice(button, text); } };
      } catch (error) {
        if (playing && playing.button === button) { playing = null; deviceVoice(button, text, error && error.message === "401"); }
      }
    });
  });
  window.addEventListener("pagehide", stopSpeaking);

  document.querySelectorAll("[data-select-all]").forEach(i => i.addEventListener("focus", () => i.select()));
  document.querySelectorAll("[data-copy]").forEach(b => b.addEventListener("click", async () => {
    const input = document.querySelector(b.dataset.copy);
    try { await navigator.clipboard.writeText(input.value); toast("Copiado."); }
    catch { input.select(); }
  }));
  const share = async (text, card) => {
    if (window.shareSheet) { window.shareSheet({...(card || {}), message: text}); return; }
    if (navigator.share) { try { await navigator.share({text}); return; } catch (e) { if (e.name === "AbortError") return; } }
    try { await navigator.clipboard.writeText(text); toast("Resultado copiado."); } catch { prompt("Copie:", text); }
  };
  document.querySelectorAll("[data-share-text]").forEach(b => b.addEventListener("click", () => share(b.dataset.shareText)));

  // Li hoje
  document.querySelector("[data-mark-read]")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await post("/hoje/li", {});
      toast(result.gained ? "Leitura registrada: +" + result.gained + " pontos." : "Leitura já registrada hoje.");
      // Sem recarregar: no Início, recarregar sortearia outro versículo.
      const badge = document.createElement("span");
      badge.className = "done-badge";
      badge.textContent = "✓ Lido hoje";
      button.replaceWith(badge);
      const quest = document.querySelector('[data-quest="read"]');
      if (quest && !quest.classList.contains("is-done")) {
        quest.classList.add("is-done");
        const ring = document.querySelector(".hoje-quests .ring, .hoje-glance .ring");
        const label = ring?.querySelector("strong");
        const n = label ? Math.min(3, parseInt(label.textContent, 10) + 1) : 0;
        if (label) { label.textContent = n + "/3"; ring.style.setProperty("--p", Math.round(n * 100 / 3)); }
      }
    } catch { button.disabled = false; toast("Não foi possível registrar agora."); }
  });

  // Adicionar ao baralho sem sair da página. Por delegação: a Bíblia troca de folha sem recarregar.
  document.addEventListener("submit", async event => {
    const form = event.target.closest?.("form[data-memo-add]");
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const response = await fetch(form.action, {
        method: "POST", credentials: "same-origin", body: new FormData(form),
        headers: {"X-Requested-With": "fetch"}
      });
      const data = await response.json();
      button.textContent = data.added ? "No baralho ✓" : "Já no baralho";
      if (data.added) { toast("Versículo guardado para memorizar: +5 pontos."); window.dispatchEvent(new CustomEvent("biblia:sound", {detail: "spark"})); }
    } catch { button.disabled = false; form.submit(); }
  });

  // Copiar um versículo (texto e referência) declarado no HTML: data-copy-verse="texto — referência"
  document.addEventListener("click", async event => {
    const button = event.target.closest?.("[data-copy-verse]");
    if (!button) return;
    try { await navigator.clipboard.writeText(button.dataset.copyVerse); toast("Versículo copiado."); }
    catch { prompt("Copie:", button.dataset.copyVerse); }
  });

  // Memorizar o versículo que está na tela da página inicial
  document.querySelector("[data-memo-current]")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    const id = document.querySelector("[data-favorite-form]")?.dataset.verseId;
    if (!id) return;
    button.disabled = true;
    const body = new FormData();
    body.set("verse_id", id); body.set("csrf_token", csrf());
    try {
      const data = await (await fetch("/memorizar/adicionar", {method: "POST", credentials: "same-origin", body, headers: {"X-Requested-With": "fetch"}})).json();
      toast(data.added ? "Versículo guardado para memorizar: +5 pontos." : "Este versículo já está no seu baralho.");
      if (data.added) window.dispatchEvent(new CustomEvent("biblia:sound", {detail: "spark"}));
    } catch { toast("Não foi possível guardar agora."); }
    button.disabled = false;
  });

  // ───── Quiz ─────
  const quiz = document.getElementById("quiz-root");
  if (quiz) {
    const questions = JSON.parse(document.getElementById("quiz-data").textContent);
    const stage = document.getElementById("quiz-stage"), dots = document.getElementById("quiz-dots");
    const answers = [];
    dots.replaceChildren(...questions.map(() => el("i")));
    const show = index => {
      [...dots.children].forEach((d, i) => d.className = i < index ? "is-ok" : i === index ? "is-now" : "");
      const q = questions[index];
      const text = el("p", {className: "question-text"});
      q.text.split("_____").forEach((part, i, all) => { text.append(part); if (i < all.length - 1) text.append(el("mark", {textContent: "_____"})); });
      const list = el("div", {className: "options", role: "group", ariaLabel: q.prompt});
      q.options.forEach((option, i) => {
        const button = el("button", {type: "button", className: "option"}, el("kbd", {textContent: "ABCD"[i]}), option);
        button.addEventListener("click", () => {
          list.querySelectorAll("button").forEach(b => b.disabled = true);
          button.classList.add("is-picked");
          answers.push(option);
          setTimeout(() => index + 1 < questions.length ? show(index + 1) : finish(), 380);
        });
        list.append(button);
      });
      stage.replaceChildren(el("p", {className: "tag", textContent: "Pergunta " + (index + 1) + " de " + questions.length}),
                            el("h2", {textContent: q.prompt, style: "margin-top:.7rem"}), text, list);
      stage.querySelector("h2").focus?.();
    };
    const finish = async () => {
      stage.replaceChildren(el("p", {className: "muted", textContent: "Conferindo suas respostas…"}));
      try {
        const data = await post(quiz.dataset.url, {answers});
        [...dots.children].forEach((d, i) => d.className = data.results[i].ok ? "is-ok" : "is-bad");
        const review = el("div", {className: "review"}, ...data.results.map((r, i) =>
          el("p", {className: r.ok ? "is-ok" : "is-bad", textContent: (i + 1) + ". " + (r.ok ? "Acertou" : "Resposta: " + r.answer) + " — " + r.reference})));
        const actions = el("div", {className: "btn-row", style: "justify-content:center"});
        const shareButton = el("button", {type: "button", className: "button", textContent: "Compartilhar resultado"});
        shareButton.addEventListener("click", () => share(data.share, {kind: "Quiz do dia", url: "/quiz", title: "Acertei " + data.score + " de 5 no Quiz do dia", text: data.grid}));
        actions.append(shareButton, el("a", {className: "button secondary", href: "/memorizar", textContent: "Memorizar agora"}));
        stage.replaceChildren(el("div", {className: "pop", style: "text-align:center"},
          el("p", {className: "result-score", textContent: data.score + "/5"}),
          el("p", {className: "result-grid", textContent: data.grid}),
          el("p", {className: "muted", textContent: data.counted ? "+" + data.xp + " pontos" + (data.xp ? "" : "") : "Resultado já registrado hoje."}),
          actions), review);
      } catch { stage.replaceChildren(el("p", {textContent: "Não foi possível conferir agora. Atualize a página e tente de novo."})); }
    };
    show(0);
  }

  // ───── Memorização ─────
  const memo = document.getElementById("memo-root");
  if (memo) {
    const cards = JSON.parse(document.getElementById("memo-data").textContent);
    const guest = memo.dataset.guest === "true";
    const stage = document.getElementById("memo-stage"), bar = document.getElementById("memo-bar");
    let position = 0, gained = 0;
    const GRADES = [["again", "Errei", "amanhã"], ["hard", "Difícil", "em breve"], ["good", "Bom", "mais adiante"], ["easy", "Fácil", "bem adiante"]];
    const next = () => {
      bar.style.width = (100 * position / cards.length) + "%";
      if (position >= cards.length) {
        stage.replaceChildren(el("div", {className: "pop", style: "text-align:center"},
          el("h2", {textContent: "Sessão concluída"}),
          el("p", {className: "muted", textContent: guest ? "Entre na sua conta para guardar o progresso." : "+" + gained + " pontos hoje. As próximas revisões já foram agendadas."}),
          el("div", {className: "btn-row", style: "justify-content:center"},
            el("a", {className: "button", href: "/hoje", textContent: "Voltar para Hoje"}),
            (() => { const b = el("button", {type: "button", className: "button secondary", textContent: "Compartilhar"});
              const title = "Revisei " + cards.length + (cards.length === 1 ? " versículo" : " versículos") + " de memória";
              b.addEventListener("click", () => share(title + " · bibliadebolso.com", {kind: "Memorizar", url: "/memorizar", title, text: cards.map(c => c.reference).slice(0, 6).join(" · ")}));
              return b; })())));
        return;
      }
      practice(cards[position]);
    };
    const rate = async (card, grade) => {
      if (!guest) {
        try { const r = await post(memo.dataset.rateUrl, {verse_id: card.id, grade}); gained += r.xp; }
        catch { toast("Não foi possível salvar esta revisão."); }
      }
      window.dispatchEvent(new CustomEvent("biblia:sound", {detail: grade >= 3 ? "chime" : "flip"}));
      position += 1; next();
    };
    const practice = card => {
      const tokens = card.text.split(/(\s+)/);
      const words = tokens.map((t, i) => ({t, i})).filter(x => !/^\s+$/.test(x.t));
      const level = card.box <= 1 ? .3 : card.box <= 3 ? .6 : 1;
      const rng = seeded(card.id * 31 + card.box);
      const candidates = words.filter(w => norm(w.t).length >= 4);
      const pool = (candidates.length >= 3 ? candidates : words).slice();
      const wanted = level === 1 ? pool.length : Math.max(2, Math.round(pool.length * level));
      const hidden = new Set(pool.sort(() => rng() - .5).slice(0, wanted).map(w => w.i));
      const blanks = [];
      const line = el("p", {className: "memo-verse"});
      let mistakes = 0, filled = 0;
      const header = el("p", {className: "tag", textContent: card.reference});
      const finishRow = () => {
        const suggestion = mistakes === 0 ? 2 : mistakes <= 2 ? 1 : 0;
        const row = el("div", {className: "rate-row"}, ...GRADES.map(([grade, label, hint], i) => {
          const b = el("button", {type: "button"}, label, el("small", {textContent: hint}));
          if (i === suggestion) b.style.borderColor = "var(--gold)";
          b.addEventListener("click", () => rate(card, grade));
          return b;
        }));
        stage.append(el("p", {className: "muted", textContent: "Como foi?"}), row);
      };
      tokens.forEach((t, i) => {
        if (hidden.has(i) && level < 1) { const b = el("span", {className: "blank", textContent: t}); blanks.push({node: b, word: norm(t)}); line.append(b); }
        else if (level === 1) { line.append(t); }
        else line.append(t);
      });
      if (level === 1) {
        stage.replaceChildren(header, el("p", {className: "memo-hidden", textContent: "Recite o versículo de memória, em voz alta ou em silêncio."}));
        const reveal = el("button", {type: "button", className: "button", textContent: "Mostrar o versículo"});
        reveal.addEventListener("click", () => { stage.replaceChildren(header, line); finishRow(); });
        stage.append(reveal);
        return;
      }
      blanks[0]?.node.classList.add("is-active");
      const bank = el("div", {className: "word-bank", role: "group", ariaLabel: "Palavras para completar"});
      const order = blanks.map(b => b.node.textContent).sort(() => rng() - .5);
      order.forEach(word => {
        const button = el("button", {type: "button", textContent: word});
        button.addEventListener("click", () => {
          const current = blanks[filled];
          if (!current) return;
          if (norm(word) === current.word) {
            current.node.classList.remove("is-active"); current.node.classList.add("is-filled");
            button.disabled = true; filled += 1;
            blanks[filled]?.node.classList.add("is-active");
            if (filled === blanks.length) { bank.remove(); finishRow(); }
          } else { mistakes += 1; button.classList.add("is-wrong"); setTimeout(() => button.classList.remove("is-wrong"), 320); }
        });
        bank.append(button);
      });
      stage.replaceChildren(header, line, el("p", {className: "muted", textContent: "Toque nas palavras, na ordem em que aparecem."}), bank);
    };
    next();
  }
})();
