// Comunidade: Amém sem recarregar, vídeo sob demanda, compartilhar, fotos reduzidas no celular antes de enviar.
(() => {
  const csrf = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  // Salvar para depois sem recarregar a página (e sem perder a posição da rolagem).
  document.addEventListener("submit", async event => {
    const form = event.target.closest("[data-save]");
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector("button");
    try {
      const r = await fetch(form.action, {method: "POST", headers: {Accept: "application/json", "X-CSRF-Token": csrf()}});
      if (!r.ok) throw Error();
      const j = await r.json(), label = j.saved ? "Tirar dos salvos" : "Salvar para depois";
      button.setAttribute("aria-pressed", j.saved ? "true" : "false");
      button.setAttribute("aria-label", label);
      button.title = label;
    } catch { form.submit(); }
  });

  document.addEventListener("submit", async event => {
    const form = event.target.closest("[data-like]");
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector("button"), count = form.querySelector("[data-like-count]");
    try {
      const r = await fetch(form.action, {method: "POST", headers: {Accept: "application/json", "X-CSRF-Token": csrf()}});
      if (!r.ok) throw Error();
      const j = await r.json();
      button.setAttribute("aria-pressed", j.liked ? "true" : "false");
      count.textContent = j.count || "";
      const label = button.querySelector("[data-like-label]");
      if (label && button.dataset.on) label.textContent = j.liked ? button.dataset.on : button.dataset.off;
    } catch { form.submit(); }
  });

  document.addEventListener("click", async event => {
    const play = event.target.closest(".sp-embed .sp-play");
    if (play) {
      const box = play.closest(".sp-embed");
      const frame = Object.assign(document.createElement("iframe"), {src: box.dataset.embed + (box.dataset.embed.includes("?") ? "&" : "?") + "autoplay=1", allow: "autoplay; encrypted-media; picture-in-picture; fullscreen", allowFullscreen: true, title: "Vídeo", loading: "lazy"});
      frame.referrerPolicy = "strict-origin-when-cross-origin";
      box.replaceChildren(frame); box.classList.add("on");
      return;
    }
    const share = event.target.closest("[data-share]");
    if (share) {
      const url = share.dataset.url;
      try { if (navigator.share) { await navigator.share({url}); return; } } catch { return; }
      try { await navigator.clipboard.writeText(url); const s = share.querySelector("span") || share; s.textContent = "Link copiado"; } catch { prompt("Copie o link:", url); }
    }
  });

  // "Publicar" na barra do celular leva a #publicar: abre o formulário e põe o cursor no texto.
  const openComposer = () => {
    const box = document.getElementById("publicar");
    if (location.hash !== "#publicar" || !box) return;
    box.open = true; box.querySelector("textarea")?.focus();
  };
  openComposer(); window.addEventListener("hashchange", openComposer);
  document.getElementById("publicar")?.addEventListener("toggle", e => { if (e.target.open) e.target.querySelector("textarea")?.focus(); });

  const form = document.querySelector("[data-compose]");
  if (!form) return;
  const input = form.querySelector("[data-photos]"), previews = form.querySelector("[data-previews]"), note = form.querySelector("[data-compose-note]");
  const video = form.querySelector("[data-video]");
  // Em grupo ou página a publicação é aberta (ainda não há grupos privados): o seletor de público some e o aviso diz isso.
  // O texto de ajuda acompanha o tipo escolhido.
  const hints = {post: "Uma palavra, um versículo, uma reflexão", oracao: "Pelo que você quer que orem? Conte só o que se sentir à vontade.", testemunho: "O que Deus fez? Conte como foi."};
  const text = form.querySelector("[data-kind-text]");
  form.querySelectorAll('input[name="kind"]').forEach(r => r.addEventListener("change", () => { if (r.checked && text) text.placeholder = hints[r.value]; }));
  if (text) text.placeholder = hints.post;
  const where = form.querySelector("[data-where]"), aud = form.querySelector(".sp-audience");
  where?.addEventListener("change", () => {
    if (aud) aud.hidden = !!where.value;
    note.textContent = where.value ? "Publicações em grupos e páginas ficam visíveis para todos por enquanto." : "";
  });
  form.querySelector("[data-toggle-video]").addEventListener("click", () => { video.hidden = !video.hidden; if (!video.hidden) video.focus(); });
  let files = [];

  function paint() {
    previews.replaceChildren();
    files.forEach((f, i) => {
      const box = document.createElement("div"); box.className = "sp-prev";
      const img = document.createElement("img"); img.alt = "Prévia"; img.src = URL.createObjectURL(f);
      const rm = document.createElement("button"); rm.type = "button"; rm.textContent = "×"; rm.setAttribute("aria-label", "Remover foto");
      rm.addEventListener("click", () => { files.splice(i, 1); paint(); });
      box.append(img, rm); previews.append(box);
    });
  }
  input.addEventListener("change", () => {
    files = files.concat([...input.files]).slice(0, 6);
    input.value = ""; paint();
    if (files.length >= 6) note.textContent = "No máximo 6 fotos por publicação.";
  });

  // Fotos de celular chegam a 5–10 MB: reduzimos para 1600 px antes de enviar (o servidor também confere).
  async function shrink(file) {
    if (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size < 400 * 1024) return file;
    try {
      const bmp = await createImageBitmap(file, {imageOrientation: "from-image"});
      const k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
      const c = document.createElement("canvas"); c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
      c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
      const blob = await new Promise(res => c.toBlob(res, "image/jpeg", 0.86));
      return blob && blob.size < file.size ? new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", {type: "image/jpeg"}) : file;
    } catch { return file; }
  }

  form.addEventListener("submit", async event => {
    if (!files.length) return;                       // sem fotos: envio normal do formulário
    event.preventDefault();
    const send = form.querySelector(".sp-send"); send.disabled = true; note.textContent = "Enviando fotos…";
    const data = new FormData(form);
    data.delete("fotos");
    for (const f of files) data.append("fotos", await shrink(f));
    try {
      const r = await fetch(form.action, {method: "POST", body: data, headers: {"X-CSRF-Token": csrf(), "X-Requested-With": "fetch", Accept: "application/json"}});
      if (r.status === 413) { note.textContent = "As fotos são grandes demais. Envie menos fotos."; send.disabled = false; return; }
      const j = await r.json().catch(() => ({}));
      if (!j.ok) { note.textContent = j.message || "Não consegui publicar. Tente de novo."; send.disabled = false; return; }
      location.href = j.go;
    } catch { note.textContent = "Não consegui enviar agora. Tente de novo."; send.disabled = false; }
  });
})();

