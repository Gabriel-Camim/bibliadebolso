/* Citar na pergunta do estudo com IA: procura no acervo do site (o mesmo do chat) e escreve a citação no campo,
   para o guia ler junto com a pergunta. */
(() => {
  const dialog = document.getElementById("study-cite");
  const open = document.querySelector("#study-form [data-cite-open]");
  const area = document.getElementById("question");
  if (!dialog || !open || !area) return;
  const q = dialog.querySelector("[data-cite-q]"), types = dialog.querySelector("[data-cite-types]"), out = dialog.querySelector("[data-cite-list]");
  let kind = "tudo", asked = 0, timer = null, spot = null;
  // Onde a pessoa estava escrevendo: a citação entra ali; sem isso, vai para o fim do texto.
  area.addEventListener("blur", () => { spot = [area.selectionStart, area.selectionEnd]; });
  const node = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

  function insert(item) {
    const body = item.text ? `: “${item.text.trim()}”` : "";
    const block = `[${item.label}] ${item.title}${body}`;
    const [at, end] = spot || [area.value.length, area.value.length];
    const before = area.value.slice(0, at), after = area.value.slice(end);
    const lead = before && !before.endsWith("\n") ? "\n\n" : "";
    area.value = (before + lead + block + "\n\n" + after.replace(/^\n+/, "")).slice(0, area.maxLength > 0 ? area.maxLength : 3000);
    const caret = (before + lead + block + "\n\n").length;
    dialog.close();
    area.focus();
    area.setSelectionRange(caret, caret);
    area.dispatchEvent(new Event("input", { bubbles: true }));
  }
  function render(items) {
    out.replaceChildren();
    if (!items.length) { out.append(node("li", "dm-cite-empty", q.value ? "Nada encontrado com essas palavras." : "Digite para procurar.")); return; }
    for (const item of items) {
      const li = node("li"), b = node("button", "dm-cite-item");
      b.type = "button";
      if (item.img) { const im = node("img"); im.src = item.img; im.alt = ""; im.loading = "lazy"; b.append(im); }
      const t = node("span");
      t.append(node("small", null, item.label), node("strong", null, item.title));
      if (item.text) t.append(node("span", null, item.text));
      b.append(t);
      b.addEventListener("click", () => insert(item));
      li.append(b); out.append(li);
    }
  }
  async function search() {
    const mine = ++asked;
    out.setAttribute("aria-busy", "true");
    try {
      const res = await fetch(`${dialog.dataset.search}?q=${encodeURIComponent(q.value.trim())}&tipo=${kind}`, { credentials: "same-origin" });
      const data = res.ok ? await res.json() : { items: [] };
      if (mine !== asked) return;
      out.removeAttribute("aria-busy");
      if (!types.children.length && data.types) {
        for (const [k, label] of data.types) {
          const c = node("button", "dm-cite-type", label);
          c.type = "button"; c.setAttribute("role", "radio"); c.setAttribute("aria-checked", String(k === kind));
          c.addEventListener("click", () => { kind = k; for (const o of types.children) o.setAttribute("aria-checked", String(o === c)); search(); });
          types.append(c);
        }
      }
      render(data.items || []);
    } catch { out.replaceChildren(node("li", "dm-cite-empty", "Não deu para procurar agora.")); }
  }
  q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(search, 220); });
  open.addEventListener("click", () => { dialog.showModal(); q.focus(); search(); });
  dialog.querySelector("[data-cite-close]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); });
})();
