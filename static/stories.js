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
    var soundBtn = view.querySelector("[data-st-sound]");
    var vtoast = view.querySelector("[data-st-vtoast]");
    var soundOn = false, vtoastTimer = 0;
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
    function videoOf(slide) { var v = slide && slide.querySelector("[data-st-video]"); return v && !v.getAttribute("data-failed") ? v : null; }
    // vídeo: a barra acompanha o tempo do próprio vídeo (se ele parar para carregar, a barra espera junto)
    function tick(now) {
      if (!last) last = now;
      var v = videoOf(slides[index]);
      if (v) {
        if (paused()) { if (!v.paused) v.pause(); }
        else if (v.paused && !v.ended && !v.getAttribute("data-trying")) {
          // o navegador pode recusar tocar sem avisar com erro (economia de dados, autoplay bloqueado): aí fica a capa
          // pelo tempo de uma foto, em vez de a barra parar para sempre
          v.setAttribute("data-trying", "1");
          var tryPlay = v.play();
          if (tryPlay && tryPlay.then) tryPlay.then(function () { v.removeAttribute("data-trying"); }, function () {
            v.removeAttribute("data-trying");
            if (!v.paused) return;
            v.setAttribute("data-failed", "1");
            if (v.closest(".st-slide") === slides[index]) { elapsed = 0; last = 0; duration = 6000; if (soundBtn) soundBtn.hidden = true; }
          });
          else v.removeAttribute("data-trying");
        }
        if (v.duration && isFinite(v.duration)) duration = Math.min(v.duration, 61) * 1000;
        elapsed = v.ended ? duration : v.currentTime * 1000;
      } else if (!paused()) elapsed += now - last;
      last = now;
      if (pauseBtn) pauseBtn.setAttribute("aria-label", paused() ? "Continuar" : "Pausar");
      paint();
      if (elapsed >= duration) { go(1); return; }
      raf = requestAnimationFrame(tick);
    }
    function show(i) {
      slides.forEach(function (other) {
        if (other.hidden) return;
        other.hidden = true;
        var ov = videoOf(other);
        if (ov) { ov.pause(); try { ov.currentTime = 0; } catch (e) {} }
      });
      index = i;
      var slide = slides[index];
      slide.hidden = false;
      var clipNow = videoOf(slide);
      if (soundBtn) soundBtn.hidden = !clipNow;
      if (clipNow) { clipNow.preload = "auto"; clipNow.muted = !soundOn; clipNow.play().catch(function () {}); }
      var clipNext = videoOf(slides[i + 1]);
      if (clipNext) clipNext.preload = "auto";
      var img = slide.querySelector("img[loading]");
      if (img) img.removeAttribute("loading");
      if (when) when.textContent = slide.getAttribute("data-when");
      var seen = slide.getAttribute("data-seen");
      if (seen) { slide.setAttribute("data-seen", ""); post(seen).catch(function () {}); }
      var nextSlide = slides[index + 1];                 // carrega a próxima foto antes de chegar nela
      if (nextSlide) { var n = nextSlide.querySelector("img[loading]"); if (n) n.removeAttribute("loading"); }
      if (status) status.textContent = slide.getAttribute("aria-label");
      try { history.replaceState(null, "", location.pathname + "?s=" + slide.getAttribute("data-id")); } catch (e) {}
      elapsed = 0; last = 0; duration = clipNow ? 15000 : durationOf(slide);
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
      // @menção no texto fica embaixo da área de toque: um toque em cima dela abre o perfil
      var under = document.elementsFromPoint ? document.elementsFromPoint(ev.clientX, ev.clientY) : [];
      for (var u = 0; u < under.length; u++) if (under[u].classList && under[u].classList.contains("st-mention")) { location.href = under[u].href; return; }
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
    slides.forEach(function (slide) {                     // vídeo que não abre neste aparelho: fica a capa, pelo tempo de uma foto
      var v = slide.querySelector("[data-st-video]");
      if (v) v.addEventListener("error", function () {
        v.setAttribute("data-failed", "1");
        if (slide === slides[index]) { elapsed = 0; duration = 6000; if (soundBtn) soundBtn.hidden = true; }
      });
    });
    if (soundBtn) soundBtn.addEventListener("click", function () {
      soundOn = !soundOn;
      soundBtn.setAttribute("aria-pressed", soundOn ? "true" : "false");
      soundBtn.setAttribute("aria-label", soundOn ? "Desligar o som" : "Ligar o som");
      var v = videoOf(slides[index]);
      if (v) v.muted = !soundOn;
    });
    function vsay(message) {
      if (status) status.textContent = message;
      if (!vtoast) return;
      clearTimeout(vtoastTimer);
      vtoast.textContent = message; vtoast.hidden = false;
      vtoastTimer = setTimeout(function () { vtoast.hidden = true; }, 4500);
    }
    // story denunciado sai da sequência de quem denunciou, sem recarregar
    function dropCurrent() {
      var gone = slides[index];
      var gv = videoOf(gone);
      if (gv) gv.pause();
      gone.parentNode.removeChild(gone);
      bars[index].parentNode.removeChild(bars[index]);
      slides.splice(index, 1); bars.splice(index, 1);
      if (index >= slides.length) { cancelAnimationFrame(raf); setTimeout(function () { location.href = nextUrl || closeUrl; }, 1400); return; }
      show(index);
    }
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
      if (form.hasAttribute("data-st-flag")) {
        ev.preventDefault();
        var flagBtn = form.querySelector("button");
        flagBtn.disabled = true;
        post(form.action, new FormData(form)).then(function (r) { if (!r.ok) throw r; return r.json(); }).then(function (data) {
          var box = form.closest("details");
          if (box) box.open = false;
          vsay(data.message);
          dropCurrent();
        }).catch(function () { flagBtn.disabled = false; form.submit(); });
      } else if (form.hasAttribute("data-st-amen")) {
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
  var qa = function (name) { return Array.prototype.slice.call(make.querySelectorAll("[data-st-" + name + "]")); };
  var form = q("form"), ui = q("ui"), fallback = q("fallback");
  var slide = q("slide"), card = q("card"), shot = q("shot"), backdrop = q("backdrop"), cam = q("cam"), clip = q("clip");
  var pick = q("pick"), pickTitle = q("picktitle"), camNote = q("camnote"), startCamBtn = q("startcam"), nativeCam = q("nativecam"), nativeVid = q("nativevid"), dropHint = q("drophint");
  var verseEl = q("verse"), textEl = q("text"), typeHint = q("typehint"), guide = q("guide"), tip = q("tip");
  var editor = q("editor"), input = q("input"), countEl = q("count");
  var styler = q("styler"), styleBtn = q("style"), styleName = q("stylename"), sizeIn = q("size"), alignBtn = q("align"), alignIcon = q("alignicon");
  var boldBtn = q("bold"), italicBtn = q("italic"), vswap = q("vswap"), people = q("people"), colorPick = q("colorpick");
  var bgSheet = q("bgsheet"), bgPick = q("bgpick");
  var tools = q("tools"), addText = q("addtext"), addVerse = q("addverse"), bgBtn = q("bgbtn"), addPhoto = q("addphoto"), clearPhoto = q("clearphoto");
  var shoot = q("shoot"), shutter = q("shutter"), flip = q("flip"), send = q("send"), aud = q("aud"), publishBtn = q("publish"), modes = q("modes");
  var sheet = q("sheet"), vq = q("vq"), vlist = q("vlist"), vremove = q("vremove"), toast = q("toast");
  var fileIn = q("file"), fileCam = q("filecam"), fileVid = q("filevid"), closeLink = q("close");

  var RATIO = 16 / 9;                                   // altura do cartão, com a largura valendo 1
  var TEXT_STYLES = [["limpo", "Limpo"], ["caixa", "Caixa"], ["papel", "Papel"]];
  var VERSE_STYLES = [["auto", "Auto"], ["papel", "Papel"], ["escuro", "Escuro"], ["limpo", "Sem fundo"]];
  var FONTS = qa("font").map(function (b) { return b.getAttribute("data-st-font"); });
  var ALIGN = { c: ["centro", "M4 6h16M7 10h10M4 14h16M7 18h10"], l: ["esquerda", "M4 6h16M4 10h10M4 14h16M4 18h10"], r: ["direita", "M4 6h16M10 10h10M4 14h16M10 18h10"] };
  var SIZE = { text: [.4, 3.5], verse: [.45, 2.2] };
  var backgrounds = (make.getAttribute("data-backgrounds") || "oliva").split(",");
  var VIDEO_MB = parseInt(make.getAttribute("data-video-mb"), 10) || 30, VIDEO_S = parseInt(make.getAttribute("data-video-s"), 10) || 60;
  var touch = window.matchMedia("(pointer: coarse)").matches;
  var canCam = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  var dailyVerse = { id: verseEl.getAttribute("data-id"), text: q("versetext").textContent, reference: q("verseref").textContent };

  function look0() { return { s: 1, r: 0, c: "", f: "moderna", b: 0, i: 0, a: "c" }; }
  function extend(a, b) { for (var k in b) a[k] = b[k]; return a; }
  var state = {
    wantsPhoto: make.getAttribute("data-kind") === "foto",
    photo: null,                                        // { w, h, z, tx, ty, cover, url }
    video: null,                                        // { file, url, w, h, dur, fit }
    verse: make.getAttribute("data-kind") === "versiculo" ? dailyVerse : null,
    versePos: extend(look0(), { x: .5, y: .5, k: "auto", f: "classica" }),
    text: extend(look0(), { value: "", x: .5, y: .5, k: "limpo" }),
    bg: make.getAttribute("data-bg") || backgrounds[0], bgChosen: false, bgOpen: false,
    sel: null,                                          // "text" (escrevendo) ou "verse" (versículo escolhido para estilo)
    editing: false, camOn: false, camFailed: false, facing: "environment", mirrored: false, busy: false
  };
  var stream = null, camCount = 0, toastTimer = 0, tipTimer = 0;

  function media() { return state.photo || state.video; }
  function mode() { return state.verse ? "versiculo" : (media() || state.wantsPhoto) ? "foto" : "texto"; }
  function picking() { return mode() === "foto" && !media(); }
  function dirty() { return !!(media() || state.text.value); }
  function solid(c) { return /^#[0-9a-f]{6}$/i.test(c || ""); }
  function inkFor(hex) {
    var r = parseInt(hex.substr(1, 2), 16) / 255, g = parseInt(hex.substr(3, 2), 16) / 255, b = parseInt(hex.substr(5, 2), 16) / 255;
    return .2126 * r + .7152 * g + .0722 * b > .55 ? "#241808" : "#f8f1de";
  }
  function target() { return state.sel === "verse" ? state.versePos : state.text; }

  function say(message) {
    clearTimeout(toastTimer);
    toast.textContent = message; toast.hidden = false;
    toastTimer = setTimeout(function () { toast.hidden = true; }, 5000);
  }
  function hint(message, ms) {
    clearTimeout(tipTimer);
    tip.textContent = message; tip.hidden = false;
    tipTimer = setTimeout(function () { tip.hidden = true; }, ms || 2600);
  }

  // ───── desenho do estado
  function render() {
    var m = mode(), isPick = picking(), hasMedia = !!media();
    var useBg = !hasMedia && (m === "texto" || (m === "versiculo" && state.bgChosen));
    slide.className = "st-slide st-k-" + m + (useBg ? (solid(state.bg) ? " st-bg-solid" : " st-bg-" + state.bg) : "");
    slide.style.setProperty("--bg", solid(state.bg) ? state.bg : "");
    slide.style.setProperty("--ink", solid(state.bg) ? inkFor(state.bg) : "");
    card.classList.toggle("has-photo", hasMedia);
    card.classList.toggle("is-editing", state.editing);
    make.classList.toggle("is-picking", isPick);
    make.classList.toggle("is-cam", state.camOn && isPick);
    make.classList.toggle("is-styling", !!state.sel);

    shot.hidden = !state.photo;
    backdrop.hidden = !state.photo;
    clip.hidden = !state.video;
    if (state.video) { clip.classList.toggle("st-vf-contain", state.video.fit === "contain"); clip.classList.toggle("st-vf-cover", state.video.fit !== "contain"); }
    cam.hidden = !(state.camOn && isPick);
    cam.classList.toggle("is-mirrored", state.mirrored);
    pick.hidden = !isPick || state.camOn;
    camNote.hidden = !state.camFailed;
    pickTitle.textContent = state.camFailed ? "A câmera não abriu" : touch && canCam ? "Abrindo a câmera…" : "Comece por uma foto ou um vídeo";
    startCamBtn.hidden = touch || !canCam || state.camFailed;
    nativeCam.hidden = !(touch && (state.camFailed || !canCam));
    nativeVid.hidden = !touch;
    dropHint.hidden = touch;

    verseEl.hidden = !state.verse;
    if (state.verse) {
      q("versetext").textContent = state.verse.text;
      q("verseref").textContent = state.verse.reference;
      verseEl.classList.toggle("is-long", state.verse.text.length > 170);
      verseEl.classList.toggle("is-xlong", state.verse.text.length > 300);
      verseEl.classList.toggle("has-quotes", state.verse.text.indexOf("“") >= 0);
      verseEl.classList.toggle("is-selected", state.sel === "verse");
      look(verseEl, state.versePos, false);
      place(verseEl, state.versePos);
    }
    var t = state.text;
    textEl.hidden = !t.value || state.editing;
    textEl.textContent = t.value;
    dress(textEl, t.value);
    look(textEl, t, true);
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
    renderStyler();

    bgSheet.hidden = !state.bgOpen;
    var busyLayer = !!state.sel || state.bgOpen;
    tools.hidden = isPick || busyLayer;
    bgBtn.hidden = hasMedia || m === "foto";
    var dot = q("dot");
    var shown = m === "versiculo" && !state.bgChosen ? "pergaminho" : state.bg;
    dot.className = "st-dot" + (solid(shown) ? "" : " st-bg-" + shown);
    dot.style.background = solid(shown) ? shown : "";
    qa("bg").forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-st-bg") === shown ? "true" : "false"); });
    addPhoto.hidden = hasMedia;
    clearPhoto.hidden = !hasMedia;

    shoot.hidden = !(isPick && state.camOn);
    flip.hidden = camCount < 2;
    send.hidden = isPick || busyLayer;
    modes.hidden = hasMedia || busyLayer;
    Array.prototype.forEach.call(modes.querySelectorAll("button"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-st-mode") === m ? "true" : "false");
    });
    if (dirty()) closeLink.setAttribute("data-confirm", "Sair sem publicar? O story que você montou será descartado.");
    else closeLink.removeAttribute("data-confirm");
  }
  function renderStyler() {
    styler.hidden = !state.sel;
    if (!state.sel) return;
    var o = target(), isVerse = state.sel === "verse", list = isVerse ? VERSE_STYLES : TEXT_STYLES;
    vswap.hidden = !isVerse;
    styleBtn.setAttribute("aria-label", isVerse ? "Fundo do versículo" : "Fundo do texto");
    styleName.textContent = (list.filter(function (st) { return st[0] === o.k; })[0] || list[0])[1];
    alignBtn.setAttribute("aria-label", "Alinhamento: " + ALIGN[o.a][0]);
    alignIcon.setAttribute("d", ALIGN[o.a][1]);
    boldBtn.setAttribute("aria-pressed", o.b ? "true" : "false");
    italicBtn.setAttribute("aria-pressed", o.i ? "true" : "false");
    sizeIn.min = SIZE[state.sel][0]; sizeIn.max = SIZE[state.sel][1];
    sizeIn.value = o.s;
    qa("font").forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-st-font") === o.f ? "true" : "false"); });
    qa("color").forEach(function (b) { b.setAttribute("aria-pressed", (b.getAttribute("data-st-color") || "") === (o.c || "") ? "true" : "false"); });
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
    el.style.setProperty("--r", (pos.r || 0) + "deg");
  }
  function dress(el, value) {
    TEXT_STYLES.forEach(function (st) { el.classList.toggle("st-ot-" + st[0], st[0] === state.text.k); });
    el.classList.toggle("is-long", value.length > 90);
    el.classList.toggle("is-xlong", value.length > 160);
  }
  // fonte, cor, negrito, itálico, alinhamento (e, no versículo, o fundo do cartão): as mesmas classes do visualizador
  function look(el, o, isText) {
    var plain = isText ? "moderna" : "classica";        // a fonte de sempre não leva classe
    FONTS.forEach(function (f) { el.classList.toggle("st-f-" + f, o.f === f && f !== plain); });
    el.classList.toggle("st-b", !!o.b);
    el.classList.toggle("st-i", !!o.i);
    el.classList.toggle("st-a-l", o.a === "l");
    el.classList.toggle("st-a-r", o.a === "r");
    el.classList.toggle("has-color", !!o.c);
    el.style.setProperty("--c", o.c || "");
    if (!isText) VERSE_STYLES.forEach(function (st) { el.classList.toggle("st-vk-" + st[0], st[0] === o.k && st[0] !== "auto"); });
  }

  // ───── foto: abrir, enquadrar e gerar o 9:16 final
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
  function setFile(file, fromCam) {
    if (!file) return;
    if (/^video\//.test(file.type || "") || /\.(mp4|mov|m4v|webm)$/i.test(file.name || "")) setVideo(file);
    else setPhoto(file, fromCam);
  }
  function setPhoto(blob, fill) {
    if (!blob || (blob.type && blob.type.indexOf("image/") !== 0)) { say("Esse arquivo não é uma foto nem um vídeo."); return; }
    var url = URL.createObjectURL(blob), probe = new Image();
    probe.onload = function () {
      var w = probe.naturalWidth, h = probe.naturalHeight;
      if (!w || !h) { probe.onerror(); return; }
      dropMedia();
      var p = { w: w, h: h, z: 1, tx: 0, ty: 0, url: url };
      p.cover = coverZoom(p);
      if (fill || w / h <= .8) p.z = p.cover;             // foto em pé enche a tela; foto deitada entra inteira
      state.photo = p;
      shot.src = url;
      var c = backdrop.getContext("2d"), k = Math.max(backdrop.width / w, backdrop.height / h);
      c.drawImage(probe, (backdrop.width - w * k) / 2, (backdrop.height - h * k) / 2, w * k, h * k);
      stopCam();
      render(); paintPhoto();
      hint(touch ? "Arraste e use dois dedos para enquadrar" : "Arraste e use a roda do mouse para enquadrar");
    };
    probe.onerror = function () { URL.revokeObjectURL(url); say("Não foi possível abrir essa foto. Tente outra."); };
    probe.src = url;
  }
  function setVideo(file) {
    if (file.size > VIDEO_MB * 1024 * 1024) { say("Esse vídeo passa de " + VIDEO_MB + " MB. Escolha um mais curto ou grave de novo."); return; }
    var url = URL.createObjectURL(file), probe = document.createElement("video");
    probe.preload = "metadata"; probe.muted = true; probe.playsInline = true;
    probe.onloadedmetadata = function () {
      var dur = isFinite(probe.duration) ? probe.duration : 0, w = probe.videoWidth, h = probe.videoHeight;
      if (!w || !h) { probe.onerror(); return; }
      if (dur > VIDEO_S + .5) {
        URL.revokeObjectURL(url);
        say("Esse vídeo tem " + Math.round(dur) + " segundos. No story cabem " + VIDEO_S + ". Corte no aparelho e escolha de novo.");
        return;
      }
      dropMedia();
      state.video = { file: file, url: url, w: w, h: h, dur: dur, fit: h / w >= 1.4 ? "cover" : "contain" };
      clip.src = url;
      clip.play().catch(function () {});
      stopCam();
      render();
      hint("Toque duas vezes para ver o vídeo inteiro ou cheio", 3200);
    };
    probe.onerror = function () { URL.revokeObjectURL(url); say("Não foi possível abrir esse vídeo aqui. Tente um MP4."); };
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
  // capa do vídeo: o quadro que está na tela, no mesmo enquadramento (cheio ou inteiro)
  function poster() {
    return new Promise(function (resolve) {
      var v = state.video, W = 720, H = 1280, out = document.createElement("canvas");
      out.width = W; out.height = H;
      var c = out.getContext("2d");
      c.fillStyle = "#0b0f0d"; c.fillRect(0, 0, W, H);
      var k = (v.fit === "contain" ? Math.min : Math.max)(W / v.w, H / v.h);
      try { c.drawImage(clip, (W - v.w * k) / 2, (H - v.h * k) / 2, v.w * k, v.h * k); } catch (e) { resolve(null); return; }
      out.toBlob(function (blob) { resolve(blob); }, "image/jpeg", .85);
    });
  }
  function dropMedia() {
    if (state.photo) URL.revokeObjectURL(state.photo.url);
    if (state.video) { clip.pause(); clip.removeAttribute("src"); clip.load(); URL.revokeObjectURL(state.video.url); }
    state.photo = null; state.video = null;
    shot.removeAttribute("src");
    fileIn.value = ""; fileCam.value = ""; fileVid.value = "";
  }

  // ───── gestos no cartão: um dedo arrasta, dois dedos fazem pinça (e giram). Vale para a foto e para o texto e o
  // versículo. O segundo dedo pode cair fora do texto: ele entra no gesto que o primeiro começou.
  var touches = {}, gest = null;
  function count() { return Object.keys(touches).length; }
  function pair() {
    var k = Object.keys(touches), a = touches[k[0]], b = touches[k[1]];
    return { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, a: Math.atan2(b.y - a.y, b.x - a.x), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  }
  function rebase() {
    var k = Object.keys(touches), one = touches[k[0]];
    gest.two = count() >= 2 ? pair() : null;
    gest.at = { x: one.x, y: one.y };
    if (gest.kind === "photo") { var p = state.photo; gest.base = { z: p.z, tx: p.tx, ty: p.ty }; }
    else { var o = gest.pos; gest.base = { x: o.x, y: o.y, s: o.s, r: o.r || 0 }; }
  }
  function elementOf(node) {
    var el = node.closest && node.closest(".st-drag");
    if (el === textEl) return { el: textEl, pos: state.text, name: "text" };
    if (el === verseEl) return { el: verseEl, pos: state.versePos, name: "verse" };
    return null;
  }
  card.addEventListener("pointerdown", function (ev) {
    if (state.editing || ev.target.closest(".st-editor, .st-pick, button, input, textarea, a")) return;
    if (!gest) {
      var hit = elementOf(ev.target);
      if (hit) gest = { kind: "el", el: hit.el, pos: hit.pos, name: hit.name, moved: false, multi: false };
      else if (state.photo) gest = { kind: "photo" };
      else { if (state.sel === "verse") { state.sel = null; render(); } return; }
    } else if (count() >= 2) return;
    touches[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
    try { card.setPointerCapture(ev.pointerId); } catch (e) {}
    if (count() >= 2) gest.multi = true;
    rebase();
    tip.hidden = true;
    ev.preventDefault();
  });
  card.addEventListener("pointermove", function (ev) {
    if (!gest || !touches[ev.pointerId]) return;
    touches[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
    var W = card.clientWidth, H = card.clientHeight, b = gest.base, now = gest.two && count() >= 2 ? pair() : null;
    if (gest.kind === "photo") {
      var p = state.photo;
      if (!p) return;
      if (now) { p.z = b.z * now.d / gest.two.d; p.tx = b.tx + (now.x - gest.two.x) / W; p.ty = b.ty + (now.y - gest.two.y) / W; }
      else if (!gest.two) { p.tx = b.tx + (ev.clientX - gest.at.x) / W; p.ty = b.ty + (ev.clientY - gest.at.y) / W; }
      paintPhoto();
      return;
    }
    var o = gest.pos, lim = SIZE[gest.name], dx, dy;
    if (now) {
      gest.moved = true;
      o.s = Math.min(Math.max(b.s * now.d / gest.two.d, lim[0]), lim[1]);
      var turn = b.r + (now.a - gest.two.a) * 180 / Math.PI;
      turn = ((turn + 540) % 360) - 180;
      o.r = Math.abs(turn) < 4 ? 0 : Math.round(turn * 10) / 10;       // perto de reto, fica reto
      dx = now.x - gest.two.x; dy = now.y - gest.two.y;
    } else if (!gest.two) {
      dx = ev.clientX - gest.at.x; dy = ev.clientY - gest.at.y;
      if (!gest.moved && Math.hypot(dx, dy) < 6) return;
      gest.moved = true;
    } else return;
    var x = b.x + dx / W, snap = Math.abs(x - .5) < .03;
    o.x = snap ? .5 : Math.min(Math.max(x, .12), .88);
    o.y = b.y + dy / H;
    guide.hidden = !snap;
    gest.el.classList.add("is-moving");
    settle(gest.el, o);
    if (state.sel === gest.name) renderStyler();
  });
  ["pointerup", "pointercancel"].forEach(function (type) {
    card.addEventListener(type, function (ev) {
      if (!gest || !touches[ev.pointerId]) return;
      delete touches[ev.pointerId];
      if (count()) { rebase(); return; }
      var done = gest;
      gest = null; guide.hidden = true;
      if (done.kind !== "el") return;
      done.el.classList.remove("is-moving");
      if (!done.moved && !done.multi && type === "pointerup") tapElement(done.name);
    });
  });
  function tapElement(name) {
    if (name === "text") openEditor();
    else { state.sel = state.sel === "verse" ? null : "verse"; state.bgOpen = false; render(); }
  }
  // computador: roda do mouse sobre o texto ou o versículo muda o tamanho (com Shift, gira); sobre a foto, aproxima
  card.addEventListener("wheel", function (ev) {
    if (state.editing) return;
    var hit = elementOf(ev.target);
    if (hit) {
      ev.preventDefault();
      var o = hit.pos, lim = SIZE[hit.name];
      if (ev.shiftKey) o.r = (((o.r || 0) + (ev.deltaY < 0 ? -3 : 3)) + 540) % 360 - 180;
      else o.s = Math.min(Math.max(o.s * (ev.deltaY < 0 ? 1.06 : 1 / 1.06), lim[0]), lim[1]);
      settle(hit.el, o);
      if (state.sel === hit.name) renderStyler();
      return;
    }
    if (!state.photo) return;
    ev.preventDefault();
    state.photo.z *= ev.deltaY < 0 ? 1.08 : 1 / 1.08;
    paintPhoto();
  }, { passive: false });
  card.addEventListener("dblclick", function (ev) {       // dois toques: alterna entre encher a tela e mostrar inteiro
    if (state.editing || ev.target.closest(".st-drag, button")) return;
    if (state.video) { state.video.fit = state.video.fit === "cover" ? "contain" : "cover"; render(); return; }
    if (!state.photo) return;
    var p = state.photo;
    p.z = Math.abs(p.z - p.cover) < .01 ? 1 : p.cover; p.tx = p.ty = 0;
    paintPhoto();
  });
  // teclado: setas movem, + e − mudam o tamanho, [ e ] giram, Enter abre o estilo
  [[textEl, "text"], [verseEl, "verse"]].forEach(function (pair) {
    var el = pair[0], name = pair[1];
    el.addEventListener("keydown", function (ev) {
      var o = name === "text" ? state.text : state.versePos, lim = SIZE[name];
      var step = { ArrowLeft: [-.02, 0], ArrowRight: [.02, 0], ArrowUp: [0, -.02], ArrowDown: [0, .02] }[ev.key];
      if (step) { o.x = Math.min(Math.max(o.x + step[0], .12), .88); o.y += step[1]; }
      else if (ev.key === "+" || ev.key === "=") o.s = Math.min(o.s * 1.08, lim[1]);
      else if (ev.key === "-") o.s = Math.max(o.s / 1.08, lim[0]);
      else if (ev.key === "[" || ev.key === "]") o.r = (((o.r || 0) + (ev.key === "[" ? -5 : 5)) + 540) % 360 - 180;
      else if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); tapElement(name); return; }
      else return;
      ev.preventDefault();
      settle(el, o);
      if (state.sel === name) renderStyler();
    });
  });
  window.addEventListener("resize", function () { paintPhoto(); render(); });

  make.addEventListener("click", function (ev) {           // galeria e câmera do aparelho: botões de verdade, alcançáveis pelo teclado
    var opener = ev.target.closest("[data-st-open]");
    if (!opener) return;
    var which = opener.getAttribute("data-st-open");
    (which === "cam" ? fileCam : which === "vid" ? fileVid : fileIn).click();
  });
  [fileIn, fileCam, fileVid].forEach(function (el) {
    el.addEventListener("change", function () {
      var f = el.files && el.files[0];
      if (f) setFile(f, el === fileCam);
    });
  });
  make.addEventListener("dragover", function (ev) { ev.preventDefault(); make.classList.add("is-drop"); });
  make.addEventListener("dragleave", function () { make.classList.remove("is-drop"); });
  make.addEventListener("drop", function (ev) {
    ev.preventDefault(); make.classList.remove("is-drop");
    var f = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
    if (f) setFile(f);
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
    state.editing = true; state.sel = "text"; state.bgOpen = false;
    tip.hidden = true;
    input.value = state.text.value;
    syncEditor();
    render();
    fitInput();
    input.focus();
  }
  function syncEditor() {
    dress(input, input.value);
    look(input, state.text, true);
    input.style.setProperty("--s", state.text.s);
    countEl.textContent = input.value.length;
  }
  function closeEditor() {
    if (!state.editing) return;
    var fresh = !state.text.value;
    state.text.value = input.value.replace(/\s+$/, "").replace(/^\s+/, "");
    if (fresh && state.text.value && state.verse) state.avoid = true;   // texto novo não cai em cima do versículo
    state.editing = false; state.sel = null;
    people.hidden = true;
    render();
  }
  function closeStyler() { if (state.editing) closeEditor(); else { state.sel = null; render(); } }
  addText.addEventListener("click", openEditor);
  typeHint.addEventListener("click", openEditor);
  q("done").addEventListener("click", closeStyler);
  editor.addEventListener("click", function (ev) { if (ev.target === editor) closeEditor(); });
  input.addEventListener("input", function () { syncEditor(); fitInput(); mentionLookup(); });
  input.addEventListener("click", mentionLookup);

  // estilo do elemento escolhido
  function restyle() {
    if (state.editing) { syncEditor(); fitInput(); }
    render();
    if (state.editing) input.focus({ preventScroll: true });
  }
  sizeIn.addEventListener("input", function () { target().s = parseFloat(sizeIn.value) || 1; restyle(); });
  styleBtn.addEventListener("click", function () {
    var o = target(), list = state.sel === "verse" ? VERSE_STYLES : TEXT_STYLES, keys = list.map(function (st) { return st[0]; });
    o.k = keys[(keys.indexOf(o.k) + 1) % keys.length];
    restyle();
  });
  alignBtn.addEventListener("click", function () { var o = target(); o.a = { c: "l", l: "r", r: "c" }[o.a]; restyle(); });
  boldBtn.addEventListener("click", function () { var o = target(); o.b = o.b ? 0 : 1; restyle(); });
  italicBtn.addEventListener("click", function () { var o = target(); o.i = o.i ? 0 : 1; restyle(); });
  vswap.addEventListener("click", function () { state.sel = null; openSheet(); });
  qa("font").forEach(function (b) { b.addEventListener("click", function () { target().f = b.getAttribute("data-st-font"); restyle(); }); });
  qa("color").forEach(function (b) { b.addEventListener("click", function () { target().c = b.getAttribute("data-st-color") || ""; restyle(); }); });
  colorPick.addEventListener("input", function () { target().c = colorPick.value.toLowerCase(); restyle(); });
  // os botões do estilo não tiram o foco do texto (o teclado do celular não fecha a cada toque)
  styler.addEventListener("pointerdown", function (ev) { if (state.editing && ev.target.closest("button")) ev.preventDefault(); });

  // ───── menções: @ abre a lista de amigos e de quem você segue
  var mentionTimer = 0, mentionSeq = 0;
  function mentionAt() {
    var upto = input.value.slice(0, input.selectionStart || 0), m = /(^|\s)@([a-z0-9_]{0,24})$/i.exec(upto);
    return m ? { term: m[2], from: upto.length - m[2].length - 1 } : null;
  }
  function mentionLookup() {
    clearTimeout(mentionTimer);
    var at = mentionAt();
    if (!at) { people.hidden = true; return; }
    mentionTimer = setTimeout(function () {
      var seq = ++mentionSeq;
      fetch(make.getAttribute("data-suggest") + "?q=" + encodeURIComponent("@" + at.term), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
        .then(function (r) { return r.json(); }).then(function (data) {
          if (seq !== mentionSeq || !state.editing) return;
          people.textContent = "";
          (data.items || []).forEach(function (p) {
            var li = document.createElement("li"), b = document.createElement("button"), name = document.createElement("strong"), handle = document.createElement("span");
            b.type = "button"; name.textContent = p.name; handle.textContent = "@" + p.value;
            b.appendChild(name); b.appendChild(handle); li.appendChild(b); people.appendChild(li);
            b.addEventListener("pointerdown", function (e) { e.preventDefault(); });
            b.addEventListener("click", function () { putMention(p.value); });
          });
          people.hidden = !people.children.length;
        }).catch(function () { people.hidden = true; });
    }, 180);
  }
  function putMention(handle) {
    var at = mentionAt();
    if (!at) return;
    var caret = input.selectionStart, before = input.value.slice(0, at.from), after = input.value.slice(caret);
    var insert = "@" + handle + " ";
    input.value = (before + insert + after).slice(0, parseInt(make.getAttribute("data-max"), 10) || 220);
    var pos = Math.min(before.length + insert.length, input.value.length);
    input.setSelectionRange(pos, pos);
    people.hidden = true;
    syncEditor(); fitInput(); input.focus();
  }

  // teclado do celular: a barra de fontes e cores sobe junto com ele
  if (window.visualViewport) {
    var keyboard = function () {
      var vv = window.visualViewport, kb = Math.max(0, window.innerHeight - vv.height - vv.offsetTop);
      // no app instalado a barra de navegação do Android já separa as duas alturas, sem teclado nenhum
      make.style.setProperty("--kb", (kb > 120 ? kb : 0) + "px");
    };
    window.visualViewport.addEventListener("resize", keyboard);
    window.visualViewport.addEventListener("scroll", keyboard);
  }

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
    state.bgOpen = false;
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
  vremove.addEventListener("click", function () { state.verse = null; state.sel = null; closeSheet(); });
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
    state.sel = null; state.bgOpen = false;
    if (state.verse) state.lastVerse = state.verse;
    if (to === "versiculo") { state.verse = null; setVerse(state.lastVerse || dailyVerse); } else state.verse = null;
    if (to !== "foto") stopCam();
    render();
    if (to === "foto" && touch && canCam && !state.camFailed) startCam();
    if (to === "texto" && !state.text.value) openEditor();
  });
  bgBtn.addEventListener("click", function () { state.bgOpen = !state.bgOpen; state.sel = null; render(); });
  function setBg(value) {
    state.bg = value;
    if (mode() === "versiculo") state.bgChosen = value !== "pergaminho";
    render();
  }
  qa("bg").forEach(function (b) { b.addEventListener("click", function () { setBg(b.getAttribute("data-st-bg")); }); });
  bgPick.addEventListener("input", function () { setBg(bgPick.value.toLowerCase()); });
  q("bgdone").addEventListener("click", function () { state.bgOpen = false; render(); });
  clearPhoto.addEventListener("click", function () {
    dropMedia();
    state.wantsPhoto = !state.verse;
    render();
    if (picking() && touch && canCam && !state.camFailed) startCam();
  });

  // ───── publicar (com o andamento do envio, que num vídeo pode levar um tempo)
  function fail(message) {
    state.busy = false;
    publishBtn.disabled = false; publishBtn.textContent = "Publicar";
    say(message || "Não foi possível publicar. Confira a conexão e tente de novo.");
  }
  function publish() {
    if (state.busy) return;
    var kind = mode();
    if (kind === "texto" && !state.text.value) { say("Escreva a frase do story."); openEditor(); return; }
    state.busy = true;
    publishBtn.disabled = true; publishBtn.textContent = "Publicando…";
    var ready = state.photo ? bake() : state.video ? poster() : Promise.resolve(null);
    ready.then(function (blob) {
      var data = new FormData(), layout = {}, t = state.text, v = state.versePos;
      var keep = function (o) { var out = { x: o.x, y: o.y, s: o.s, r: o.r || 0, c: o.c, f: o.f, a: o.a, k: o.k }; if (o.b) out.b = 1; if (o.i) out.i = 1; return out; };
      data.append("csrf_token", csrf);
      data.append("kind", kind);
      data.append(kind === "texto" ? "body" : "caption", t.value);
      data.append("bg", state.bg);
      data.append("audience", aud.value);
      if (state.verse) { data.append("verse", state.verse.id); layout.v = keep(v); if (!media() && state.bgChosen) layout.cb = 1; }
      if (t.value) layout.t = keep(t);
      if (state.video) {
        data.append("video", state.video.file, state.video.file.name || "story.mp4");
        if (blob) data.append("poster", blob, "capa.jpg");
        layout.vf = state.video.fit;
      } else if (blob) { data.append("foto", blob, "story.jpg"); layout.fit = 1; }
      data.append("layout", JSON.stringify(layout));
      var xhr = new XMLHttpRequest();
      xhr.open("POST", form.action);
      xhr.setRequestHeader("X-Requested-With", "fetch");
      xhr.upload.onprogress = function (e) {
        if (e.lengthComputable && state.video) publishBtn.textContent = "Enviando " + Math.min(99, Math.round(e.loaded / e.total * 100)) + "%";
      };
      xhr.onload = function () {
        var d = {};
        try { d = JSON.parse(xhr.responseText); } catch (e) {}
        if (xhr.status === 200 && d.url) { closeLink.removeAttribute("data-confirm"); location.href = d.url; return; }
        fail(xhr.status === 413 ? "O arquivo ficou grande demais para enviar. Tente um vídeo mais curto." : d.message);
      };
      xhr.onerror = function () { fail(); };
      xhr.send(data);
    }).catch(function () { fail(); });
  }
  publishBtn.addEventListener("click", publish);
  form.addEventListener("submit", function (ev) { ev.preventDefault(); publish(); });

  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    if (!sheet.hidden) closeSheet();
    else if (state.sel) closeStyler();
    else if (state.bgOpen) { state.bgOpen = false; render(); }
  });

  // ───── liga o editor
  if (fallback) fallback.parentNode.removeChild(fallback);
  ui.hidden = false;
  make.classList.add("is-ready");
  render();
  if (picking() && touch && canCam) startCam();
  else if (mode() === "texto") openEditor();
})();
