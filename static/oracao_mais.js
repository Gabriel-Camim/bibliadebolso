// Sala de oração: painéis (pedidos, oração guiada) e o botão "Orei por isso" sem sair da sala.
(() => {
  const room = document.getElementById("oracao");
  if (!room) return;
  document.addEventListener("click", e => {
    const open = e.target.closest("[data-panel-open]");
    if (open) { const d = document.getElementById(open.dataset.panelOpen); if (d && !d.open) d.showModal(); return; }
    const close = e.target.closest("[data-panel-close]");
    if (close) close.closest("dialog").close();
  });
  document.querySelectorAll("dialog.pz-panel").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));
  document.addEventListener("submit", async e => {
    const form = e.target.closest("form[data-pray]");
    if (!form) return;
    e.preventDefault();
    const button = form.querySelector("button");
    if (!button || button.disabled) return;
    button.disabled = true;
    try {
      const r = await fetch(form.action, {method: "POST", body: new FormData(form), headers: {"Accept": "application/json", "X-Requested-With": "fetch"}});
      const data = await r.json();
      if (!r.ok || !data.liked) { button.disabled = false; return; }
      button.setAttribute("aria-pressed", "true");
      button.querySelector("span").textContent = "Você orou";
      const live = document.getElementById("pz-live"); if (live) live.textContent = "Oração registrada. Quem pediu vai saber.";
      let n = form.querySelector("small"); if (!n) { n = document.createElement("small"); form.append(n); }
      n.textContent = `${data.count} orando`;
    } catch (_) { button.disabled = false; }
  });
})();

// Oração guiada: seis passos com tempo proporcional; a intercessão percorre a lista pessoal e os pedidos dos grupos.
(() => {
  const box = document.getElementById("pz-guide");
  if (!box) return;
  const data = JSON.parse(document.getElementById("pz-guide-data").textContent || "{}");
  const $ = id => document.getElementById(id);
  const step = $("pz-guide-step"), text = $("pz-guide-text"), sub = $("pz-guide-sub"), bar = box.querySelector(".pz-guide-bar i");
  const pause = box.querySelector('[data-guide="pause"]');
  let plan = [], at = 0, left = 0, total = 0, minutes = 0, timer = 0, paused = false;

  const people = [...(data.list || []).map(i => ({who: i.person, body: i.body})),
                  ...(data.community || []).map(i => ({who: i.person, body: i.body}))];
  function build(m) {
    const s = m * 60;
    const out = [
      {name: "Aquiete-se", line: "Respire devagar. Deus já está aqui.", sub: "“Aquietai-vos e sabei que eu sou Deus.” Salmo 46:10", share: .1},
      {name: "Adoração", line: "Diga a Deus quem ele é para você.", sub: "Santo. Fiel. Bom. Pai. Use as suas palavras.", share: .15},
      {name: "Gratidão", line: (data.thanks || [])[0] ? "Agradeça de novo: " + data.thanks[0] : "Agradeça por três coisas de hoje.", sub: "Pequenas também contam: o pão, uma conversa, o descanso.", share: .15},
      {name: "Confissão", line: "Conte a ele o que pesa no coração.", sub: "“Se confessarmos os nossos pecados, ele é fiel e justo para nos perdoar.” 1 João 1:9", share: .15},
    ];
    const pray = .3 * s;
    if (people.length) {
      const each = pray / people.length;
      people.forEach(p => out.push({name: "Intercessão", line: p.who ? `Ore por ${p.who}` : "Ore por este pedido", sub: p.body, secs: Math.max(20, each)}));
    } else {
      out.push({name: "Intercessão", line: "Ore pela sua família.", sub: "Diga o nome de cada um.", secs: pray / 3},
               {name: "Intercessão", line: "Ore pela sua igreja e por quem lidera.", sub: "Peça sabedoria e cuidado.", secs: pray / 3},
               {name: "Intercessão", line: "Ore pela sua cidade.", sub: "Por quem está doente, sozinho ou sem trabalho.", secs: pray / 3});
    }
    out.push({name: "Entrega", line: "Entregue a Deus o que está nas suas mãos.", sub: "“Seja feita a tua vontade.” Termine com um amém.", share: .15});
    out.forEach(x => { x.secs = Math.round(x.secs || x.share * s); });
    return out;
  }
  function show() {
    const x = plan[at];
    step.textContent = `${x.name} · ${at + 1} de ${plan.length}`;
    text.textContent = x.line; sub.textContent = x.sub || "";
    left = x.secs;
    box.classList.remove("on"); void box.offsetWidth; box.classList.add("on");
  }
  function tick() {
    if (paused) return;
    left -= 1;
    const spent = plan.slice(0, at).reduce((a, x) => a + x.secs, 0) + (plan[at].secs - left);
    bar.style.width = `${Math.min(100, spent / total * 100)}%`;
    if (left <= 0) next();
  }
  function next() { if (at + 1 >= plan.length) return finish(true); at += 1; show(); }
  function finish(done) {
    clearInterval(timer); box.hidden = true; document.getElementById("oracao").removeAttribute("data-guiding");
    if (!done) return;
    const url = box.dataset.doneUrl, room = document.getElementById("oracao");
    if (url) {
      const body = new FormData(); body.append("minutos", minutes); body.append("csrf_token", room.dataset.csrf);
      fetch(url, {method: "POST", body, headers: {"X-Requested-With": "fetch"}}).catch(() => {});
    }
    const amen = document.getElementById("pz-amen"); if (amen) { amen.hidden = false; document.getElementById("pz-stay").focus(); }
  }
  function start(m) {
    minutes = m; plan = build(m); total = plan.reduce((a, x) => a + x.secs, 0); at = 0; paused = false;
    pause.textContent = "Pausar"; box.hidden = false; document.getElementById("oracao").setAttribute("data-guiding", "");
    const pick = document.getElementById("pz-guide-pick"); if (pick && pick.open) pick.close();
    show(); clearInterval(timer); timer = setInterval(tick, 1000);
    const lit = document.querySelectorAll('.pz-candle[aria-pressed="false"]'); if (lit[0]) lit[0].click();     // acende uma vela ao começar
  }
  document.addEventListener("click", e => {
    const s = e.target.closest("[data-guide-start]"); if (s) { start(+s.dataset.guideStart); return; }
    const c = e.target.closest("[data-guide]"); if (!c) return;
    if (c.dataset.guide === "pause") { paused = !paused; c.textContent = paused ? "Continuar" : "Pausar"; }
    if (c.dataset.guide === "next") next();
    if (c.dataset.guide === "stop") finish(false);
  });
  if (box.dataset.autostart) start(+box.dataset.autostart);
})();
