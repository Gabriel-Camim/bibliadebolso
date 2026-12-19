// Linha do tempo da comunidade: editor de publicação (formatação, versículo, @menção, #tema, fotos, enquete)
// e ações dos cartões sem recarregar (repostar, votar, responder, sino da comunidade).
(() => {
  const csrf = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  const $ = (s, el) => (el || document).querySelector(s), $$ = (s, el) => [...(el || document).querySelectorAll(s)];
  const el = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props || {}); n.append(...kids); return n; };
  const fold = s => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const getJSON = async url => { const r = await fetch(url, {headers: {Accept: "application/json"}}); if (!r.ok) throw Error(); return r.json(); };
  const postForm = async form => {
    const r = await fetch(form.action, {method: "POST", body: new FormData(form), headers: {Accept: "application/json", "X-CSRF-Token": csrf()}});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw Error(j.message || "");
    return j;
  };
  const LIMIT = 2000;

  // ───────── do editor para o texto com marcas (**negrito**, *itálico*, "- " lista, "> " citação)
  function serialize(root) {
    const inline = node => {
      if (node.nodeType === 3) return node.textContent.replace(/\u00a0/g, " ");
      if (node.nodeType !== 1) return "";
      const tag = node.tagName, inner = () => [...node.childNodes].map(inline).join("");
      if (tag === "BR") return "\n";
      if (tag === "B" || tag === "STRONG") { const t = inner(); return t.trim() ? t.replace(/^(\s*)([\s\S]*?)(\s*)$/, "$1**$2**$3") : t; }
      if (tag === "I" || tag === "EM") { const t = inner(); return t.trim() ? t.replace(/^(\s*)([\s\S]*?)(\s*)$/, "$1*$2*$3") : t; }
      return inner();
    };
    const lines = [];
    const block = (node, prefix) => {
      let buffer = "";
      const push = () => { buffer.split("\n").forEach(line => lines.push(prefix && line.trim() ? prefix + line.trim() : line)); buffer = ""; };
      for (const child of node.childNodes) {
        const tag = child.nodeType === 1 ? child.tagName : "";
        if (tag === "UL" || tag === "OL") { if (buffer) push(); $$(":scope > li", child).forEach(li => block(li, "- ")); }
        else if (tag === "BLOCKQUOTE") { if (buffer) push(); block(child, "> "); }
        else if (tag === "DIV" || tag === "P") { if (buffer) push(); block(child, prefix); }
        else buffer += inline(child);
      }
      if (buffer || !node.childNodes.length) push();
    };
    block(root, "");
    return lines.join("\n").replace(/\n{3,}/g, "\n\n").trim();
  }

  $$("[data-composer]").forEach(form => {
    const body = $("[data-body]", form), ed = $("[data-ed]", form), ac = $("[data-ac]", form), attach = $("[data-attach]", form);
    const ring = $("[data-ring]", form), send = $("[data-send]", form), note = $("[data-note]", form);
    const pollForm = $("[data-pollform]", form), videoWrap = $("[data-video-wrap]", form), video = $("[data-video]", form);
    const previews = $("[data-previews]", form), photos = $("[data-photos]", form);
    const PH = {post: ed.dataset.ph, oracao: "Pelo que podemos orar com você? Conte só o que se sentir à vontade.", testemunho: "O que Deus fez? Conte como foi."};
    const SEND = {post: "Publicar", oracao: "Pedir oração", testemunho: "Publicar testemunho"};
    let files = [];

    // liga o editor rico: a caixa de texto simples continua no formulário, escondida, e recebe o texto na hora de enviar
    body.hidden = true; ed.hidden = false; ring.hidden = false;
    $$("[data-fmt], [data-js-only]", form).forEach(x => { x.hidden = false; });
    if (body.value) ed.textContent = body.value;
    try { document.execCommand("defaultParagraphSeparator", false, "div"); } catch { /* navegadores antigos */ }

    const length = () => serialize(ed).length;
    function refresh() {
      if (ed.innerHTML === "<br>" || ed.innerHTML === "<div><br></div>") ed.innerHTML = "";
      const n = length(), left = LIMIT - n;
      ring.style.setProperty("--p", Math.min(100, n / LIMIT * 100));
      ring.classList.toggle("is-near", left <= 200);
      $("span", ring).textContent = left <= 200 ? left : "";
      ring.setAttribute("aria-label", left + " caracteres restantes");
      const extras = attach.children.length || files.length || video.value.trim() || (!pollForm.disabled && $$("input[type=text]", pollForm).filter(i => i.value.trim()).length >= 2);
      send.disabled = (!n && !extras) || left < 0;
    }

    $$("[name=kind]", form).forEach(r => r.addEventListener("change", () => { form.dataset.kind = r.value; ed.dataset.ph = PH[r.value]; send.textContent = SEND[r.value]; }));
    const where = $("[data-where]", form), aud = $("[data-aud-wrap]", form);
    where?.addEventListener("change", () => {
      const option = where.selectedOptions[0];
      if (aud) aud.hidden = !!where.value;
      note.textContent = !where.value ? "" : option.dataset.kind === "pagina" ? "Vai para a página. Quem segue recebe." : "Vai para " + option.textContent.trim() + ". Vale a privacidade da comunidade.";
    });

    // formatação
    const marks = () => $$("[data-cmd]", form).forEach(b => {
      let on = false;
      try { on = b.dataset.cmd === "quote" ? /blockquote/i.test(document.queryCommandValue("formatBlock")) : document.queryCommandState(b.dataset.cmd); } catch { /* sem suporte */ }
      b.setAttribute("aria-pressed", on);
    });
    $$("[data-cmd]", form).forEach(b => {
      b.addEventListener("mousedown", e => e.preventDefault());
      b.addEventListener("click", () => {
        ed.focus();
        const c = b.dataset.cmd;
        if (c === "quote") document.execCommand("formatBlock", false, /blockquote/i.test(document.queryCommandValue("formatBlock")) ? "div" : "blockquote");
        else document.execCommand(c, false, null);
        marks(); refresh();
      });
    });
    document.addEventListener("selectionchange", () => { if (document.activeElement === ed) marks(); });
    // colar: só texto, para não trazer formatação nem HTML de fora
    ed.addEventListener("paste", e => { e.preventDefault(); document.execCommand("insertText", false, (e.clipboardData || window.clipboardData).getData("text/plain")); });
    ed.addEventListener("drop", e => e.preventDefault());

    // @menção e #tema
    let acIndex = 0, acItems = [], acTok = null, acTimer = 0, acSeq = 0;
    function token() {
      const s = getSelection();
      if (!s.rangeCount || !s.isCollapsed) return null;
      const n = s.anchorNode;
      if (!n || n.nodeType !== 3 || !ed.contains(n)) return null;
      const m = n.textContent.slice(0, s.anchorOffset).match(/(^|\s)([@#])([\wÀ-ÿ]*)$/);
      return m ? {node: n, start: s.anchorOffset - m[3].length - 1, end: s.anchorOffset, sign: m[2], q: m[3]} : null;
    }
    function paintAc() {
      ac.replaceChildren(...acItems.map((x, i) => {
        const b = el("button", {type: "button"});
        b.setAttribute("role", "option"); b.setAttribute("aria-selected", i === acIndex); b.dataset.i = i;
        if (acTok.sign === "@") {
          const face = x.photo ? el("img", {className: "av av-xs", src: x.photo, alt: ""}) : el("span", {className: "av av-xs av-initial av-c" + (x.id % 6 + 1), textContent: (x.name || "?")[0].toUpperCase()});
          b.append(face, el("span", {}, x.name, el("small", {textContent: "@" + x.value})));
        } else b.append(el("span", {className: "tl-hash", textContent: "#"}), el("span", {}, "#" + x.value, el("small", {textContent: x.note || ""})));
        return b;
      }));
      ac.hidden = !acItems.length;
    }
    function showAc() {
      acTok = token();
      clearTimeout(acTimer);
      if (!acTok) { ac.hidden = true; return; }
      const tok = acTok, seq = ++acSeq;
      acTimer = setTimeout(async () => {
        let items = [];
        try { items = (await getJSON(form.dataset.suggest + "?q=" + encodeURIComponent(tok.sign + tok.q))).items || []; } catch { /* sem rede: segue sem sugestão */ }
        if (seq !== acSeq) return;
        if (tok.sign === "#" && tok.q.length >= 2 && !items.some(t => fold(t.value) === fold(tok.q))) items.push({value: tok.q, note: "tema novo"});
        acItems = items; acIndex = 0; paintAc();
      }, 140);
    }
    function pick(i) {
      const x = acItems[i];
      if (!x || !acTok) return;
      const r = document.createRange();
      r.setStart(acTok.node, acTok.start); r.setEnd(acTok.node, Math.min(acTok.end, acTok.node.textContent.length)); r.deleteContents();
      const text = document.createTextNode(acTok.sign + x.value + "\u00a0");
      r.insertNode(text);
      const s = getSelection(), after = document.createRange();
      after.setStart(text, text.length); after.collapse(true); s.removeAllRanges(); s.addRange(after);
      ac.hidden = true; refresh();
    }
    ac.addEventListener("mousedown", e => { const b = e.target.closest("button"); if (b) { e.preventDefault(); pick(+b.dataset.i); } });
    ed.addEventListener("input", () => { showAc(); refresh(); });
    ed.addEventListener("keydown", e => {
      if (!ac.hidden) {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); acIndex = (acIndex + (e.key === "ArrowDown" ? 1 : acItems.length - 1)) % acItems.length; paintAc(); return; }
        if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pick(acIndex); return; }
        if (e.key === "Escape") { ac.hidden = true; return; }
      }
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !send.disabled) { e.preventDefault(); form.requestSubmit(); }
    });
    ed.addEventListener("blur", () => setTimeout(() => { ac.hidden = true; }, 150));
    $$("[data-insert]", form).forEach(b => {
      b.addEventListener("mousedown", e => e.preventDefault());
      b.addEventListener("click", () => { ed.focus(); document.execCommand("insertText", false, (ed.innerText && !/\s$/.test(ed.innerText) ? " " : "") + b.dataset.insert); showAc(); });
    });

    // versículo sem sair da tela
    const panel = $("[data-vpanel]", form), vin = $("[data-vq]", form), vres = $("[data-vres]", form), vhint = $("[data-vhint]", form), vbtn = $("[data-verse-toggle]", form);
    let vTimer = 0, vSeq = 0;
    function mark(text, words) {
      const span = el("span");
      const pattern = words.filter(w => w.length > 2).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, "").replace(/[aeiouc]/g, c => ({a: "[aáàâã]", e: "[eéê]", i: "[ií]", o: "[oóôõ]", u: "[uú]", c: "[cç]"}[c]))).filter(Boolean).join("|");
      if (!pattern) { span.textContent = text; return span; }
      text.split(new RegExp("(" + pattern + ")", "gi")).forEach((part, i) => span.append(i % 2 ? el("mark", {textContent: part}) : part));
      return span;
    }
    function attachVerse(v) {
      $("[data-verse-card]", attach)?.remove();
      const card = el("blockquote", {className: "tl-verse"}, el("input", {type: "hidden", name: "verse", value: v.id}), el("p", {textContent: v.text}),
        el("cite", {textContent: v.ref}), el("button", {type: "button", className: "tl-x", textContent: "×"}));
      card.dataset.verseCard = ""; card.lastChild.dataset.rm = ""; card.lastChild.setAttribute("aria-label", "Tirar o versículo");
      attach.prepend(card);
      toggleVerse(false); ed.focus(); refresh();
    }
    function vsearch() {
      const q = vin.value.trim();
      vhint.hidden = !!q;
      clearTimeout(vTimer);
      if (q.length < 2) { vres.replaceChildren(); return; }
      const seq = ++vSeq;
      vTimer = setTimeout(async () => {
        let items = null;
        try { items = (await getJSON(form.dataset.verses + "?q=" + encodeURIComponent(q))).items; } catch { /* trata abaixo */ }
        if (seq !== vSeq) return;
        if (!items) { vres.replaceChildren(el("li", {}, el("p", {className: "tl-vempty", textContent: "Não consegui buscar agora. Tente de novo."}))); return; }
        if (!items.length) { vres.replaceChildren(el("li", {}, el("p", {className: "tl-vempty", textContent: "Nada com “" + q + "”. Tente uma referência (Salmos 23:1) ou outras palavras."}))); return; }
        const words = fold(q).split(/\s+/);
        vres.replaceChildren(...items.map(v => {
          const b = el("button", {type: "button"}, el("b", {textContent: v.ref}), mark(v.text, words), el("em", {textContent: "Citar"}));
          b.addEventListener("click", () => attachVerse(v));
          return el("li", {}, b);
        }));
      }, 220);
    }
    function toggleVerse(open) {
      panel.hidden = !open;
      vbtn?.setAttribute("aria-expanded", open);
      if (open) { vin.focus(); vsearch(); }
    }
    vbtn?.addEventListener("click", e => { e.preventDefault(); toggleVerse(panel.hidden); });
    vin.addEventListener("input", vsearch);
    vin.addEventListener("keydown", e => {
      if (e.key === "Escape") toggleVerse(false);
      if (e.key === "Enter") { e.preventDefault(); $("button", vres)?.click(); }
    });
    $("[data-vclose]", form).addEventListener("click", () => toggleVerse(false));
    vhint.addEventListener("click", e => { const b = e.target.closest("button"); if (b) { vin.value = b.textContent; vsearch(); vin.focus(); } });
    attach.addEventListener("click", e => { const rm = e.target.closest("[data-rm]"); if (rm) { rm.parentElement.remove(); refresh(); } });

    // vídeo e enquete
    $("[data-video-toggle]", form).addEventListener("click", e => {
      videoWrap.hidden = !videoWrap.hidden;
      e.currentTarget.setAttribute("aria-pressed", !videoWrap.hidden);
      if (videoWrap.hidden) video.value = ""; else video.focus();
      refresh();
    });
    video.addEventListener("input", refresh);
    $$("[data-poll-toggle]", form).forEach(b => b.addEventListener("click", () => {
      const open = pollForm.hidden;
      pollForm.hidden = !open; pollForm.disabled = !open;
      $(".tl-tools [data-poll-toggle]", form).setAttribute("aria-pressed", open);
      if (open) $("input", pollForm).focus();
      refresh();
    }));
    pollForm.addEventListener("input", refresh);
    $("[data-addopt]", pollForm).addEventListener("click", e => {
      const next = $$("input[type=text]", pollForm).find(i => i.hidden);
      if (next) { next.hidden = false; next.focus(); }
      if (!$$("input[type=text]", pollForm).some(i => i.hidden)) e.currentTarget.hidden = true;
    });

    // fotos: prévia e redução antes de enviar (o servidor confere de novo)
    function paint() {
      previews.replaceChildren(...files.map((f, i) => {
        const rm = el("button", {type: "button", className: "tl-x", textContent: "×"});
        rm.setAttribute("aria-label", "Tirar a foto");
        rm.addEventListener("click", () => { files.splice(i, 1); paint(); refresh(); });
        return el("figure", {}, el("img", {alt: "Prévia", src: URL.createObjectURL(f)}), rm);
      }));
    }
    photos.addEventListener("change", () => {
      files = files.concat([...photos.files]).slice(0, 6);
      photos.value = ""; paint(); refresh();
      if (files.length >= 6) note.textContent = "No máximo 6 fotos por publicação.";
    });
    async function shrink(file) {
      if (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size < 400 * 1024) return file;
      try {
        const bmp = await createImageBitmap(file, {imageOrientation: "from-image"});
        const k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
        const c = el("canvas", {width: Math.round(bmp.width * k), height: Math.round(bmp.height * k)});
        c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
        const blob = await new Promise(res => c.toBlob(res, "image/jpeg", 0.86));
        return blob && blob.size < file.size ? new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", {type: "image/jpeg"}) : file;
      } catch { return file; }
    }

    form.addEventListener("submit", async event => {
      body.value = serialize(ed);
      if (!files.length) return;                       // sem fotos: envio normal do formulário
      event.preventDefault();
      send.disabled = true; note.textContent = "Enviando fotos…";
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

    refresh();
    if (location.hash === "#publicar" || $("[data-quote-card], [data-verse-card]", attach)) { form.scrollIntoView({block: "center"}); ed.focus(); }
    window.addEventListener("hashchange", () => { if (location.hash === "#publicar") ed.focus(); });
  });

  // tecla N abre o editor de qualquer lugar da comunidade (fora de campos de texto)
  document.addEventListener("keydown", e => {
    if (e.key !== "n" || e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable) return;
    const ed = $("[data-composer] [data-ed]"), link = $("[data-publish-link]");
    if (ed) { e.preventDefault(); ed.scrollIntoView({block: "center"}); ed.focus(); } else if (link) location.href = link.href;
  });

  // ───────── ações dos cartões
  document.addEventListener("submit", async event => {
    const form = event.target;
    if (form.matches("[data-repost]")) {
      event.preventDefault();
      try {
        const j = await postForm(form), wrap = form.closest("details"), button = $("summary", wrap);
        button.setAttribute("aria-pressed", j.reposted); $("b", button).textContent = j.count || "";
        $("button", form).firstChild.textContent = j.reposted ? "Desfazer o repost" : "Repostar";
        wrap.open = false;
      } catch { form.submit(); }
    } else if (form.matches("[data-poll]")) {
      event.preventDefault();
      const chosen = event.submitter;
      try {
        const data = new FormData(form); data.set("opcao", chosen.value);
        const r = await fetch(form.action, {method: "POST", body: data, headers: {Accept: "application/json", "X-CSRF-Token": csrf()}});
        if (!r.ok) throw Error();
        const j = await r.json();
        j.options.forEach(o => {
          const b = $('button[value="' + o.id + '"]', form);
          b.style.setProperty("--w", o.pct + "%"); $("b", b).textContent = o.pct + "%"; b.disabled = true;
          b.setAttribute("aria-pressed", o.id === j.voted);
        });
        form.classList.add("is-voted");
        const total = $("[data-total]", form); if (total) total.textContent = j.total + (j.total === 1 ? " voto" : " votos");
      } catch { chosen.form.submit(); }
    } else if (form.matches("[data-reply-form]")) {
      event.preventDefault();
      const input = $("input[name=body]", form);
      if (!input.value.trim()) return;
      try {
        const j = await postForm(form), card = form.closest(".tl-b");
        let list = $(".tl-replies", card);
        if (!list) { list = el("ul", {className: "tl-replies"}); form.before(list); }
        list.append(el("li", {}, el("span", {}, el("b", {textContent: j.name}), " " + j.body)));
        const count = $("[data-reply] b", card); if (count) count.textContent = j.count;
        input.value = "";
      } catch (error) { $(".tl-note", form).textContent = error.message || "Não consegui enviar. Tente de novo."; }
    } else if (form.matches("[data-level-form]")) {
      event.preventDefault();
      const chosen = event.submitter;
      try {
        const data = new FormData(form); data.set("nivel", chosen.value);
        const r = await fetch(form.action, {method: "POST", body: data, headers: {Accept: "application/json", "X-CSRF-Token": csrf()}});
        if (!r.ok) throw Error();
        const j = await r.json(), wrap = form.closest("details"), bell = $("summary", wrap);
        bell.dataset.level = j.level; bell.setAttribute("aria-label", "Avisos daqui: " + j.label.toLowerCase());
        const label = $("[data-level-lab]", bell); if (label) label.textContent = j.label;
        $$("button", form).forEach(b => b.setAttribute("aria-checked", b === chosen));
        wrap.open = false;
      } catch { const hidden = el("input", {type: "hidden", name: "nivel", value: chosen.value}); form.append(hidden); form.submit(); }
    }
  });

  document.addEventListener("click", event => {
    const reply = event.target.closest("[data-reply]");
    if (reply) {
      const box = $("[data-reply-form]", reply.closest(".tl-b"));
      if (box) { event.preventDefault(); box.hidden = !box.hidden; if (!box.hidden) $("input[name=body]", box).focus(); }
      return;
    }
    // menus em <details> (repostar, sino, mais opções): fecha os outros e fecha ao clicar fora
    $$("details.tl-wrap[open], details.sp-more[open]").forEach(d => { if (!d.contains(event.target)) d.open = false; });
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") $$("details.tl-wrap[open]").forEach(d => { d.open = false; $("summary", d).focus(); }); });
})();
