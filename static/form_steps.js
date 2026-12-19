// Formulários em passos (criar evento, página, comunidade, igreja…).
//
// Marcação esperada:
//   <form data-wizard data-validate="/rota/validar" data-draft="chave" data-errors='{"campo": "mensagem"}'>
//     <p data-progress hidden></p>
//     <section data-step="Nome do passo">…campos…</section> …
//     <button type="button" data-back hidden>  <button type="button" data-next hidden>  <button data-submit>
//
// O que faz:
//   • mostra um passo por vez e confere o passo ANTES de avançar: primeiro as regras do próprio campo (required,
//     pattern…), depois o servidor (data-validate), que devolve {campo: erro} usando a mesma validação do envio final.
//     Assim um erro no 2º passo aparece no 2º passo, não só no fim;
//   • mostra o erro embaixo do campo (aria-invalid + aria-describedby) e some quando a pessoa corrige;
//   • guarda o rascunho no aparelho (data-draft) enquanto a pessoa digita: se a página recarregar ou a conexão cair,
//     o que foi preenchido volta. Fotos não entram no rascunho;
//   • se o envio final voltar com erro, o servidor manda data-errors: abre no primeiro passo com problema e marca todos.
// Sem JavaScript, tudo aparece numa página só e o servidor confere no envio.
(() => {
  const forms = document.querySelectorAll("form[data-wizard], form[data-errors]");
  forms.forEach(setup);

  function setup(form) {
    const steps = [...form.querySelectorAll("[data-step]")];
    const wizard = form.hasAttribute("data-wizard") && steps.length > 1;
    const progress = form.querySelector("[data-progress]");
    const back = form.querySelector("[data-back]"), next = form.querySelector("[data-next]"), submit = form.querySelector("[data-submit]");
    const draftKey = form.dataset.draft ? "rascunho:" + form.dataset.draft : "";
    let serverErrors = {};
    try { serverErrors = JSON.parse(form.dataset.errors || "{}") || {}; } catch { serverErrors = {}; }
    let at = 0;

    // ───────── erros embaixo do campo
    const fieldsNamed = name => [...form.elements].filter(el => el.name === name);
    function slot(name) {
      const custom = form.querySelector(`[data-error-for="${CSS.escape(name)}"]`);
      if (custom) return custom;
      const el = fieldsNamed(name).find(x => x.type !== "hidden") || fieldsNamed(name)[0];
      if (!el) return null;
      const holder = el.closest("fieldset") || el.closest("label") || el;
      let box = holder.nextElementSibling;
      if (!box || !box.matches(`.field-error[data-for="${CSS.escape(name)}"]`)) {
        box = document.createElement("p");
        box.className = "field-error";
        box.dataset.for = name;
        box.id = "erro-" + name.replace(/[^\w-]/g, "") + "-" + Math.random().toString(36).slice(2, 7);
        box.setAttribute("role", "alert");
        box.hidden = true;
        holder.after(box);
      }
      return box;
    }
    function mark(name, message) {
      const box = slot(name);
      if (!box) return false;
      if (!box.id) box.id = "erro-" + name.replace(/[^\w-]/g, "");
      box.textContent = message; box.hidden = false; box.classList.add("field-error");
      fieldsNamed(name).forEach(el => {
        if (el.type === "hidden") return;
        el.setAttribute("aria-invalid", "true");
        const ids = new Set((el.getAttribute("aria-describedby") || "").split(" ").filter(Boolean)); ids.add(box.id);
        el.setAttribute("aria-describedby", [...ids].join(" "));
      });
      return true;
    }
    function unmark(name) {
      const box = form.querySelector(`[data-error-for="${CSS.escape(name)}"]`) || form.querySelector(`.field-error[data-for="${CSS.escape(name)}"]`);
      if (box) { box.hidden = true; box.textContent = ""; }
      fieldsNamed(name).forEach(el => el.removeAttribute("aria-invalid"));
    }
    const clearStep = step => step.querySelectorAll("[name]").forEach(el => unmark(el.name));
    form.addEventListener("input", e => { if (e.target.name) unmark(e.target.name); });
    form.addEventListener("change", e => { if (e.target.name) unmark(e.target.name); });

    const stepOf = name => {
      const el = fieldsNamed(name)[0] || form.querySelector(`[data-error-for="${CSS.escape(name)}"]`);
      return el ? steps.findIndex(s => s.contains(el)) : -1;
    };
    const focusField = name => {
      const el = fieldsNamed(name).find(x => x.type !== "hidden" && !offByChoice(x));
      if (el) { el.focus({preventScroll: true}); el.scrollIntoView({block: "center", behavior: "smooth"}); }
      else { const box = slot(name); box && box.scrollIntoView({block: "center", behavior: "smooth"}); }
    };

    // ───────── conferência de um passo
    // Campo escondido por escolha (ex.: endereço quando o evento é online) não conta; passo escondido conta.
    const offByChoice = el => { for (let n = el; n && n !== form; n = n.parentElement) if (n.hidden && !n.hasAttribute("data-step")) return true; return false; };
    // Mensagens em português, iguais em qualquer navegador (o texto nativo vem no idioma do aparelho)
    function message(el) {
      const v = el.validity;
      if (v.valueMissing) return el.type === "radio" || el.type === "checkbox" ? "Escolha uma opção." : el.type === "date" ? "Escolha a data." : el.type === "time" ? "Informe o horário." : "Preencha este campo.";
      if (v.tooShort) return `Use pelo menos ${el.minLength} letras (agora são ${el.value.trim().length}).`;
      if (v.tooLong) return `Use no máximo ${el.maxLength} caracteres.`;
      if (v.typeMismatch) return el.type === "email" ? "Confira o e-mail: falta algo como nome@exemplo.com." : el.type === "url" ? "Confira o link: use um endereço como https://exemplo.com.br." : "Confira este campo.";
      if (v.patternMismatch) return el.title || (el.inputMode === "numeric" ? "Use só números." : "Confira o formato deste campo.");
      if (v.rangeUnderflow || v.rangeOverflow) return "Esse valor está fora do permitido.";
      if (v.badInput) return "Confira este campo.";
      return el.validationMessage || "Confira este campo.";
    }
    function nativeCheck(step, focus = true) {
      const bad = [...step.querySelectorAll("input,textarea,select")].find(x => !x.disabled && !offByChoice(x) && !x.checkValidity());
      if (!bad) return true;
      if (wizard) { const i = steps.indexOf(step); if (i !== at) { at = i; show(); } }
      mark(bad.name, message(bad));
      if (focus) focusField(bad.name);
      return false;
    }
    async function serverCheck(upTo) {
      if (!form.dataset.validate) return {};
      const body = new FormData(form);
      for (const [k, val] of [...body.entries()]) if (val instanceof File) body.delete(k);
      try {
        const r = await fetch(form.dataset.validate, {method: "POST", body, headers: {Accept: "application/json"}, credentials: "same-origin"});
        if (!r.ok) return {};
        const {errors} = await r.json();
        const out = {};
        for (const [name, msg] of Object.entries(errors || {})) {
          const i = stepOf(name);
          if (i === -1 || i <= upTo) out[name] = msg;   // erro de campo de passo futuro espera a pessoa chegar lá
        }
        return out;
      } catch { return {}; }                              // sem rede: o servidor confere de novo no envio
    }
    function showErrors(errors) {
      const names = Object.keys(errors);
      if (!names.length) return false;
      names.forEach(n => mark(n, errors[n]));
      const first = names.map(n => [n, stepOf(n)]).sort((a, b) => (a[1] < 0 ? 1e9 : a[1]) - (b[1] < 0 ? 1e9 : b[1]))[0];
      if (wizard && first[1] >= 0 && first[1] !== at) { at = first[1]; show(); }
      focusField(first[0]);
      return true;
    }

    // ───────── passos
    function show() {
      if (!wizard) return;
      steps.forEach((s, i) => { s.hidden = i !== at; });
      if (progress) { progress.hidden = false; progress.textContent = `Passo ${at + 1} de ${steps.length} · ${steps[at].dataset.step}`; }
      if (back) back.hidden = at === 0;
      if (next) next.hidden = at === steps.length - 1;
      if (submit) submit.hidden = at !== steps.length - 1;
      form.dispatchEvent(new CustomEvent("step-change", {detail: {index: at, step: steps[at]}}));
      saveDraft();
    }
    async function advance() {
      const step = steps[at];
      clearStep(step);
      if (!nativeCheck(step)) return;
      next.disabled = true; const label = next.textContent; next.textContent = "Conferindo…";
      const errors = await serverCheck(at);
      next.disabled = false; next.textContent = label;
      if (showErrors(errors)) return;
      at = Math.min(at + 1, steps.length - 1); show();
      steps[at].querySelector("h2")?.focus({preventScroll: true});
      window.scrollTo({top: Math.max(0, form.getBoundingClientRect().top + window.scrollY - 90)});
    }
    if (wizard) {
      steps.forEach(s => s.querySelector("h2")?.setAttribute("tabindex", "-1"));
      next && next.addEventListener("click", advance);
      back && back.addEventListener("click", () => { at = Math.max(at - 1, 0); show(); window.scrollTo({top: Math.max(0, form.getBoundingClientRect().top + window.scrollY - 90)}); });
      // Enter num campo avança o passo em vez de enviar o formulário pela metade
      form.addEventListener("keydown", e => {
        if (e.key === "Enter" && e.target.matches("input:not([type=search])") && at < steps.length - 1) { e.preventDefault(); advance(); }
      });
    }

    // ───────── envio: confere tudo uma última vez e trava o botão
    let sending = false;
    form.addEventListener("submit", async e => {
      if (sending) return;
      e.preventDefault();
      for (const step of (steps.length ? steps : [form])) if (!nativeCheck(step)) return;
      if (submit) { submit.disabled = true; submit.dataset.label = submit.textContent; submit.textContent = "Conferindo…"; }
      const errors = await serverCheck(steps.length);
      if (showErrors(errors)) { if (submit) { submit.disabled = false; submit.textContent = submit.dataset.label; } return; }
      if (submit) submit.textContent = "Enviando…";
      sending = true;
      // o rascunho só é apagado quando a próxima página abre sem este formulário (envio aceito; ver site.js).
      // Se a conexão cair no envio, ele continua aqui.
      if (draftKey) try { sessionStorage.setItem("rascunho:enviado", draftKey); } catch {}
      HTMLFormElement.prototype.submit.call(form);
    });

    // ───────── rascunho no aparelho
    function snapshot() {
      const out = {};
      for (const el of form.elements) {
        if (!el.name || el.type === "file" || el.type === "password" || el.name === "csrf_token" || el.type === "submit" || el.type === "button") continue;
        if ((el.type === "checkbox" || el.type === "radio")) { (out[el.name] ||= {checked: []}); if (el.checked) out[el.name].checked.push(el.value); continue; }
        (out[el.name] ||= {values: []}).values.push(el.value);
      }
      return out;
    }
    let draftTimer = null;
    function saveDraft() {
      if (!draftKey) return;
      clearTimeout(draftTimer);
      draftTimer = setTimeout(() => { try { localStorage.setItem(draftKey, JSON.stringify({t: Date.now(), at, data: snapshot()})); } catch {} }, 300);
    }
    function restore(saved) {
      for (const [name, entry] of Object.entries(saved.data || {})) {
        const els = fieldsNamed(name);
        if (entry.checked) els.forEach(el => { el.checked = entry.checked.includes(el.value); });
        else els.forEach((el, i) => { if (entry.values[i] !== undefined) el.value = entry.values[i]; });
      }
      form.querySelectorAll("input,select,textarea").forEach(el => el.dispatchEvent(new Event("change", {bubbles: true})));
      form.dispatchEvent(new Event("input", {bubbles: true}));
      form.dispatchEvent(new CustomEvent("draft-restored", {detail: saved}));
      if (wizard && Number.isInteger(saved.at)) at = Math.min(Math.max(saved.at, 0), steps.length - 1);
    }
    if (draftKey) {
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(draftKey) || "null"); } catch {}
      const fresh = saved && Date.now() - saved.t < 14 * 86400e3;
      if (fresh && !Object.keys(serverErrors).length) {
        restore(saved);
        const note = document.createElement("p");
        note.className = "draft-note"; note.setAttribute("role", "status");
        const when = new Date(saved.t).toLocaleString("pt-BR", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});
        note.append(`Recuperamos o que você tinha preenchido (${when}). `);
        const reset = document.createElement("button"); reset.type = "button"; reset.className = "linklike"; reset.textContent = "Começar do zero";
        reset.addEventListener("click", () => { try { localStorage.removeItem(draftKey); } catch {} location.reload(); });
        note.append(reset);
        (progress || form.firstElementChild).before(note);
      } else if (saved && !fresh) { try { localStorage.removeItem(draftKey); } catch {} }
      form.addEventListener("input", saveDraft);
      form.addEventListener("change", saveDraft);
    }

    show();
    if (Object.keys(serverErrors).length) showErrors(serverErrors);
  }
})();
