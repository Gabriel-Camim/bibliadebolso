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
  // Checkout: o CEP completo abre o endereço já preenchido (rua, bairro, cidade e estado), pronto para número e complemento
  const more = $('#addr-more'), note = $('#cep-note');
  let cepSeen = '', cepSeq = 0;
  const fill = (name, value) => {
    const el = $(`[name=${name}]`); if (!el || !value) return;
    if (el.value && el.dataset.auto !== '1') return;      // o que a pessoa digitou ou veio do perfil não é sobrescrito
    el.value = value; el.dataset.auto = '1';
  };
  $$('#addr-more input, #addr-more select').forEach(el => el.addEventListener('input', () => { el.dataset.auto = '0'; }));
  const lookup = async () => {
    const d = (cep.value || '').replace(/\D/g, '');
    if (d.length !== 8 || d === cepSeen) return;
    cepSeen = d; const mine = ++cepSeq;
    if (more) more.hidden = false;
    if (note) note.textContent = 'Buscando o endereço…';
    try {
      const res = await fetch(`/loja/cep/${d}`);
      const a = await res.json();
      if (mine !== cepSeq) return;
      if (!res.ok) { if (note) note.textContent = a.error || 'Não achamos esse CEP. Preencha o endereço à mão.'; return; }
      fill('street', a.street); fill('district', a.district); fill('city', a.city); fill('uf', a.uf);
      if (note) note.textContent = a.street ? 'Confira o endereço e complete o número.' : 'CEP geral da cidade: informe a rua e o bairro.';
      const no = $('[name=street_no]'); if (no && !no.value) no.focus({ preventScroll: true });
    } catch { if (mine === cepSeq && note) note.textContent = 'Sem conexão. Preencha o endereço à mão.'; }
  };
  if (cep && more) { cep.addEventListener('input', lookup); cep.addEventListener('blur', lookup);
    if ((cep.value || '').replace(/\D/g, '').length === 8) cepSeen = cep.value.replace(/\D/g, ''); }
  const gift = $('#gift');
  if (gift) gift.addEventListener('change', () => { $('#gift-box').hidden = !gift.checked; });
  $$('input[name=delivery]').forEach(r => r.addEventListener('change', () => {
    $('#address').hidden = r.value === 'retirada' && r.checked;
  }));
  $$('input[name=method]').forEach(r => r.addEventListener('change', () => {
    const u = new URL(location.href); u.searchParams.set('method', r.value); history.replaceState(null, '', u);
  }));

  // Frete real (Melhor Envio): CEP → opções com preço e prazo. No checkout a escolha entra no pedido.
  const brl = c => (c / 100).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
  const quoteBox = $('#me-box') || $('[data-me-quote]');
  if (quoteBox) {
    const checkout = quoteBox.id === 'me-box';
    const input = checkout ? $('input[name=cep]') : $('.me-cep', quoteBox);
    const list = checkout ? $('#me-list') : $('.me-list', quoteBox);
    const hidden = $('#me-service');
    let last = '', seq = 0, options = [];
    const method = () => (($('input[name=method]:checked') || {}).value) === 'pix' ? 'pix' : 'stripe';
    const apply = o => {
      if (!checkout || !o) return;
      hidden.value = o.service;
      const ship = $('#sum-ship'), total = $('#sum-total'), s = $('#pay-stripe-total'), p = $('#pay-pix-total');
      if (ship) ship.textContent = o.free ? 'grátis' : brl(o.ship);
      if (total) total.textContent = brl(method() === 'pix' ? o.total_pix : o.total);
      if (s) s.textContent = method() === 'pix' ? '' : brl(o.total);
      if (p) p.textContent = brl(o.total_pix);
    };
    const days = o => o.min === o.max ? `${o.max} dia${o.max > 1 ? 's' : ''} úteis` : `${o.min} a ${o.max} dias úteis`;
    const draw = () => {
      list.textContent = '';
      options.forEach((o, i) => {
        const row = document.createElement('label'); row.className = 'pay-opt me-opt';
        const text = document.createElement('span');
        const name = document.createElement('strong'); name.textContent = o.label;
        const small = document.createElement('small'); small.textContent = days(o);
        text.append(name, small);
        const price = document.createElement('b'); price.textContent = o.free ? 'Grátis' : brl(o.ship);
        if (checkout) {
          const r = document.createElement('input'); r.type = 'radio'; r.name = 'me_choice'; r.value = o.service; r.checked = i === 0;
          r.addEventListener('change', () => apply(o));
          row.append(r);
        }
        row.append(text, price);
        list.append(row);
      });
      apply(options[0]);
    };
    const run = async () => {
      const d = (input.value || '').replace(/\D/g, '');
      if (d.length !== 8) { if (!checkout && last === '' && d.length) list.innerHTML = '<p class="shop-fine">Digite o CEP com 8 números.</p>'; return; }
      if (d === last) return;
      last = d; const mine = ++seq;
      list.innerHTML = '<p class="shop-fine">Calculando o frete…</p>';
      if (checkout) quoteBox.hidden = false;
      try {
        const q = new URLSearchParams({ cep: d });
        if (!checkout) { q.set('slug', quoteBox.dataset.slug); q.set('qty', ($('.tier input:checked') || {}).value || 1); }
        const res = await fetch(quoteBox.dataset.url + '?' + q);
        const data = await res.json();
        if (mine !== seq) return;
        if (!res.ok || !data.options) {
          options = []; if (checkout) hidden.value = '';
          list.innerHTML = ''; const p = document.createElement('p'); p.className = 'shop-fine';
          p.textContent = data.fallback ? 'Não deu para calcular agora; o frete pela tabela do estado será aplicado.' : (data.error || 'Não foi possível calcular.');
          list.append(p); return;
        }
        options = data.options; draw();
      } catch { if (mine === seq) list.innerHTML = '<p class="shop-fine">Sem conexão. Tente de novo.</p>'; }
    };
    const go = $('.me-go', quoteBox);
    if (go && input) {
      go.addEventListener('click', () => { last = ''; run(); });
      input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); last = ''; run(); } });
    }
    if (input) { input.addEventListener('input', () => { if (!checkout) { const x = input.value.replace(/\D/g, '').slice(0, 8); input.value = x.length > 5 ? x.slice(0, 5) + '-' + x.slice(5) : x; } run(); });
      input.addEventListener('blur', run); }
    $$('input[name=method]').forEach(r => r.addEventListener('change', () => apply(options.find(o => String(o.service) === hidden.value) || options[0])));
    if (checkout && input) run();   // endereço salvo: já mostra as opções
  }
  // Copiar chave PIX
  $$('[data-copy]').forEach(b => b.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.textContent = 'Copiado'; } catch {}
  }));
})();
