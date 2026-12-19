/* Ambiente de oração: velas que se acendem ao toque, poeira de luz, frases que surgem devagar e um tempo de silêncio opcional.
   O que a pessoa reza fica só com ela. O único sinal enviado é o do botão "Orar junto", e só se ela tocar nele. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const room = $("#oracao");
  if (!room) return;
  const reduced = matchMedia("(prefers-reduced-motion:reduce)").matches;
  const candles = [...room.querySelectorAll(".pz-candle")];
  const live = $("#pz-live");
  const snd = name => window.dispatchEvent(new CustomEvent("biblia:sound", {detail: name}));

  /* ───── Velas ───── */
  function count() { return candles.filter(c => c.getAttribute("aria-pressed") === "true").length; }
  function setCandle(candle, on, quiet) {
    if (on === (candle.getAttribute("aria-pressed") === "true")) return;
    candle.setAttribute("aria-pressed", String(on));
    const n = candles.indexOf(candle) + 1;
    candle.setAttribute("aria-label", "Vela " + n + (on ? ": acesa. Tocar para apagar" : ": apagada. Tocar para acender"));
    room.dataset.lit = String(count());
    room.style.setProperty("--warm", String(0.25 + count() * 0.1));
    if (!quiet) { snd(on ? "ignite" : "soft"); live.textContent = on ? "Vela acesa." : "Vela apagada."; hintDone(); }
  }
  candles.forEach((candle, i) => {
    candle.style.setProperty("--fd", (2.1 + Math.random() * 1.6).toFixed(2) + "s");
    candle.style.setProperty("--fl", (-Math.random() * 3).toFixed(2) + "s");
    candle.setAttribute("aria-label", "Vela " + (i + 1) + ": apagada. Tocar para acender");
    candle.addEventListener("click", () => setCandle(candle, candle.getAttribute("aria-pressed") !== "true"));
  });
  // Ao chegar, as duas velas do meio já estão acesas: a sala nunca começa no escuro.
  [2, 3].forEach((i, k) => setTimeout(() => setCandle(candles[i], true, true), 700 + k * 900));
  let hinted = false;
  function hintDone() { if (!hinted) { hinted = true; room.dataset.hintDone = ""; } }

  /* ───── Palavras ───── */
  const line = $(".pz-line p");
  const sayings = [[1800, "Ele está aqui."], [8200, "Fale com calma. Ele escuta."], [16500, "Acenda uma vela por quem você ama."], [25000, "Fique o tempo que precisar."]];
  sayings.forEach(([at, text]) => {
    setTimeout(() => { line.textContent = text; line.classList.add("on"); setTimeout(() => line.classList.remove("on"), 5200); }, at);
  });

  /* ───── Controles que somem ───── */
  let idleTimer = 0;
  function wake() { delete room.dataset.idle; clearTimeout(idleTimer); idleTimer = setTimeout(() => { room.dataset.idle = ""; }, 4500); }
  ["pointermove", "pointerdown", "keydown", "touchstart"].forEach(type => addEventListener(type, wake, {passive: true}));
  wake();

  /* ───── Sair: volta para onde a pessoa estava ───── */
  // Quem veio de outra página do site volta para ela. Quem chegou de fora, por link direto ou numa aba nova, vai para o início.
  function leave() {
    let from = null;
    try { from = document.referrer ? new URL(document.referrer) : null; } catch (e) { from = null; }
    const inside = !!from && from.origin === location.origin && from.pathname !== location.pathname;
    const target = inside ? from.href : "/";
    // O tamanho do histórico conta também as páginas "para frente", então não prova que existe uma anterior.
    // Onde o navegador sabe dizer (navigation.canGoBack), confia nele; senão tenta voltar e, se a página não sair, vai para o destino.
    const nav = window.navigation;
    if (!inside || (nav && nav.canGoBack === false)) { location.assign(target); return; }
    const fallback = setTimeout(() => location.assign(target), 400);
    addEventListener("pagehide", () => clearTimeout(fallback), {once: true});
    history.back();
  }
  document.querySelectorAll("[data-leave]").forEach(link => link.addEventListener("click", event => {
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    leave();
  }));
  addEventListener("keydown", event => { if (event.key === "Escape" && !document.fullscreenElement && !$(".snd")) leave(); });

  /* ───── Tela cheia ───── */
  const full = $("#pz-full");
  if (document.documentElement.requestFullscreen) {
    full.hidden = false;
    full.addEventListener("click", () => { if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen().catch(() => {}); });
  }

  /* ───── Música: o painel de sons é o mesmo do resto do site ───── */
  let soundLoading = null;
  const soundSrc = room.dataset.soundSrc;
  function loadSound() {
    if (window.BibliaSound) return Promise.resolve(window.BibliaSound);
    return soundLoading || (soundLoading = new Promise((resolve, reject) => {
      const s = Object.assign(document.createElement("script"), {src: soundSrc, async: true});
      s.onload = () => window.BibliaSound ? resolve(window.BibliaSound) : reject(new Error("sound"));
      s.onerror = () => { soundLoading = null; reject(new Error("sound")); };
      document.head.append(s);
    }));
  }
  const musicButton = $("#pz-music");
  function paintMusic() {
    const s = window.BibliaSound;
    musicButton.setAttribute("aria-pressed", String(!!(s && s.prefs.music)));
  }
  window.addEventListener("biblia:sound-state", paintMusic);
  musicButton.addEventListener("click", () => {
    loadSound().then(s => { if (s.prefs.music) s.setMusic(false); else s.pick("presenca"); paintMusic(); }).catch(() => { musicButton.title = "Não consegui carregar a música agora."; });
  });
  const gear = $("[data-sound-open]");
  gear.addEventListener("click", () => loadSound().then(s => s.toggle(gear)).catch(() => {}));
  // Quem já deixou os sons ligados em outra página continua ouvindo aqui.
  try {
    const saved = JSON.parse((document.documentElement.dataset.cookies === "preferences" ? localStorage : sessionStorage).getItem("biblia.som.v1") || "{}");
    if (saved.sfx || saved.music) loadSound().then(paintMusic).catch(() => {});
  } catch {}


  /* ───── Orar junto: só um número, e só depois que a pessoa toca no botão ───── */
  const together = $("#pz-together"), togetherLabel = $("#pz-together-label");
  if (together) {
    const rand = () => Array.from(crypto.getRandomValues(new Uint8Array(18)), b => (b % 36).toString(36)).join("");
    let token = "", beat = 0;
    const paint = n => { togetherLabel.textContent = together.getAttribute("aria-pressed") === "true" ? (n <= 1 ? "Você está orando junto" : "Orando junto com " + (n - 1) + (n - 1 === 1 ? " pessoa" : " pessoas")) : (n ? "Orar junto · " + n + " agora" : "Orar junto"); };
    const send = leave => fetch(room.dataset.presenceUrl, {method: "POST", keepalive: true, headers: {"Content-Type": "application/json", "X-CSRF-Token": room.dataset.csrf}, body: JSON.stringify({token, leave: !!leave, room: room.dataset.room || ""})})
      .then(r => r.json()).then(b => { if (!leave) paint(b.n); }).catch(() => {});
    together.addEventListener("click", () => {
      const on = together.getAttribute("aria-pressed") !== "true";
      together.setAttribute("aria-pressed", String(on));
      if (on) {
        token = rand(); send(false); beat = setInterval(() => { if (!document.hidden) send(false); }, 30000);
        live.textContent = "Você está orando junto. Só um número anônimo é mostrado."; snd("chime");
      } else { clearInterval(beat); send(true); paint(0); live.textContent = "Você deixou de orar junto."; }
    });
    addEventListener("pagehide", () => { if (token && together.getAttribute("aria-pressed") === "true") send(true); });
  }

  /* ───── Tempo de silêncio ───── */
  const timerButton = $("#pz-timer"), label = $("#pz-timer-label"), amen = $("#pz-amen");
  const choices = [0, 5, 10, 20];
  let choice = 0, tick = 0, endsAt = 0, total = 0;
  function paintTimer(remaining) {
    if (!choice) { label.textContent = "Silêncio"; timerButton.style.removeProperty("--prog"); return; }
    const mins = Math.max(0, Math.ceil(remaining / 60000));
    label.textContent = mins + " min";
    timerButton.style.setProperty("--prog", String(Math.min(1, 1 - remaining / total)));
  }
  function finish() {
    clearInterval(tick); choice = 0; paintTimer(0);
    snd("chime"); amen.hidden = false; $("#pz-stay").focus();
  }
  timerButton.addEventListener("click", () => {
    choice = choices[(choices.indexOf(choice) + 1) % choices.length];
    clearInterval(tick);
    if (!choice) { paintTimer(0); live.textContent = "Tempo de silêncio desligado."; return; }
    total = choice * 60000; endsAt = Date.now() + total; paintTimer(total);
    live.textContent = "Silêncio por " + choice + " minutos.";
    tick = setInterval(() => { const left = endsAt - Date.now(); if (left <= 0) finish(); else paintTimer(left); }, 1000);
  });
  $("#pz-stay").addEventListener("click", () => { amen.hidden = true; });

  /* ───── Poeira de luz e faíscas ───── */
  const canvas = $(".pz-motes");
  if (!reduced && canvas.getContext) {
    const g = canvas.getContext("2d"), dpr = Math.min(devicePixelRatio || 1, 2);
    let W = 0, H = 0, running = true;
    const fit = () => { W = innerWidth; H = innerHeight; canvas.width = W * dpr; canvas.height = H * dpr; g.setTransform(dpr, 0, 0, dpr, 0, 0); };
    fit(); addEventListener("resize", fit);
    const motes = Array.from({length: innerWidth < 700 ? 38 : 70}, () => ({x: Math.random() * W, y: Math.random() * H, r: .6 + Math.random() * 1.8, vx: (Math.random() - .5) * .12, vy: -.04 - Math.random() * .16, ph: Math.random() * 6.28, sp: .4 + Math.random() * 1.2}));
    const sparks = [];
    let last = performance.now();
    function frame(now) {
      if (!running) return;
      const dt = Math.min(48, now - last) / 16.7; last = now;
      g.clearRect(0, 0, W, H);
      for (const m of motes) {
        m.x += m.vx * dt; m.y += m.vy * dt; m.ph += .012 * m.sp * dt;
        if (m.y < -6) { m.y = H + 6; m.x = Math.random() * W; }
        if (m.x < -6) m.x = W + 6; else if (m.x > W + 6) m.x = -6;
        const a = (.25 + .5 * Math.abs(Math.sin(m.ph))) * .55;
        g.fillStyle = "rgba(255,226,160," + a.toFixed(3) + ")";
        g.beginPath(); g.arc(m.x, m.y, m.r, 0, 6.283); g.fill();
      }
      // Faíscas pequenas sobem das velas acesas.
      if (Math.random() < .05 * count()) {
        const lit = candles.filter(c => c.getAttribute("aria-pressed") === "true");
        const f = lit[(Math.random() * lit.length) | 0].querySelector(".pz-flame").getBoundingClientRect();
        sparks.push({x: f.left + f.width / 2, y: f.top + f.height * .2, vx: (Math.random() - .5) * .5, vy: -.5 - Math.random() * .7, life: 1, r: .7 + Math.random() * 1});
      }
      for (let i = sparks.length - 1; i >= 0; i--) {
        const s = sparks[i];
        s.x += s.vx * dt + Math.sin(s.y * .05) * .15; s.y += s.vy * dt; s.life -= .011 * dt;
        if (s.life <= 0) { sparks.splice(i, 1); continue; }
        g.fillStyle = "rgba(255," + (170 + (s.life * 60 | 0)) + ",90," + s.life.toFixed(2) + ")";
        g.beginPath(); g.arc(s.x, s.y, s.r, 0, 6.283); g.fill();
      }
      requestAnimationFrame(frame);
    }
    document.addEventListener("visibilitychange", () => { running = !document.hidden; if (running) { last = performance.now(); requestAnimationFrame(frame); } });
    requestAnimationFrame(frame);
  }
})();
