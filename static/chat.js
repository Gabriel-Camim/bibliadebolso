// Conversa entre amigos: envia sem recarregar, pergunta por novidades enquanto a aba está aberta e rola para o fim.
(function () {
  var box = document.querySelector('.dm-thread');
  if (!box) return;
  var list = box.querySelector('.dm-msgs');
  var form = box.querySelector('.dm-compose');
  var last = parseInt(box.dataset.last || '0', 10);
  var busy = false;
  var wait = 4000;

  function toEnd(smooth) {
    // rola até o fim da página: o campo de escrever fica no lugar dele, sem cobrir a última mensagem
    var cover = form ? form.offsetHeight + (parseFloat(getComputedStyle(form).bottom) || 0) : 0;
    var bottom = list.getBoundingClientRect().bottom + window.scrollY;
    window.scrollTo({ top: Math.max(0, bottom - window.innerHeight + cover + 12), behavior: smooth ? 'smooth' : 'auto' });
  }
  function nearEnd() {
    return window.innerHeight + window.scrollY > document.body.scrollHeight - 220;
  }
  function add(html) {
    if (!html) return;
    var empty = list.querySelector('.dm-empty');
    if (empty) empty.remove();
    var tmp = document.createElement('ol');
    tmp.innerHTML = html;
    Array.prototype.slice.call(tmp.children).forEach(function (li) {
      if (!document.getElementById(li.id)) list.appendChild(li);
    });
  }
  function gone(ids) {
    (ids || []).forEach(function (id) {
      var li = document.getElementById('m' + id);
      if (li && !li.classList.contains('is-gone')) {
        li.classList.add('is-gone');
        li.querySelector('.dm-bubble').innerHTML = '<em>Mensagem apagada</em>';
        var opt = li.querySelector('.dm-opt');
        if (opt) opt.remove();
      }
    });
  }

  function poll() {
    if (document.hidden || busy) return schedule();
    fetch(box.dataset.poll + '?depois=' + last, { headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (data) {
          var stick = nearEnd();
          if (data.html) { add(data.html); wait = 3000; } else { wait = Math.min(wait + 1000, 12000); }
          last = Math.max(last, data.last || 0);
          gone(data.deleted);
          if (data.html && stick) toEnd(true);
        }
      })
      .catch(function () { wait = 15000; })
      .then(schedule);
  }
  var timer;
  function schedule() { clearTimeout(timer); timer = setTimeout(poll, wait); }
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { wait = 3000; poll(); } });

  if (form) {
    var area = form.querySelector('textarea');
    var grow = function () { area.style.height = 'auto'; area.style.height = Math.min(area.scrollHeight, 180) + 'px'; };
    area.addEventListener('input', grow);
    area.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && window.matchMedia('(pointer: fine)').matches) {
        e.preventDefault();
        form.requestSubmit();
      }
    });
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (busy) return;
      var data = new FormData(form);
      var attach = form.querySelector('.dm-attach');
      if (!String(data.get('body') || '').trim() && !attach) return;
      data.append('depois', last);
      busy = true;
      form.classList.add('is-sending');
      fetch(form.action, { method: 'POST', body: data, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (res) {
          if (!res.ok) { alertLine(res.message); return; }
          add(res.html);
          last = Math.max(last, res.last || 0);
          area.value = ''; grow();
          if (attach) {
            attach.remove();
            area.required = true;
            area.placeholder = 'Escreva uma mensagem';
            history.replaceState(null, '', location.pathname);
          }
          toEnd(true);
        })
        .catch(function () { alertLine('Não deu para enviar agora. Confira a conexão e tente de novo.'); })
        .then(function () { busy = false; form.classList.remove('is-sending'); area.focus(); });
    });
  }

  function alertLine(text) {
    var p = form.querySelector('.dm-error') || document.createElement('p');
    p.className = 'dm-error';
    p.setAttribute('role', 'alert');
    p.textContent = text;
    form.prepend(p);
    setTimeout(function () { p.remove(); }, 6000);
  }

  // Apagar a própria mensagem sem recarregar.
  list.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-dm-delete]');
    if (!btn) return;
    e.preventDefault();
    var f = btn.form;
    var data = new FormData(f);
    data.append('acao', 'apagar');
    fetch(f.action, { method: 'POST', body: data, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
      .then(function (r) { if (r.ok) gone([data.get('mensagem')]); });
  });

  // Citar: procurar no acervo do site e anexar à mensagem como cartão.
  var cite = document.getElementById('dm-cite');
  if (form && cite) {
    var q = cite.querySelector('[data-cite-q]');
    var types = cite.querySelector('[data-cite-types]');
    var out = cite.querySelector('[data-cite-list]');
    var kind = 'tudo', timer2 = null, asked = 0;
    function node(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
    function attach(item) {
      var old = form.querySelector('.dm-attach');
      if (old) old.remove();
      var box = node('div', 'dm-attach');
      var fields = item.post ? { post: item.post } : item.verse ? { versiculo: item.verse } : item.caderno ? { caderno: item.caderno }
        : { url: item.url, titulo: item.title, texto: item.text, tipo: item.label, img: item.img || '' };
      Object.keys(fields).forEach(function (k) { var i = node('input'); i.type = 'hidden'; i.name = k; i.value = fields[k]; box.appendChild(i); });
      var label = node('span'); label.appendChild(node('small', null, 'Citando · ' + item.label)); label.appendChild(document.createTextNode(item.title));
      var x = node('a', null, '×'); x.href = '#'; x.setAttribute('aria-label', 'Tirar a citação');
      x.addEventListener('click', function (e) { e.preventDefault(); box.remove(); area.required = true; area.placeholder = 'Escreva uma mensagem'; });
      box.appendChild(label); box.appendChild(x);
      form.insertBefore(box, form.querySelector('[data-cite-open]'));
      area.required = false;
      area.placeholder = 'Escreva algo junto (opcional)';
      cite.close();
      area.focus();
    }
    function render(items) {
      out.replaceChildren();
      if (!items.length) { out.appendChild(node('li', 'dm-cite-empty', q.value ? 'Nada encontrado com essas palavras.' : 'Digite para procurar.')); return; }
      items.forEach(function (item) {
        var li = node('li'), b = node('button', 'dm-cite-item');
        b.type = 'button';
        if (item.img) { var im = node('img'); im.src = item.img; im.alt = ''; im.loading = 'lazy'; b.appendChild(im); }
        var t = node('span'); t.appendChild(node('small', null, item.label)); t.appendChild(node('strong', null, item.title));
        if (item.text) t.appendChild(node('span', null, item.text));
        b.appendChild(t);
        b.addEventListener('click', function () { attach(item); });
        li.appendChild(b); out.appendChild(li);
      });
    }
    function search() {
      var mine = ++asked;
      out.setAttribute('aria-busy', 'true');
      fetch(cite.dataset.search + '?q=' + encodeURIComponent(q.value.trim()) + '&tipo=' + kind, { credentials: 'same-origin' })
        .then(function (r) { return r.ok ? r.json() : { items: [] }; })
        .then(function (data) {
          if (mine !== asked) return;
          out.removeAttribute('aria-busy');
          if (!types.children.length && data.types) {
            data.types.forEach(function (pair) {
              var k = pair[0], c = node('button', 'dm-cite-type', pair[1]); c.type = 'button'; c.setAttribute('role', 'radio');
              c.setAttribute('aria-checked', String(k === kind)); c.dataset.kind = k;
              c.addEventListener('click', function () {
                kind = k;
                Array.prototype.forEach.call(types.children, function (o) { o.setAttribute('aria-checked', String(o === c)); });
                search();
              });
              types.appendChild(c);
            });
          }
          render(data.items || []);
        })
        .catch(function () { out.replaceChildren(node('li', 'dm-cite-empty', 'Não deu para procurar agora.')); });
    }
    q.addEventListener('input', function () { clearTimeout(timer2); timer2 = setTimeout(search, 220); });
    form.querySelector('[data-cite-open]').addEventListener('click', function () { cite.showModal(); q.focus(); search(); });
    cite.querySelector('[data-cite-close]').addEventListener('click', function () { cite.close(); });
    cite.addEventListener('click', function (e) { if (e.target === cite) cite.close(); });
  }

  toEnd(false);
  schedule();
})();
