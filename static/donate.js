(() => {
  const form = document.querySelector("[data-donate]"); if (!form) return;
  const custom = form.querySelector("[data-custom]"), label = form.querySelector("[data-donate-label]");
  const brl = c => (c / 100).toLocaleString("pt-BR", {style: "currency", currency: "BRL"});
  const sync = () => {
    const on = form.querySelector("input[name=amount]:checked"); if (!on) return;
    const other = on.value === "outro"; custom.hidden = !other;
    if (other) { const raw = (form.elements.custom.value || "").replace(/[^\d,.]/g, "").replace(/\./g, "").replace(",", "."); const n = Math.round(parseFloat(raw) * 100); label.textContent = n > 0 ? `Apoiar com ${brl(n)}` : "Apoiar"; }
    else label.textContent = `Apoiar com ${brl(+on.value)}`;
  };
  form.addEventListener("input", sync); form.addEventListener("change", sync); sync();
})();
