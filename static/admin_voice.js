// Painel de voz: escolher a voz da conta e ouvir o texto de teste em cada provedor.
(() => {
  const pick = document.querySelector("[data-eleven-pick]");
  const field = document.querySelector('input[name="eleven_voice_id"]');
  if (pick && field) pick.addEventListener("change", () => { if (pick.value) field.value = pick.value; });

  const lab = document.querySelector("[data-voice-lab]");
  if (!lab) return;
  const status = lab.querySelector("[data-voice-status]");
  const player = lab.querySelector("[data-voice-audio]");
  lab.querySelectorAll("[data-provider]").forEach(button => button.addEventListener("click", async () => {
    const body = new FormData();
    body.set("provider", button.dataset.provider);
    body.set("text", lab.querySelector("textarea").value);
    status.textContent = "Gerando…";
    const started = performance.now();
    try {
      const response = await fetch(lab.dataset.endpoint, {method: "POST", body, credentials: "same-origin",
                                                          headers: {"X-CSRF-Token": lab.dataset.token}});
      if (!response.ok) {
        let message = "Não consegui gerar o áudio.";
        try { message = (await response.json()).message || message; } catch {}
        status.textContent = message;
        return;
      }
      const model = response.headers.get("X-Voice-Model") || "";
      player.src = URL.createObjectURL(await response.blob());
      player.hidden = false;
      status.textContent = `${button.dataset.provider === "elevenlabs" ? "ElevenLabs" : "OpenAI"} · ${model} · ${Math.round(performance.now() - started)} ms`;
      player.play().catch(() => {});
    } catch { status.textContent = "Sem conexão com o servidor."; }
  }));
})();
