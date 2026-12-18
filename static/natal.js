/* Caminho de Belém. Com conta, o servidor já entrega as janelas acesas. Sem conta, elas ficam guardadas neste aparelho. */
(() => {
  const root = document.querySelector("[data-natal]");
  if (!root) return;
  const year = root.dataset.year, key = `natal.${year}`;
  const server = root.hasAttribute("data-server"), season = root.hasAttribute("data-season");
  const read = () => { try { return JSON.parse(localStorage.getItem(key) || "[]").filter(d => d >= 1 && d <= 25); } catch (e) { return []; } };
  const save = days => { try { localStorage.setItem(key, JSON.stringify([...new Set(days)].sort((a, b) => a - b))); } catch (e) { /* sem armazenamento: vale só nesta visita */ } };
  const say = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));

  // Página de uma janela, sem conta: acender guarda no aparelho e volta ao caminho.
  const door = Number(root.dataset.natalDoor || 0);
  if (door && !server && season) {
    const button = root.querySelector("[data-natal-light]"), done = root.querySelector("[data-natal-lit]");
    const show = () => { if (button) button.hidden = true; if (done) done.hidden = false; root.querySelector(".nt-scene")?.classList.add("is-lit"); root.querySelector(".nt-scene")?.style.setProperty("--lit", 25); };
    if (read().includes(door)) show();
    button?.addEventListener("click", () => { save([...read(), door]); location.href = button.dataset.next; });
  }

  // Calendário.
  const grid = root.querySelector(".nt-grid");
  if (!grid) return;
  const scene = root.querySelector(".nt-scene");
  if (!server && season) {
    const openUntil = Number(root.dataset.openUntil), lit = read().filter(d => d <= openUntil);
    lit.forEach(day => {
      const link = grid.querySelector(`a[data-day="${day}"]`);
      if (!link) return;
      link.classList.add("lit");
      const state = link.querySelector("[data-natal-state]"); if (state) state.textContent = ", acesa";
    });
    if (lit.length) {
      scene.style.setProperty("--lit", lit.length);
      const progress = root.querySelector("[data-natal-progress]");
      if (progress) { progress.hidden = false; progress.querySelector("[data-natal-count]").textContent = lit.length; }
      const cta = root.querySelector("[data-natal-cta]");
      const next = [...grid.querySelectorAll("a.nt-w:not(.lit)")];
      const today = next.find(a => a.classList.contains("today")) || next[0];
      if (cta && today) { cta.href = today.href; cta.firstChild.textContent = today.classList.contains("today") ? "Abrir a janela de hoje " : `Abrir a janela ${today.dataset.day} `; }
      else if (cta) cta.hidden = true;
    }
  }
  // Acabou de acender: a janela ganha destaque e o endereço fica limpo.
  const just = Number(new URLSearchParams(location.search).get("acesa") || 0);
  const target = just && grid.querySelector(`a[data-day="${just}"].lit`);
  if (target) {
    target.classList.add("just");
    scene.classList.add("just");
    const count = grid.querySelectorAll("a.lit").length;
    say(count === 25 ? "As 25 janelas estão acesas. Feliz Natal!" : `Janela ${just} acesa. ${count} de 25.`);
    history.replaceState(null, "", location.pathname + location.hash);
  }
})();
