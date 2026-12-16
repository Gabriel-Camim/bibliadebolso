/* Sons do bibliadebolso.com: efeitos sonoros e música ambiente.
   Os efeitos são sintetizados aqui, na hora, com Web Audio (nenhum arquivo, nenhuma amostra de terceiros).
   As trilhas (static/audio/*.m4a) são geradas por tools/make_audio.py, também por síntese própria.
   Tudo começa desligado e só toca depois que a pessoa liga; o arquivo só é baixado quando há motivo. */
(() => {
  "use strict";
  if (window.BibliaSound) return;
  const root = document.documentElement;
  const KEY = "biblia.som.v1", POS = "biblia.som.pos";
  const TRACKS = [
    { id: "amanhecer", name: "Amanhecer", note: "Harpa suave e luz da manhã" },
    { id: "calmaria", name: "Calmaria", note: "Pad quente para ler e orar" },
    { id: "noite-estrelada", name: "Noite estrelada", note: "Sinos lentos, para o fim do dia" },
    { id: "presenca", name: "Presença", note: "Coro suave e silêncio, para orar" },
  ];
  const DEFAULTS = { sfx: false, music: false, track: "amanhecer", sfxVol: 0.6, musicVol: 0.5, background: false };
  const base = "/static/audio/";

  // O que a pessoa escolheu fica no aparelho só se aceitou as preferências; senão vale nesta aba.
  const store = () => (root.dataset.cookies === "preferences" ? localStorage : sessionStorage);
  let prefs = { ...DEFAULTS };
  try { Object.assign(prefs, JSON.parse(store().getItem(KEY) || "{}")); } catch {}
  if (!TRACKS.some(t => t.id === prefs.track)) prefs.track = DEFAULTS.track;
  const save = () => { try { store().setItem(KEY, JSON.stringify(prefs)); } catch {} };
  const clamp = (v, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, Number(v) || 0));

  /* ───────────── Efeitos ───────────── */
  let ctx = null, master = null, send = null, lastTap = 0;
  function engine() {
    if (ctx) { if (ctx.state === "suspended") ctx.resume().catch(() => {}); return ctx; }
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    master = ctx.createGain();
    master.gain.value = 1.7;            // cada efeito já nasce com pico baixo; a soma dos mais cheios fica abaixo de 0,6
    master.connect(ctx.destination);
    // Reverberação curta e macia para os sinos: ruído que decai.
    const len = Math.floor(ctx.sampleRate * 1.3), ir = ctx.createBuffer(2, len, ctx.sampleRate);
    for (let ch = 0; ch < 2; ch++) {
      const d = ir.getChannelData(ch);
      for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 2.6);
    }
    const verb = ctx.createConvolver(); verb.buffer = ir;
    send = ctx.createGain(); send.gain.value = 0.3;
    send.connect(verb); verb.connect(master);
    return ctx;
  }
  function level() { return clamp(prefs.sfxVol) * 0.9; }
  function voice(t0, peak, dur, attack = 0.004) {
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(Math.max(peak, 0.0002), t0 + attack);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    g.connect(master);
    return g;
  }
  function tone(freq, t0, dur, peak, type = "sine", glide = 0, wet = 0) {
    const o = ctx.createOscillator(), g = voice(t0, peak * level(), dur);
    o.type = type; o.frequency.setValueAtTime(freq, t0);
    if (glide) o.frequency.exponentialRampToValueAtTime(glide, t0 + dur);
    o.connect(g);
    if (wet) { const w = ctx.createGain(); w.gain.value = wet; g.connect(w); w.connect(send); }
    o.start(t0); o.stop(t0 + dur + 0.05);
  }
  function bell(freq, t0, peak, dur) {
    tone(freq, t0, dur, peak, "sine", 0, 0.9);
    tone(freq * 2.76, t0, dur * 0.45, peak * 0.22, "sine", 0, 0.9);
    tone(freq * 4.07, t0, dur * 0.25, peak * 0.08, "sine", 0, 0.9);
  }
  function noise(t0, dur, from, to, q, peak, type = "bandpass") {
    const n = Math.floor(ctx.sampleRate * (dur + 0.05)), buf = ctx.createBuffer(1, n, ctx.sampleRate), d = buf.getChannelData(0);
    for (let i = 0; i < n; i++) d[i] = Math.random() * 2 - 1;
    const src = ctx.createBufferSource(); src.buffer = buf;
    const f = ctx.createBiquadFilter(); f.type = type; f.Q.value = q;
    f.frequency.setValueAtTime(from, t0); f.frequency.exponentialRampToValueAtTime(to, t0 + dur);
    const g = voice(t0, peak * level(), dur, Math.min(0.03, dur / 3));
    src.connect(f); f.connect(g); src.start(t0); src.stop(t0 + dur + 0.05);
  }
  const SOUNDS = {
    tap: t => { tone(760, t, 0.07, 0.16, "sine", 520); tone(1520, t, 0.04, 0.04); },
    on: t => { tone(660, t, 0.09, 0.15); tone(990, t + 0.08, 0.14, 0.15, "sine", 0, 0.3); },
    off: t => { tone(880, t, 0.09, 0.13); tone(587, t + 0.08, 0.14, 0.12); },
    // Folha de papel: um raspão que sobe, o ar da página e o toque dela pousando.
    page: t => { noise(t, 0.2, 1300, 5200, 0.8, 0.5); noise(t + 0.07, 0.16, 3400, 1100, 0.7, 0.32, "highpass"); tone(150, t + 0.2, 0.09, 0.16, "sine", 75); },
    flick: t => { noise(t, 0.075, 2600, 5200, 1, 0.55); },
    flip: t => { noise(t, 0.05, 3200, 2400, 1.5, 0.3, "highpass"); noise(t + 0.075, 0.05, 3600, 2600, 1.5, 0.22, "highpass"); tone(310, t, 0.05, 0.08, "triangle", 220); },
    mark: t => { noise(t, 0.28, 1100, 3400, 1.1, 0.3); tone(880, t + 0.1, 0.22, 0.07, "sine", 0, 0.4); },
    spark: t => { [1568, 2093, 2637].forEach((f, i) => bell(f, t + i * 0.065, 0.11, 0.55)); },
    chime: t => { [1046.5, 1318.5, 1568].forEach((f, i) => bell(f, t + i * 0.1, 0.15, 1.1)); },
    level: t => { [523.25, 659.25, 783.99, 1046.5, 1318.5].forEach((f, i) => bell(f, t + i * 0.11, 0.15, 1.5)); },
    ignite: t => { noise(t, 0.2, 2400, 800, 0.9, 0.34); tone(180, t + 0.02, 0.16, 0.1, "sine", 120); bell(1760, t + 0.1, 0.05, 0.6); },
    soft: t => { tone(196, t, 0.2, 0.18, "triangle", 165); tone(165, t + 0.16, 0.26, 0.16, "triangle", 130); },
  };
  function play(name) {
    if (!prefs.sfx || !SOUNDS[name]) return;
    const now = performance.now();
    if (name === "tap" && now - lastTap < 45) return;
    if (name === "tap") lastTap = now;
    if (!engine()) return;
    try { SOUNDS[name](ctx.currentTime + 0.005); } catch {}
  }
  function preview(name) {            // o botão de teste toca mesmo com os efeitos desligados
    const was = prefs.sfx; prefs.sfx = true; play(name); prefs.sfx = was;
  }

  // Toques automáticos: botões dão um tique; links do menu viram página; ações marcadas com data-sfx escolhem o som.
  document.addEventListener("click", event => {
    if (!prefs.sfx) return;
    const marked = event.target.closest("[data-sfx]");
    if (marked) { if (marked.dataset.sfx !== "none") play(marked.dataset.sfx); return; }
    const favorite = event.target.closest("[data-favorite-button]");
    if (favorite) return play("spark");
    // Botões e links do menu do alto e da barra de baixo usam o mesmo toque dos demais botões.
    if (event.target.closest(".a-rail a, .a-top a, .a-drawer a, .tabbar a")) return play("tap");
    if (event.target.closest("button, .button, summary, [role=button], .vt, label.tier")) play("tap");
  }, true);
  // Outros módulos (tutorial, jornada, estudo) pedem um som sem depender deste arquivo estar carregado.
  window.addEventListener("biblia:sound", event => play(String(event.detail || "")));

  /* ───────────── Música ───────────── */
  let audio = null, fadeTimer = 0, ducked = 0, waiting = false;
  const target = () => clamp(prefs.musicVol) * 0.8 * (ducked ? 0.28 : 1);
  function fadeTo(volume, ms, done) {
    clearInterval(fadeTimer);
    if (!audio) return done && done();
    const from = audio.volume, steps = Math.max(1, Math.round(ms / 40));
    let i = 0;
    fadeTimer = setInterval(() => {
      i++;
      if (!audio) return clearInterval(fadeTimer);
      audio.volume = clamp(from + (volume - from) * (i / steps));
      if (i >= steps) { clearInterval(fadeTimer); done && done(); }
    }, 40);
  }
  function ensureAudio() {
    if (audio) return audio;
    // Música já ligada: o <head> da página começou a tocar a faixa; aqui só se assume esse mesmo elemento.
    audio = window.__bibliaAudio || new Audio();
    window.__bibliaAudio = null;
    if (!audio.dataset.early) { audio.loop = true; audio.preload = "auto"; audio.volume = 0; }
    audio.addEventListener("timeupdate", rememberPosition);
    audio.addEventListener("play", paint); audio.addEventListener("pause", paint);
    return audio;
  }
  function trackUrl() { return base + prefs.track + ".m4a"; }
  function rememberPosition() {
    if (!audio || audio.paused) return;
    try { sessionStorage.setItem(POS, JSON.stringify({ track: prefs.track, time: audio.currentTime, at: Date.now() })); } catch {}
  }
  function resumeTime() {
    try {
      const saved = JSON.parse(sessionStorage.getItem(POS) || "null");
      // Retoma do ponto em que a página anterior parou (somando o tempo da troca) quando é a mesma faixa e a troca foi agora há pouco.
      if (saved && saved.track === prefs.track && Date.now() - saved.at < 45000) return Math.max(0, saved.time + (Date.now() - saved.at) / 1000);
    } catch {}
    return 0;
  }
  function startMusic(fromStart = false) {
    if (window.__bibliaHold) return;              // chat de voz aberto: a música fica parada
    const el = ensureAudio();
    let resumed = false;
    if (el.dataset.early && el.dataset.track === prefs.track) {
      // Já está tocando (ou esperando o toque da pessoa): não troca a faixa nem reinicia.
      delete el.dataset.early;
      if (!el.paused) { waiting = false; mediaSession(); el.volume = Math.max(el.volume, 0); fadeTo(target(), 250); return; }
      if (el.readyState >= 1) return go(el);
      el.addEventListener("loadedmetadata", () => go(el), { once: true });
      return;
    }
    if (el.dataset.track !== prefs.track) {
      el.dataset.track = prefs.track;
      el.src = trackUrl();
      const at = fromStart ? 0 : resumeTime();
      if (at) {
        resumed = true;
        // Posiciona antes de tocar, para não aparecer um pedaço do começo da faixa; a faixa é um laço, então vale o resto da divisão.
        el.addEventListener("loadedmetadata", () => { try { if (el.duration) el.currentTime = at % el.duration; } catch {} }, { once: true });
      }
    }
    el.dataset.resumed = resumed ? "1" : (el.dataset.resumed || "");
    // Retomando, o som só começa depois do salto para o ponto certo (senão se ouve um instante do começo da faixa).
    if (resumed) { el.preload = "auto"; el.addEventListener("loadedmetadata", () => go(el), { once: true }); return; }
    go(el);
  }
  function go(el) {
    el.play().then(() => { waiting = false; fadeTo(target(), el.dataset.resumed ? 250 : 1800); el.dataset.resumed = ""; mediaSession(); })
      .catch(() => { waiting = true; });          // o navegador só deixa tocar depois de um toque da pessoa
  }
  function stopMusic() {
    waiting = false;
    fadeTo(0, 900, () => { if (audio) audio.pause(); });
  }
  function unlockOnGesture() {
    const go = () => { if (prefs.music && (waiting || (audio && audio.paused))) startMusic(); };
    for (const type of ["pointerdown", "keydown", "touchstart"]) window.addEventListener(type, go, { once: true, passive: true, capture: true });
  }
  function mediaSession() {
    if (!("mediaSession" in navigator) || !window.MediaMetadata) return;
    const t = TRACKS.find(x => x.id === prefs.track);
    navigator.mediaSession.metadata = new MediaMetadata({ title: t.name, artist: "bibliadebolso.com", album: "Trilhas para ler e orar" });
    navigator.mediaSession.setActionHandler("play", () => setMusic(true));
    navigator.mediaSession.setActionHandler("pause", () => setMusic(false));
  }
  // A leitura em voz alta e a conversa ao vivo ganham o primeiro plano: a música abaixa enquanto elas tocam.
  document.addEventListener("play", event => {
    if (event.target === audio || !(event.target instanceof HTMLMediaElement)) return;
    ducked++; if (audio && !audio.paused) fadeTo(target(), 400);
    const release = () => { ducked = Math.max(0, ducked - 1); if (audio && !audio.paused) fadeTo(target(), 900); };
    event.target.addEventListener("pause", release, { once: true }); event.target.addEventListener("ended", release, { once: true });
  }, true);
  window.addEventListener("pagehide", rememberPosition);
  // Segundo plano: ao sair da aba (ou apagar a tela) a música, a narração e o Ouvir param; ao voltar, a música retoma se tocava.
  // Quem quiser manter o som tocando liga "Continuar tocando em segundo plano" no painel de Sons.
  let bgPaused = false;
  function toBackground() {
    if (prefs.background || window.__bibliaHold) return;       // chat de voz aberto também continua
    bgPaused = !!audio && !audio.paused && prefs.music;
    if (audio) { clearInterval(fadeTimer); audio.pause(); }
    for (const el of document.querySelectorAll("audio,video")) if (el !== audio && !el.paused) el.pause();
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    window.dispatchEvent(new CustomEvent("biblia:background"));
  }
  function toForeground() {
    if (!bgPaused) return;
    bgPaused = false;
    if (prefs.music && !window.__bibliaHold) startMusic();
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") { rememberPosition(); toBackground(); } else toForeground();
  });

  let held = false, heldWasPlaying = false;
  function hold(on) {                // o chat de voz para a música (sem mudar a preferência) e a devolve ao terminar
    if (on) {
      if (held) return;
      held = true; window.__bibliaHold = true;
      heldWasPlaying = !!audio && !audio.paused;
      waiting = false;
      if (audio) { clearInterval(fadeTimer); audio.pause(); }
    } else {
      if (!held && !window.__bibliaHold) return;
      if (!held) heldWasPlaying = prefs.music;     // a pausa veio antes deste script carregar
      held = false; window.__bibliaHold = false;
      if (prefs.music && heldWasPlaying) startMusic();
      heldWasPlaying = false;
    }
  }
  function setMusic(on) {
    prefs.music = !!on; save();
    if (on) startMusic(); else stopMusic();
    paint(); sync();
  }
  function setSfx(on) {
    prefs.sfx = !!on; save();
    if (on) preview("on"); paint(); sync();
  }
  function pickTrack(id) {
    if (!TRACKS.some(t => t.id === id)) return;
    prefs.track = id; prefs.music = true; save();
    if (audio) { fadeTo(0, 400, () => { audio.pause(); delete audio.dataset.track; startMusic(true); }); } else startMusic(true);
    paint(); sync();
  }

  /* ───────────── Botões do site e painel ───────────── */
  function paint() {
    window.dispatchEvent(new CustomEvent("biblia:sound-state"));
    const playing = prefs.music && audio && !audio.paused;
    for (const b of document.querySelectorAll("[data-sound-open]")) {
      b.classList.toggle("is-on", !!(playing || prefs.sfx));
      b.setAttribute("aria-label", prefs.music || prefs.sfx ? "Sons e música: ligados" : "Sons e música: desligados");
    }
  }
  let panel = null, opener = null;
  const CSS = `
.snd{position:fixed;z-index:80;right:max(.75rem,env(safe-area-inset-right));top:4.4rem;width:min(21.5rem,calc(100vw - 1.5rem));max-height:calc(100dvh - 5.5rem);overflow:auto;padding:1rem 1rem .9rem;border:1px solid var(--line-2,#c9bfa1);border-radius:1rem;background:var(--surface,#fffdf6);color:var(--ink,#1f2a22);box-shadow:0 18px 50px #0003;animation:snd-in .18s ease-out}
@keyframes snd-in{from{opacity:0;transform:translateY(-.4rem) scale(.98)}}
.snd h2{margin:0 0 .15rem;font:600 1.25rem var(--serif,Georgia,serif)}
.snd p.snd-sub{margin:0 0 .8rem;color:var(--muted,#5d6455);font-size:.85rem}
.snd-x{position:absolute;right:.5rem;top:.5rem;width:2.2rem;height:2.2rem;border:0;border-radius:50%;background:transparent;color:inherit;font-size:1.3rem;line-height:1;cursor:pointer}
.snd-x:hover{background:var(--surface-3,#ede4cb)}
.snd-row{display:flex;align-items:center;justify-content:space-between;gap:.8rem;padding:.55rem 0;border-top:1px solid var(--line,#ddd5bc)}
.snd-row strong{display:block;font-size:.95rem}.snd-row small{color:var(--muted,#5d6455);font-size:.78rem}
.snd-sw{appearance:none;position:relative;flex:none;width:2.9rem;height:1.7rem;border:0;border-radius:99px;background:var(--line-2,#c9bfa1);cursor:pointer;transition:background .2s}
.snd-sw::after{content:"";position:absolute;left:.2rem;top:.2rem;width:1.3rem;height:1.3rem;border-radius:50%;background:#fff;box-shadow:0 1px 3px #0004;transition:transform .2s}
.snd-sw[aria-checked="true"]{background:var(--forest,#2f4a3a)}.snd-sw[aria-checked="true"]::after{transform:translateX(1.2rem)}
.snd-sw:focus-visible,.snd-x:focus-visible,.snd-track:focus-visible,.snd-chip:focus-visible{outline:2px solid var(--focus,#8a6a2c);outline-offset:2px}
.snd-tracks{display:grid;gap:.4rem;margin:.2rem 0 .6rem}
.snd-track{display:flex;align-items:center;gap:.7rem;width:100%;padding:.55rem .7rem;border:1px solid var(--line,#ddd5bc);border-radius:.7rem;background:transparent;color:inherit;font:inherit;text-align:left;cursor:pointer}
.snd-track[aria-checked="true"]{border-color:var(--forest,#2f4a3a);background:var(--surface-2,#f7f1df)}
.snd-track b{display:block;font-size:.92rem}.snd-track small{color:var(--muted,#5d6455);font-size:.76rem}
.snd-dot{flex:none;width:.95rem;height:.95rem;border:2px solid var(--line-2,#c9bfa1);border-radius:50%}
.snd-track[aria-checked="true"] .snd-dot{border-color:var(--forest,#2f4a3a);background:radial-gradient(var(--forest,#2f4a3a) 45%,transparent 50%)}
.snd label.snd-vol{display:grid;gap:.15rem;margin:.35rem 0;font-size:.82rem;color:var(--muted,#5d6455)}
.snd input[type=range]{width:100%;accent-color:var(--forest,#2f4a3a)}
.snd-test{display:flex;flex-wrap:wrap;gap:.4rem;margin-top:.5rem;padding-top:.65rem;border-top:1px solid var(--line,#ddd5bc)}
.snd-test span{flex:1 0 100%;font-size:.78rem;color:var(--muted,#5d6455)}
.snd-chip{padding:.35rem .7rem;border:1px solid var(--line-2,#c9bfa1);border-radius:99px;background:transparent;color:inherit;font:inherit;font-size:.82rem;cursor:pointer}
.snd-chip:hover{background:var(--surface-2,#f7f1df)}
.sound-launch.is-on{color:var(--gold-ink,#8a5a14)}
@media(max-width:48rem){.snd{top:auto;right:.6rem;left:.6rem;bottom:calc(4.6rem + env(safe-area-inset-bottom));width:auto;max-height:calc(100dvh - 7rem)}}
@media(prefers-reduced-motion:reduce){.snd{animation:none}.snd-sw,.snd-sw::after{transition:none}}`;
  function sync() {
    if (!panel) return;
    panel.querySelector("[data-sw=sfx]").setAttribute("aria-checked", String(prefs.sfx));
    panel.querySelector("[data-sw=music]").setAttribute("aria-checked", String(prefs.music));
    panel.querySelector("[data-sw=bg]").setAttribute("aria-checked", String(!!prefs.background));
    for (const t of panel.querySelectorAll(".snd-track")) t.setAttribute("aria-checked", String(t.dataset.id === prefs.track));
    panel.querySelector("[data-vol=music]").value = prefs.musicVol;
    panel.querySelector("[data-vol=sfx]").value = prefs.sfxVol;
  }
  function close() {
    if (!panel) return;
    panel.remove(); panel = null;
    document.removeEventListener("keydown", onKey, true); document.removeEventListener("pointerdown", onOutside, true);
    if (opener && document.contains(opener)) opener.focus({ preventScroll: true });
  }
  const onKey = e => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  const onOutside = e => { if (panel && !panel.contains(e.target) && !e.target.closest("[data-sound-open]")) close(); };
  function open(button) {
    if (panel) return close();
    opener = button || null;
    if (!document.getElementById("snd-css")) document.head.append(Object.assign(document.createElement("style"), { id: "snd-css", textContent: CSS }));
    panel = document.createElement("section");
    panel.className = "snd"; panel.setAttribute("role", "dialog"); panel.setAttribute("aria-label", "Sons e música");
    panel.innerHTML = `
      <button class="snd-x" type="button" data-sfx="none" aria-label="Fechar">×</button>
      <h2>Sons e música</h2><p class="snd-sub">Tudo criado para este site, sem direitos de terceiros. Começa desligado.</p>
      <div class="snd-row"><div><strong>Efeitos sonoros</strong><small>Toques, páginas e conquistas</small></div>
        <button class="snd-sw" type="button" role="switch" data-sw="sfx" data-sfx="none" aria-label="Efeitos sonoros"></button></div>
      <div class="snd-row"><div><strong>Música ambiente</strong><small>Toca em laço enquanto você lê</small></div>
        <button class="snd-sw" type="button" role="switch" data-sw="music" data-sfx="none" aria-label="Música ambiente"></button></div>
      <div class="snd-row"><div><strong>Continuar tocando em segundo plano</strong><small>Mantém a música e a narração ao sair da aba ou apagar a tela</small></div>
        <button class="snd-sw" type="button" role="switch" data-sfx="none" data-sw="bg" aria-label="Continuar tocando em segundo plano"></button></div>
      <div class="snd-tracks" role="radiogroup" aria-label="Trilha">${TRACKS.map(t =>
        `<button class="snd-track" type="button" role="radio" data-sfx="none" data-id="${t.id}"><span class="snd-dot"></span><span><b>${t.name}</b><small>${t.note}</small></span></button>`).join("")}</div>
      <label class="snd-vol">Volume da música<input type="range" min="0.05" max="1" step="0.05" data-vol="music"></label>
      <label class="snd-vol">Volume dos efeitos<input type="range" min="0.05" max="1" step="0.05" data-vol="sfx"></label>
      <div class="snd-test"><span>Ouvir os efeitos</span>
        ${[["tap", "Toque"], ["page", "Página"], ["flip", "Virar"], ["mark", "Grifar"], ["spark", "Favorito"], ["chime", "Conquista"], ["level", "Nível"]]
          .map(([id, label]) => `<button class="snd-chip" type="button" data-sfx="none" data-test="${id}">${label}</button>`).join("")}</div>`;
    document.body.append(panel);
    panel.addEventListener("click", event => {
      const el = event.target.closest("button"); if (!el) return;
      if (el.matches(".snd-x")) close();
      else if (el.dataset.sw === "sfx") setSfx(!prefs.sfx);
      else if (el.dataset.sw === "music") setMusic(!prefs.music);
      else if (el.dataset.sw === "bg") { prefs.background = !prefs.background; save(); sync(); }
      else if (el.dataset.id) pickTrack(el.dataset.id);
      else if (el.dataset.test) preview(el.dataset.test);
    });
    panel.addEventListener("input", event => {
      const range = event.target.closest("[data-vol]"); if (!range) return;
      if (range.dataset.vol === "music") { prefs.musicVol = clamp(range.value); if (audio && !audio.paused) audio.volume = target(); }
      else prefs.sfxVol = clamp(range.value);
      save();
    });
    panel.addEventListener("change", event => { if (event.target.dataset.vol === "sfx") preview("tap"); });
    document.addEventListener("keydown", onKey, true); document.addEventListener("pointerdown", onOutside, true);
    sync();
    panel.querySelector(".snd-sw").focus({ preventScroll: true });
  }

  window.BibliaSound = {
    play, preview, toggle: open, open, close, tracks: TRACKS, get prefs() { return { ...prefs }; }, toBackground, toForeground,
    setMusic, setSfx, pick: pickTrack, hold,
    get state() { return { playing: !!audio && !audio.paused, time: audio ? audio.currentTime : 0, volume: audio ? audio.volume : 0, src: audio ? audio.currentSrc : "", ctx: ctx ? ctx.state : "none", error: audio && audio.error ? audio.error.code : 0 }; },
  };
  paint();
  if (prefs.music) { startMusic(); unlockOnGesture(); }
})();
