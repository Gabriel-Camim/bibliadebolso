/* Carrinho em painel lateral: abre sem sair da página. O conteúdo é a própria página do carrinho (mesmo servidor,
   mesmos cálculos e frete por CEP), mostrada num quadro. Sem JavaScript, o botão continua sendo um link normal. */
(function () {
  'use strict';
  var ADD = '/loja/carrinho/adicionar';
  var drawer, frame, closeBtn, opener, built = false;

  function build() {
    if (built) return;
    built = true;
    drawer = document.createElement('div');
    drawer.className = 'cart-drawer';
    drawer.hidden = true;
    drawer.innerHTML =
      '<div class="cart-drawer-back" data-cart-close></div>' +
      '<section class="cart-drawer-panel" role="dialog" aria-modal="true" aria-label="Seu carrinho">' +
      '<header><strong>Seu carrinho</strong>' +
      '<a class="cart-drawer-full" href="/loja/carrinho">Abrir em tela cheia</a>' +
      '<button type="button" class="cart-drawer-x" data-cart-close aria-label="Fechar o carrinho">×</button></header>' +
      '<iframe title="Carrinho de compras" loading="lazy"></iframe></section>';
    document.body.appendChild(drawer);
    frame = drawer.querySelector('iframe');
    closeBtn = drawer.querySelector('.cart-drawer-x');
    drawer.addEventListener('click', function (e) { if (e.target.closest('[data-cart-close]')) close(); });
    document.addEventListener('keydown', function (e) {
      if (!drawer.hidden && e.key === 'Escape') { e.preventDefault(); close(); }
      else if (!drawer.hidden && e.key === 'Tab') trap(e);
    });
  }

  // Mantém o Tab dentro do painel: botões do cabeçalho e o quadro do carrinho.
  function trap(e) {
    var items = [drawer.querySelector('.cart-drawer-full'), closeBtn, frame];
    var at = items.indexOf(document.activeElement);
    if (e.shiftKey && at <= 0) { e.preventDefault(); items[items.length - 1].focus(); }
    else if (!e.shiftKey && at === items.length - 1) { e.preventDefault(); items[0].focus(); }
  }

  function open(from) {
    build();
    opener = from || document.activeElement;
    frame.src = '/loja/carrinho?painel=1&t=' + Date.now();
    drawer.hidden = false;
    document.documentElement.classList.add('cart-open');
    closeBtn.focus();
  }

  function close() {
    if (!drawer || drawer.hidden) return;
    drawer.hidden = true;
    document.documentElement.classList.remove('cart-open');
    frame.removeAttribute('src');
    if (opener && opener.focus) opener.focus();
  }

  function setCount(n) {
    document.querySelectorAll('.cart-badge').forEach(function (b) {
      if (n > 0) b.textContent = n; else b.remove();
    });
    var fab = document.querySelector('.cart-fab');
    if (fab) fab.setAttribute('aria-label', 'Carrinho' + (n ? ', ' + n + (n === 1 ? ' item' : ' itens') : ''));
  }

  window.addEventListener('message', function (e) {
    if (e.origin !== location.origin || !e.data) return;
    if (e.data.type === 'biblia-cart') setCount(+e.data.count || 0);
    else if (e.data.type === 'biblia-cart-close') close();
  });

  document.addEventListener('click', function (e) {
    var a = e.target.closest('a.cart-fab, a[data-cart-open]');
    if (!a || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    open(a);
  });

  // "Adicionar ao carrinho" na loja: soma o item e abre o painel, sem recarregar a página.
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form.matches || !form.matches('form[action="' + ADD + '"]') || e.defaultPrevented) return;
    var who = e.submitter;
    if (who && who.name === 'go' && who.value === 'checkout') return;          // "Comprar agora" segue para a finalização
    if (!window.fetch || !window.FormData) return;
    e.preventDefault();
    var data = new FormData(form);
    if (who && who.name) data.set(who.name, who.value);
    fetch(ADD, { method: 'POST', body: data, credentials: 'same-origin', headers: { 'X-Cart-Panel': '1', 'Accept': 'application/json' } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (j) { setCount(j.count); open(who || form); })
      .catch(function () { form.submit(); });
  });
})();
