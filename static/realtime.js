// Conversa ao vivo: microfone e voz da IA por WebRTC direto com a OpenAI (Realtime), com chave temporária do servidor.
(() => {
  const root = document.querySelector("[data-live]");
  if (!root || !window.RTCPeerConnection || !navigator.mediaDevices) { if (root) root.hidden = true; return; }
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || root.dataset.token || "";
  const button = root.querySelector("[data-live-toggle]");
  const statusEl = root.querySelector("[data-live-status]");
  const log = root.querySelector("[data-live-log]");
  const consent = root.querySelector("[data-live-consent]");
  const timerEl = root.querySelector("[data-live-timer]");
  let pc = null, channel = null, stream = null, audioEl = null, session = null, timer = null, started = 0, active = false, eleven = null;
  let assistantLine = null;
  const handled = new Set();

  const say = text => { statusEl.textContent = text; };
  const post = (url, body) => fetch(url, {method: "POST", credentials: "same-origin", keepalive: true,
    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf()}, body: JSON.stringify(body || {})});
  function line(who, text) {
    const li = document.createElement("li");
    li.className = "live-" + who;
    li.textContent = text;
    log.append(li);
    li.scrollIntoView({block: "nearest"});
    return li;
  }

  async function begin() {
    if (consent && !consent.checked) { say("Marque a autorização para conversar por voz."); consent.focus(); return; }
    button.disabled = true; say("Abrindo a conversa…");
    let data;
    try {
      const response = await post(root.dataset.start, {verse_id: Number(root.dataset.verse), consent: consent ? consent.checked : undefined});
      data = await response.json().catch(() => ({}));
      if (!response.ok) {
        say(data.message || "Não consegui abrir a conversa ao vivo.");
        if (data.url) { const a = Object.assign(document.createElement("a"), {href: data.url, textContent: " Ver o plano de IA"}); statusEl.append(a); }
        button.disabled = false; return;
      }
    } catch { say("Sem conexão com o servidor."); button.disabled = false; return; }
    session = data;
    if (data.provider === "elevenlabs") { await beginEleven(data); return; }
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}});
    } catch {
      say("Não consegui acessar o microfone. Permita o acesso no navegador."); await endSession(); return;
    }
    try {
      pc = new RTCPeerConnection();
      audioEl = Object.assign(document.createElement("audio"), {autoplay: true});
      pc.ontrack = event => { audioEl.srcObject = event.streams[0]; };
      stream.getTracks().forEach(track => pc.addTrack(track, stream));
      channel = pc.createDataChannel("oai-events");
      channel.onmessage = event => { try { onEvent(JSON.parse(event.data)); } catch {} };
      channel.onopen = () => { say("Pode falar. Eu escuto e você pode me interromper."); };
      pc.onconnectionstatechange = () => { if (active && ["failed", "disconnected", "closed"].includes(pc.connectionState)) { say("A conexão caiu."); finish(); } };
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      const answer = await fetch("https://api.openai.com/v1/realtime/calls", {
        method: "POST", body: offer.sdp, headers: {Authorization: `Bearer ${session.secret}`, "Content-Type": "application/sdp"}});
      if (!answer.ok) throw new Error(String(answer.status));
      await pc.setRemoteDescription({type: "answer", sdp: await answer.text()});
    } catch {
      say("Não consegui conectar a voz agora. Tente de novo em instantes."); await endSession(); return;
    }
    active = true; started = Date.now();
    button.disabled = false; button.textContent = "Encerrar"; button.setAttribute("aria-pressed", "true");
    root.classList.add("is-live");
    log.replaceChildren();
    tick();
    timer = setInterval(tick, 1000);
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
    say("Conectando a voz…");
    try {
      const Conversation = await loadSdk();
      const o = data.overrides || {};
      eleven = await Conversation.startSession({
        signedUrl: data.signed_url,
        overrides: {agent: {prompt: {prompt: o.prompt}, firstMessage: o.first_message, language: o.language}, tts: {voiceId: o.voice_id}},
        workletPaths: {rawAudioProcessor: "/static/vendor/elevenlabs/rawAudioProcessor.js", audioConcatProcessor: "/static/vendor/elevenlabs/audioConcatProcessor.js"},
        clientTools: {
          buscar_passagens: async args => {
            say("Consultando a Bíblia…");
            let output = {passagens: []};
            try {
              const response = await post(root.dataset.search, {consulta: (args || {}).consulta, verse_id: Number(root.dataset.verse)});
              if (response.ok) output = await response.json();
            } catch {}
            return JSON.stringify(output);
          }
        },
        onMessage: m => { const text = (m.message || "").trim(); if (text) line(m.source === "user" || m.role === "user" ? "user" : "assistant", text); },
        onModeChange: m => say(m.mode === "speaking" ? "Falando…" : "Pode falar. Eu escuto e você pode me interromper."),
        onDisconnect: () => { if (active) { say("A conversa terminou."); finish(); } },
        onError: () => say("A voz encontrou um problema nesta conversa."),
      });
    } catch {
      say("Não consegui conectar a voz agora. Confira o microfone e tente de novo."); await endSession(); return;
    }
    active = true; started = Date.now();
    button.disabled = false; button.textContent = "Encerrar"; button.setAttribute("aria-pressed", "true");
    root.classList.add("is-live");
    log.replaceChildren();
    say("Pode falar. Eu escuto e você pode me interromper.");
    tick();
    timer = setInterval(tick, 1000);
  }

  function tick() {
    const left = Math.max(0, session.max_seconds - Math.floor((Date.now() - started) / 1000));
    if (timerEl) timerEl.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    if (left <= 0) { say("O tempo desta conversa acabou."); finish(); }
  }

  function onEvent(e) {
    switch (e.type) {
      case "input_audio_buffer.speech_started": say("Ouvindo você…"); break;
      case "input_audio_buffer.speech_stopped": say("Pensando…"); break;
      case "conversation.item.input_audio_transcription.completed":
        if (e.transcript && e.transcript.trim()) line("user", e.transcript.trim());
        break;
      case "response.output_audio_transcript.delta":
      case "response.audio_transcript.delta":
        say("Falando…");
        if (!assistantLine) assistantLine = line("assistant", "");
        assistantLine.textContent += e.delta || "";
        break;
      case "response.output_audio_transcript.done":
      case "response.audio_transcript.done":
        assistantLine = null; say("Pode falar."); break;
      case "response.function_call_arguments.done": runTool(e); break;
      case "error": say("A IA encontrou um problema nesta conversa."); break;
    }
  }

  async function runTool(e) {
    if (e.name !== "buscar_passagens" || handled.has(e.call_id)) return;
    handled.add(e.call_id);
    say("Consultando a Bíblia…");
    let output = {passagens: []};
    try {
      const args = JSON.parse(e.arguments || "{}");
      const response = await post(root.dataset.search, {consulta: args.consulta, verse_id: Number(root.dataset.verse)});
      if (response.ok) output = await response.json();
    } catch {}
    if (!channel || channel.readyState !== "open") return;
    channel.send(JSON.stringify({type: "conversation.item.create", item: {type: "function_call_output", call_id: e.call_id, output: JSON.stringify(output)}}));
    channel.send(JSON.stringify({type: "response.create"}));
  }

  async function endSession() {
    clearInterval(timer); timer = null; active = false;
    try { channel && channel.close(); } catch {}
    try { pc && pc.close(); } catch {}
    if (eleven) { const c = eleven; eleven = null; try { await c.endSession(); } catch {} }
    if (stream) stream.getTracks().forEach(t => t.stop());
    if (audioEl) { audioEl.srcObject = null; audioEl = null; }
    pc = channel = stream = null; assistantLine = null;
    root.classList.remove("is-live");
    button.disabled = false; button.textContent = "Começar a conversar"; button.setAttribute("aria-pressed", "false");
    if (timerEl) timerEl.textContent = "";
    if (session) { const id = session.id; session = null; try { await post(root.dataset.finish, {id}); } catch {} }
  }
  async function finish() { if (session) await endSession(); }

  button.addEventListener("click", () => { active || button.disabled ? finish() : begin(); });

  // "x": fecha o cartão (encerrando a conversa, se houver) e deixa um atalho discreto para reabrir.
  const closeButton = root.querySelector("[data-live-close]");
  const chip = Object.assign(document.createElement("button"), {type: "button", className: "live-chip", hidden: true,
                                                                  textContent: "Conversa ao vivo"});
  root.after(chip);
  const remember = value => { try { sessionStorage.setItem("live-closed", value ? "1" : ""); } catch {} };
  const setClosed = closed => { root.hidden = closed; chip.hidden = !closed; remember(closed); };
  closeButton?.addEventListener("click", async () => { setClosed(true); if (session) await finish(); });
  chip.addEventListener("click", () => { setClosed(false); button.focus(); });
  try { if (sessionStorage.getItem("live-closed") === "1") setClosed(true); } catch {}
  window.addEventListener("pagehide", () => { if (session) { post(root.dataset.finish, {id: session.id}); } });
})();
