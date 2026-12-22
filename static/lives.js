// Transmissões ao vivo: relógio da sala agendada e conversa da sala ao vivo.
// Todo texto de pessoa entra na tela por textContent. Nada aqui decide permissão: o servidor confere cada ação.
(() => {
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const say = message => message && window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));
  const el = (tag, props = {}, ...kids) => { const node = Object.assign(document.createElement(tag), props); node.append(...kids.filter(k => k != null)); return node; };
  document.querySelectorAll("[data-lv-nojs]").forEach(node => { node.hidden = true; });

  async function send(form, submitter) {
    const data = new FormData(form);
    if (submitter && submitter.name) data.set(submitter.name, submitter.value);
    const r = await fetch(form.action, {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch", "X-CSRF-Token": csrf(), "Accept": "application/json"}});
    let j = null;
    try { j = await r.json(); } catch { /* resposta sem JSON: tratada abaixo */ }
    return {ok: r.ok && j && j.ok !== false, status: r.status, data: j || {}};
  }

  // Caixa "Avisar em todas as transmissões": grava ao marcar, sem botão.
  document.querySelectorAll("form[data-lv-auto]").forEach(form => {
    form.addEventListener("change", async () => {
      try { const r = await send(form); say(r.data.message || (r.ok ? "" : "Não deu para salvar agora.")); } catch { form.submit(); }
    });
  });

  // ── Sala agendada: relógio na última hora; depois do horário, pergunta se já começou e abre o vídeo sozinha.
  const waitBox = document.querySelector("[data-live-wait]");
  if (waitBox) {
    const starts = parseInt(waitBox.dataset.starts, 10) * 1000;
    const label = waitBox.querySelector("[data-live-soon]");
    let asking = false;
    const check = async () => {
      if (asking || document.hidden) return;
      asking = true;
      try {
        const r = await fetch(waitBox.dataset.poll + "?depois=0", {credentials: "same-origin", headers: {"X-Requested-With": "fetch"}});
        if (r.ok) { const j = await r.json(); if (j.state && j.state.status === "ao_vivo") location.reload(); }
      } catch { /* tenta de novo na próxima volta */ }
      asking = false;
    };
    let lastCheck = 0;
    const tick = () => {
      const left = Math.round((starts - Date.now()) / 1000);
      if (label && left > 0 && left <= 3600) {
        label.textContent = "Começa em " + String(Math.floor(left / 60)).padStart(2, "0") + ":" + String(left % 60).padStart(2, "0");
        label.classList.add("is-clock");
      } else if (label && left <= 0) {
        label.textContent = "Está na hora";
        label.classList.remove("is-clock");
      }
      if (left <= 0 && Date.now() - lastCheck > 15000) { lastCheck = Date.now(); check(); }
    };
    if (label) { tick(); setInterval(tick, 1000); }
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { lastCheck = 0; tick(); } });
  }

  // ── Sala ao vivo e reprise
  const room = document.querySelector("[data-live-room]");
  if (!room) return;
  const list = room.querySelector("[data-lv-list]");
  const live = room.dataset.status === "ao_vivo";
  const me = parseInt(room.dataset.user, 10) || 0;
  const mod = room.dataset.mod === "1";
  let last = parseInt(room.dataset.last, 10) || 0;
  let wait = parseInt(room.dataset.wait, 10) || 4000;

  // Abas sem recarregar (recarregar reiniciaria o vídeo).
  const tabs = room.querySelectorAll(".lv-tabs a[data-tab]");
  const show = name => {
    room.dataset.tab = name;
    tabs.forEach(a => { if (a.dataset.tab === name) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); });
    room.querySelectorAll("[data-panel]").forEach(p => { p.hidden = p.dataset.panel !== name; });
    if (name === "conversa") toEnd();
  };
  tabs.forEach(a => a.addEventListener("click", event => { event.preventDefault(); show(a.dataset.tab); }));

  const nearEnd = () => list.scrollHeight - list.scrollTop - list.clientHeight < 140;
  function toEnd() { list.scrollTop = list.scrollHeight; }

  function hidden(name, value) { return el("input", {type: "hidden", name, value: String(value)}); }
  function menu(m) {
    if (!me || !live || (!mod && m.uid === me)) return null;
    const box = el("div", {className: "lv-menu"});
    if (mod) {
      const del = el("form", {method: "post", action: room.dataset.lvModerate}, hidden("csrf_token", csrf()), hidden("mid", m.id), el("button", {name: "acao", value: "apagar", textContent: "Apagar mensagem"}));
      del.dataset.lvAjax = "";
      box.append(del);
      if (m.uid !== me) {
        const mute = el("form", {method: "post", action: room.dataset.lvModerate}, hidden("csrf_token", csrf()), hidden("uid", m.uid),
          el("button", {name: "acao", value: "silenciar10", textContent: "Silenciar por 10 minutos"}), el("button", {name: "acao", value: "silenciar", textContent: "Silenciar nesta página"}));
        mute.dataset.lvAjax = "";
        box.append(mute);
      }
    } else {
      const flag = el("form", {method: "post", action: room.dataset.lvFlag.replace("/0/", "/" + m.id + "/")}, hidden("csrf_token", csrf()), el("button", {textContent: "Denunciar mensagem"}));
      flag.dataset.lvAjax = "";
      box.append(flag);
    }
    const summary = el("summary", {textContent: "⋯"});
    summary.setAttribute("aria-label", "Opções da mensagem de " + m.name);
    return el("details", {className: "lv-opt"}, summary, box);
  }
  function build(m) {
    const li = el("li", {className: "lv-msg" + (m.kind === "oracao" ? " lv-pray" : ""), id: "lm" + m.id});
    li.dataset.uid = m.uid;
    li.dataset.lvMessage = m.id;
    if (m.kind === "oracao") {
      const card = el("div", {className: "lv-pray-card"}, el("small", {textContent: m.name + " pede oração"}), el("p", {textContent: m.body}));
      if (me && m.post) {
        const form = el("form", {method: "post", action: room.dataset.lvLike.replace("/0/", "/" + m.post + "/")}, hidden("csrf_token", csrf()), el("button", {className: "button secondary small", textContent: "Orei"}));
        form.dataset.lvOrei = "";
        card.append(form);
      }
      li.append(card);
    } else {
      li.append(el("p", {}, el("time", {textContent: m.at}), " ", el("b", {textContent: m.name}), " ", el("span", {textContent: m.body})));
    }
    const opt = menu(m);
    if (opt) li.append(opt);
    return li;
  }
  function add(items) {
    let added = false;
    (items || []).forEach(m => {
      if (!m || document.getElementById("lm" + m.id)) return;
      const empty = list.querySelector(".lv-empty");
      if (empty) empty.remove();
      list.insertBefore(build(m), list.querySelector(".lv-end"));
      added = true;
    });
    while (list.children.length > 301) list.firstElementChild.remove();      // a tela não cresce sem fim num culto longo
    return added;
  }
  const shown = () => Array.from(room.querySelectorAll("[data-lv-message]"));
  const flags = () => Array.from(room.querySelectorAll("[data-lv-flag]"));
  const gone = ids => {
    const removed = new Set((ids || []).map(String));
    if (removed.size) shown().forEach(node => { if (removed.has(node.dataset.lvMessage)) node.remove(); });
  };

  const pin = room.querySelector("[data-lv-pin]");
  const why = room.querySelector("[data-lv-why]");
  const sayForm = room.querySelector("[data-lv-say]");
  const amens = room.querySelector("[data-lv-amens]");
  const watching = room.querySelector("[data-lv-watching]");
  let blocked = "";                 // frase do servidor quando a pessoa não pode escrever (silenciada, suspensa)
  function apply(state) {
    if (!state) return;
    if (state.status !== room.dataset.status || (state.has_video ? "1" : "0") !== room.dataset.video) { location.reload(); return; }
    if (pin) { pin.hidden = !state.pinned; pin.querySelector("span").textContent = state.pinned || ""; }
    if (amens) amens.textContent = state.amens || "";
    if (watching) watching.textContent = state.watching;
    if (sayForm && !mod) {
      const paused = state.chat_mode === "pausado";
      const reason = blocked || (paused ? "A equipe pausou a conversa." : "");
      sayForm.hidden = !!reason;
      if (why) { why.hidden = !reason; if (reason) why.textContent = reason; }
      const field = sayForm.querySelector("input[name=body]");
      if (field) field.placeholder = state.slow ? "Modo lento: uma mensagem a cada " + state.slow + " s" : "Escreva uma mensagem";
    }
  }

  // Perguntas periódicas: o servidor diz o intervalo; aba oculta para de perguntar e volta na hora.
  let timer = null, asking = false, hiddenAt = 0;
  async function poll() {
    if (document.hidden || asking) return;
    asking = true;
    try {
      const r = await fetch(room.dataset.poll + "?depois=" + last + "&tela=" + [...new Set(shown().map(n => n.dataset.lvMessage))].join(",") + "&equipe=" + flags().map(n => n.dataset.lvFlag).join(","), {credentials: "same-origin", headers: {"X-Requested-With": "fetch"}});
      if (r.status === 404) { location.reload(); return; }
      if (r.ok) {
        const j = await r.json();
        const stick = nearEnd();
        const added = add(j.messages);
        last = Math.max(last, j.last || 0);
        gone(j.gone);
        const withdrawn = new Set((j.gone_flags || []).map(String));
        if (withdrawn.size) flags().forEach(n => { if (withdrawn.has(n.dataset.lvFlag)) n.remove(); });
        apply(j.state);
        wait = live ? Math.min(Math.max(parseInt(j.wait, 10) || 4000, 2000), 30000) : 30000;
        if (added && stick) toEnd();
      } else { wait = 15000; }
    } catch { wait = 15000; }
    asking = false;
    schedule();
  }
  function schedule() { clearTimeout(timer); timer = setTimeout(poll, wait); }
  if (live || shown().length || flags().length) {
    if (live) toEnd(); else wait = 30000;
    schedule();
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) { hiddenAt = Date.now(); clearTimeout(timer); return; }
      if (hiddenAt && Date.now() - hiddenAt > 10 * 60 * 1000) { location.reload(); return; }      // retoma a sala com dados atuais
      poll();
    });
  }

  // Enviar mensagem: aparece na hora com o que o servidor devolveu.
  if (sayForm) {
    const field = sayForm.querySelector("input[name=body]");
    const button = sayForm.querySelector("button");
    sayForm.addEventListener("submit", async event => {
      event.preventDefault();
      const text = field.value.trim();
      if (!text || button.disabled) return;
      button.disabled = true;
      try {
        const r = await send(sayForm);
        if (r.ok && r.data.item) { field.value = ""; add([r.data.item]); toEnd(); }
        else {
          say(r.data.message || "Não deu para enviar. Tente de novo.");
          if (r.status === 403) { blocked = r.data.message || ""; sayForm.hidden = true; if (why) { why.hidden = false; why.textContent = blocked; } }
        }
      } catch { say("Sem conexão. Tente de novo."); }
      setTimeout(() => { button.disabled = false; }, 1200);
      field.focus();
    });
  }

  // Amém: um a cada 10 segundos (o servidor também confere).
  const amenForm = room.querySelector("[data-lv-amen]");
  if (amenForm) amenForm.addEventListener("submit", async event => {
    event.preventDefault();
    const button = amenForm.querySelector("button");
    if (button.disabled) return;
    button.disabled = true;
    button.classList.add("is-sent");
    try { const r = await send(amenForm); if (amens && r.data.amens != null) amens.textContent = r.data.amens || ""; } catch { /* o contador volta na próxima pergunta */ }
    setTimeout(() => { button.disabled = false; button.classList.remove("is-sent"); }, 10000);
  });

  // Ações de moderação, denúncia e ajustes sem recarregar (recarregar reiniciaria o vídeo).
  room.addEventListener("submit", async event => {
    const form = event.target;
    if (form.matches("[data-lv-orei]")) {
      event.preventDefault();
      const button = form.querySelector("button");
      try {
        const r = await fetch(form.action, {method: "POST", body: new FormData(form), credentials: "same-origin", headers: {"X-CSRF-Token": csrf(), "Accept": "application/json"}});
        const j = await r.json();
        button.textContent = j.liked ? "Você orou" : "Orei";
        button.classList.toggle("primary", !!j.liked); button.classList.toggle("secondary", !j.liked);
      } catch { say("Não deu para registrar agora."); }
      return;
    }
    if (!form.matches("[data-lv-ajax]")) return;
    event.preventDefault();
    const ask = form.dataset.confirm || event.submitter?.dataset.confirm;
    if (ask && !window.confirm(ask)) return;
    try {
      const r = await send(form, event.submitter);
      say(r.data.message || (r.ok ? "" : "Não deu para fazer isso agora."));
      if (r.data.gone) gone([r.data.gone]);
      if (r.data.go) { location.href = r.data.go; return; }
      if (r.data.reload) { location.reload(); return; }
      form.closest("details.lv-opt")?.removeAttribute("open");
    } catch { say("Sem conexão. Tente de novo."); }
  });
  // Um menu aberto por vez.
  room.addEventListener("toggle", event => {
    if (event.target.matches?.("details.lv-opt") && event.target.open) room.querySelectorAll("details.lv-opt[open]").forEach(d => { if (d !== event.target) d.open = false; });
  }, true);
})();
