// Busca rápida (Ctrl+K, ⌘K ou "/"): uma caixa só para ir a qualquer lugar do site, abrir uma referência
// ("jo 3 16", "salmo 23") ou procurar uma palavra na Bíblia. Carrega só quando alguém abre.
(() => {
  if (window.quickSearch) return;
  const fold = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const el = (tag, props = {}, ...kids) => { const node = Object.assign(document.createElement(tag), props); node.append(...kids.filter(k => k != null)); return node; };
  const mac = /Mac|iPhone|iPad/.test(navigator.platform || "");

  const input = el("input", {type: "search", className: "qk-input", placeholder: "Ir para, referência ou palavra…", autocomplete: "off", spellcheck: false, enterKeyHint: "go"});
  input.setAttribute("role", "combobox"); input.setAttribute("aria-expanded", "true"); input.setAttribute("aria-controls", "qk-list");
  input.setAttribute("aria-autocomplete", "list"); input.setAttribute("aria-label", "Busca rápida");
  const list = el("ul", {className: "qk-list", id: "qk-list"}); list.setAttribute("role", "listbox"); list.setAttribute("aria-label", "Resultados");
  const status = el("p", {className: "qk-status"}); status.setAttribute("aria-live", "polite");
  const hint = el("p", {className: "qk-hint"}, el("span", {}, el("kbd", {textContent: "↑"}), el("kbd", {textContent: "↓"}), " escolher"), el("span", {}, el("kbd", {textContent: "Enter"}), " abrir"), el("span", {}, el("kbd", {textContent: "Esc"}), " fechar"));
  const closer = el("button", {type: "button", className: "qk-close", textContent: "Fechar"});
  const dialog = el("dialog", {className: "qk"}, el("div", {className: "qk-top"}, input, closer), status, list, hint);
  dialog.setAttribute("aria-label", "Busca rápida");
  document.body.append(dialog);

  let catalog = null, items = [], active = -1, run = 0, timer = 0;
  const load = () => catalog || (catalog = fetch("/atalhos.json", {headers: {Accept: "application/json"}}).then(r => r.ok ? r.json() : {pages: [], trails: []}).catch(() => ({pages: [], trails: []})));

  function paint(groups, note) {
    list.replaceChildren(); items = []; active = -1;
    groups.forEach(([title, rows]) => {
      if (!rows.length) return;
      const head = el("li", {className: "qk-group", textContent: title}); head.setAttribute("role", "presentation");
      list.append(head);
      rows.forEach(row => {
        const link = el("a", {href: row.u, className: "qk-item", id: "qk-o" + items.length}, el("strong", {textContent: row.t}), row.s ? el("small", {textContent: row.s}) : null);
        link.setAttribute("role", "option"); link.setAttribute("aria-selected", "false"); link.tabIndex = -1;
        const li = el("li", {}, link); li.setAttribute("role", "presentation");
        list.append(li); items.push(link);
      });
    });
    status.textContent = note || "";
    status.hidden = !note;
    if (items.length) mark(0);
  }
  function mark(index) {
    if (!items.length) return;
    active = (index + items.length) % items.length;
    items.forEach((item, i) => item.setAttribute("aria-selected", String(i === active)));
    input.setAttribute("aria-activedescendant", items[active].id);
    items[active].scrollIntoView({block: "nearest"});
  }
  function local(data, query) {
    const q = fold(query).trim(), words = q.split(/\s+/).filter(Boolean);
    const match = row => { const hay = fold(row.t) + " " + (row.k || ""); return words.every(w => hay.includes(w)); };
    const rank = row => fold(row.t).startsWith(q) ? 0 : fold(row.t).includes(q) ? 1 : 2;
    const pick = (rows, max) => rows.filter(match).sort((a, b) => rank(a) - rank(b)).slice(0, max);
    return [pick(data.pages, 5), pick(data.trails, 4)];
  }
  async function search() {
    const query = input.value.trim(), mine = ++run;
    const data = await load();
    if (mine !== run) return;
    if (!query) { paint([["Ir para", data.pages.slice(0, 8)]]); return; }
    const [pages, trails] = local(data, query);
    const everywhere = {t: `Buscar “${query}” na Bíblia`, u: "/buscar?q=" + encodeURIComponent(query)};
    paint([["Ir para", pages], ["Trilhas", trails], ["Na Bíblia", [everywhere]]]);
    if (query.length < 2) return;
    let found = null;
    try {
      // "jo 3 16" e "jo 3.16" valem como "jo 3:16": a referência é o pedido mais comum nesta caixa.
      const spoken = query.match(/^(.*?\D)\s*(\d{1,3})[\s.,;]+(\d{1,3})$/);
      const asked = spoken ? `${spoken[1].trim()} ${spoken[2]}:${spoken[3]}` : query;
      const res = await fetch("/biblia/localizar?q=" + encodeURIComponent(asked), {headers: {Accept: "application/json"}});
      found = res.ok ? await res.json() : null;
    } catch { found = null; }
    if (mine !== run || !found) return;
    let bible = [everywhere];
    if (found.url) bible = [{t: "Abrir " + query, s: "Referência na Bíblia", u: found.url}, everywhere];
    else if (found.results && found.results.length) {
      bible = found.results.slice(0, 4).map(r => ({t: r.reference, s: r.text, u: r.url}));
      bible.push({t: found.total > bible.length ? `Ver os ${found.total} versículos com “${query}”` : everywhere.t, u: found.more || everywhere.u});
    }
    // Uma referência exata vem primeiro; palavras soltas ficam depois dos destinos do site.
    paint(found.url ? [["Na Bíblia", bible], ["Ir para", pages], ["Trilhas", trails]] : [["Ir para", pages], ["Trilhas", trails], ["Na Bíblia", bible]]);
  }

  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(search, 140); });
  input.addEventListener("keydown", event => {
    if (event.key === "ArrowDown") { event.preventDefault(); mark(active + 1); }
    else if (event.key === "ArrowUp") { event.preventDefault(); mark(active - 1); }
    else if (event.key === "Enter") {
      event.preventDefault();
      if (items[active]) { const go = items[active].href; dialog.close(); location.href = go; }
    }
  });
  closer.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", event => { if (event.target === dialog) dialog.close(); });
  list.addEventListener("click", event => { if (event.target.closest("a")) dialog.close(); });
  list.addEventListener("pointermove", event => { const a = event.target.closest("a"); const i = items.indexOf(a); if (i >= 0 && i !== active) mark(i); });

  window.quickSearch = () => {
    if (dialog.open) { input.select(); return; }
    document.querySelectorAll("details.site-menu[open]").forEach(menu => { menu.open = false; });
    input.value = "";
    dialog.showModal();
    input.focus();
    search();
  };
  hint.hidden = matchMedia("(pointer: coarse)").matches;
  window.quickSearch.key = mac ? "⌘K" : "Ctrl+K";
})();
