// Conversa por voz no estudo guiado: fala -> transcrição -> resposta em streaming -> leitura em voz alta.
(() => {
  const form = document.querySelector("#study-form");
  const workspace = document.querySelector("[data-chat-workspace]");
  if (!form || !workspace || !navigator.mediaDevices || !window.MediaRecorder) return;
  const question = form.elements.question;
  const box = form.querySelector(".compose-box");
  const status = document.querySelector("#study-status");
  const token = form.elements.csrf_token.value;
  const chatInput = form.elements.chat_id;
  let mode = new URLSearchParams(location.search).get("voz") === "1";
  let recorder = null, stream = null, chunks = [], audio = null, audioUrl = null, listening = false, speaking = false;
  let audioContext = null, silenceTimer = null;

  const mic = Object.assign(document.createElement("button"), {type: "button", className: "chat-mic", title: "Falar com o guia"});
  mic.setAttribute("aria-label", "Falar com o guia");
  mic.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>';
  box.insertBefore(mic, box.querySelector(".chat-send"));

  const bar = document.createElement("div");
  bar.className = "voice-bar";
  bar.innerHTML = '<label><input type="checkbox" data-voice-mode> Conversa por voz <small>(o guia responde em áudio e escuta em seguida)</small></label><button type="button" class="voice-stop" hidden>Parar áudio</button>';
  form.insertBefore(bar, box);
  const toggle = bar.querySelector("[data-voice-mode]");
  const stopButton = bar.querySelector(".voice-stop");
  toggle.checked = mode;
  syncVoiceField();

  function syncVoiceField() {
    let field = form.elements.voice;
    if (!field) { field = Object.assign(document.createElement("input"), {type: "hidden", name: "voice"}); form.append(field); }
    field.value = mode ? "1" : "";
  }
  function say(message) { if (status) status.textContent = message; }
  function fail(message) {
    const box = form.querySelector("#chat-error");
    if (box) { box.textContent = message; box.hidden = false; }
  }
  function consentMissing() {
    const consent = form.querySelector(".chat-consent input");
    if (consent && !consent.checked) { fail("Marque a autorização acima para falar com o guia."); consent.focus(); return true; }
    return false;
  }

  toggle.addEventListener("change", () => { mode = toggle.checked; syncVoiceField(); if (!mode) { stopAudio(); stopListening(true); } });

  function stopAudio() {
    if (audio) { audio.pause(); audio.removeAttribute("src"); audio.load(); audio = null; }
    if (audioUrl) { URL.revokeObjectURL(audioUrl); audioUrl = null; }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    speaking = false; stopButton.hidden = true;
  }
  stopButton.addEventListener("click", () => { stopAudio(); say(""); });

  function cleanup() {
    clearTimeout(silenceTimer);
    if (stream) stream.getTracks().forEach(t => t.stop());
    if (audioContext) { audioContext.close().catch(() => {}); audioContext = null; }
    stream = null; recorder = null; listening = false;
    mic.classList.remove("is-listening");
    mic.setAttribute("aria-pressed", "false");
  }
  function stopListening(discard = false) {
    if (recorder && recorder.state !== "inactive") { if (discard) chunks = []; recorder.stop(); } else cleanup();
  }

  async function startListening() {
    if (listening || consentMissing()) return;
    stopAudio();
    try { stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}}); }
    catch { fail("Não consegui acessar o microfone. Permita o acesso no navegador."); return; }
    const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find(t => MediaRecorder.isTypeSupported(t)) || "";
    recorder = new MediaRecorder(stream, type ? {mimeType: type} : undefined);
    chunks = [];
    recorder.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
    recorder.onstop = async () => {
      const blob = new Blob(chunks, {type: recorder?.mimeType || "audio/webm"});
      const heardSpeech = spoke;
      cleanup();
      if (!chunks.length || !heardSpeech) { say("Não ouvi nada. Toque no microfone para tentar de novo."); return; }
      await transcribe(blob);
    };
    let spoke = false;
    recorder.start();
    listening = true;
    mic.classList.add("is-listening");
    mic.setAttribute("aria-pressed", "true");
    say("Ouvindo… toque no microfone para enviar.");
    // Detecta o fim da fala: silêncio de 1,6 s depois de a pessoa ter falado.
    try {
      audioContext = new (window.AudioContext || window.webkitAudioContext)();
      const analyser = audioContext.createAnalyser(); analyser.fftSize = 512;
      audioContext.createMediaStreamSource(stream).connect(analyser);
      const data = new Uint8Array(analyser.fftSize);
      let quietSince = performance.now();
      const started = performance.now();
      const tick = () => {
        if (!listening) return;
        analyser.getByteTimeDomainData(data);
        let peak = 0; for (const v of data) peak = Math.max(peak, Math.abs(v - 128));
        const now = performance.now();
        if (peak > 14) { spoke = true; quietSince = now; }
        if ((spoke && now - quietSince > 1600) || now - started > 60000) { stopListening(); return; }
        requestAnimationFrame(tick);
      };
      tick();
    } catch { spoke = true; /* sem análise de volume, vale o toque manual */ }
  }

  async function transcribe(blob) {
    say("Transcrevendo…");
    const body = new FormData(); body.append("audio", blob, "fala");
    try {
      const response = await fetch("/api/voz/transcrever", {method: "POST", body, headers: {"X-CSRF-Token": token}});
      const result = await response.json().catch(() => ({}));
      if (!response.ok) { fail(result.message || "Não foi possível transcrever agora."); say(""); return; }
      if (!result.text) { say("Não entendi. Tente de novo."); return; }
      question.value = result.text;
      question.dispatchEvent(new Event("input", {bubbles: true}));
      say("");
      form.requestSubmit();
    } catch { fail("Não foi possível transcrever agora."); say(""); }
  }

  mic.addEventListener("click", () => { if (listening) stopListening(); else startListening(); });

  async function speak(chatId) {
    stopAudio();
    speaking = true; stopButton.hidden = false;
    try {
      const finished = () => { stopAudio(); if (mode) startListening(); };
      audio = new Audio("/api/voz/fluxo?chat=" + Number(chatId));
      audio.onended = finished;
      try { await audio.play(); }
      catch {
        if (!speaking) return;
        const response = await fetch("/api/voz/resposta", {method: "POST", headers: {"Content-Type": "application/json", "X-CSRF-Token": token}, body: JSON.stringify({chat_id: chatId})});
        if (!response.ok) throw Error();
        const blob = await response.blob();
        if (!speaking) return;
        audioUrl = URL.createObjectURL(blob);
        audio = new Audio(audioUrl);
        audio.onended = finished;
        await audio.play();
      }
      say("Lendo a resposta em voz alta…");
    } catch {
      speaking = false; stopButton.hidden = true;
      say("A voz do servidor está indisponível. A resposta continua escrita aqui.");
    }
  }

  document.addEventListener("study:answer", event => {
    if (mode) speak(event.detail.chat_id);
    else addListenButton(event.detail.chat_id);
  });
  function addListenButton(chatId) {
    const replies = document.querySelectorAll(".assistant-reply");
    const last = replies[replies.length - 1];
    if (!last || last.querySelector(".reply-listen")) return;
    const button = Object.assign(document.createElement("button"), {type: "button", className: "reply-listen", textContent: "Ouvir resposta"});
    button.addEventListener("click", () => speak(chatId));
    last.append(button);
  }
  // Ao abrir pelo botão “Conversar”, o guia fica pronto para ouvir.
  if (mode) say("Conversa por voz ativada. Toque no microfone e faça sua pergunta.");
})();
