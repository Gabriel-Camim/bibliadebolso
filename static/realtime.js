// Chat de voz com o guia: tela cheia, espectro circular (ouvindo/falando) e legendas da conversa.
// Voz por WebRTC direto com a OpenAI (chave temporária do servidor) ou pelo agente da ElevenLabs.
(() => {
  const root = document.querySelector("[data-call]");
  const openers = document.querySelectorAll("[data-call-open]");
  if (!root || !window.RTCPeerConnection || !navigator.mediaDevices) { openers.forEach(b => { b.hidden = true; }); return; }
  document.body.append(root);            // fora do caderno e do cabeçalho do site: o chat de voz cobre a tela toda
  const $ = s => root.querySelector(s);
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || root.dataset.token || "";
  const els = {
    state: $("[data-call-state]"), timer: $("[data-call-timer]"), orb: $("[data-call-orb]"), canvas: $("[data-call-canvas]"),
    intro: $("[data-call-intro]"), consent: $("[data-call-consent]"), log: $("[data-call-log]"), note: $("[data-call-note]"),
    start: $("[data-call-start]"), end: $("[data-call-end]"), mute: $("[data-call-mute]"), close: $("[data-call-close]"),
  };
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let pc = null, channel = null, stream = null, audioEl = null, session = null, timer = null, started = 0, active = false, eleven = null;
  let ctx = null, inAn = null, outAn = null, wake = null, muted = false, state = "idle", assistantLine = null, ghost = null, lastOpener = null;
  const handled = new Set();

  // ───────── estado e legendas
  const LABEL = {idle: "Pronto para começar", connecting: "Conectando…", listening: "Ouvindo você", thinking: "Pensando…", speaking: "Falando", searching: "Consultando a Bíblia…", ended: "Conversa encerrada"};
  // A música do site para assim que o chat de voz começa e só volta (se estava tocando) quando ele termina.
  let heldWas = false;
  function holdMusic(on) {
    const s = window.BibliaSound;
    if (s && s.hold) { s.hold(on); return; }
    window.__bibliaHold = on;
    const a = window.__bibliaAudio;
    if (on) { heldWas = !!a && !a.paused; if (a) a.pause(); }
    else if (heldWas && a) { heldWas = false; a.play().catch(() => {}); }
  }
  function setState(next, label) {
    if (next === "idle" || next === "ended") holdMusic(false);
    state = next; root.dataset.state = next === "listening" || next === "thinking" || next === "speaking" || next === "searching" ? "live" : next;
    root.dataset.phase = next;
    els.state.textContent = label || LABEL[next] || "";
  }
  const note = (text, link) => {
    els.note.textContent = text || "";
    if (link) els.note.append(" ", Object.assign(document.createElement("a"), {href: link.url, textContent: link.text}));
  };
  const post = (url, body) => fetch(url, {method: "POST", credentials: "same-origin", keepalive: true,
    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf()}, body: JSON.stringify(body || {})});
  function scrollLog() { els.log.scrollTop = els.log.scrollHeight; }
  function dropGhost() { if (ghost) { ghost.remove(); ghost = null; } }
  function line(who, text) {
    dropGhost();
    const li = document.createElement("li");
    li.className = who === "user" ? "c-user" : "c-ai"; li.textContent = text;
    els.log.append(li); scrollLog();
    return li;
  }
  function showGhost() {
    if (ghost) return;
    ghost = document.createElement("li"); ghost.className = "c-ghost"; ghost.innerHTML = "<i></i><i></i><i></i>";
    els.log.append(ghost); scrollLog();
  }
  const transcriptText = () => [...els.log.querySelectorAll("li:not(.c-ghost)")].map(li => (li.classList.contains("c-user") ? "Você: " : "Guia: ") + li.textContent).join("\n");

  // ───────── espectro circular
  const bars = 80;
  const cur = {ai: new Float32Array(bars / 2 + 1), me: new Float32Array(bars / 2 + 1)};
  const bufs = {};
  let raf = 0, level = 0, t0 = performance.now();
  function freq(which) {
    if (eleven) {
      try { return {data: which === "ai" ? eleven.getOutputByteFrequencyData() : eleven.getInputByteFrequencyData(), span: 0.3}; } catch { return null; }
    }
    const an = which === "ai" ? outAn : inAn;
    if (!an) return null;
    const data = bufs[which] || (bufs[which] = new Uint8Array(an.frequencyBinCount));
    an.getByteFrequencyData(data);
    return {data, span: 0.2};
  }
  function energy(which, out) {
    const f = freq(which); let sum = 0;
    for (let i = 0; i < out.length; i++) {
      let v = 0;
      if (f && f.data.length) {
        const n = f.data.length, hi = Math.max(4, Math.floor(n * f.span));
        const a = 1 + Math.floor((i / out.length) * hi), b = 1 + Math.floor(((i + 1) / out.length) * hi);
        for (let k = a; k <= Math.min(b, n - 1); k++) v = Math.max(v, f.data[k]);
        v = Math.pow(v / 255, 1.35) * (1 + i / out.length * 0.9);   // realça agudos, que ficam fracos na voz
      }
      out[i] = Math.max(v, out[i] * 0.88 + v * 0.12);            // sobe rápido, desce devagar
      sum += out[i];
    }
    return sum / out.length;
  }
  function draw(now) {
    raf = requestAnimationFrame(draw);
    const c = els.canvas, size = c.clientWidth;
    if (!size) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    if (c.width !== Math.round(size * dpr)) { c.width = c.height = Math.round(size * dpr); }
    const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, size, size);
    const t = (now - t0) / 1000, mid = size / 2, r0 = size * 0.36;
    const live = active && state !== "connecting";
    const ai = live ? energy("ai", cur.ai) : 0, me = live && !muted ? energy("me", cur.me) : 0;
    if (!live) { cur.ai.fill(0); cur.me.fill(0); }
    const lvl = Math.max(ai, me * 0.8); level += (lvl - level) * 0.25;
    els.orb.style.setProperty("--lvl", reduced ? "0" : Math.min(1, level * 2.2).toFixed(3));
    // halo
    const halo = g.createRadialGradient(mid, mid, r0 * 0.7, mid, mid, r0 * (1.25 + level * 0.5));
    const warm = state === "speaking" || ai > me;
    halo.addColorStop(0, warm ? "rgba(232,201,122,.30)" : "rgba(160,205,150,.22)"); halo.addColorStop(1, "rgba(0,0,0,0)");
    g.fillStyle = halo; g.beginPath(); g.arc(mid, mid, r0 * (1.25 + level * 0.5), 0, 7); g.fill();
    g.lineCap = "round";
    const wave = state === "thinking" || state === "searching" || state === "connecting";
    for (let i = 0; i < bars; i++) {
      const idx = i <= bars / 2 ? i : bars - i;                      // espelhado: esquerda = direita
      const ang = -Math.PI / 2 + (i / bars) * Math.PI * 2, cs = Math.cos(ang), sn = Math.sin(ang);
      const breath = 0.025 + 0.015 * Math.sin(t * 1.6 + i * 0.25);
      let sweep = 0; if (wave) { const d = ((ang + t * 2.4) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2); sweep = Math.max(0, 1 - Math.min(d, Math.PI * 2 - d) / 0.9) * 0.2; }
      const outer = size * (breath + cur.ai[idx] * 0.12 + sweep * 0.7) * (reduced ? 0.4 : 1);
      const inner = size * (cur.me[idx] * 0.07);
      g.strokeStyle = `hsl(${44 + idx * 1.3},${46 + cur.ai[idx] * 26}%,${66 + cur.ai[idx] * 8}%)`;
      g.lineWidth = Math.max(2, size * 0.011);
      g.beginPath(); g.moveTo(mid + cs * (r0 + 3), mid + sn * (r0 + 3)); g.lineTo(mid + cs * (r0 + 3 + outer), mid + sn * (r0 + 3 + outer)); g.stroke();
      if (inner > 1.5) {
        g.strokeStyle = "rgba(255,244,214,.85)"; g.lineWidth = Math.max(2, size * 0.01);
        g.beginPath(); g.moveTo(mid + cs * (r0 - 4), mid + sn * (r0 - 4)); g.lineTo(mid + cs * (r0 - 4 - inner), mid + sn * (r0 - 4 - inner)); g.stroke();
      }
    }
    // anel fino de referência
    g.strokeStyle = "rgba(243,223,170,.28)"; g.lineWidth = 1.5; g.beginPath(); g.arc(mid, mid, r0, 0, 7); g.stroke();
  }
  const startDraw = () => { if (!raf) { t0 = performance.now(); raf = requestAnimationFrame(draw); } };
  const stopDraw = () => { cancelAnimationFrame(raf); raf = 0; };

  function wireAnalysers(mic, remote) {
    try {
      ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
      ctx.resume?.();
      if (mic) { inAn = ctx.createAnalyser(); inAn.fftSize = 512; inAn.smoothingTimeConstant = 0.6; ctx.createMediaStreamSource(mic).connect(inAn); }
      if (remote) { outAn = ctx.createAnalyser(); outAn.fftSize = 512; outAn.smoothingTimeConstant = 0.6; ctx.createMediaStreamSource(remote).connect(outAn); }
    } catch {}
  }

  // ───────── abrir / fechar a tela
  function open() {
    lastOpener = document.activeElement;
    root.hidden = false; document.documentElement.classList.add("call-open");
    if (!active) {
      setState("idle"); els.intro.hidden = false;
      els.start.hidden = false; els.end.hidden = true; els.mute.hidden = true; els.close.hidden = false;
      els.start.querySelector(".lb").textContent = els.log.children.length ? "Iniciar de novo" : "Iniciar chat de voz";
    }
    startDraw(); els.start.focus({preventScroll: true});
  }
  async function close() {
    if (active) await finish();
    root.hidden = true; document.documentElement.classList.remove("call-open"); stopDraw();
    if (lastOpener && lastOpener.focus) lastOpener.focus({preventScroll: true});
  }
  openers.forEach(b => b.addEventListener("click", open));
  els.close.addEventListener("click", close);
  root.addEventListener("keydown", e => {
    if (e.key === "Escape") { e.preventDefault(); if (active) finish(); else close(); return; }
    if (e.key !== "Tab") return;
    const items = [...root.querySelectorAll("button:not([hidden]):not(:disabled), input, a[href]")].filter(x => x.offsetParent !== null);
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });

  // ───────── ligar
  async function begin() {
    if (els.consent && !els.consent.checked) { note("Marque a autorização para conversar por voz."); els.consent.focus(); return; }
    note(""); els.start.disabled = true; holdMusic(true); setState("connecting");
    let data;
    try {
      const response = await post(root.dataset.start, {verse_id: Number(root.dataset.verse), consent: els.consent ? els.consent.checked : undefined});
      data = await response.json().catch(() => ({}));
      if (!response.ok) {
        note(data.message || "Não consegui abrir o chat de voz.", data.url ? {url: data.url, text: "Ver o plano de IA"} : null);
        els.start.disabled = false; setState("idle"); return;
      }
    } catch { note("Sem conexão com o servidor."); els.start.disabled = false; setState("idle"); return; }
    session = data; els.log.replaceChildren(); els.intro.hidden = true;
    if (data.provider === "elevenlabs") return beginEleven(data);
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}});
    } catch { note("Não consegui acessar o microfone. Permita o acesso no navegador."); await endSession(); return; }
    try {
      pc = new RTCPeerConnection();
      audioEl = Object.assign(document.createElement("audio"), {autoplay: true});
      pc.ontrack = event => { audioEl.srcObject = event.streams[0]; wireAnalysers(null, event.streams[0]); };
      wireAnalysers(stream, null);
      stream.getTracks().forEach(track => pc.addTrack(track, stream));
      channel = pc.createDataChannel("oai-events");
      channel.onmessage = event => { try { onEvent(JSON.parse(event.data)); } catch {} };
      channel.onopen = () => { if (active) { setState("listening"); note(""); } };
      pc.onconnectionstatechange = () => { if (active && ["failed", "disconnected", "closed"].includes(pc.connectionState)) { note("A conexão caiu."); finish(); } };
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      const answer = await fetch("https://api.openai.com/v1/realtime/calls", {
        method: "POST", body: offer.sdp, headers: {Authorization: `Bearer ${session.secret}`, "Content-Type": "application/sdp"}});
      if (!answer.ok) throw new Error(String(answer.status));
      await pc.setRemoteDescription({type: "answer", sdp: await answer.text()});
    } catch { note("Não consegui conectar a voz agora. Tente de novo em instantes."); await endSession(); return; }
    goLive();
  }

  // ElevenLabs (agente de voz): o SDK abre o microfone, toca a voz e trata interrupções; o servidor só entregou a URL assinada.
  let sdkPromise = null;
  const loadSdk = () => sdkPromise || (sdkPromise = new Promise((resolve, reject) => {
    if (window.ElevenConversation) return resolve(window.ElevenConversation);
    const tag = Object.assign(document.createElement("script"), {src: root.dataset.sdk || "/static/vendor/elevenlabs/client.js", async: true});
    tag.onload = () => window.ElevenConversation ? resolve(window.ElevenConversation) : reject(new Error("sdk"));
    tag.onerror = () => { sdkPromise = null; reject(new Error("sdk")); };
    document.head.append(tag);
  }));
  async function beginEleven(data) {
    try {
      const Conversation = await loadSdk();
      const o = data.overrides || {};
      eleven = await Conversation.startSession({
        signedUrl: data.signed_url,
        overrides: {agent: {prompt: {prompt: o.prompt}, firstMessage: o.first_message, language: o.language}, tts: {voiceId: o.voice_id}},
        workletPaths: {rawAudioProcessor: "/static/vendor/elevenlabs/rawAudioProcessor.js", audioConcatProcessor: "/static/vendor/elevenlabs/audioConcatProcessor.js"},
        clientTools: {
          buscar_passagens: async args => {
            setState("searching");
            let output = {passagens: []};
            try {
              const response = await post(root.dataset.search, {consulta: (args || {}).consulta, verse_id: Number(root.dataset.verse)});
              if (response.ok) output = await response.json();
            } catch {}
            return JSON.stringify(output);
          }
        },
        onMessage: m => { const text = (m.message || "").trim(); if (text) line(m.source === "user" || m.role === "user" ? "user" : "ai", text); },
        onModeChange: m => { if (active) setState(m.mode === "speaking" ? "speaking" : "listening"); },
        onDisconnect: () => { if (active) { note("A conversa terminou."); finish(); } },
        onError: () => note("A voz encontrou um problema nesta conversa."),
      });
    } catch { note("Não consegui conectar a voz agora. Confira o microfone e tente de novo."); await endSession(); return; }
    goLive();
  }

  function goLive() {
    active = true; started = Date.now(); muted = false;
    setState("listening");
    els.start.hidden = true; els.start.disabled = false; els.close.hidden = true; els.end.hidden = false; els.mute.hidden = false;
    els.mute.setAttribute("aria-pressed", "false"); els.mute.querySelector(".lb").textContent = "Silenciar";
    els.timer.hidden = false; tick(); timer = setInterval(tick, 1000);
    els.end.focus({preventScroll: true});
    startDraw();
    try { navigator.wakeLock?.request("screen").then(l => { wake = l; }).catch(() => {}); } catch {}
  }
  function tick() {
    const left = Math.max(0, session.max_seconds - Math.floor((Date.now() - started) / 1000));
    els.timer.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    if (left <= 0) { note("O tempo desta conversa acabou."); finish(); }
  }

  els.mute.addEventListener("click", () => {
    muted = !muted;
    stream?.getAudioTracks().forEach(t => { t.enabled = !muted; });
    try { eleven?.setMicMuted(muted); } catch {}
    els.mute.setAttribute("aria-pressed", String(muted));
    els.mute.querySelector(".lb").textContent = muted ? "Ativar microfone" : "Silenciar";
    els.mute.querySelector(".ic").innerHTML = muted ? MIC_OFF : MIC_ON;
    note(muted ? "Microfone silenciado. O guia não está te ouvindo." : "");
  });
  const MIC_ON = els.mute.querySelector(".ic").innerHTML;
  const MIC_OFF = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 4l16 16M9 9V6a3 3 0 0 1 5.7-1.3M15 10v1a3 3 0 0 1-4.5 2.6M5.5 11a6.5 6.5 0 0 0 10.2 5.3M18.5 11a6.5 6.5 0 0 1-.6 2.7M12 17.5V21"/></svg>';

  // ───────── eventos da OpenAI Realtime
  function onEvent(e) {
    switch (e.type) {
      case "input_audio_buffer.speech_started": setState("listening"); assistantLine = null; showGhost(); break;
      case "input_audio_buffer.speech_stopped": setState("thinking"); break;
      case "conversation.item.input_audio_transcription.completed":
        if (e.transcript && e.transcript.trim()) line("user", e.transcript.trim()); else dropGhost();
        break;
      case "output_audio_buffer.started": setState("speaking"); break;
      case "output_audio_buffer.stopped": case "output_audio_buffer.cleared": if (state === "speaking") setState("listening"); break;
      case "response.output_audio_transcript.delta":
      case "response.audio_transcript.delta":
        if (state !== "speaking") setState("speaking");
        if (!assistantLine) assistantLine = line("ai", "");
        assistantLine.textContent += e.delta || ""; scrollLog();
        break;
      case "response.output_audio_transcript.done":
      case "response.audio_transcript.done": assistantLine = null; break;
      case "response.function_call_arguments.done": runTool(e); break;
      case "error": note("A IA encontrou um problema nesta conversa."); break;
    }
  }
  async function runTool(e) {
    if (e.name !== "buscar_passagens" || handled.has(e.call_id)) return;
    handled.add(e.call_id);
    setState("searching");
    let output = {passagens: []};
    try {
      const args = JSON.parse(e.arguments || "{}");
      const response = await post(root.dataset.search, {consulta: args.consulta, verse_id: Number(root.dataset.verse)});
      if (response.ok) output = await response.json();
    } catch {}
    if (!channel || channel.readyState !== "open") return;
    channel.send(JSON.stringify({type: "conversation.item.create", item: {type: "function_call_output", call_id: e.call_id, output: JSON.stringify(output)}}));
    channel.send(JSON.stringify({type: "response.create"}));
    setState("thinking");
  }

  // ───────── encerrar
  async function endSession() {
    const had = active, hadLines = els.log.children.length > 0;
    clearInterval(timer); timer = null; active = false;
    try { channel && channel.close(); } catch {}
    try { pc && pc.close(); } catch {}
    if (eleven) { const c = eleven; eleven = null; try { await c.endSession(); } catch {} }
    if (stream) stream.getTracks().forEach(t => t.stop());
    if (audioEl) { audioEl.srcObject = null; audioEl = null; }
    try { ctx && ctx.close(); } catch {}
    try { wake && wake.release(); } catch {} wake = null;
    pc = channel = stream = ctx = inAn = outAn = null; assistantLine = null; dropGhost(); muted = false;
    els.timer.hidden = true; els.end.hidden = true; els.mute.hidden = true; els.close.hidden = false; els.start.hidden = false; els.start.disabled = false;
    els.mute.querySelector(".ic").innerHTML = MIC_ON;
    els.start.querySelector(".lb").textContent = (had || hadLines) ? "Iniciar de novo" : "Iniciar chat de voz";
    setState(had ? "ended" : "idle");
    if (had && hadLines) offerCopy();
    if (session) { const id = session.id; session = null; try { await post(root.dataset.finish, {id}); } catch {} }
  }
  function offerCopy() {
    if (els.note.textContent === "") note("A conversa não fica guardada por nós.");
    const copy = Object.assign(document.createElement("button"), {type: "button", textContent: "Copiar texto", className: "call-copy"});
    copy.style.cssText = "margin-left:.6rem;background:none;border:1px solid #f0d9a0aa;border-radius:999px;color:inherit;padding:.15rem .7rem;font:inherit;cursor:pointer";
    copy.addEventListener("click", async () => { try { await navigator.clipboard.writeText(transcriptText()); copy.textContent = "Copiado"; } catch { copy.textContent = "Não deu para copiar"; } });
    els.note.append(copy);
  }
  async function finish() { if (session || active) await endSession(); }

  els.start.addEventListener("click", () => { if (!els.start.disabled) begin(); });
  els.end.addEventListener("click", () => finish());
  window.addEventListener("pagehide", () => { if (session) { post(root.dataset.finish, {id: session.id}); } });
  document.addEventListener("visibilitychange", () => { if (!root.hidden && document.visibilityState === "visible") startDraw(); });

  // Chegou por "Conversar" (?voz=1): a tela do chat de voz já abre, pronta para começar.
  try {
    const url = new URL(location.href);
    if (url.searchParams.get("voz") === "1") { url.searchParams.delete("voz"); history.replaceState(null, "", url); setTimeout(open, 250); }
  } catch {}
})();
