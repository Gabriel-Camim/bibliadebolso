/* Citar na pergunta do estudo com IA: procura versículos, o caderno, trilhas, publicações e mensagens recebidas,
   e anexa à pergunta para o guia ler o texto inteiro sabendo de onde ele veio. */
(() => {
  const dialog = document.getElementById("study-cite");
  const open = document.querySelector("#study-form [data-cite-open]");
  const area = document.getElementById("question");
  if (!dialog || !open || !area) return;
  const q = dialog.querySelector("[data-cite-q]"), types = dialog.querySelector("[data-cite-types]"), out = dialog.querySelector("[data-cite-list]");
  let kind = "tudo", asked = 0, timer = null;
  const node = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

  // Cada citação vira uma etiqueta acima do campo e um campo escondido cite=tipo:id. O servidor confere e manda o texto
  // inteiro para a IA com a origem (Bíblia, caderno, trilha, publicação ou mensagem do direct).
  const form = document.getElementById("study-form");
  const box = form.querySelector(".compose-box");
  let chips = form.querySelector(".study-cites");
  if (!chips) { chips = node("div", "study-cites"); chips.setAttribute("aria-label", "Citações desta pergunta"); box.before(chips); }
  const keyOf = item => item.verse ? "versiculo:" + item.verse : item.caderno ? "caderno:" + item.caderno : item.trilha ? "trilha:" + item.trilha
    : item.post ? "post:" + item.post : item.mensagem ? "mensagem:" + item.mensagem : null;
  function insert(item) {
    const key = keyOf(item);
    dialog.close();
    if (!key || chips.querySelector(`input[value="${CSS.escape(key)}"]`)) { area.focus(); return; }
    if (chips.children.length >= 5) { window.dispatchEvent(new CustomEvent("site:toast", { detail: { message: "Até 5 citações por pergunta." } })); return; }
    const chip = node("span", "study-cite-chip");
    const input = node("input"); input.type = "hidden"; input.name = "cite"; input.value = key;
    const x = node("button", null, "×"); x.type = "button"; x.setAttribute("aria-label", "Tirar a citação " + item.title);
    x.addEventListener("click", () => { chip.remove(); area.focus(); });
    chip.append(input, node("small", null, item.label), node("span", null, item.title), x);
    chips.append(chip);
    if (!area.value.trim() || area.value === area.defaultValue) {
      area.value = "O que este trecho ensina e como ele se relaciona com a Bíblia?";
      area.dispatchEvent(new Event("input", { bubbles: true }));
    }
    area.focus();
  }
  form.addEventListener("submit", () => { if (area.value.trim() || area.readOnly) setTimeout(() => chips.replaceChildren(), 0); });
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
