/* Página pública da campanha (etapa 7). Tudo funciona sem este arquivo; ele só melhora:
   - galeria: tocar numa miniatura troca a foto grande (sem script, o link abre a foto);
   - cartaz: o botão [data-fp-print] abre a impressão (o cartaz é uma página própria, sem o script do site). */
(() => {
  const cover = document.querySelector("[data-fp-cover]");
  const count = document.querySelector("[data-fp-count]");
  const thumbs = [...document.querySelectorAll("[data-fp-thumb]")];
  thumbs.forEach(link => link.addEventListener("click", event => {
    if (!cover || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    cover.src = link.getAttribute("href");
    cover.alt = link.dataset.alt || "";
    cover.style.setProperty("--p43", link.dataset.p43 || "50% 50%");
    cover.style.setProperty("--p169", link.dataset.p169 || "50% 50%");
    cover.removeAttribute("width");
    cover.removeAttribute("height");
    thumbs.forEach(other => other.removeAttribute("aria-current"));
    link.setAttribute("aria-current", "true");
    if (count) count.textContent = `Foto ${link.dataset.n} de ${thumbs.length}`;
  }));
  document.querySelectorAll("[data-fp-print]").forEach(button => button.addEventListener("click", () => window.print()));
})();
