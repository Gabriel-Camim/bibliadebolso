/* Jogos da Bíblia (Complete o versículo, Ordem dos livros, Linha do tempo, Quem disse?).
   Tudo funciona por botões, com teclado e leitor de tela; o resultado é anunciado em texto. */
(() => {
  "use strict";
  const root = document.getElementById("gm");
  if (!root) return;
  const body = root.querySelector("[data-gm-body]"), feedback = root.querySelector("[data-gm-feedback]"), actions = root.querySelector("[data-gm-actions]");
  const count = root.querySelector("[data-gm-count]"), scoreBox = root.querySelector("[data-gm-score]");
  const slug = root.dataset.slug, needed = Number(root.dataset.needed);
  let rounds = [], index = 0, score = 0, locked = false;
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const button = (label, cls, onClick) => { const b = el("button", cls, label); b.type = "button"; b.addEventListener("click", onClick); return b; };
  const shuffle = list => { const a = [...list]; for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  void shuffle;

  async function start() {
    feedback.textContent = ""; actions.replaceChildren(); score = 0; index = 0;
    body.replaceChildren(el("p", "muted", "Carregando…"));
    try {
      const response = await fetch(root.dataset.api, {headers: {Accept: "application/json"}});
      if (!response.ok) throw Error();
      rounds = (await response.json()).rounds;
      if (!rounds.length) throw Error();
    } catch { body.replaceChildren(el("p", "", "Não foi possível carregar o jogo agora.")); actions.replaceChildren(button("Tentar de novo", "button secondary", start)); return; }
    show();
  }
  function status() { count.textContent = "Rodada " + (index + 1) + " de " + rounds.length; scoreBox.textContent = "Acertos: " + score; }
  function next() {
    index += 1;
    if (index >= rounds.length) return finish();
    show();
  }
  function afterAnswer(correct, message) {
    locked = true;
    if (correct) score += 1;
    status();
    feedback.textContent = (correct ? "Certo! " : "Quase. ") + message;
    actions.replaceChildren(button(index === rounds.length - 1 ? "Ver resultado" : "Próxima", "button primary", next));
    actions.firstChild.focus();
  }
  function show() {
    locked = false; feedback.textContent = ""; actions.replaceChildren(); status();
    ({complete: pickWord, quem: pickWho, livros: ordering, linha: ordering})[slug](rounds[index]);
  }

  /* Complete o versículo e Quem disse?: escolha entre opções */
  function options(round, onPick) {
    const list = el("div", "gm-options"); list.setAttribute("role", "group"); list.setAttribute("aria-label", "Opções");
    for (const option of round.options) {
      const b = button(option, "gm-opt", () => {
        if (locked) return;
        const right = option === round.answer;
        b.classList.add(right ? "ok" : "bad");
        for (const other of list.children) { other.disabled = true; if (other.textContent === round.answer) other.classList.add("ok"); }
        onPick(right);
      });
      list.append(b);
    }
    return list;
  }
  function pickWord(round) {
    const gap = el("span", "gm-gap", "______"); gap.setAttribute("aria-label", "palavra que falta");
    const p = el("p", "gm-prompt"); p.append(round.before, gap, round.after);
    body.replaceChildren(p, el("p", "gm-ref", round.ref),
      options(round, right => { gap.textContent = round.answer; gap.classList.add(right ? "ok" : "bad"); afterAnswer(right, right ? "Era “" + round.answer + "”." : "A palavra era “" + round.answer + "”."); }));
    body.querySelector(".gm-opt")?.focus({preventScroll: true});
  }
  function pickWho(round) {
    const p = el("p", "gm-prompt", "“" + round.quote + "”");
    body.replaceChildren(p, el("p", "gm-ref", "Quem disse isto? (" + round.ref + ")"),
      options(round, right => afterAnswer(right, right ? round.answer + ", em " + round.ref + "." : "Foi " + round.answer + ", em " + round.ref + ".")));
    body.querySelector(".gm-opt")?.focus({preventScroll: true});
  }

  /* Ordem dos livros e Linha do tempo: tocar na ordem */
  function ordering(round) {
    const items = round.items, chosen = [];
    const hint = el("p", "gm-hint", slug === "livros" ? "Toque nos livros na ordem em que aparecem na Bíblia (do primeiro ao último)." : "Toque nos acontecimentos do mais antigo ao mais recente.");
    const pool = el("ul", "gm-pool"), line = el("ol", "gm-line"); line.setAttribute("aria-label", "Sua ordem");
    const buttons = new Map();
    items.forEach(item => {
      const li = el("li"), b = button(item.name, "gm-opt", () => {
        if (locked || chosen.includes(item)) return;
        chosen.push(item); b.disabled = true; renderLine(); undo.disabled = false;
        if (chosen.length === items.length) check();
      });
      buttons.set(item, b); li.append(b); pool.append(li);
    });
    const renderLine = () => { line.replaceChildren(...chosen.map(item => el("li", "", item.name))); };
    const undo = button("Desfazer último", "button secondary", () => {
      if (locked || !chosen.length) return;
      const item = chosen.pop(); buttons.get(item).disabled = false; renderLine(); undo.disabled = !chosen.length;
    });
    undo.disabled = true;
    function check() {
      const right = chosen.every((item, i) => i === 0 || chosen[i - 1].rank < item.rank);
      [...line.children].forEach((li, i) => li.classList.add(i === 0 || chosen[i - 1].rank < chosen[i].rank ? "ok" : "bad"));
      const answer = [...items].sort((a, b) => a.rank - b.rank).map(item => item.name + (item.ref ? " (" + item.ref + ")" : "")).join(" → ");
      afterAnswer(right, right ? "Ordem certa: " + answer + "." : "A ordem certa é: " + answer + ".");
      undo.remove();
    }
    body.replaceChildren(hint, pool, line);
    actions.replaceChildren(undo);
  }

  async function finish() {
    locked = true; count.textContent = "Fim de jogo"; scoreBox.textContent = "";
    const box = el("div", "gm-end");
    const win = score >= needed;
    box.append(el("strong", "", score + " de " + rounds.length), el("p", "", win ? "Muito bem!" : "Continue praticando, você chega lá."));
    body.replaceChildren(box); feedback.textContent = "";
    if (root.dataset.guest !== "true") {
      try {
        const response = await fetch(root.dataset.end, {method: "POST", headers: {"Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": root.dataset.csrf}, body: JSON.stringify({score})});
        const result = await response.json();
        if (result.xp) box.append(el("p", "", "+" + result.xp + " pontos na sua jornada."));
        else if (win) box.append(el("p", "muted", "Os pontos deste jogo de hoje já foram somados."));
        else box.append(el("p", "muted", "Acerte " + needed + " ou mais para somar pontos."));
      } catch {}
    }
    actions.replaceChildren(button("Jogar de novo", "button primary", start), Object.assign(el("a", "button secondary", "Outros jogos"), {href: "/praticar/jogos"}));
    feedback.textContent = "Você acertou " + score + " de " + rounds.length + ".";
    actions.firstChild.focus();
  }
  start();
})();
