(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const brl = c => (c / 100).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
  const token = () => (($('input[name=csrf_token]') || {}).value) || '';

  // ───────── Galeria (fotos e vídeos). O vídeo só carrega depois do toque.
  const stageImg = $('#stage-img'), stageVideo = $('#stage-video');
  const clearVideo = () => { if (stageVideo) { stageVideo.replaceChildren(); stageVideo.hidden = true; } if (stageImg) stageImg.hidden = false; };
  $$('.thumb').forEach(b => b.addEventListener('click', () => {
    $$('.thumb').forEach(x => x.classList.toggle('on', x === b));
    const kind = b.dataset.kind || 'image';
    if (kind === 'image') { clearVideo(); stageImg.src = b.dataset.src; return; }
    stageVideo.replaceChildren();
    let el;
    if (kind === 'file') { el = document.createElement('video'); el.src = b.dataset.src; el.controls = true; el.autoplay = true; el.playsInline = true; el.preload = 'metadata'; }
    else {
      el = document.createElement('iframe'); el.src = b.dataset.src; el.title = 'Vídeo do produto'; el.loading = 'lazy';
      el.allow = 'autoplay; encrypted-media; picture-in-picture; fullscreen'; el.allowFullscreen = true; el.referrerPolicy = 'strict-origin-when-cross-origin';
    }
    stageVideo.append(el); stageVideo.hidden = false; stageImg.hidden = true;
  }));

  // ───────── Prazos em dias úteis → datas
  const addBusiness = (from, n) => { const d = new Date(from); while (n > 0) { d.setDate(d.getDate() + 1); if (d.getDay() % 6) n--; } return d; };
  const day = d => d.toLocaleDateString('pt-BR', { weekday: 'short', day: '2-digit', month: '2-digit' }).replace('.', '');
  const window_ = (o, handling) => { const now = new Date(); return [addBusiness(now, handling + o.min), addBusiness(now, handling + o.max)]; };
  const days = o => o.min === o.max ? `${o.max} dia${o.max > 1 ? 's' : ''} úteis` : `${o.min} a ${o.max} dias úteis`;
  const etaText = (o, handling) => {
    const [lo, hi] = window_(o, handling);
    const now = new Date();
    const xmas = now.getMonth() === 11 && now.getDate() <= 23 && hi <= new Date(now.getFullYear(), 11, 24, 23, 59);
    return `Previsão de chegada: ${day(lo)} a ${day(hi)}.` + (xmas ? ' Dá tempo de chegar antes do Natal.' : '');
  };

  // ───────── Seletor de quantidade (produto e carrinho)
  $$('.stepper').forEach(box => {
    const input = $('input', box); if (!input) return;
    const clamp = () => {
      const lo = +input.min || 1, hi = +input.max || 99;
      let v = parseInt(input.value, 10); if (!v || v < lo) v = lo; if (v > hi) v = hi; input.value = v; return v;
    };
    $$('.step', box).forEach(b => b.addEventListener('click', () => {
      const before = parseInt(input.value, 10) || 0; input.value = before + (+b.dataset.step); clamp();
      input.dispatchEvent(new Event('input', { bubbles: true })); input.dispatchEvent(new Event('change', { bubbles: true }));
    }));
    input.addEventListener('blur', () => { clamp(); input.dispatchEvent(new Event('change', { bubbles: true })); });
    input.addEventListener('keydown', e => { if (e.key === 'Enter' && input.closest('#cart-form')) { e.preventDefault(); clamp(); input.closest('form').submit(); } });
  });
  const cartForm = $('#cart-form');
  if (cartForm) {
    let t; $$('.stepper input', cartForm).forEach(i => i.addEventListener('change', () => { clearTimeout(t); t = setTimeout(() => cartForm.submit(), 700); }));
  }

  // ───────── Produto: preço, descontos, frete grátis e sugestões por quantidade
  const qb = $('#qty-block');
  const bar = $('#sticky-buy');
  if (qb) {
    const table = JSON.parse(qb.dataset.table || '[]'), free = +qb.dataset.free || 0;
    const input = $('#qty'), hint = $('#qty-hint'), min = table.length ? table[0].q : 1, max = table.length ? table[table.length - 1].q : 1;
    const draw = () => {
      let q = parseInt(input.value, 10) || min; const over = q > max; q = Math.max(min, Math.min(q, max));
      const r = table.find(x => x.q === q) || table[0];
      $('#price-now').textContent = brl(r.total);
      const full = $('#price-full'); full.hidden = !(r.full > r.total); full.textContent = r.full > r.total ? brl(r.full) : '';
      $('#price-each').textContent = q > 1 ? `${brl(r.each)} cada` : '';
      const sticky = $('#sticky-price'); if (sticky) sticky.textContent = brl(r.total);
      $$('.deal-steps li').forEach(li => li.classList.remove('on'));
      const on = $$('.deal-steps li').filter(li => +li.dataset.q <= q).pop(); if (on) on.classList.add('on');
      const next = table.find(x => x.q > q && x.pct > r.pct);
      if (over) hint.innerHTML = `O máximo é ${max} por pedido. Para quantidades maiores, veja o <a href="/loja/atacado">atacado</a>.`;
      else if (next) hint.textContent = `Leve mais ${next.q - q} e ganhe ${next.pct}% de desconto no pedido.`;
      else if (r.full > r.total) hint.textContent = `Você economiza ${brl(r.full - r.total)} (${r.pct}%).`;
      else hint.textContent = '';
      if (free) {
        const barEl = $('#free-bar'); barEl.hidden = false; $('#free-fill').style.width = Math.min(100, Math.round(r.total * 100 / free)) + '%';
        $('#free-text').textContent = r.free_missing > 0 ? `Faltam ${brl(r.free_missing)} para o frete grátis.` : 'Esse pedido tem frete grátis.';
      }
    };
    input.addEventListener('input', draw); input.addEventListener('change', () => { draw(); quoteRun && quoteRun(true); });
    draw();
  }

  // ───────── Barra fixa de compra no celular
  const cta = $('.shop-cta');
  if (cta && bar && 'IntersectionObserver' in window) {
    new IntersectionObserver(([e]) => { bar.hidden = e.isIntersecting; document.body.classList.toggle('has-sticky', !e.isIntersecting); }).observe(cta);
  }

  // ───────── Checkout: máscara de CEP, endereço pelo CEP, presente e retirada
  const cep = $('input[name=cep]');
  if (cep) cep.addEventListener('input', () => {
    const d = cep.value.replace(/\D/g, '').slice(0, 8);
    cep.value = d.length > 5 ? d.slice(0, 5) + '-' + d.slice(5) : d;
  });
  const more = $('#addr-more'), note = $('#cep-note');
  let cepSeen = '', cepSeq = 0;
  const fill = (name, value) => {
    const el = $(`[name=${name}]`); if (!el || !value) return;
    if (el.value && el.dataset.auto !== '1') return;
    el.value = value; el.dataset.auto = '1';
  };
  $$('#addr-more input, #addr-more select').forEach(el => el.addEventListener('input', () => { el.dataset.auto = '0'; }));
  const lookup = async () => {
    const d = (cep.value || '').replace(/\D/g, '');
    if (d.length !== 8 || d === cepSeen) return;
    cepSeen = d; const mine = ++cepSeq;
    // O endereço preenchido sozinho pertence ao CEP anterior: sai antes de buscar o novo.
    $$('#addr-more input, #addr-more select').forEach(el => { if (el.dataset.auto === '1') { el.value = ''; el.dataset.auto = '0'; } });
    if (more) more.hidden = false;
    if (note) note.textContent = 'Buscando o endereço…';
    try {
      const res = await fetch(`/loja/cep/${d}`); const a = await res.json();
      if (mine !== cepSeq) return;
      if (!res.ok) { if (note) note.textContent = (a.error || 'Não achamos esse CEP.') + ' Confira o CEP ou preencha o endereço à mão.'; return; }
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
    const pickup = r.value === 'retirada' && r.checked;
    $('#address').hidden = pickup;
    const doc = $('[data-need-envio]'); if (doc) doc.required = !pickup;   // CPF/CNPJ só é obrigatório quando há envio
  }));
  // Volta do servidor com erro: foco no primeiro campo marcado (ou no aviso, se o erro não é de um campo).
  const errs = $('#checkout-errors');
  if (errs) { const first = $('.checkout-fields [aria-invalid="true"]'); (first || errs).focus(); }
  const docField = $('input[name=document]');
  if (docField) docField.addEventListener('input', () => {        // máscara: 000.000.000-00 ou 00.000.000/0000-00 (o CNPJ novo aceita letras)
    const d = docField.value.toUpperCase().replace(/[^0-9A-Z]/g, '').slice(0, 14);
    const cpf = d.length <= 11 && /^\d*$/.test(d);
    const parts = cpf ? [[0, 3, ''], [3, 6, '.'], [6, 9, '.'], [9, 11, '-']]
                      : [[0, 2, ''], [2, 5, '.'], [5, 8, '.'], [8, 12, '/'], [12, 14, '-']];
    docField.value = parts.map(([a, b, sep]) => d.slice(a, b) ? sep + d.slice(a, b) : '').join('');
  });

  // ───────── Frete real (Melhor Envio): CEP → opções com preço, prazo e data. Produto mostra, carrinho guarda, checkout envia.
  let quoteRun = null;
  const box = $('#me-box') || $('#cart-ship') || $('[data-me-quote]');
  if (box) {
    const mode = box.id === 'me-box' ? 'checkout' : box.id === 'cart-ship' ? 'cart' : 'product';
    const input = mode === 'checkout' ? $('input[name=cep]') : $('.me-cep', box);
    const list = mode === 'checkout' ? $('#me-list') : $('.me-list', box);
    const hidden = $('#me-service'), etaEl = $('#cart-eta') || $('#me-eta');
    const handling = +box.dataset.handling || 0;
    let wanted = box.dataset.service || '', last = '', seq = 0, options = [];
    const hold = (name, value) => {            // no produto, a escolha viaja com o formulário de compra
      const form = $('#buy-form'); if (!form) return;
      let h = $('input[data-ship=' + name + ']', form);
      if (!h) { h = document.createElement('input'); h.type = 'hidden'; h.name = name; h.dataset.ship = name; form.append(h); }
      h.value = value;
    };
    const summary = o => {
      if (mode === 'product') {
        if (!o) return;
        hold('ship_cep', input.value.replace(/\D/g, '')); hold('ship_service', o.service);
        let note = $('.me-picked', box);
        if (!note) { note = document.createElement('p'); note.className = 'shop-fine me-picked'; note.setAttribute('role', 'status'); box.append(note); }
        note.textContent = `Frete escolhido: ${o.label} · ${o.free ? 'grátis' : brl(o.ship)} · chega ${day(window_(o, handling)[0])} a ${day(window_(o, handling)[1])}. Ele já vai marcado no carrinho.`;
        return;
      }
      if (!o) return;
      if (hidden) hidden.value = o.service;
      const ship = $('#sum-ship'), total = $('#sum-total'), s = $('#pay-stripe-total'), nm = $('#sum-ship-name'), nt = $('#sum-note');
      if (ship) ship.textContent = o.free ? 'grátis' : brl(o.ship);
      if (nm) nm.textContent = `(${o.label})`;
      if (total) total.textContent = brl(o.total);
      if (s) s.textContent = brl(o.total);
      if (nt) nt.remove();
      if (etaEl) etaEl.textContent = etaText(o, handling);
    };
    // Sem cotação válida (CEP incompleto, inexistente ou sem transportadora): o resumo volta ao estado sem frete.
    const neutral = () => {
      const ship = $('#sum-ship'), total = $('#sum-total'), s = $('#pay-stripe-total'), nm = $('#sum-ship-name');
      if (mode === 'product') { $$('input[data-ship]', $('#buy-form') || document).forEach(h => h.remove()); const n = $('.me-picked', box); if (n) n.remove(); return; }
      if (hidden) hidden.value = '';
      wanted = '';
      if (ship) ship.textContent = mode === 'cart' ? 'escolha acima' : 'calculado pelo CEP';
      if (nm) nm.textContent = '';
      if (total && total.dataset.neutral) { total.textContent = total.dataset.neutral; if (s) s.textContent = total.dataset.neutral; }
      if (etaEl) etaEl.textContent = '';
      if (mode === 'cart') fetch(box.dataset.save, { method: 'POST', headers: { 'X-CSRF-Token': token(), 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams({ limpar: '1' }) }).catch(() => {});
    };
    const save = async o => {
      if (mode !== 'cart') return;
      const body = new URLSearchParams({ cep: input.value.replace(/\D/g, ''), service: o.service });
      try { await fetch(box.dataset.save, { method: 'POST', headers: { 'X-CSRF-Token': token(), 'Content-Type': 'application/x-www-form-urlencoded' }, body }); } catch {}
    };
    const pick = (o, persist) => { wanted = String(o.service); summary(o); if (persist) save(o); };
    const draw = () => {
      list.textContent = '';
      const cheapest = options[0];
      const chosen = options.find(o => String(o.service) === wanted) || (mode === 'product' ? null : cheapest);
      options.forEach(o => {
        const row = document.createElement('label'); row.className = 'pay-opt me-opt';
        const text = document.createElement('span');
        const name = document.createElement('strong'); name.textContent = o.label;
        const small = document.createElement('small'); const [lo, hi] = window_(o, handling);
        small.textContent = `${days(o)} · chega ${day(lo)} a ${day(hi)}`;
        text.append(name, small);
        const price = document.createElement('b'); price.textContent = o.free ? 'Grátis' : brl(o.ship);
        {
          const r = document.createElement('input'); r.type = 'radio'; r.name = 'me_choice'; r.value = o.service; r.checked = chosen === o;
          r.addEventListener('change', () => { $$('.me-opt', list).forEach(l => l.classList.toggle('on', $('input', l).checked)); pick(o, true); });
          row.append(r);
          if (chosen === o) row.classList.add('on');
        }
        row.append(text, price); list.append(row);
      });
      if (mode === 'product') { if (chosen) pick(chosen, false); return; }
      if (chosen) { const first = String(chosen.service) !== (box.dataset.service || ''); pick(chosen, mode === 'cart' && first); }
    };
    const run = async force => {
      const d = (input.value || '').replace(/\D/g, '');
      if (d.length !== 8) { if (last) { last = ''; options = []; neutral(); if (mode !== 'product') list.textContent = ''; } if (mode === 'product' && d.length) list.innerHTML = '<p class="shop-fine">Digite o CEP com 8 números.</p>'; return; }
      if (d === last && !force) return;
      last = d; const mine = ++seq;
      list.innerHTML = '<p class="shop-fine">Calculando o frete…</p>';
      if (mode === 'checkout') box.hidden = false;
      try {
        const q = new URLSearchParams({ cep: d });
        if (mode === 'product') { q.set('slug', box.dataset.slug); q.set('qty', ($('#qty') || {}).value || 1); }
        const res = await fetch(box.dataset.url + '?' + q); const data = await res.json();
        if (mine !== seq) return;
        if (!res.ok || !data.options) {
          options = []; neutral();
          list.innerHTML = ''; const p = document.createElement('p'); p.className = 'shop-fine';
          p.textContent = data.fallback ? 'Não deu para calcular agora; tente de novo em instantes.' : (data.error || 'Não foi possível calcular.');
          list.append(p); return;
        }
        options = data.options; draw();
      } catch { if (mine === seq) { options = []; neutral(); last = ''; list.innerHTML = '<p class="shop-fine">Sem conexão. Tente de novo.</p>'; } }
    };
    quoteRun = run;
    const go = $('.me-go', box);
    if (input) {
      input.addEventListener('input', () => {
        if (mode !== 'checkout') { const x = input.value.replace(/\D/g, '').slice(0, 8); input.value = x.length > 5 ? x.slice(0, 5) + '-' + x.slice(5) : x; }
        run();
      });
      input.addEventListener('blur', () => run());
      input.addEventListener('keydown', e => { if (e.key === 'Enter' && mode !== 'checkout') { e.preventDefault(); run(true); } });
    }
    if (go) go.addEventListener('click', () => run(true));
    if (input && (mode === 'checkout' || mode === 'cart')) run();
  }

  // ───────── Copiar chave PIX (pedidos antigos)
  $$('[data-copy]').forEach(b => b.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($(b.dataset.copy).textContent); b.textContent = 'Copiado'; } catch {}
  }));
})();
