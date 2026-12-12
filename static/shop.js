(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  // Galeria
  $$('.thumb').forEach(b => b.addEventListener('click', () => {
    $('#stage-img').src = b.dataset.src;
    $$('.thumb').forEach(x => x.classList.toggle('on', x === b));
  }));
  // Preço conforme a quantidade
  $$('.tier input').forEach(r => r.addEventListener('change', () => {
    const t = r.dataset.total;
    $('#price-now') && ($('#price-now').textContent = t);
    $('#sticky-price') && ($('#sticky-price').textContent = t);
  }));
  // Frete por estado
  const sel = $('#ship-uf');
  if (sel) sel.addEventListener('change', async () => {
    const out = $('#ship-out');
    if (!sel.value) { out.textContent = ''; return; }
    const qty = ($('.tier input:checked') || {}).value || 1;
    const slug = sel.closest('.shop-ship').dataset.slug;
    out.textContent = 'Calculando…';
    try {
      const res = await fetch(`/loja/frete?uf=${sel.value}&qty=${qty}&slug=${slug}`);
      const d = await res.json();
      if (!res.ok) { out.textContent = d.error || 'Não foi possível calcular.'; return; }
      const brl = c => (c / 100).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
      out.textContent = `${d.free ? 'Frete grátis' : brl(d.price)} · ${d.min} a ${d.max} dias úteis`;
    } catch { out.textContent = 'Sem conexão. Tente de novo.'; }
  });
  // Barra fixa no celular quando o botão sai da tela
  const cta = $('.shop-cta'), bar = $('#sticky-buy');
  if (cta && bar && 'IntersectionObserver' in window) {
    new IntersectionObserver(([e]) => { bar.hidden = e.isIntersecting; }).observe(cta);
  }
  // Checkout: máscara de CEP, presente e retirada
  const cep = $('input[name=cep]');
  if (cep) cep.addEventListener('input', () => {
    const d = cep.value.replace(/\D/g, '').slice(0, 8);
    cep.value = d.length > 5 ? d.slice(0, 5) + '-' + d.slice(5) : d;
  });
  const gift = $('#gift');
  if (gift) gift.addEventListener('change', () => { $('#gift-box').hidden = !gift.checked; });
  $$('input[name=delivery]').forEach(r => r.addEventListener('change', () => {
    $('#address').hidden = r.value === 'retirada' && r.checked;
  }));
  $$('input[name=method]').forEach(r => r.addEventListener('change', () => {
    const u = new URL(location.href); u.searchParams.set('method', r.value); history.replaceState(null, '', u);
  }));
  // Copiar chave PIX
  $$('[data-copy]').forEach(b => b.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.textContent = 'Copiado'; } catch {}
  }));
})();
