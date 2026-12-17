/* Um endereço válido abre a passagem. Palavras soltas mostram os primeiros
   versículos ali mesmo, no índice. Se houver um erro de digitação, deixamos
   a pessoa no índice com a busca atual para que possa corrigi-la. */
(() => {
  let pending;
  const fold = value => value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  function clear(form) {
    const status = form.querySelector("[data-jump-status]");
    status.textContent = "";
    delete status.dataset.found;
    const list = form.querySelector("[data-jump-results]");
    const more = form.querySelector("[data-jump-more]");
    if (list) { list.replaceChildren(); list.hidden = true; }
    if (more) more.hidden = true;
  }
  function showResults(form, data) {
    // O texto vem da edição pública, mas entra apenas como texto.
    const status = form.querySelector("[data-jump-status]");
    const list = form.querySelector("[data-jump-results]");
    const more = form.querySelector("[data-jump-more]");
    const words = new Set(data.words || []);
    if (!data.results.length) {
      status.textContent = "Nenhum versículo tem todas essas palavras. Tente uma palavra mais curta.";
      return;
    }
    status.dataset.found = "";
    status.textContent = data.total === 1 ? "1 passagem encontrada." : data.total + " passagens encontradas.";
    for (const verse of data.results) {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = verse.url;
      const title = document.createElement("strong");
      title.textContent = verse.reference;
      const text = document.createElement("span");
      for (const part of verse.text.split(/([\p{L}\p{N}]+)/u)) {
        if (!part) continue;
        if (words.has(fold(part))) {
          const mark = document.createElement("mark");
          mark.textContent = part;
          text.append(mark);
        } else text.append(part);
      }
      link.append(title, text);
      item.append(link);
      list.append(item);
    }
    list.hidden = false;
    if (more && data.total > data.results.length) {
      more.href = data.more;
      more.textContent = "Ver todas as " + data.total + " passagens";
      more.hidden = false;
    }
  }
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
    clear(form);
    try {
      const response = await fetch(url, {headers:{Accept:"application/json"}, signal:controller.signal});
      const data = await response.json();
      if (!response.ok) {
        status.textContent = data.message || "Confira a referência e tente novamente.";
        query.focus();
      } else if (data.results) {
        showResults(form, data);
        document.dispatchEvent(new Event("bible:index-branch"));
      } else {
        location.assign(data.url);
      }
    } catch {
      if (!controller.signal.aborted) status.textContent = "Não foi possível fazer a busca. Tente novamente.";
    } finally {
      if (pending === controller) pending = null;
    }
  });
  document.addEventListener("input", event => {
    if (!event.target.matches("[data-jump-query]")) return;
    pending?.abort();
    clear(event.target.form);
  });
})();
