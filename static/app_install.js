// Faixa "Adicione a Bíblia na sua tela inicial" (templates/_ios_install.html).
// Android/computador: o Chrome entrega o pedido de instalação (guardado por site.js em window.__installPrompt)
// e a faixa aparece; o toque abre a instalação. iPhone: o toque abre a folha com os dois passos.
(() => {
  const band = document.querySelector("[data-app-install]");
  if (!band) return;
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  if (standalone) { band.hidden = true; return; }
  const sheet = document.getElementById("app-install-sheet");

  const offer = () => { if (!band.hasAttribute("data-ios")) band.hidden = false; };
  if (window.__installPrompt) offer();
  window.addEventListener("installprompt:ready", offer);
  window.addEventListener("appinstalled", () => { band.hidden = true; window.__installPrompt = null; });

  band.addEventListener("click", async () => {
    if (band.hasAttribute("data-ios")) {
      if (sheet && typeof sheet.showModal === "function") sheet.showModal();
      return;
    }
    const prompt = window.__installPrompt;
    if (!prompt) return;
    // O pedido do Chrome só vale uma vez: a faixa some e volta só se o navegador mandar um novo.
    window.__installPrompt = null;
    band.hidden = true;
    prompt.prompt();
    await prompt.userChoice.catch(() => null);
  });
  // Toque fora da folha fecha, como as folhas do próprio iOS.
  sheet?.addEventListener("click", event => { if (event.target === sheet) sheet.close(); });
})();
