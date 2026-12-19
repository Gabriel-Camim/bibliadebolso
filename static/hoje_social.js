/* Hoje compartilhado: carrega o cartão "Hoje com os amigos" e cuida do Amém sem recarregar a página. */
(function () {
  "use strict";
  var slot = document.querySelector("[data-hoje-social]");
  if (slot) fetch(slot.getAttribute("data-hoje-social"), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
    .then(function (r) { return r.status === 200 ? r.text() : ""; })
    .then(function (html) {
      if (!html) { slot.remove(); return; }
      slot.innerHTML = html;
      if (location.hash === "#hoje-amigos") slot.scrollIntoView({ block: "start" });
    })
    .catch(function () { slot.remove(); });

  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (!form.hasAttribute("data-hs-amen")) return;
    ev.preventDefault();
    var btn = form.querySelector("button");
    btn.disabled = true;
    fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { if (!r.ok) throw r; return r.json(); })
      .then(function (data) {
        btn.classList.toggle("is-on", data.on);
        btn.setAttribute("aria-pressed", data.on ? "true" : "false");
        btn.querySelector("[data-hs-count]").textContent = data.count || "";
      })
      .catch(function () { form.submit(); })
      .finally(function () { btn.disabled = false; });
  });
})();
