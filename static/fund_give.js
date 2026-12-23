/* Arrecadação, etapa 8: a folha de contribuição. Tudo funciona sem este arquivo (formulários comuns); ele só melhora:
   - passo 1: mostra o campo "Outro valor" só quando escolhido e atualiza o resumo com a conta feita no servidor
     (/campanhas/<id>/contribuir/conta). O navegador não calcula taxa nenhuma;
   - o passo 2 abre num <dialog> por cima da página (foco preso, Esc fecha, o foco volta ao botão Continuar);
   - passo 2: o campo do nome só aparece quando a pessoa escolhe mostrar o nome; as caixas obrigatórias avisam junto do campo;
   - barra fixa do celular: some quando a área de contribuir está na tela;
   - volta do pagamento: esperando o Pix, confere a situação a cada 4 segundos por até 10 minutos e copia o código Pix. */
(() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  // ── passo 1
  const step1 = $("[data-give]");
  const dialog = $("[data-give-dialog]");
  const step2s = $$("[data-give-step2]");
  if (step1) {
    const other = $("[data-give-other]", step1);
    const split = $("[data-give-split]", step1);
    const note = $("[data-give-note]", step1);
    const error = $("[data-give-error]", step1);
    const next = $("[data-give-next]", step1);
    let timer = 0, last = null, asked = 0;

    const params = () => {
      const data = new FormData(step1);
      const out = new URLSearchParams();
      for (const key of ["valor", "outro", "meio", "cobrir", "de"]) if (data.get(key)) out.set(key, data.get(key));
      return out;
    };
    const showOther = (focus) => {
      const on = (new FormData(step1).get("valor")) === "outro";
      if (other) {
        other.hidden = !on;
        if (on && focus) $("input", other).focus();
      }
    };
    const paint = (out) => {
      error.hidden = out.ok;
      error.textContent = out.ok ? "" : out.error;
      if (!out.ok) return;
      split.replaceChildren(...out.lines.map(line => {
        const row = document.createElement("div");
        if (line.to) row.className = "to";
        const dt = document.createElement("dt"), dd = document.createElement("dd");
        dt.textContent = line.label;
        dd.textContent = line.value;
        row.append(dt, dd);
        return row;
      }));
      const cover = $("[data-give-cover]", step1);
      if (cover && out.cover) {
        const help = document.createElement("span");
        help.className = "help";
        help.textContent = out.cover.help;
        const b = document.createElement("b");
        b.textContent = out.cover.amount;
        cover.replaceChildren("Cobrir as taxas: somar cerca de ", b, ` para a igreja receber os ${out.cover.base} ${out.cover.what}.`, help);
      }
      if (note) note.textContent = out.note || "";
    };
    const ask = (opening) => {
      const mine = ++asked;
      const query = params();
      if (opening) query.set("abrir", "1");          // conta quem abriu a folha (sem pessoa), para o funil do painel
      return fetch(step1.dataset.quote + "?" + query, {headers: {"Accept": "application/json"}, credentials: "same-origin"})
        .then(r => r.json()).then(out => { if (mine === asked) { last = out; paint(out); } return out; })
        .catch(() => null);
    };
    step1.addEventListener("change", event => {
      if (event.target.name === "valor") showOther(true);
      ask();
    });
    step1.addEventListener("input", event => {
      if (event.target.name !== "outro") return;
      clearTimeout(timer);
      timer = setTimeout(ask, 300);
    });
    showOther(false);

    if (dialog && typeof dialog.showModal === "function") {
      step1.addEventListener("submit", event => {
        event.preventDefault();
        ask(true).then(out => {
          if (out === null) { step1.submit(); return; }        // sem resposta: segue sem o script, pela página do passo 2
          if (!out.ok) { (other && !other.hidden ? $("input", other) : next).focus(); return; }
          const data = new FormData(step1);
          const form = $("[data-give-step2]", dialog);
          $$("[data-give-copy]", form).forEach(input => { input.value = data.get(input.dataset.giveCopy) || ""; });
          const summary = $("[data-give-summary]", form);
          if (summary) summary.textContent = out.summary;
          dialog.showModal();
          const first = $("input[name=mostrar]:checked", form) || $("input:not([type=hidden])", form);
          if (first) first.focus();
        });
      });
      dialog.addEventListener("close", () => next && next.focus());
      dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
      $$("[data-give-close], [data-give-back]", dialog).forEach(el => el.addEventListener("click", event => {
        event.preventDefault();
        dialog.close();
      }));
    }
  }

  // ── passo 2 (no dialog e na página própria)
  step2s.forEach(form => {
    const name = $("[data-give-name]", form);
    const mode = () => (new FormData(form).get("mostrar")) || "anonimo";
    const toggle = () => { if (name) name.hidden = mode() === "anonimo"; };
    form.addEventListener("change", event => { if (event.target.name === "mostrar") toggle(); });
    toggle();
    form.addEventListener("submit", event => {
      let bad = null;
      $$("[data-give-js-err]", form).forEach(el => el.remove());
      $$("input[required]", form).forEach(input => {
        const ok = input.type === "checkbox" ? input.checked : input.checkValidity() && input.value.trim();
        if (ok) { input.removeAttribute("aria-invalid"); return; }
        input.setAttribute("aria-invalid", "true");
        const msg = document.createElement("p");
        msg.className = "fg-err";
        msg.dataset.giveJsErr = "";
        msg.id = "js-err-" + input.name;
        msg.textContent = input.type === "checkbox" ? "Marque esta caixa para continuar." : "Escreva um e-mail válido, como nome@exemplo.com.br.";
        input.setAttribute("aria-describedby", msg.id);
        (input.closest("label") || input).after(msg);
        bad = bad || input;
      });
      if (name && !name.hidden) {
        const input = $("input", name);
        if (input.value.trim().length < 2) {
          const msg = document.createElement("p");
          msg.className = "fg-err";
          msg.dataset.giveJsErr = "";
          msg.textContent = "Escreva o nome que vai aparecer, ou escolha não mostrar o nome.";
          name.after(msg);
          bad = bad || input;
        }
      }
      if (bad) { event.preventDefault(); bad.focus(); }
    });
  });

  // ── barra fixa do celular
  const dock = $("[data-give-dock]");
  const area = $("#contribuir");
  if (dock && area && "IntersectionObserver" in window) {
    new IntersectionObserver(entries => { dock.hidden = entries.some(e => e.isIntersecting); }, {threshold: 0.15}).observe(area);
  }

  // ── volta do pagamento: esperando o Pix
  const poll = $("[data-give-poll]");
  if (poll) {
    const live = $("[data-give-live]", poll);
    let n = 0;
    const tick = () => {
      if (++n > 150 || document.hidden) { if (n <= 150) setTimeout(tick, 4000); return; }
      fetch(poll.dataset.givePoll, {headers: {"Accept": "application/json"}, credentials: "same-origin", cache: "no-store"})
        .then(r => r.json()).then(out => {
          if (out.key && out.key !== poll.dataset.giveKey) { if (live) live.textContent = "A situação mudou. Atualizando."; location.reload(); return; }
          setTimeout(tick, 4000);
        }).catch(() => setTimeout(tick, 4000));
    };
    setTimeout(tick, 4000);
  }
  const code = $("[data-give-pixcode]");
  const copy = $("[data-give-copy-pix]");
  if (code && copy && navigator.clipboard) {
    copy.hidden = false;
    copy.addEventListener("click", () => navigator.clipboard.writeText(code.value).then(() => {
      const live = $("[data-give-live]");
      if (live) live.textContent = "Código Pix copiado.";
      copy.lastChild.textContent = "Código copiado";
    }));
  }
})();
