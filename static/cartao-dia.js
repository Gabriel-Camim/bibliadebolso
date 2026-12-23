/* Cartão de hoje no /hoje: "Postar no status" manda a própria imagem (todas as partes) pelo compartilhar do aparelho;
   onde o aparelho não aceita arquivos, abre a folha de Compartilhar do site com o endereço curto do cartão. */
(() => {
  const box = document.querySelector("[data-daily-card]");
  if (!box) return;
  const share = box.querySelector("[data-daily-share]");
  const wallpaper = box.querySelector("[data-daily-wallpaper]");
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const track = detalhe => {
    try {
      fetch("/cartao/evento", {method: "POST", keepalive: true, credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-CSRF-Token": csrf()},
        body: JSON.stringify({tipo: "dia", detalhe, verso: box.dataset.verse})}).catch(() => {});
    } catch {}
  };
  let files = null;
  async function prepare() {
    if (files) return files;
    try {
      const srcs = JSON.parse(share.dataset.srcs || "[]");
      const blobs = await Promise.all(srcs.map(async src => {
        const res = await fetch(src, {credentials: "same-origin"});
        if (!res.ok) throw new Error("imagem");
        return res.blob();
      }));
      const base = share.dataset.name.replace(/\.(png|jpg)$/, "");
      const ext = share.dataset.name.split(".").pop();
      files = blobs.map((blob, i) => new File([blob], blobs.length > 1 ? `${base}-${i + 1}de${blobs.length}.${ext}` : share.dataset.name,
                                              {type: blob.type || (ext === "jpg" ? "image/jpeg" : "image/png")}));
    } catch { files = []; }
    return files;
  }
  // Baixa as imagens logo que a página fica parada, para o toque em "Postar" já sair com o arquivo
  // (alguns navegadores recusam o compartilhar se esperarmos a rede depois do toque).
  if ("requestIdleCallback" in window) requestIdleCallback(() => prepare(), {timeout: 4000}); else setTimeout(prepare, 2500);

  share.addEventListener("click", async () => {
    const ready = await prepare();
    const link = new URL(share.dataset.url, document.body.dataset.publicOrigin || location.origin).href;
    track("status");
    if (ready.length && navigator.canShare && navigator.share) {
      let can = false;
      try { can = navigator.canShare({files: ready}); } catch {}
      if (can) {
        try { await navigator.share({files: ready, title: share.dataset.title, text: share.dataset.message + "\n\n" + link}); return; }
        catch (error) { if (error && error.name === "AbortError") return; }
      }
    }
    const item = {url: share.dataset.url, title: share.dataset.title, text: share.dataset.message, kind: "Cartão de hoje",
                  verse: box.dataset.verse, message: share.dataset.message};
    if (window.shareSheet) window.shareSheet(item);
    else location.href = share.dataset.url;
  });
  wallpaper.addEventListener("click", () => track("papel"));
})();
