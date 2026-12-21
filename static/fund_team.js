/* Campanha da igreja: contador de letras do resumo e da história. Sem JavaScript, o limite continua escrito no texto de ajuda. */
(function () {
  "use strict";
  document.querySelectorAll("[data-count]").forEach(function (field) {
    var most = Number(field.getAttribute("data-count"));
    var least = Number(field.getAttribute("data-count-min") || 0);
    var note = document.createElement("small");
    note.className = "ft-count";
    note.setAttribute("aria-hidden", "true");
    field.insertAdjacentElement("afterend", note);
    function show() {
      var n = field.value.trim().length;
      note.textContent = n < least ? n + " de " + least + " letras" : n > most * 0.8 ? n + " de " + most + " letras" : "";
    }
    field.addEventListener("input", show);
    show();
  });
})();
