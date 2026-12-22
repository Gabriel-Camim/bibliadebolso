// Formulário de contribuição: mostra no botão o valor escolhido e, em reais, quanto fica com a Bíblia de Bolso e quanto vai para a igreja.
// É só exibição: o servidor recalcula valor e taxa (fundraising.fee_of e fundraising._cents). Sem JavaScript o formulário funciona igual.
(() => {
  const form = document.querySelector("[data-fund]"); if (!form) return;
  const go = form.querySelector("[data-fund-go]"), split = form.querySelector("[data-fund-split]");
  const other = form.elements.outro, name = form.elements.nome;
  const {bps, fixed, min, max} = Object.fromEntries(["bps", "fixed", "min", "max"].map(k => [k, Number(form.dataset[k]) || 0]));
  const brl = cents => `R$ ${Math.floor(cents / 100).toLocaleString("pt-BR", {useGrouping: "always"})},${String(cents % 100).padStart(2, "0")}`;
  const feeOf = cents => Math.min(cents, Math.floor((cents * bps + 5000) / 10000) + fixed);
  const parse = text => {
    text = text.replace("R$", "").replace(/\s/g, "");
    if (/^\d{1,3}(\.\d{3})+$/.test(text)) text = text.replace(/\./g, "");       // 1.000 são mil reais, como no servidor
    if (text.includes(",")) text = text.replace(/\./g, "").replace(",", ".");
    return /^\d+(\.\d{0,2})?$/.test(text) ? Math.round(Number(text) * 100) : 0;
  };
  const sync = () => {
    const picked = form.elements.valor.value, typed = picked === "outro";
    const cents = typed ? parse(other.value) : Number(picked), ok = cents >= min && cents <= max;
    go.textContent = ok ? `Contribuir com ${brl(cents)}` : "Contribuir";
    other.required = typed;
    other.setCustomValidity(typed && other.value.trim() && !ok ? `Digite um valor entre ${brl(min)} e ${brl(max)}.` : "");
    name.required = form.elements.mostrar.value !== "anonimo";
    if (!split) return;
    split.hidden = !ok;
    if (ok) {
      split.querySelector("[data-fund-fee]").textContent = brl(feeOf(cents));
      split.querySelector("[data-fund-net]").textContent = brl(cents - feeOf(cents));
    }
  };
  form.addEventListener("input", sync);
  form.addEventListener("change", event => { sync(); if (event.target.value === "outro") other.focus(); });
  window.addEventListener("pageshow", sync);       // ao voltar do pagamento o navegador restaura a escolha
  sync();
})();
