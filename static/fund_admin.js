// Políticas da arrecadação (/ademir/arrecadacao/politicas): marca o que mudou, mostra a prévia e a simulação sem recarregar
// e abre a confirmação de "Parar tudo" por cima da tela. Toda conta e toda validação vêm do servidor (a mesma da gravação):
// o script só envia o formulário como prévia e aplica a resposta. Sem script, o botão "Ver o que muda" faz o mesmo.
(function () {
  const root = document.querySelector("[data-fund-policy]");
  if (!root) return;
  const form = document.getElementById("fa-form");
  const bar = root.querySelector("[data-savebar]");
  const save = root.querySelector("[data-save]");
  root.querySelectorAll("[data-nojs]").forEach((el) => el.classList.add("js-hide"));
  let state = { can_save: false, changes: (bar && bar.querySelectorAll("[data-changes] li").length) || 0 };
  let timer = null, seq = 0, leaving = false;

  if (bar && !state.changes && !root.querySelector(".fa-rule.bad")) bar.classList.add("js-empty");

  function rowState(id, st) {
    const row = document.getElementById(id);
    if (!row) return;
    row.classList.toggle("changed", !!st.was);
    row.classList.toggle("bad", !!st.err);
    const was = row.querySelector("[data-was]");
    if (was) { was.textContent = st.was; was.hidden = !st.was; }
    const err = row.querySelector("[data-err]");
    if (err) { err.querySelector("span").textContent = st.err; err.hidden = !st.err; }
    row.querySelectorAll("input[name], select[name], textarea[name]").forEach((el) => {
      if (el.type === "checkbox") return;
      if (st.bad.includes(el.name)) {
        el.setAttribute("aria-invalid", "true");
        el.setAttribute("aria-describedby", "e-" + id);
      } else {
        el.removeAttribute("aria-invalid");
        el.removeAttribute("aria-describedby");
      }
    });
  }

  function apply(data) {
    Object.entries(data.rows).forEach(([id, st]) => rowState(id, st));
    const preview = root.querySelector("[data-preview]");
    if (preview) preview.innerHTML = data.preview;
    const sim = root.querySelector("[data-sim]");
    if (sim) sim.innerHTML = data.sim;
    state = { can_save: data.can_save, changes: data.changes.length, bad: data.bad_rows };
    if (!bar) return;
    const n = data.changes.length;
    bar.querySelector("[data-count]").textContent = n ? n + (n === 1 ? " mudança não salva" : " mudanças não salvas") : "Nenhuma mudança";
    const list = bar.querySelector("[data-changes]");
    list.replaceChildren(...data.changes.map((c) => {
      const li = document.createElement("li");
      li.textContent = c.text;
      if (c.bad) { const b = document.createElement("b"); b.textContent = " (com erro)"; li.append(b); }
      return li;
    }));
    const err = bar.querySelector("[data-save-err]");
    const span = err.querySelector("span");
    span.replaceChildren("Corrija antes de salvar: ");
    data.bad_rows.forEach((r, i) => {
      const a = document.createElement("a");
      a.href = "#" + r.row;
      a.textContent = r.name;
      span.append(a, i < data.bad_rows.length - 1 ? "; " : "");
    });
    err.hidden = !data.bad_rows.length;
    const empty = !n && !data.bad_rows.length;
    if (bar.classList.contains("js-empty") && !empty) bar.open = true;
    bar.classList.toggle("js-empty", empty);
    if (save) save.setAttribute("aria-disabled", data.can_save ? "false" : "true");
  }

  function refresh() {
    const body = new FormData(form);
    body.set("acao", "previa");
    body.set("formato", "json");
    const mine = ++seq;
    fetch(root.dataset.liveUrl, { method: "POST", body, headers: { Accept: "application/json" }, credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => { if (data && mine === seq) apply(data); })
      .catch(() => {});
  }

  function later() {
    clearTimeout(timer);
    timer = setTimeout(refresh, 300);
  }

  root.addEventListener("input", (e) => { if (e.target.form === form) later(); });
  root.addEventListener("change", (e) => { if (e.target.form === form) { clearTimeout(timer); refresh(); } });

  form.addEventListener("submit", (e) => {
    if (e.submitter !== save) {       // Enter num campo: só atualiza a prévia
      e.preventDefault();
      clearTimeout(timer);
      refresh();
      return;
    }
    if (save.getAttribute("aria-disabled") === "true") {
      e.preventDefault();
      const first = state.bad && state.bad[0] && document.getElementById(state.bad[0].row);
      const field = first && first.querySelector("[aria-invalid='true'], input, select, textarea");
      if (field) field.focus();
      return;
    }
    leaving = true;
  });

  window.addEventListener("beforeunload", (e) => {
    if (!leaving && state.changes) { e.preventDefault(); e.returnValue = ""; }
  });
  root.querySelectorAll("[data-discard]").forEach((a) => a.addEventListener("click", () => { leaving = true; }));
  const badNow = [...root.querySelectorAll(".fa-rule.bad")].map((r) => ({ row: r.id }));
  state.bad = badNow;
  if (save && (state.changes === 0 || badNow.length)) save.setAttribute("aria-disabled", "true");

  // "Parar tudo": confirmação por cima da tela; sem script, a mesma caixa abre na própria página (?parar=1).
  const open = root.querySelector("[data-stop-open]");
  const box = root.querySelector("[data-stop-box]");
  const dialog = root.querySelector("[data-stop-dialog]");
  if (open && box) {
    const word = box.querySelector("[data-stop-word]");
    const go = box.querySelector("[data-stop-submit]");
    const check = () => go.setAttribute("aria-disabled", word.value.trim().toUpperCase() === word.dataset.stopWord ? "false" : "true");
    word.addEventListener("input", check);
    check();
    box.querySelector("[data-stop-form]").addEventListener("submit", (e) => {
      if (go.getAttribute("aria-disabled") === "true") { e.preventDefault(); word.focus(); return; }
      leaving = true;
    });
    open.addEventListener("click", (e) => {
      e.preventDefault();
      box.hidden = false;
      if (dialog && dialog.showModal) {
        dialog.append(box);
        dialog.showModal();
      } else {
        box.scrollIntoView({ block: "center" });
      }
      const first = box.querySelector("textarea");
      if (first) first.focus();
    });
    box.querySelector("[data-stop-cancel]").addEventListener("click", (e) => {
      e.preventDefault();
      if (dialog && dialog.open) dialog.close();
      else box.hidden = true;
      open.focus();
    });
    if (dialog) dialog.addEventListener("close", () => open.focus());
  }
})();
