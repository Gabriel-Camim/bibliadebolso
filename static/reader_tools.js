/* A leitura acontece mesmo sem JavaScript. Acrescentamos a data local e o
   compartilhamento apenas quando os recursos do navegador estão disponíveis. */
(() => {
  "use strict";
  const dateline = document.querySelector("[data-reading-dateline]");
  const today = new Date();
  const date = dateline.querySelector("time");
  // Montamos o atributo em hora local para não mostrar o dia seguinte à noite.
  date.dateTime = [today.getFullYear(), today.getMonth() + 1, today.getDate()]
    .map(part => String(part).padStart(2, "0")).join("-");
  date.textContent = new Intl.DateTimeFormat("pt-BR", {
    weekday: "long", day: "numeric", month: "long"
  }).format(today);
  dateline.hidden = false;

  const button = document.querySelector("[data-share-verse]");
  const fallback = document.querySelector("[data-share-fallback]");
  const field = fallback.querySelector("textarea");
  const draw = document.querySelector("#draw");
  const verseElement = document.querySelector("#verse-text");
  // A tipografia automática dá mais espaço a um versículo extenso. Os
  // controles de tamanho escolhidos pelo leitor sempre têm precedência.
  const verseObserver = new MutationObserver(() => {
    verseElement.toggleAttribute("data-long", verseElement.textContent.trim().length > 240);
  });
  verseObserver.observe(verseElement, {childList: true, characterData: true, subtree: true});
  button.hidden = false;

  button.addEventListener("click", async () => {
    // O sorteio atualiza o link da Bíblia junto com o texto. Ler os dois no
    // clique evita compartilhar o primeiro versículo depois de sortear outro.
    const reference = document.querySelector("#verse-reference").textContent.trim();
    const verse = verseElement.textContent.trim();
    const path = document.querySelector("#bible-link").pathname;
    const url = new URL(path, button.dataset.publicOrigin || window.location.origin).href;
    const text = verse + "\n— " + reference;
    const content = text + "\n\n" + url;
    fallback.hidden = true;
    if (typeof navigator.share === "function") {
      try {
        await navigator.share({title: reference + " · Bíblia de Bolso", text, url});
        return;
      } catch (error) {
        // Fechar o menu de compartilhamento é uma escolha da pessoa.
        if (error.name === "AbortError") return;
      }
    }
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(content);
        window.dispatchEvent(new CustomEvent("site:toast", {
          detail: {message: reference + " e o link foram copiados."}
        }));
        return;
      } catch {
        // Alguns navegadores embarcados permitem selecionar e copiar à mão.
      }
    }
    field.value = content;
    fallback.hidden = false;
    field.focus();
    field.select();
  });

  fallback.querySelector("[data-close-share]").addEventListener("click", () => {
    fallback.hidden = true;
    button.focus();
  });
  draw.addEventListener("click", () => { fallback.hidden = true; });

  // Um toque fora dos ajustes ou Escape devolve a área de leitura à passagem.
  const settings = document.querySelector(".folio .appearance");
  document.addEventListener("click", event => {
    if (settings.open && !settings.contains(event.target)) settings.open = false;
  });
  settings.addEventListener("keydown", event => {
    if (event.key === "Escape" && settings.open) {
      settings.open = false;
      settings.querySelector("summary").focus();
    }
  });
})();
