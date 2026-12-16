/* Arte de conclusão da trilha: um cartão 1080×1350 com a capa da trilha, para salvar ou compartilhar. */
(() => {
  "use strict";
  const button = document.querySelector("[data-trail-art]");
  if (!button || !document.createElement("canvas").getContext) return;
  button.hidden = false;
  const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const image = src => new Promise(resolve => { const img = new Image(); img.onload = () => resolve(img); img.onerror = () => resolve(null); img.src = src; });
  const wrap = (ctx, text, width) => {
    const lines = []; let line = "";
    for (const word of text.split(/\s+/)) {
      const test = line ? line + " " + word : word;
      if (line && ctx.measureText(test).width > width) { lines.push(line); line = word; } else line = test;
    }
    if (line) lines.push(line);
    return lines;
  };
  button.addEventListener("click", async () => {
    button.setAttribute("aria-busy", "true");
    try {
      try { await Promise.all([document.fonts.load('600 70px Baskervville'), document.fonts.load('600 30px "DM Sans"')]); } catch {}
      const W = 1080, H = 1350, canvas = Object.assign(document.createElement("canvas"), {width: W, height: H}), ctx = canvas.getContext("2d");
      const night = document.documentElement.dataset.theme === "night";
      ctx.fillStyle = css(night ? "--bg" : "--surface") || "#fffdf6"; ctx.fillRect(0, 0, W, H);
      const cover = await image(button.dataset.cover);
      if (cover) {                       // capa recortada para preencher o topo
        const h = 700, scale = Math.max(W / cover.width, h / cover.height), w = cover.width * scale, ch = cover.height * scale;
        ctx.drawImage(cover, (W - w) / 2, (h - ch) / 2, w, ch);
        const fade = ctx.createLinearGradient(0, h - 260, 0, h);
        fade.addColorStop(0, "rgba(0,0,0,0)"); fade.addColorStop(1, ctx.fillStyle);
        ctx.fillStyle = fade; ctx.fillRect(0, h - 260, W, 260);
      }
      const gold = css("--gold") || "#b8893a", ink = css("--ink") || "#222";
      ctx.textAlign = "center";
      ctx.fillStyle = gold; ctx.font = '600 32px "DM Sans", sans-serif';
      if ("letterSpacing" in ctx) ctx.letterSpacing = "8px";
      ctx.fillText("TRILHA CONCLUÍDA", W / 2, 800);
      if ("letterSpacing" in ctx) ctx.letterSpacing = "0px";
      ctx.fillStyle = ink; let size = 84, lines;
      for (; size >= 48; size -= 4) { ctx.font = "600 " + size + "px Baskervville, Georgia, serif"; lines = wrap(ctx, button.dataset.title, W - 200); if (lines.length <= 2) break; }
      let y = 900; for (const line of lines) { ctx.fillText(line, W / 2, y); y += size * 1.15; }
      ctx.fillStyle = css("--muted") || "#666"; ctx.font = '500 34px "DM Sans", sans-serif';
      ctx.fillText(button.dataset.days + " dias de leitura e oração", W / 2, y + 40);
      ctx.fillStyle = gold; ctx.fillRect(W / 2 - 40, y + 90, 80, 3);
      ctx.fillStyle = css("--muted") || "#666"; ctx.font = '500 28px "DM Sans", sans-serif';
      ctx.fillText("Bíblia de Bolso · bibliadebolso.com", W / 2, H - 80);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
      const file = new File([blob], "trilha-concluida.png", {type: "image/png"});
      if (navigator.canShare?.({files: [file]})) {
        try { await navigator.share({files: [file], title: button.dataset.title}); return; } catch (error) { if (error.name === "AbortError") return; }
      }
      const link = Object.assign(document.createElement("a"), {href: URL.createObjectURL(file), download: file.name});
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 4000);
      window.dispatchEvent(new CustomEvent("site:toast", {detail: {message: "Arte da conclusão salva."}}));
    } finally { button.removeAttribute("aria-busy"); }
  });
})();
