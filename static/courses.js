/* Cursos: guarda no aparelho o que a pessoa está escrevendo (anotação da aula, texto da aula no editor), para não perder
   se a página fechar. Restaura só quando o que veio do servidor ainda é o mesmo de quando o rascunho foi guardado. */
(function () {
  "use strict";
  var store;
  try { store = window.localStorage; store.getItem("x"); } catch (e) { return; }

  document.querySelectorAll("textarea[data-draft-key]").forEach(function (area) {
    var key = area.getAttribute("data-draft-key");
    var base = area.value;
    var saved = null;
    try { saved = JSON.parse(store.getItem(key) || "null"); } catch (e) { saved = null; }
    if (saved && saved.base === base && typeof saved.text === "string" && saved.text !== base) {
      area.value = saved.text;
      var note = area.parentNode.querySelector(".cr-draftnote");
      if (note) { note.hidden = false; }
    } else if (saved) {
      store.removeItem(key);
    }
    var timer = 0;
    area.addEventListener("input", function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        try {
          if (area.value === base) { store.removeItem(key); } else { store.setItem(key, JSON.stringify({ base: base, text: area.value })); }
        } catch (e) { /* aparelho sem espaço: segue sem rascunho */ }
      }, 400);
    });
    var form = area.form;
    if (form) {
      form.addEventListener("submit", function () {
        window.clearTimeout(timer);
        try { store.removeItem(key); } catch (e) { /* nada a limpar */ }
      });
    }
  });
})();
