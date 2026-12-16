// Gaveta do menu no celular e atalho Ctrl/⌘ + K para a busca.
(() => {
  const drawer = document.getElementById("a-drawer");
  const open = document.querySelector(".a-open");
  if (drawer && open) {
    open.addEventListener("click", () => drawer.showModal());
    drawer.addEventListener("click", event => {
      if (event.target.closest("button,a,form") || (event.target === drawer && event.clientX > drawer.getBoundingClientRect().right)) {
        // O envio do formulário de saída precisa acontecer antes de a gaveta fechar.
        if (event.target.closest("form")) return;
        drawer.close();
      }
    });
  }
  document.addEventListener("keydown", event => {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k" || event.altKey || event.shiftKey) return;
    const link = document.querySelector(".a-search");
    if (!link) return;
    event.preventDefault();
    window.location.href = link.href;
  });
})();
