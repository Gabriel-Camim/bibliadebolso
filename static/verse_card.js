/* Desenha o cartão 1080×1350 de um versículo com as cores do tema atual (PNG).
   Usado pela página inicial e pela barra de seleção da Bíblia. */
(() => {
  "use strict";
    const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    const wrap = (ctx, text, width) => {
      const lines = []; let line = "";
      for (const word of text.split(/\s+/)) {
        const test = line ? line + " " + word : word;
        if (line && ctx.measureText(test).width > width) { lines.push(line); line = word; } else line = test;
      }
      if (line) lines.push(line);
      return lines;
    };
    window.BibliaVerseCard = async (verse, reference) => {
      try { await Promise.all([document.fonts.load('500 60px Baskervville'), document.fonts.load('600 30px "DM Sans"')]); } catch {}
      const W = 1080, H = 1350, M = 110;
      const canvas = Object.assign(document.createElement("canvas"), {width: W, height: H});
      const ctx = canvas.getContext("2d");
      const night = document.documentElement.dataset.theme === "night";
      const bg = css(night ? "--bg" : "--surface"), ink = css("--ink"), gold = css("--gold"), forest = css("--forest");
      ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);
      const top = ctx.createLinearGradient(0, 0, 0, 330);
      top.addColorStop(0, forest); top.addColorStop(1, "rgba(0,0,0,0)");
      ctx.globalAlpha = night ? .9 : 1; ctx.fillStyle = top; ctx.fillRect(0, 0, W, 330); ctx.globalAlpha = 1;
      ctx.strokeStyle = gold; ctx.globalAlpha = .55; ctx.lineWidth = 3; ctx.strokeRect(44, 44, W - 88, H - 88); ctx.globalAlpha = 1;
      ctx.fillStyle = css("--on-forest"); ctx.font = '600 28px "DM Sans", sans-serif'; ctx.textAlign = "center";
      if ("letterSpacing" in ctx) ctx.letterSpacing = "6px";
      ctx.fillText("BÍBLIA DE BOLSO", W / 2, 120);
      if ("letterSpacing" in ctx) ctx.letterSpacing = "0px";
      ctx.fillStyle = gold; ctx.globalAlpha = .35; ctx.font = '400 340px Baskervville, Georgia, serif'; ctx.textAlign = "left";
      ctx.fillText("\u201C", M - 20, 560); ctx.globalAlpha = 1;
      let size = 76, lines;
      for (; size >= 38; size -= 2) {
        ctx.font = "500 " + size + "px Baskervville, Georgia, serif";
        lines = wrap(ctx, verse, W - 2 * M);
        if (lines.length * size * 1.3 <= 700) break;
      }
      const block = lines.length * size * 1.3;
      let y = Math.max(430, 330 + (760 - block) / 2 + size);
      ctx.fillStyle = ink; ctx.textAlign = "left";
      for (const line of lines) { ctx.fillText(line, M, y); y += size * 1.3; }
      y += 30;
      ctx.fillStyle = gold; ctx.fillRect(M, y - 14, 70, 3);
      ctx.font = 'italic 500 44px Baskervville, Georgia, serif';
      ctx.fillText(reference, M + 96, y);
      ctx.fillStyle = css("--muted"); ctx.font = '500 26px "DM Sans", sans-serif'; ctx.textAlign = "center";
      ctx.fillText("bibliadebolso.com", W / 2, H - 92);
      return new Promise(resolve => canvas.toBlob(resolve, "image/png"));
    };
})();
