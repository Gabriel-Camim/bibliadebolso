/* Jogos de memorização: relâmpago (60 s), monte o versículo e revele em partes.
   Tudo roda no navegador com os versículos que o servidor entregou; o placar só vai ao servidor para somar pontos. */
(() => {
  "use strict";
  const root = document.getElementById("game-root");
  const dataNode = document.getElementById("game-data");
  if (!root || !dataNode) return;
  const { pool, inDeck } = JSON.parse(dataNode.textContent);
  const menu = document.getElementById("game-menu"), stage = document.getElementById("game-stage");
  const guest = root.dataset.guest === "true";
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const deck = new Set(inDeck);
  const sound = name => window.dispatchEvent(new CustomEvent("biblia:sound", { detail: name }));
  const rand = n => Math.floor(Math.random() * n);
  const shuffle = list => { const a = [...list]; for (let i = a.length - 1; i > 0; i--) { const j = rand(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const clean = w => w.replace(/^[^\p{L}]+|[^\p{L}]+$/gu, "");
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const el = (tag, attrs = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), attrs);
    for (const kid of kids) if (kid != null) node.append(kid);
    return node;
  };
  const bestKey = "biblia.jogo.melhor";
  const store = () => (document.documentElement.dataset.cookies === "preferences" ? localStorage : sessionStorage);
  const readBest = () => { try { return JSON.parse(store().getItem(bestKey) || "{}"); } catch { return {}; } };
  const saveBest = (mode, score) => {
    const all = readBest(), old = all[mode] || 0;
    if (score > old) { all[mode] = score; try { store().setItem(bestKey, JSON.stringify(all)); } catch {} }
    return Math.max(old, score);
  };

  // Palavras que servem de lacuna: com 6 letras ou mais e fora das de ligação (a lista é a mesma do quiz).
  const LINK = new Set("porque quando então ainda também depois sobre entre contra desde mesmo muito todos todas nossa nosso vocês pelos pelas dentro durante enquanto embora assim aquele aquela aquilo ninguém nenhum nenhuma somente apenas".split(" "));
  const candidates = verse => verse.text.split(/\s+/).map((raw, index) => ({ raw, index, word: clean(raw) }))
    .filter(t => t.word.length >= 6 && !LINK.has(t.word.toLowerCase()) && t.index > 0);
  const bank = [...new Set(pool.flatMap(v => v.text.split(/\s+/).map(clean)).filter(w => w.length >= 6 && !LINK.has(w.toLowerCase())))];

  // Partes do versículo: corta nas vírgulas e pontos; se ficar curto demais, junta de novo por grupos de palavras.
  function chunks(text, want = 4) {
    let parts = text.split(/(?<=[,;:.!?])\s+/).map(s => s.trim()).filter(Boolean);
    if (parts.length < 3) {
      const words = text.split(/\s+/), size = Math.ceil(words.length / want);
      parts = []; for (let i = 0; i < words.length; i += size) parts.push(words.slice(i, i + size).join(" "));
    }
    while (parts.length > 6) { // junta as duas menores vizinhas
      let at = 0, min = 1e9;
      for (let i = 0; i < parts.length - 1; i++) { const s = parts[i].length + parts[i + 1].length; if (s < min) { min = s; at = i; } }
      parts.splice(at, 2, parts[at] + " " + parts[at + 1]);
    }
    return parts;
  }

  let queue = [];
  const nextVerse = () => { if (!queue.length) queue = shuffle(pool); return queue.pop(); };

  function show(...nodes) { menu.hidden = true; stage.hidden = false; stage.replaceChildren(...nodes); stage.scrollIntoView({ block: "nearest", behavior: reduce ? "auto" : "smooth" }); }
  function backToMenu() { stage.hidden = true; stage.replaceChildren(); menu.hidden = false; menu.querySelector("button")?.focus(); }

  const NAMES = { relampago: "Relâmpago", monte: "Monte o versículo", revele: "Revele em partes" };
  async function finish(mode, score, label) {
    const best = saveBest(mode, score);
    let note = "";
    if (!guest) {
      try {
        const res = await fetch(root.dataset.endUrl, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() }, body: JSON.stringify({ mode, score }) });
        const body = await res.json();
        note = body.xp ? `+${body.xp} pontos na sua jornada.` : (body.needed && score < body.needed ? `Faça ${body.needed} ou mais para somar pontos hoje.` : "Os pontos deste modo de hoje já foram somados.");
      } catch { note = ""; }
    } else note = "Entre na sua conta para somar pontos.";
    sound(score > 0 ? "chime" : "soft");
    show(el("h2", { textContent: label }), el("p", { className: "game-big", textContent: String(score) }),
      el("p", { className: "muted", textContent: `Seu melhor neste aparelho: ${best}. ${note}` }),
      el("div", { className: "btn-row" },
        el("button", { className: "button", type: "button", textContent: "Jogar de novo", onclick: () => start(mode) }),
        el("button", { className: "button secondary", type: "button", textContent: "Outros jogos", onclick: backToMenu }),
        window.shareSheet ? el("button", { className: "button secondary", type: "button", textContent: "Compartilhar", onclick: () => window.shareSheet({
          kind: "Jogo de memorização", url: "/memorizar/jogo", title: `${NAMES[mode] || "Jogo"}: ${label === "Tempo!" ? score + " acertos em 60 segundos" : label}`,
          message: `${NAMES[mode] || "Jogo"} · bibliadebolso.com\n${label === "Tempo!" ? score + " acertos em 60 segundos" : label}` }) }) : null));
  }

  /* ── Relâmpago ── */
  function relampago() {
    let score = 0, streak = 0, locked = false, over = false;
    const end = performance.now() + 60000;
    const clock = el("strong", { className: "game-clock", textContent: "60" });
    const points = el("span", { textContent: "0 acertos" });
    const verseBox = el("p", { className: "memo-verse" }), options = el("div", { className: "word-bank game-options" }), ref = el("p", { className: "muted game-ref" });
    show(el("div", { className: "game-bar" }, clock, points), verseBox, options, ref);
    const timer = setInterval(() => {
      const left = Math.max(0, Math.ceil((end - performance.now()) / 1000));
      clock.textContent = String(left);
      if (left <= 0) { over = true; clearInterval(timer); finish("relampago", score, "Tempo!"); }
    }, 250);
    function round() {
      let verse, picks;
      for (let tries = 0; tries < 20; tries++) { verse = nextVerse(); picks = candidates(verse); if (picks.length) break; }
      if (!picks.length) return round();
      const target = picks[rand(picks.length)];
      const wrong = shuffle(bank.filter(w => w.toLowerCase() !== target.word.toLowerCase() && Math.abs(w.length - target.word.length) <= 3)).slice(0, 3);
      const words = verse.text.split(/\s+/);
      words[target.index] = "_____" + target.raw.slice(target.raw.indexOf(target.word) + target.word.length);
      verseBox.textContent = words.join(" "); ref.textContent = verse.reference; locked = false;
      options.replaceChildren(...shuffle([target.word, ...wrong]).map(word => el("button", {
        type: "button", textContent: word, onclick: event => {
          if (locked || over) return; locked = true;
          const right = word.toLowerCase() === target.word.toLowerCase();
          event.currentTarget.classList.add(right ? "is-right" : "is-wrong");
          if (right) { score++; streak++; sound("spark"); }
          else { streak = 0; sound("soft"); [...options.children].find(b => b.textContent.toLowerCase() === target.word.toLowerCase())?.classList.add("is-right"); }
          points.textContent = `${score} ${score === 1 ? "acerto" : "acertos"}${streak >= 3 ? ` · sequência de ${streak}` : ""}`;
          setTimeout(() => { if (!over) round(); }, right ? 350 : 900);
        } })));
    }
    round();
  }

  /* ── Monte o versículo ── */
  function monte() {
    const rounds = 5; let n = 0, perfect = 0;
    function round() {
      const verse = nextVerse(), parts = chunks(verse.text);
      let placed = 0, errors = 0;
      const line = el("p", { className: "memo-verse game-line" }), tray = el("div", { className: "word-bank game-options" });
      const head = el("div", { className: "game-bar" }, el("span", { textContent: `Versículo ${n + 1} de ${rounds}` }), el("span", { textContent: verse.reference }));
      show(head, line, tray, el("p", { className: "muted", textContent: "Toque nas partes na ordem em que aparecem na Bíblia." }));
      const order = shuffle(parts.map((text, i) => ({ text, i })));
      if (order.length > 1 && order.every((o, k) => o.i === k)) order.reverse();
      for (const item of order) {
        tray.append(el("button", { type: "button", textContent: item.text, onclick: event => {
          const button = event.currentTarget;
          if (item.i !== placed) { errors++; sound("soft"); button.classList.add("is-wrong"); setTimeout(() => button.classList.remove("is-wrong"), 350); return; }
          placed++; sound("spark"); button.disabled = true; button.hidden = true;
          line.append(el("span", { textContent: (placed > 1 ? " " : "") + item.text }));
          if (placed === parts.length) {
            if (!errors) perfect++;
            n++;
            line.after(el("p", { className: errors ? "muted" : "game-ok", textContent: errors ? `${errors} ${errors === 1 ? "tropeço" : "tropeços"}.` : "Sem errar!" }));
            setTimeout(() => (n >= rounds ? finish("monte", perfect, `${perfect} de ${rounds} sem errar`) : round()), 1100);
          }
        } }));
      }
    }
    round();
  }

  /* ── Revele em partes ── */
  function revele() {
    const rounds = 5; let n = 0, knew = 0;
    function round() {
      const verse = nextVerse(), parts = chunks(verse.text, 4);
      let shown = 0;
      const line = el("p", { className: "memo-verse game-line" });
      const hint = el("p", { className: "muted", textContent: "Diga o versículo em voz alta ou de cabeça. Depois abra a primeira parte para conferir." });
      const actions = el("div", { className: "btn-row" });
      const draw = () => {
        line.replaceChildren(...parts.map((p, i) => el("span", { className: i < shown ? "" : "game-hidden", textContent: (i ? " " : "") + (i < shown ? p : "•".repeat(Math.max(3, Math.round(p.length / 4)))) })));
        actions.replaceChildren();
        if (shown < parts.length) {
          actions.append(el("button", { className: "button", type: "button", textContent: shown ? "Mostrar a próxima parte" : "Mostrar a primeira parte", onclick: () => { shown++; sound("flip"); draw(); } }));
        } else {
          hint.textContent = "Você sabia o versículo?";
          const next = ok => { if (ok) knew++; n++; if (n >= rounds) finish("revele", knew, `${knew} de ${rounds} de cabeça`); else round(); };
          actions.append(el("button", { className: "button", type: "button", textContent: "Sabia", onclick: () => next(true) }),
            el("button", { className: "button secondary", type: "button", textContent: "Preciso repetir", onclick: () => next(false) }));
          if (!guest && !deck.has(verse.id)) actions.append(el("button", { className: "button secondary", type: "button", textContent: "Guardar no baralho", onclick: async event => {
            const body = new FormData(); body.set("verse_id", verse.id); body.set("csrf_token", csrf());
            const b = event.currentTarget; b.disabled = true;
            try { await fetch(root.dataset.addUrl, { method: "POST", body, headers: { "X-Requested-With": "fetch" } }); deck.add(verse.id); b.textContent = "Guardado"; } catch { b.disabled = false; }
          } }));
        }
      };
      show(el("div", { className: "game-bar" }, el("span", { textContent: `Versículo ${n + 1} de ${rounds}` }), el("strong", { textContent: verse.reference })), line, hint, actions);
      draw();
    }
    round();
  }

  function start(mode) { queue = shuffle(pool); ({ relampago, monte, revele })[mode](); }
  menu.addEventListener("click", event => { const pick = event.target.closest("[data-mode]"); if (pick) start(pick.dataset.mode); });
})();
