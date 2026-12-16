/* Um endereço válido abre a passagem. Se houver um erro de digitação, deixamos
   a pessoa no índice com a busca atual para que possa corrigi-la. */
(() => {
  let pending;
  document.addEventListener("submit", async event => {
    const form = event.target.closest("[data-bible-jump]");
    if (!form || !window.fetch) return;
    event.preventDefault();
    pending?.abort();
    const controller = new AbortController();
    pending = controller;
    const query = form.elements.q;
    const status = form.querySelector("[data-jump-status]");
    const url = new URL(form.action);
    url.search = new URLSearchParams(new FormData(form)).toString();
    status.textContent = "";
    try {
      const response = await fetch(url, {headers:{Accept:"application/json"}, signal:controller.signal});
      const data = await response.json();
      if (!response.ok && data.search) {
        status.textContent = data.message;
        location.assign(data.search);          // palavra comum: busca completa
      } else if (!response.ok) {
        status.textContent = data.message || "Confira a referência e tente novamente.";
        query.focus();
      } else {
        location.assign(data.url);
      }
    } catch {
      if (!controller.signal.aborted) status.textContent = "Não foi possível abrir a passagem. Tente novamente.";
    } finally {
      if (pending === controller) pending = null;
    }
  });
  // Filtra a lista de livros enquanto a pessoa digita: sem acento, sem espaço, com abreviação ("1co", "jo", "gn").
  const fold = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[\s.]/g, "");
  function filterBooks(value) {
    const tree = document.querySelector(".bible-tree[data-aliases]");
    if (!tree) return;
    let aliases = tree._aliases;
    if (!aliases) { try { aliases = tree._aliases = JSON.parse(tree.dataset.aliases); } catch { aliases = tree._aliases = {}; } }
    // Só o começo do que foi digitado, antes de capítulo e versículo ("joao 3:16" filtra "joao").
    const match = value.match(/^(.*\D)\s*\d+(?:\s*[:,.\-].*)?$/);
    const term = fold(match ? match[1] : value);
    let shown = 0;
    for (const book of tree.querySelectorAll(".tree-book")) {
      const names = [fold(book.dataset.bookName || ""), ...(aliases[book.dataset.treeBook] || [])];
      const hit = !term || names.some(name => name.startsWith(term) || (term.length > 2 && name.includes(term)));
      book.hidden = !hit;
      if (hit) shown++;
    }
    for (const title of tree.querySelectorAll(".tree-division")) {
      let next = title.nextElementSibling, any = false;
      while (next && !next.matches(".tree-division")) { if (next.matches(".tree-book") && !next.hidden) any = true; next = next.nextElementSibling; }
      title.hidden = !any;
    }
    const empty = document.querySelector("[data-tree-empty]");
    if (empty) empty.hidden = shown > 0 || !term;
  }
  document.addEventListener("input", event => {
    if (!event.target.matches("[data-jump-query]")) return;
    filterBooks(event.target.value);
    pending?.abort();
    event.target.form.querySelector("[data-jump-status]").textContent = "";
  });
})();
