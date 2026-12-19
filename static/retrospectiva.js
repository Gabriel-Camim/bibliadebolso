// Retrospectiva: entrada dos quadros, contagem dos números e a imagem para compartilhar (desenhada no aparelho).
(() => {
  const root = document.querySelector(".rt");
  if (!root) return;
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const frames = [...root.querySelectorAll(".rt-f")];

  const count = node => {
    const goal = Number(node.textContent);
    if (!Number.isFinite(goal) || goal < 2 || calm) return;
    const started = performance.now(), length = Math.min(1100, 420 + goal * 6);
    const tick = now => {
      const t = Math.min(1, (now - started) / length);
      node.textContent = Math.round(goal * (1 - Math.pow(1 - t, 3)));
      if (t < 1) requestAnimationFrame(tick); else node.textContent = goal;
    };
    node.textContent = "0";
    requestAnimationFrame(tick);
  };

  if ("IntersectionObserver" in window && !calm) {
    root.classList.add("is-live");
    const seen = new IntersectionObserver(entries => entries.forEach(entry => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add("in");
      entry.target.querySelectorAll("[data-count]").forEach(count);
      seen.unobserve(entry.target);
    }), {threshold: .28});
    frames.forEach(frame => seen.observe(frame));
  }

  // Imagem 1080 x 1350 com os mesmos números do cartão. Nada é enviado ao servidor.
  const card = document.getElementById("rt-card"), button = root.querySelector("[data-rt-image]");
  if (!card || !button || !document.createElement("canvas").getContext) return;
  button.hidden = false;
  let lines = [];
  try { lines = JSON.parse(card.dataset.lines || "[]"); } catch { lines = []; }

  async function draw() {
    const W = 1080, H = 1350, canvas = Object.assign(document.createElement("canvas"), {width: W, height: H});
    const c = canvas.getContext("2d");
    try { await Promise.all([document.fonts.load("500 120px Baskervville"), document.fonts.load("600 40px 'DM Sans'")]); } catch {}
    const glow = c.createLinearGradient(0, 0, W, H);
    glow.addColorStop(0, "#254536"); glow.addColorStop(1, "#16281f");
    c.fillStyle = glow; c.fillRect(0, 0, W, H);
    c.strokeStyle = "#ecd9a955"; c.lineWidth = 3; c.strokeRect(36, 36, W - 72, H - 72);
    c.fillStyle = "#e3d7b4"; c.font = "600 38px 'DM Sans', system-ui, sans-serif"; c.textBaseline = "alphabetic";
    c.fillText("bibliadebolso.com", 96, 150);
    c.fillStyle = "#fbf3dc"; c.font = "500 118px Baskervville, Georgia, serif";
    c.fillText("Meu " + card.dataset.year, 96, 320);
    c.fillText("na Bíblia", 96, 440);
    let y = 560;
    const step = Math.min(190, (H - 150 - y) / Math.max(1, lines.length));
    lines.forEach(line => {
      c.fillStyle = "#ffffff26"; c.fillRect(96, y, W - 192, 2);
      c.fillStyle = "#ecd9a9"; c.font = "500 112px Baskervville, Georgia, serif";
      c.fillText(line.value, 96, y + 128);
      const offset = Math.max(300, c.measureText(line.value).width + 40);
      c.fillStyle = "#f1e8cd"; c.font = "500 44px 'DM Sans', system-ui, sans-serif";
      c.fillText(line.label, 96 + offset, y + 118, W - 192 - offset);
      y += step;
    });
    return new Promise(resolve => canvas.toBlob(resolve, "image/png"));
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const blob = await draw();
      if (!blob) throw new Error("sem imagem");
      const name = "meu-" + card.dataset.year + "-na-biblia.png";
      const file = new File([blob], name, {type: "image/png"});
      if (navigator.canShare && navigator.canShare({files: [file]}) && matchMedia("(pointer: coarse)").matches) {
        await navigator.share({files: [file], title: "Meu " + card.dataset.year + " na Bíblia"});
      } else {
        const link = Object.assign(document.createElement("a"), {href: URL.createObjectURL(blob), download: name});
        document.body.append(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(link.href), 4000);
        window.dispatchEvent(new CustomEvent("site:toast", {detail: {message: "Imagem salva."}}));
      }
    } catch (error) {
      if (!error || error.name !== "AbortError") window.dispatchEvent(new CustomEvent("site:toast", {detail: {message: "Não foi possível gerar a imagem agora.", error: true}}));
    } finally { button.disabled = false; }
  });
})();
