/* Cartão com a foto da pessoa (aba Fundo, "Sua foto"). Tudo acontece aqui no aparelho: a foto é lida do celular,
   escurecida, desfocada e tingida num <canvas>, e por cima vai a camada do texto que o site desenha (PNG transparente
   em /c/<código>/camada.png, a mesma letra e a mesma quebra de linha do cartão comum). A foto nunca é enviada.
   A leitura fica garantida como no site: mede o fundo atrás do texto e põe um véu suave até 4,5:1. */
(() => {
  const root = document.querySelector("[data-card-gen]");
  if (!root) return;
  const box = root.querySelector("[data-card-photo]");
  if (!box || !window.HTMLCanvasElement || !window.URL || !URL.createObjectURL) return;
  box.hidden = false;
  const input = box.querySelector("[data-card-photo-file]");
  const controls = box.querySelector("[data-card-photo-controls]");
  const reading = box.querySelector("[data-card-photo-reading]");
  const label = box.querySelector("[data-card-photo-label]");
  const settings = {escurecer: 35, desfocar: 3, enquadrar: 50, tom: "natural"};
  const INK = [251, 247, 236];                   // letra clara da camada (card_backgrounds.LIGHT_INK)
  const TARGET = 4.5;
  let photo = null;                              // a foto já reduzida (canvas)
  let urls = [];
  let made = [];                                 // [{blob, url}] por parte
  let busy = null;

  const api = () => root.cardApi;
  const lum = ([r, g, b]) => {
    const c = v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; };
    return .2126 * c(r) + .7152 * c(g) + .0722 * c(b);
  };
  const contrast = (a, b) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + .05) / (lo + .05); };

  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      image.decoding = "async";
      image.onload = () => resolve(image);
      image.onerror = reject;
      image.src = src;
    });
  }

  async function readPhoto(file) {
    const url = URL.createObjectURL(file);
    try {
      const image = await loadImage(url);
      const scale = Math.min(1, 2400 / Math.max(image.naturalWidth, image.naturalHeight));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(image.naturalWidth * scale);
      canvas.height = Math.round(image.naturalHeight * scale);
      canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
      return canvas;
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  // Foto cobrindo o cartão; Enquadrar move o corte no lado que sobra (0 = topo/esquerda, 100 = base/direita).
  function drawCover(ctx, w, h) {
    const scale = Math.max(w / photo.width, h / photo.height);
    const dw = photo.width * scale;
    const dh = photo.height * scale;
    const t = settings.enquadrar / 100;
    ctx.drawImage(photo, (w - dw) * t, (h - dh) * t, dw, dh);
  }

  // Desfocar sem depender de ctx.filter (o Safari não tem): reduz e amplia de novo, que espalha como um desfoque.
  function blurred(w, h) {
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    const amount = settings.desfocar;
    if (!amount) { drawCover(ctx, w, h); return canvas; }
    const factor = 1 / (1 + amount * 1.6);
    const small = document.createElement("canvas");
    small.width = Math.max(8, Math.round(w * factor));
    small.height = Math.max(8, Math.round(h * factor));
    const sctx = small.getContext("2d");
    sctx.imageSmoothingQuality = "high";
    drawCover(sctx, small.width, small.height);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(small, 0, 0, w, h);
    return canvas;
  }

  function tone(ctx, w, h) {
    if (settings.tom === "natural") return;
    const data = ctx.getImageData(0, 0, w, h);
    const px = data.data;
    for (let i = 0; i < px.length; i += 4) {
      const r = px[i], g = px[i + 1], b = px[i + 2];
      const y = .299 * r + .587 * g + .114 * b;
      if (settings.tom === "pb") {
        px[i] = px[i + 1] = px[i + 2] = y;
      } else if (settings.tom === "sepia") {
        px[i] = Math.min(255, .393 * r + .769 * g + .189 * b);
        px[i + 1] = Math.min(255, .349 * r + .686 * g + .168 * b);
        px[i + 2] = Math.min(255, .272 * r + .534 * g + .131 * b);
      } else {                                    // cores do site: verde-floresta nas sombras, pergaminho na luz
        const t = y / 255;
        px[i] = 22 + (238 - 22) * t;
        px[i + 1] = 44 + (230 - 44) * t;
        px[i + 2] = 35 + (208 - 35) * t;
      }
    }
    ctx.putImageData(data, 0, 0);
  }

  // Fundo mais difícil atrás do texto (média + 1,5 desvio, como _worst no site), já com o escurecer aplicado.
  function worstBehind(ctx, w, top, bottom) {
    const y0 = Math.max(0, Math.floor(top)), y1 = Math.min(ctx.canvas.height, Math.ceil(bottom));
    const data = ctx.getImageData(0, y0, w, Math.max(1, y1 - y0)).data;
    const sum = [0, 0, 0], sq = [0, 0, 0];
    let n = 0;
    for (let i = 0; i < data.length; i += 4 * 7) {
      for (let c = 0; c < 3; c++) { sum[c] += data[i + c]; sq[c] += data[i + c] ** 2; }
      n++;
    }
    const mean = sum.map(v => v / n);
    const dev = sq.map((v, c) => Math.sqrt(Math.max(0, v / n - mean[c] ** 2))).reduce((a, b) => a + b) / 3 * 1.5;
    return mean.map(m => Math.min(255, m + dev));
  }

  async function compose(parte) {
    const {state, versao, boxes} = api();
    // Tamanho real do formato (o atributo), não o tamanho mostrado na tela: as caixas do texto vêm em pixels do cartão.
    const img = api().img;
    const [w, h] = [Number(img.getAttribute("width")) || 1080, Number(img.getAttribute("height")) || 1350];
    const canvas = blurred(w, h);
    const ctx = canvas.getContext("2d");
    tone(ctx, w, h);
    ctx.fillStyle = `rgba(0,0,0,${settings.escurecer / 100})`;
    ctx.fillRect(0, 0, w, h);
    // Véu suave atrás do texto, só se ainda faltar contraste.
    const [top, bottom] = boxes[state.formato] || [h * .2, h * .9];
    const worst = worstBehind(ctx, w, top, bottom);
    let veil = 0;
    while (contrast(INK, worst.map(v => v * (1 - veil))) < TARGET && veil < .85) veil = Math.round((veil + .05) * 100) / 100;
    if (veil) {
      const grad = ctx.createLinearGradient(0, top - 160, 0, bottom + 160);
      grad.addColorStop(0, "rgba(0,0,0,0)");
      grad.addColorStop(160 / (bottom - top + 320), `rgba(0,0,0,${veil})`);
      grad.addColorStop(1 - 160 / (bottom - top + 320), `rgba(0,0,0,${veil})`);
      grad.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = grad;
      ctx.fillRect(0, top - 160, w, bottom - top + 320);
    }
    const ratio = contrast(INK, worst.map(v => v * (1 - veil)));
    const layer = await loadImage(`/c/${state.code}/camada.png?parte=${parte}&v=${versao}`);
    ctx.drawImage(layer, 0, 0, w, h);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", .88));
    return {blob, ratio, veil};
  }

  async function refresh() {
    if (!photo) return;
    const {state, img, download, fileName} = api();
    if (!state.code) {                            // sem código (sem rede) não há camada do texto
      reading.textContent = "Não consegui montar o cartão agora. Tente de novo em instantes.";
      return;
    }
    const mine = busy = {};
    const results = [];
    for (let parte = 1; parte <= state.partes; parte++) results.push(await compose(parte));
    if (busy !== mine || !root.cardPhoto.active) return;     // a pessoa trocou de novo ou voltou aos fundos do site
    urls.forEach(u => URL.revokeObjectURL(u));
    made = results.map(r => ({...r, url: URL.createObjectURL(r.blob)}));
    urls = made.map(m => m.url);
    const current = made[Math.min(state.parte, made.length) - 1];
    img.src = current.url;
    download.href = current.url;
    download.setAttribute("download", fileName(state.parte).replace(/\.(png|jpg)$/, "-foto.jpg"));
    const r = String(current.ratio.toFixed(1)).replace(".", ",");
    reading.textContent = current.veil
      ? `Leitura boa: contraste de ${r} para 1; o site pôs um véu suave de ${Math.round(current.veil * 100)}% atrás do texto.`
      : `Leitura boa: contraste de ${r} para 1.`;
  }

  async function files() {
    const {state, fileName} = api();
    if (!made.length) await refresh();
    return made.map((m, i) => new File([m.blob], fileName(i + 1).replace(/\.(png|jpg)$/, "-foto.jpg"), {type: "image/jpeg"}));
  }

  function off(redraw = true) {
    busy = null;                                  // a montagem que ainda estiver a caminho não sobrepõe o fundo do site
    root.cardPhoto.active = false;
    controls.hidden = true;
    label.textContent = "Usar uma foto do celular";
    photo = null;
    made = [];
    urls.forEach(u => URL.revokeObjectURL(u));
    urls = [];
    input.value = "";
    if (redraw) api().show(500);
  }

  root.cardPhoto = {active: false, refresh, files, off};

  input.addEventListener("change", async () => {
    const file = input.files && input.files[0];
    if (!file || !/^image\//.test(file.type)) return;
    try {
      photo = await readPhoto(file);
    } catch {
      reading.textContent = "Não consegui abrir essa foto. Tente outra.";
      controls.hidden = false;
      return;
    }
    root.querySelectorAll("[data-card-style]").forEach(link => link.removeAttribute("aria-current"));
    root.cardPhoto.active = true;
    controls.hidden = false;
    label.textContent = "Trocar foto";
    api().track("foto", "escolheu");
    api().show(700);
  });

  box.querySelectorAll("[data-card-photo-range]").forEach(range => {
    const out = box.querySelector(`[data-card-photo-out="${range.dataset.cardPhotoRange}"]`);
    let timer = 0;
    range.addEventListener("input", () => {
      const key = range.dataset.cardPhotoRange;
      settings[key] = Number(range.value);
      out.textContent = key === "escurecer" ? `${range.value}%` : key === "enquadrar"
        ? (settings.enquadrar < 34 ? "começo" : settings.enquadrar > 66 ? "fim" : "meio") : range.value;
      clearTimeout(timer);
      timer = setTimeout(() => { if (root.cardPhoto.active) api().show(300); }, 250);
    });
  });

  box.querySelectorAll("[data-card-photo-tone]").forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    box.querySelectorAll("[data-card-photo-tone]").forEach(other => other.removeAttribute("aria-current"));
    link.setAttribute("aria-current", "true");
    settings.tom = link.dataset.cardPhotoTone;
    api().track("foto", settings.tom);
    if (root.cardPhoto.active) api().show(300);
  }));

  box.querySelector("[data-card-photo-off]").addEventListener("click", () => {
    const current = root.querySelector(`[data-card-style="${api().state.estilo}"]`);
    if (current) current.setAttribute("aria-current", "true");
    off();
  });
})();
