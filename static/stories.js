/* Stories: visualizador (barras, toque, teclado, pausa, Amém e resposta sem recarregar) e prévia do formulário. */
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

  // ───────── formulário: prévia ao vivo
  var form = document.querySelector("[data-st-form]");
  if (form) {
    var preview = form.querySelector("[data-st-preview]");
    var file = form.querySelector("[data-st-file]");
    var img = form.querySelector("[data-st-img]");
    var noimg = form.querySelector("[data-st-noimg]");
    var body = form.querySelector("[data-st-body]");
    var count = form.querySelector("[data-st-count]");
    var text = form.querySelector("[data-st-text]");
    var textCard = form.querySelector("[data-st-textcard]");
    var capIn = form.querySelector("[data-st-capin]");
    var caps = form.querySelectorAll("[data-st-cap]");
    var placeholder = text ? text.textContent : "";
    var url = "";

    if (file) file.addEventListener("change", function () {
      if (url) URL.revokeObjectURL(url);
      var f = file.files && file.files[0];
      if (!f) { img.hidden = true; noimg.hidden = false; return; }
      url = URL.createObjectURL(f);
      img.src = url; img.hidden = false; noimg.hidden = true;
      var foto = form.querySelector("#st-k-foto");
      if (foto && !foto.checked) { foto.checked = true; }
    });
    if (body) body.addEventListener("input", function () {
      text.textContent = body.value || placeholder;
      text.classList.toggle("is-long", body.value.length > 120);
      count.textContent = body.value.length;
    });
    if (capIn) capIn.addEventListener("input", function () {
      Array.prototype.forEach.call(caps, function (c) { c.textContent = capIn.value; c.hidden = !capIn.value; });
    });
    form.addEventListener("change", function (ev) {
      if (ev.target.name === "bg" && textCard) textCard.className = textCard.className.replace(/st-bg-\w+/, "st-bg-" + ev.target.value);
    });
    form.addEventListener("submit", function () {
      var btn = form.querySelector(".st-submit");
      btn.disabled = true; btn.textContent = "Publicando…";
    });
  }
})();
