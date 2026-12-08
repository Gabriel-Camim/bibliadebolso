"use strict";

// A parte após # fica no navegador. O servidor recebe o código somente
// no corpo do formulário, junto com a senha nova e o token CSRF da sessão.
const recoveryCode = window.location.hash.slice(1);
if (recoveryCode && recoveryCode.length <= 512) {
  const label = document.querySelector("[data-reset-code]");
  label.querySelector("input").value = recoveryCode;
  label.hidden = true;
  // Retira o código da barra de endereço e da entrada atual do histórico.
  window.history.replaceState(null, "", window.location.pathname);
}
