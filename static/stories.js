/* Stories: visualizador (barras, toque, teclado, pausa, Amém e resposta sem recarregar) e editor em tela cheia
   (câmera, galeria, enquadrar a foto, texto e versículo arrastáveis, publicar). */
(function () {
  "use strict";
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  function post(url, body) {
    return fetch(url, { method: "POST", body: body || (function () { var f = new FormData(); f.append("csrf_token", csrf); return f; })(),
      credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
  }

  // ───────── visualizador
  var view = document.querySelector("[data-stories]");
  if (view) {
    var slides = Array.prototype.slice.call(view.querySelectorAll(".st-slide"));
    var bars = Array.prototype.slice.call(view.querySelectorAll(".st-bars > span"));
    var when = view.querySelector("[data-st-when]");
    var status = view.querySelector("[data-st-status]");
    var pauseBtn = view.querySelector("[data-st-pause]");
    var nextUrl = view.getAttribute("data-next");
    var closeUrl = view.getAttribute("data-close");
    var mine = !!view.getAttribute("data-mine");
    var index = parseInt(view.getAttribute("data-start"), 10) || 0;
    var elapsed = 0, last = 0, duration = 6000, held = false, userPaused = false, raf = 0, holdTimer = 0, longPress = false;

    function durationOf(slide) {
      var len = parseInt(slide.getAttribute("data-len"), 10) || 0;
      var base = slide.getAttribute("data-kind") === "foto" ? 6000 : 5000;
      return Math.min(base + len * 45, 15000);          // texto longo fica mais tempo (até 15 s)
    }
    function paused() {
      var a = document.activeElement;
      return userPaused || held || document.hidden || !!view.querySelector("details[open]") || !!(a && view.contains(a) && /INPUT|SELECT|TEXTAREA/.test(a.tagName));
    }
    function paint() {
      bars.forEach(function (bar, i) {
        bar.classList.toggle("is-done", i < index);
        bar.firstChild.style.transform = "scaleX(" + (i < index ? 1 : i > index ? 0 : Math.min(elapsed / duration, 1)) + ")";
      });
    }
    function tick(now) {
      if (!last) last = now;
      if (!paused()) elapsed += now - last;
      last = now;
      if (pauseBtn) pauseBtn.setAttribute("aria-label", paused() ? "Continuar" : "Pausar");
      paint();
      if (elapsed >= duration) { go(1); return; }
      raf = requestAnimationFrame(tick);
    }
    function show(i) {
      slides[index].hidden = true;
      index = i;
      var slide = slides[index];
      slide.hidden = false;
      var img = slide.querySelector("img[loading]");
      if (img) img.removeAttribute("loading");
      if (when) when.textContent = slide.getAttribute("data-when");
      var seen = slide.getAttribute("data-seen");
      if (seen) { slide.setAttribute("data-seen", ""); post(seen).catch(function () {}); }
      var nextSlide = slides[index + 1];                 // carrega a próxima foto antes de chegar nela
      if (nextSlide) { var n = nextSlide.querySelector("img[loading]"); if (n) n.removeAttribute("loading"); }
      if (status) status.textContent = slide.getAttribute("aria-label");
      try { history.replaceState(null, "", location.pathname + "?s=" + slide.getAttribute("data-id")); } catch (e) {}
      elapsed = 0; last = 0; duration = durationOf(slide);
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(tick);
    }
    function go(step) {
      var to = index + step;
      if (to < 0) { elapsed = 0; return; }
      if (to >= slides.length) { cancelAnimationFrame(raf); location.href = nextUrl || closeUrl; return; }
      show(to);
    }

    view.addEventListener("click", function (ev) {
      var tap = ev.target.closest("[data-st-prev], [data-st-next]");
      if (!tap) return;
      ev.preventDefault();
      if (longPress) { longPress = false; return; }      // soltar depois de segurar só retoma, não pula
      go(tap.hasAttribute("data-st-next") ? 1 : -1);
    });
    // segurar a tela pausa (como num livro: o dedo na página)
    view.addEventListener("pointerdown", function (ev) {
      if (!ev.target.closest(".st-tap")) return;
      holdTimer = setTimeout(function () { held = true; longPress = true; view.classList.add("is-held"); }, 220);
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach(function (type) {
      view.addEventListener(type, function () { clearTimeout(holdTimer); held = false; view.classList.remove("is-held"); });
    });
    if (pauseBtn) {
      pauseBtn.hidden = false;
      pauseBtn.addEventListener("click", function () { userPaused = !userPaused; pauseBtn.setAttribute("aria-pressed", userPaused ? "true" : "false"); });
    }
    document.addEventListener("keydown", function (ev) {
      var a = document.activeElement;
      if (a && /INPUT|SELECT|TEXTAREA/.test(a.tagName)) { if (ev.key === "Escape") a.blur(); return; }
      if (ev.key === "ArrowRight") { ev.preventDefault(); go(1); }
      else if (ev.key === "ArrowLeft") { ev.preventDefault(); go(-1); }
      else if (ev.key === "Escape") { location.href = closeUrl; }
      else if (ev.key === " " && pauseBtn) { ev.preventDefault(); pauseBtn.click(); }
    });

    // Amém e resposta sem sair do story
    view.addEventListener("submit", function (ev) {
      var form = ev.target;
      if (form.hasAttribute("data-st-amen")) {
        ev.preventDefault();
        var btn = form.querySelector("button");
        post(form.action, new FormData(form)).then(function (r) { if (!r.ok) throw r; return r.json(); }).then(function (data) {
          btn.classList.toggle("is-on", data.on);
          btn.setAttribute("aria-pressed", data.on ? "true" : "false");
          if (status) status.textContent = data.on ? "Você disse Amém." : "Amém retirado.";
        }).catch(function () { form.submit(); });
      } else if (form.hasAttribute("data-st-reply")) {
        ev.preventDefault();
        var input = form.querySelector("input[name=body]");
        if (!input.value.trim()) return;
        var sendBtn = form.querySelector("button");
        sendBtn.disabled = true;
        post(form.action, new FormData(form)).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); }).then(function (res) {
          sendBtn.disabled = false;
          if (!res.ok) { if (status) status.textContent = res.d.message || "Não foi possível enviar."; form.classList.add("is-error"); return; }
          input.value = "";
          input.placeholder = "Enviado por mensagem";
          input.blur();
          form.classList.add("is-sent");
          if (status) status.textContent = res.d.message;
        }).catch(function () { sendBtn.disabled = false; form.submit(); });
      }
    });
    show(index);
  }

  // ───────── editor em tela cheia
  var make = document.querySelector("[data-st-make]");
  if (!make) return;
  var q = function (name) { return make.querySelector("[data-st-" + name + "]"); };
  var form = q("form"), ui = q("ui"), fallback = q("fallback");
  var slide = q("slide"), card = q("card"), shot = q("shot"), backdrop = q("backdrop"), cam = q("cam");
  var pick = q("pick"), pickTitle = q("picktitle"), camNote = q("camnote"), startCamBtn = q("startcam"), nativeCam = q("nativecam"), dropHint = q("drophint");
  var verseEl = q("verse"), textEl = q("text"), typeHint = q("typehint"), guide = q("guide"), tip = q("tip");
  var editor = q("editor"), input = q("input"), countEl = q("count"), styleBtn = q("style"), styleName = q("stylename"), sizeIn = q("size");
  var tools = q("tools"), addText = q("addtext"), addVerse = q("addverse"), bgBtn = q("bgbtn"), addPhoto = q("addphoto"), clearPhoto = q("clearphoto");
  var shoot = q("shoot"), shutter = q("shutter"), flip = q("flip"), send = q("send"), aud = q("aud"), publishBtn = q("publish"), modes = q("modes");
  var sheet = q("sheet"), vq = q("vq"), vlist = q("vlist"), vremove = q("vremove"), toast = q("toast");
  var fileIn = q("file"), fileCam = q("filecam"), closeLink = q("close");

  var RATIO = 16 / 9;                                   // altura do cartão, com a largura valendo 1
  var STYLES = [["limpo", "Limpo"], ["caixa", "Caixa"], ["papel", "Papel"]];
  var backgrounds = (make.getAttribute("data-backgrounds") || "oliva").split(",");
  var touch = window.matchMedia("(pointer: coarse)").matches;
  var canCam = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  var dailyVerse = { id: verseEl.getAttribute("data-id"), text: q("versetext").textContent, reference: q("verseref").textContent };

  var state = {
    wantsPhoto: make.getAttribute("data-kind") === "foto",
    photo: null,                                        // { w, h, z, tx, ty, cover, url }
    verse: make.getAttribute("data-kind") === "versiculo" ? dailyVerse : null,
    versePos: { x: .5, y: .5, s: 1 },
    text: { value: "", x: .5, y: .5, s: 1, k: "limpo" },
    bg: make.getAttribute("data-bg") || backgrounds[0],
    editing: false, camOn: false, camFailed: false, facing: "environment", mirrored: false, busy: false
  };
  var stream = null, camCount = 0, toastTimer = 0, tipTimer = 0;

  function mode() { return state.verse ? "versiculo" : (state.photo || state.wantsPhoto) ? "foto" : "texto"; }
  function picking() { return mode() === "foto" && !state.photo; }
  function dirty() { return !!(state.photo || state.text.value); }

  function say(message) {
    clearTimeout(toastTimer);
    toast.textContent = message; toast.hidden = false;
    toastTimer = setTimeout(function () { toast.hidden = true; }, 5000);
  }

  // ───── desenho do estado
  function render() {
    var m = mode(), isPick = picking();
    slide.className = "st-slide st-k-" + m + (m === "texto" ? " st-bg-" + state.bg : "");
    card.classList.toggle("has-photo", !!state.photo);
    card.classList.toggle("is-editing", state.editing);
    make.classList.toggle("is-picking", isPick);
    make.classList.toggle("is-cam", state.camOn && isPick);

    shot.hidden = backdrop.hidden = !state.photo;
    cam.hidden = !(state.camOn && isPick);
    cam.classList.toggle("is-mirrored", state.mirrored);
    pick.hidden = !isPick || state.camOn;
    camNote.hidden = !state.camFailed;
    pickTitle.textContent = state.camFailed ? "A câmera não abriu" : touch ? "Abrindo a câmera…" : "Comece por uma foto";
    if (touch && !canCam) pickTitle.textContent = "Comece por uma foto";
    startCamBtn.hidden = touch || !canCam || state.camFailed;
    nativeCam.hidden = !(touch && (state.camFailed || !canCam));
    dropHint.hidden = touch;

    verseEl.hidden = !state.verse;
    if (state.verse) {
      q("versetext").textContent = state.verse.text;
      q("verseref").textContent = state.verse.reference;
      verseEl.classList.toggle("is-long", state.verse.text.length > 170);
      verseEl.classList.toggle("is-xlong", state.verse.text.length > 300);
      verseEl.classList.toggle("has-quotes", state.verse.text.indexOf("“") >= 0);
      place(verseEl, state.versePos);
    }
    var t = state.text;
    textEl.hidden = !t.value || state.editing;
    textEl.textContent = t.value;
    dress(textEl, t.value);
    place(textEl, t);
    if (state.verse) settle(verseEl, state.versePos);
    if (state.avoid && state.verse && !textEl.hidden) {          // versículo recém-posto: o texto vai para cima ou para baixo dele
      var h = card.clientHeight, vh = verseEl.offsetHeight / h / 2, th = textEl.offsetHeight / h / 2, above = state.versePos.y - vh - th - .03;
      t.y = above >= .12 + th ? above : state.versePos.y + vh + th + .03;
    }
    state.avoid = false;
    settle(textEl, t);
    typeHint.hidden = !(m === "texto" && !t.value && !state.editing);
    editor.hidden = !state.editing;

    tools.hidden = isPick || state.editing;
    addText.hidden = false;
    bgBtn.hidden = m !== "texto";
    q("dot").className = "st-dot st-bg-" + state.bg;
    addPhoto.hidden = !!state.photo;
    clearPhoto.hidden = !state.photo;

    shoot.hidden = !(isPick && state.camOn);
    flip.hidden = camCount < 2;
    send.hidden = isPick || state.editing;
    modes.hidden = !!state.photo || state.editing;
    Array.prototype.forEach.call(modes.querySelectorAll("button"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-st-mode") === m ? "true" : "false");
    });
    if (dirty()) closeLink.setAttribute("data-confirm", "Sair sem publicar? O story que você montou será descartado.");
    else closeLink.removeAttribute("data-confirm");
  }
  // Mantém o bloco inteiro na área livre do cartão: longe do cabeçalho (nome, fechar) e da barra de baixo de quem vê.
  function settle(el, pos) {
    var h = card.clientHeight;
    if (!h || el.hidden) return;
    var half = el.offsetHeight / h / 2, low = .12 + half, high = .9 - half;
    pos.y = low > high ? .5 : Math.min(Math.max(pos.y, low), high);
    place(el, pos);
  }
  function place(el, pos) {
    el.style.setProperty("--x", pos.x); el.style.setProperty("--y", pos.y); el.style.setProperty("--s", pos.s);
  }
  function dress(el, value) {
    STYLES.forEach(function (st) { el.classList.toggle("st-ot-" + st[0], st[0] === state.text.k); });
    el.classList.toggle("is-long", value.length > 90);
    el.classList.toggle("is-xlong", value.length > 160);
  }

  // ───── foto: abrir, enquadrar (arrastar, pinça, roda do mouse) e gerar o 9:16 final
  function coverZoom(p) { return Math.max(1 / p.w, RATIO / p.h) / Math.min(1 / p.w, RATIO / p.h); }
  function clampPhoto() {
    var p = state.photo, base = Math.min(1 / p.w, RATIO / p.h);
    p.z = Math.min(Math.max(p.z, 1), p.cover * 4);
    var ex = (p.w * base * p.z - 1) / 2, ey = (p.h * base * p.z - RATIO) / 2;
    p.tx = ex > 0 ? Math.min(Math.max(p.tx, -ex), ex) : 0;
    p.ty = ey > 0 ? Math.min(Math.max(p.ty, -ey), ey) : 0;
  }
  function paintPhoto() {
    var p = state.photo;
    if (!p) return;
    clampPhoto();
    var size = card.clientWidth, base = Math.min(1 / p.w, RATIO / p.h);
    shot.style.width = (p.w * base * p.z * 100) + "%";
    shot.style.transform = "translate(-50%, -50%) translate(" + (p.tx * size) + "px, " + (p.ty * size) + "px)";
  }
  function setPhoto(blob, fill) {
    if (!blob || (blob.type && blob.type.indexOf("image/") !== 0)) { say("Esse arquivo não é uma foto."); return; }
    var url = URL.createObjectURL(blob), probe = new Image();
    probe.onload = function () {
      var w = probe.naturalWidth, h = probe.naturalHeight;
      if (!w || !h) { probe.onerror(); return; }
      if (state.photo) URL.revokeObjectURL(state.photo.url);
      var p = { w: w, h: h, z: 1, tx: 0, ty: 0, url: url };
      p.cover = coverZoom(p);
      if (fill || w / h <= .8) p.z = p.cover;             // foto em pé enche a tela; foto deitada entra inteira
      state.photo = p;
      shot.src = url;
      var c = backdrop.getContext("2d"), k = Math.max(backdrop.width / w, backdrop.height / h);
      c.drawImage(probe, (backdrop.width - w * k) / 2, (backdrop.height - h * k) / 2, w * k, h * k);
      stopCam();
      render(); paintPhoto();
      clearTimeout(tipTimer);
      tip.hidden = false;
      tipTimer = setTimeout(function () { tip.hidden = true; }, 2600);
    };
    probe.onerror = function () { URL.revokeObjectURL(url); say("Não foi possível abrir essa foto. Tente outra."); };
    probe.src = url;
  }
  function bake() {
    return new Promise(function (resolve, reject) {
      var p = state.photo, W = 1080, H = 1920, out = document.createElement("canvas");
      out.width = W; out.height = H;
      var c = out.getContext("2d"), base = Math.min(1 / p.w, RATIO / p.h);
      c.fillStyle = "#0b0f0d"; c.fillRect(0, 0, W, H);
      c.imageSmoothingEnabled = true; c.imageSmoothingQuality = "high";
      c.globalAlpha = .55; c.drawImage(backdrop, 0, 0, W, H); c.globalAlpha = 1;
      var dw = p.w * base * p.z * W, dh = p.h * base * p.z * W;
      c.drawImage(shot, W / 2 + p.tx * W - dw / 2, H / 2 + p.ty * W - dh / 2, dw, dh);
      out.toBlob(function (blob) { blob ? resolve(blob) : reject(new Error("foto")); }, "image/jpeg", .9);
    });
  }
  function dropPhoto() {
    if (state.photo) URL.revokeObjectURL(state.photo.url);
    state.photo = null;
    shot.removeAttribute("src");
    fileIn.value = ""; fileCam.value = "";
  }

  var pointers = {}, gesture = null;
  function count(o) { return Object.keys(o).length; }
  function spread() {
    var k = Object.keys(pointers), a = pointers[k[0]], b = pointers[k[1]];
    return { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  }
  function startGesture() {
    var p = state.photo, k = Object.keys(pointers);
    gesture = count(pointers) >= 2 ? { two: spread(), z: p.z, tx: p.tx, ty: p.ty }
      : { x: pointers[k[0]].x, y: pointers[k[0]].y, tx: p.tx, ty: p.ty };
  }
  card.addEventListener("pointerdown", function (ev) {
    if (!state.photo || state.editing || ev.target.closest(".st-drag, .st-editor, button")) return;
    pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
    try { card.setPointerCapture(ev.pointerId); } catch (e) {}
    startGesture();
    tip.hidden = true;
  });
  card.addEventListener("pointermove", function (ev) {
    if (!pointers[ev.pointerId] || !state.photo) return;
    pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
    var p = state.photo, size = card.clientWidth;
    if (gesture.two && count(pointers) >= 2) {
      var now = spread();
      p.z = gesture.z * now.d / gesture.two.d;
      p.tx = gesture.tx + (now.x - gesture.two.x) / size; p.ty = gesture.ty + (now.y - gesture.two.y) / size;
    } else if (!gesture.two) {
      p.tx = gesture.tx + (ev.clientX - gesture.x) / size; p.ty = gesture.ty + (ev.clientY - gesture.y) / size;
    }
    paintPhoto();
  });
  ["pointerup", "pointercancel"].forEach(function (type) {
    card.addEventListener(type, function (ev) {
      if (!pointers[ev.pointerId]) return;
      delete pointers[ev.pointerId];
      if (count(pointers) && state.photo) startGesture(); else gesture = null;
    });
  });
  card.addEventListener("wheel", function (ev) {
    if (!state.photo || state.editing) return;
    ev.preventDefault();
    state.photo.z *= ev.deltaY < 0 ? 1.08 : 1 / 1.08;
    paintPhoto();
  }, { passive: false });
  card.addEventListener("dblclick", function (ev) {       // dois toques: alterna entre encher a tela e mostrar a foto inteira
    if (!state.photo || state.editing || ev.target.closest(".st-drag, button")) return;
    var p = state.photo;
    p.z = Math.abs(p.z - p.cover) < .01 ? 1 : p.cover; p.tx = p.ty = 0;
    paintPhoto();
  });
  window.addEventListener("resize", function () { paintPhoto(); render(); });

  make.addEventListener("click", function (ev) {           // galeria e câmera do aparelho: botões de verdade, alcançáveis pelo teclado
    var opener = ev.target.closest("[data-st-open]");
    if (opener) (opener.getAttribute("data-st-open") === "cam" ? fileCam : fileIn).click();
  });
  [fileIn, fileCam].forEach(function (el) {
    el.addEventListener("change", function () {
      var f = el.files && el.files[0];
      if (f) setPhoto(f, el === fileCam);
    });
  });
  make.addEventListener("dragover", function (ev) { ev.preventDefault(); make.classList.add("is-drop"); });
  make.addEventListener("dragleave", function () { make.classList.remove("is-drop"); });
  make.addEventListener("drop", function (ev) {
    ev.preventDefault(); make.classList.remove("is-drop");
    var f = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
    if (f) setPhoto(f);
  });
  document.addEventListener("paste", function (ev) {
    if (state.editing || !sheet.hidden) return;
    var items = (ev.clipboardData && ev.clipboardData.items) || [];
    for (var i = 0; i < items.length; i++) if (items[i].type.indexOf("image/") === 0) { setPhoto(items[i].getAsFile()); ev.preventDefault(); return; }
  });

  // ───── câmera dentro da página
  function stopCam() {
    if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
    stream = null; cam.srcObject = null; state.camOn = false;
  }
  function startCam() {
    if (!canCam) { state.camFailed = true; render(); return; }
    stopCam();
    navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: state.facing }, width: { ideal: 1920 }, height: { ideal: 1080 } } }).then(function (s) {
      if (!picking() || document.hidden) { s.getTracks().forEach(function (t) { t.stop(); }); return; }
      stream = s;
      var settings = s.getVideoTracks()[0].getSettings ? s.getVideoTracks()[0].getSettings() : {};
      state.mirrored = settings.facingMode ? settings.facingMode === "user" : !touch;   // webcam e câmera da frente: espelho
      cam.srcObject = s;
      cam.play().catch(function () {});
      state.camOn = true; state.camFailed = false;
      render();
      if (navigator.mediaDevices.enumerateDevices) navigator.mediaDevices.enumerateDevices().then(function (list) {
        camCount = list.filter(function (d) { return d.kind === "videoinput"; }).length;
        render();
      }).catch(function () {});
    }).catch(function () { state.camOn = false; state.camFailed = true; render(); });
  }
  startCamBtn.addEventListener("click", startCam);
  flip.addEventListener("click", function () { state.facing = state.facing === "user" ? "environment" : "user"; startCam(); });
  shutter.addEventListener("click", function () {
    var w = cam.videoWidth, h = cam.videoHeight;
    if (!w || !h) return;
    var frame = document.createElement("canvas");
    frame.width = w; frame.height = h;
    var c = frame.getContext("2d");
    if (state.mirrored) { c.translate(w, 0); c.scale(-1, 1); }
    c.drawImage(cam, 0, 0, w, h);
    card.classList.add("is-flash");
    setTimeout(function () { card.classList.remove("is-flash"); }, 180);
    frame.toBlob(function (blob) { setPhoto(blob, true); }, "image/jpeg", .92);
  });
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) { if (state.camOn) { stopCam(); state.resume = true; render(); } }
    else if (state.resume && picking()) { state.resume = false; startCam(); }
  });
  window.addEventListener("pagehide", stopCam);

  // ───── texto
  function fitInput() { input.style.height = "auto"; input.style.height = input.scrollHeight + "px"; }
  function openEditor() {
    state.editing = true;
    tip.hidden = true;
    input.value = state.text.value;
    sizeIn.value = state.text.s;
    syncEditor();
    render();
    fitInput();
    input.focus();
  }
  function syncEditor() {
    dress(input, input.value);
    input.style.setProperty("--s", state.text.s);
    countEl.textContent = input.value.length;
    styleName.textContent = STYLES.filter(function (st) { return st[0] === state.text.k; })[0][1];
  }
  function closeEditor() {
    if (!state.editing) return;
    state.text.value = input.value.replace(/\s+$/, "").replace(/^\s+/, "");
    state.editing = false;
    render();
  }
  addText.addEventListener("click", openEditor);
  typeHint.addEventListener("click", openEditor);
  q("done").addEventListener("click", closeEditor);
  editor.addEventListener("click", function (ev) { if (ev.target === editor) closeEditor(); });
  input.addEventListener("input", function () { syncEditor(); fitInput(); });
  sizeIn.addEventListener("input", function () { state.text.s = parseFloat(sizeIn.value) || 1; syncEditor(); fitInput(); });
  styleBtn.addEventListener("click", function () {
    var i = STYLES.map(function (st) { return st[0]; }).indexOf(state.text.k);
    state.text.k = STYLES[(i + 1) % STYLES.length][0];
    syncEditor(); fitInput(); input.focus();
  });

  // ───── arrastar texto e versículo (dedo, mouse ou setas)
  function draggable(el, pos, onTap) {
    var start = null;
    el.addEventListener("pointerdown", function (ev) {
      if (state.editing) return;
      ev.stopPropagation();
      start = { x: ev.clientX, y: ev.clientY, px: pos().x, py: pos().y, moved: false };
      try { el.setPointerCapture(ev.pointerId); } catch (e) {}
    });
    el.addEventListener("pointermove", function (ev) {
      if (!start) return;
      var dx = ev.clientX - start.x, dy = ev.clientY - start.y;
      if (!start.moved && Math.hypot(dx, dy) < 6) return;
      start.moved = true;
      var p = pos(), x = start.px + dx / card.clientWidth, y = start.py + dy / card.clientHeight;
      var snap = Math.abs(x - .5) < .03;
      p.x = snap ? .5 : Math.min(Math.max(x, .12), .88);
      p.y = y;
      guide.hidden = !snap;
      el.classList.add("is-moving");
      settle(el, p);
    });
    ["pointerup", "pointercancel"].forEach(function (type) {
      el.addEventListener(type, function (ev) {
        if (!start) return;
        var tapped = !start.moved && type === "pointerup";
        start = null; guide.hidden = true; el.classList.remove("is-moving");
        if (tapped) onTap();
      });
    });
    el.addEventListener("keydown", function (ev) {
      var step = { ArrowLeft: [-.02, 0], ArrowRight: [.02, 0], ArrowUp: [0, -.02], ArrowDown: [0, .02] }[ev.key];
      if (step) {
        ev.preventDefault();
        var p = pos();
        p.x = Math.min(Math.max(p.x + step[0], .12), .88); p.y += step[1];
        settle(el, p);
      } else if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); onTap(); }
    });
  }
  draggable(textEl, function () { return state.text; }, openEditor);
  draggable(verseEl, function () { return state.versePos; }, openSheet);

  // ───── versículo: trocar, buscar, tirar
  var searchTimer = 0, searchSeq = 0;
  function listVerses(query) {
    var seq = ++searchSeq;
    fetch(make.getAttribute("data-verses") + "?q=" + encodeURIComponent(query), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { return r.json(); }).then(function (data) {
        if (seq !== searchSeq) return;
        vlist.textContent = "";
        var found = data.verses || [];
        if (!query && dailyVerse.id && !found.some(function (v) { return String(v.id) === String(dailyVerse.id); })) found.unshift(dailyVerse);
        if (!found.length) { var none = document.createElement("li"); none.className = "st-vnone"; none.textContent = "Nada encontrado. Tente a referência, como Salmos 23:1."; vlist.appendChild(none); return; }
        found.forEach(function (v) {
          var li = document.createElement("li"), b = document.createElement("button"), ref = document.createElement("strong"), txt = document.createElement("span");
          b.type = "button"; ref.textContent = v.reference; txt.textContent = v.text;
          b.appendChild(ref); b.appendChild(txt); li.appendChild(b); vlist.appendChild(li);
          b.addEventListener("click", function () { setVerse(v); closeSheet(); });
        });
      }).catch(function () { if (seq === searchSeq) { vlist.textContent = ""; say("Não foi possível buscar agora. Confira a conexão."); } });
  }
  function setVerse(v) {
    var t = state.text;
    if (!state.verse && t.value) state.avoid = true;
    state.verse = v; state.wantsPhoto = false;
  }
  function openSheet() {
    sheet.hidden = false; make.classList.add("has-sheet");
    vremove.hidden = !state.verse;
    vq.value = "";
    listVerses("");
    if (!touch) vq.focus();
  }
  function closeSheet() {
    if (sheet.hidden) return;
    sheet.hidden = true; make.classList.remove("has-sheet");
    render();
  }
  addVerse.addEventListener("click", openSheet);
  q("sheetclose").addEventListener("click", closeSheet);
  vremove.addEventListener("click", function () { state.verse = null; closeSheet(); });
  vq.addEventListener("input", function () {
    clearTimeout(searchTimer);
    var value = vq.value.trim();
    searchTimer = setTimeout(function () { listVerses(value.length >= 3 ? value : ""); }, 260);
  });
  vq.addEventListener("keydown", function (ev) { if (ev.key === "Enter") ev.preventDefault(); });

  // ───── modos, fundo, foto de fundo
  modes.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-st-mode]");
    if (!b) return;
    var to = b.getAttribute("data-st-mode");
    state.wantsPhoto = to === "foto";
    if (state.verse) state.lastVerse = state.verse;
    if (to === "versiculo") { state.verse = null; setVerse(state.lastVerse || dailyVerse); } else state.verse = null;
    if (to !== "foto") stopCam();
    render();
    if (to === "foto" && touch && canCam && !state.camFailed) startCam();
    if (to === "texto" && !state.text.value) openEditor();
  });
  bgBtn.addEventListener("click", function () {
    state.bg = backgrounds[(backgrounds.indexOf(state.bg) + 1) % backgrounds.length];
    render();
  });
  clearPhoto.addEventListener("click", function () {
    dropPhoto();
    state.wantsPhoto = !state.verse;
    render();
    if (picking() && touch && canCam && !state.camFailed) startCam();
  });

  // ───── publicar
  function publish() {
    if (state.busy) return;
    var kind = mode();
    if (kind === "texto" && !state.text.value) { say("Escreva a frase do story."); openEditor(); return; }
    state.busy = true;
    publishBtn.disabled = true; publishBtn.textContent = "Publicando…";
    (state.photo ? bake() : Promise.resolve(null)).then(function (blob) {
      var data = new FormData(), layout = {}, t = state.text;
      data.append("csrf_token", csrf);
      data.append("kind", kind);
      data.append(kind === "texto" ? "body" : "caption", t.value);
      data.append("bg", state.bg);
      data.append("audience", aud.value);
      if (state.verse) { data.append("verse", state.verse.id); layout.v = state.versePos; }
      if (t.value) layout.t = { x: t.x, y: t.y, s: t.s, k: t.k };
      if (blob) { data.append("foto", blob, "story.jpg"); layout.fit = 1; }
      data.append("layout", JSON.stringify(layout));
      return fetch(form.action, { method: "POST", body: data, credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); }).then(function (res) {
      if (res.ok && res.d.url) { closeLink.removeAttribute("data-confirm"); location.href = res.d.url; return; }
      throw new Error(res.d.message || "");
    }).catch(function (problem) {
      state.busy = false;
      publishBtn.disabled = false; publishBtn.textContent = "Publicar";
      say(problem && problem.message && problem.message !== "foto" && !/fetch|network|json/i.test(problem.message) ? problem.message : "Não foi possível publicar. Confira a conexão e tente de novo.");
    });
  }
  publishBtn.addEventListener("click", publish);
  form.addEventListener("submit", function (ev) { ev.preventDefault(); publish(); });

  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    if (!sheet.hidden) closeSheet();
    else if (state.editing) closeEditor();
  });

  // ───── liga o editor
  if (fallback) fallback.parentNode.removeChild(fallback);
  ui.hidden = false;
  make.classList.add("is-ready");
  render();
  if (picking() && touch && canCam) startCam();
  else if (mode() === "texto") openEditor();
})();