// Barra de ordem e período: troca de opção já aplica o filtro
document.querySelectorAll('select[data-autosubmit]').forEach(select => select.addEventListener('change', () => select.form.submit()));

// Faixa de abas da comunidade no celular: se as abas não couberem, a aba aberta é trazida para a vista
// (só rolagem lateral da faixa; a página não se mexe).
document.querySelectorAll('[data-cm-strip]').forEach(strip => {
  const on = strip.querySelector('[aria-current="page"]');
  if (on && strip.scrollWidth > strip.clientWidth) strip.scrollLeft = on.offsetLeft - (strip.clientWidth - on.offsetWidth) / 2;
  const edge = () => { strip.dataset.more = strip.scrollLeft + strip.clientWidth < strip.scrollWidth - 2 ? (strip.scrollLeft > 2 ? 'both' : 'end') : (strip.scrollLeft > 2 ? 'start' : ''); };
  edge(); strip.addEventListener('scroll', edge, {passive: true});
});

// Editor de publicação no celular: começa como uma linha ("O que Deus tem falado com você?") e mostra onde publicar,
// tipo, anexos e o botão Publicar ao primeiro toque. Uma vez aberto, fica aberto. Sem JavaScript, fica sempre aberto.
document.querySelectorAll('form.tl-composer').forEach(form => {
  const open = () => form.classList.add('is-open');
  const text = form.querySelector('textarea');
  if (location.hash === '#' + form.id || (text && text.value.trim()) || form.querySelector('[data-verse-card], [data-quote-card]')) open();
  form.dataset.collapsible = '';
  form.addEventListener('focusin', open);
  form.addEventListener('pointerdown', open);
  window.addEventListener('hashchange', () => { if (location.hash === '#' + form.id) open(); });
});
