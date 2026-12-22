// Assinatura de termos: máscara do CPF, campo do código que aceita colar, contagem para pedir outro código e foco no aviso.
// Tudo funciona sem este arquivo; ele só ajuda.
(function () {
  "use strict";
  var form = document.querySelector("[data-fund-sign]");
  if (!form) return;

  var cpf = form.querySelector("[data-cpf]");
  if (cpf) {
    cpf.addEventListener("input", function () {
      var d = cpf.value.replace(/\D/g, "").slice(0, 11), out = d;
      if (d.length > 9) out = d.slice(0, 3) + "." + d.slice(3, 6) + "." + d.slice(6, 9) + "-" + d.slice(9);
      else if (d.length > 6) out = d.slice(0, 3) + "." + d.slice(3, 6) + "." + d.slice(6);
      else if (d.length > 3) out = d.slice(0, 3) + "." + d.slice(3);
      if (out !== cpf.value) cpf.value = out;
    });
  }

  var code = form.querySelector("[data-code]");
  if (code) {
    code.addEventListener("input", function () {
      var d = code.value.replace(/\D/g, "").slice(0, 6);
      if (d !== code.value) code.value = d;
    });
  }

  form.querySelectorAll("[data-wait]").forEach(function (btn) {
    var left = parseInt(btn.getAttribute("data-wait"), 10) || 0;
    if (left <= 0) return;
    var label = btn.textContent;
    btn.disabled = true;
    var tick = function () {
      if (left <= 0) { btn.disabled = false; btn.textContent = label; clearInterval(timer); return; }
      btn.textContent = label + " em " + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
      left -= 1;
    };
    var timer = setInterval(tick, 1000);
    tick();
  });

  var alert = document.querySelector("[data-fs-alert]");
  if (alert) {
    alert.focus({ preventScroll: true });
    alert.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }
})();
