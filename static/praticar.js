/* Praticar: revisão rápida pelas primeiras letras, com os cartões vencidos do baralho.
   Sem JavaScript, a página mostra o primeiro versículo e o link para Memorizar. */
(() => {
  "use strict";
  // Quiz embutido: quando o resultado aparece, oferece seguir para o próximo passo do treino.
  const quizStage = document.getElementById("quiz-stage");
  const focus = document.querySelector(".pr")?.dataset.focus;
  if (quizStage && focus && focus !== "visitante") {
    const watcher = new MutationObserver(() => {
      const actions = quizStage.querySelector(".result-grid") && quizStage.querySelector(".btn-row");
      if (!actions || actions.querySelector("[data-pr-next]")) return;
      const link = Object.assign(document.createElement("a"), {className: "button secondary", href: "/praticar", textContent: "Continuar o treino"});
      link.dataset.prNext = "";
      actions.append(link);
      watcher.disconnect();
    });
    watcher.observe(quizStage, {childList: true, subtree: true});
  }

  const root = document.getElementById("pr-review");
  if (!root) return;
  const cards = JSON.parse(document.getElementById("pr-review-data").textContent || "[]");
  const stage = document.getElementById("pr-review-stage");
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const toast = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));
  const el = (tag, attrs = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), attrs);
    for (const kid of kids) node.append(kid);
    return node;
  };
  const GRADES = [["again", "Errei"], ["hard", "Difícil"], ["good", "Bom"], ["easy", "Fácil"]];
  // "Porque Deus amou o mundo," vira "P D a o m,": a primeira letra de cada palavra, com a pontuação.
  const initials = text => text.split(/\s+/).filter(Boolean).map(word => {
    const match = word.match(/[\p{L}\p{N}]/u);
    if (!match) return word;
    const start = word.slice(0, match.index), tail = word.slice(match.index).replace(/^[\p{L}\p{N}]+/u, "");
    return start + match[0] + tail.replace(/[\p{L}\p{N}]/gu, "");
  }).join(" ");
  const when = iso => {
    const [y, m, d] = iso.split("-").map(Number);
    const days = Math.round((Date.UTC(y, m - 1, d) - Date.UTC(...todayParts())) / 864e5);
    return days <= 1 ? "amanhã" : days < 7 ? `em ${days} dias` : `em ${String(d).padStart(2, "0")}/${String(m).padStart(2, "0")}`;
  };
  const todayParts = () => { const t = new Date(); return [t.getFullYear(), t.getMonth(), t.getDate()]; };
  let position = 0, gained = 0, done = 0;

  const finish = () => {
    const rest = Number(root.dataset.due || 0);
    stage.replaceChildren(
      el("p", {className: "pr-ref", textContent: "Revisão rápida concluída"}),
      el("p", {className: "pr-lead", textContent: `${done} ${done === 1 ? "versículo revisado" : "versículos revisados"}` + (gained ? `, +${gained} pontos.` : ".")}),
      el("div", {className: "btn-row"},
        el("a", {className: "button", href: "/memorizar", textContent: rest > done ? "Revisar os outros" : "Abrir Memorizar"}),
        el("a", {className: "button secondary", href: "/memorizar/jogo", textContent: "Jogar uma rodada"})));
  };

  const rate = async (card, grade, row) => {
    row.querySelectorAll("button").forEach(b => { b.disabled = true; });
    try {
      const response = await fetch(root.dataset.rateUrl, {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf()},
        body: JSON.stringify({verse_id: card.id, grade})
      });
      if (!response.ok) throw new Error(response.status);
      const data = await response.json();
      gained += data.xp || 0; done += 1;
      window.dispatchEvent(new CustomEvent("biblia:sound", {detail: grade === "good" || grade === "easy" ? "chime" : "flip"}));
      document.getElementById("pr-howwas")?.remove();
      row.replaceWith(el("p", {className: "pr-saved", textContent: "Salvo. Próxima revisão " + when(data.next) + "."}));
      const next = el("button", {type: "button", className: "button", textContent: position + 1 < cards.length ? "Próximo versículo" : "Concluir"});
      next.addEventListener("click", () => { position += 1; position < cards.length ? show() : finish(); });
      stage.append(next);
      next.focus();
    } catch {
      row.querySelectorAll("button").forEach(b => { b.disabled = false; });
      toast("Não foi possível salvar esta revisão. Tente de novo.");
    }
  };

  const show = () => {
    const card = cards[position];
    const counter = el("p", {className: "pr-count", textContent: `${position + 1} de ${cards.length}`});
    const ref = el("p", {className: "pr-ref", textContent: card.reference});
    const hint = el("p", {className: "pr-verse pr-initials", textContent: initials(card.text)});
    const reveal = el("button", {type: "button", className: "button", textContent: "Mostrar o versículo"});
    reveal.addEventListener("click", () => {
      const row = el("div", {className: "pr-grades", role: "group", ariaLabel: "Como foi?"},
        ...GRADES.map(([grade, label]) => {
          const b = el("button", {type: "button", textContent: label});
          b.addEventListener("click", () => rate(card, grade, row));
          return b;
        }));
      stage.replaceChildren(counter, ref, el("p", {className: "pr-verse", textContent: card.text}),
                            el("p", {className: "pr-muted", textContent: "Como foi?", id: "pr-howwas"}), row);
      row.querySelector("button")?.focus();
    });
    stage.replaceChildren(counter, ref, hint, el("p", {className: "pr-muted", textContent: "Diga o versículo inteiro, em voz alta ou em silêncio."}), reveal);
  };

  if (cards.length) show();
})();
