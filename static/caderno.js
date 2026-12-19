// Caderno: editor de texto da página (formatação, inserir marcação/passagem/trilha, salvar sozinho),
// copiar o link de leitura e escolher a página de destino nos formulários "Pôr numa página".
(function () {
  var copy = document.querySelector('[data-nb-copy]');
  if (copy) copy.addEventListener('click', function () {
    var src = document.querySelector('[data-nb-copy-src]');
    (navigator.clipboard ? navigator.clipboard.writeText(src.value) : Promise.reject()).then(function () {
      copy.textContent = 'Copiado';
    }, function () { src.select(); });
  });
  document.querySelectorAll('[data-nb-put]').forEach(function (form) {
    var pick = form.querySelector('[data-nb-page]');
    if (pick) pick.addEventListener('change', function () { form.action = pick.value; });
  });
  // um popover aberto fecha os outros e fecha ao clicar fora
  document.addEventListener('click', function (e) {
    document.querySelectorAll('details.nb-pop[open]').forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
  });

  var doc = document.querySelector('[data-nb-editor]');
  if (!doc) return;
  var title = document.querySelector('[data-nb-title]');
  var status = document.querySelector('[data-nb-status]');
  var toolbar = document.querySelector('[data-nb-toolbar]');
  var blockPick = toolbar.querySelector('[data-nb-block]');
  var revision = parseInt(doc.dataset.revision || '0', 10);
  var saved = null, timer = null, saving = false, again = false, blocked = false;
  var lastRange = null, lastPicked = null, pickedAt = 0;

  try { document.execCommand('defaultParagraphSeparator', false, 'p'); } catch (e) {}
  if (!doc.innerHTML.trim()) doc.innerHTML = '<p><br></p>';

  // ───────── salvar
  function serialize() {
    var copy = doc.cloneNode(true);
    copy.querySelectorAll('figure[data-embed]').forEach(function (f) {
      var bare = document.createElement('figure');
      bare.setAttribute('data-embed', f.dataset.embed);
      bare.setAttribute('data-ref', f.dataset.ref);
      f.replaceWith(bare);
    });
    return copy.innerHTML;
  }
  function state() { return (title ? title.textContent : '') + '\u0000' + serialize(); }
  function show(text, kind) { status.textContent = text; status.dataset.kind = kind || ''; }
  function schedule() {
    if (blocked) return;
    show('Salvando…', 'busy');
    clearTimeout(timer);
    timer = setTimeout(save, 900);
  }
  function save() {
    clearTimeout(timer);
    if (blocked) return Promise.resolve();
    var now = state();
    if (now === saved) { show('Salvo'); return Promise.resolve(); }
    if (saving) { again = true; return Promise.resolve(); }
    saving = true;
    show('Salvando…', 'busy');
    return fetch(doc.dataset.save, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': doc.dataset.csrf, 'Accept': 'application/json' },
      body: JSON.stringify({ content: serialize(), title: title ? title.textContent.trim() : '', revision: revision })
    }).then(function (r) {
      return r.json().then(function (data) {
        if (r.status === 409) { blocked = true; show(data.message, 'error'); return; }
        if (!r.ok || !data.ok) throw Error();
        revision = data.revision;
        saved = now;
        show('Salvo');
      });
    }).catch(function () {
      show('Não salvou. Tentando de novo…', 'error');
      setTimeout(schedule, 4000);
    }).then(function () {
      saving = false;
      if (again) { again = false; schedule(); }
    });
  }
  saved = state();
  doc.addEventListener('input', schedule);
  if (title) {
    title.addEventListener('input', schedule);
    title.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); doc.focus(); placeAtStart(doc.firstElementChild || doc); }
    });
  }
  window.addEventListener('beforeunload', function (e) {
    if (!blocked && state() !== saved) { save(); e.preventDefault(); e.returnValue = ''; }
  });
  document.addEventListener('visibilitychange', function () { if (document.hidden) save(); });

  // ───────── seleção e comandos
  function inDoc(node) { return node && (node === doc || doc.contains(node)); }
  document.addEventListener('selectionchange', function () {
    var sel = window.getSelection();
    if (sel.rangeCount && inDoc(sel.anchorNode)) {
      lastRange = sel.getRangeAt(0).cloneRange();
      // no celular, tocar num botão pode desfazer a seleção antes do clique: guarda o último trecho selecionado
      if (!lastRange.collapsed) { lastPicked = lastRange.cloneRange(); pickedAt = Date.now(); }
      refresh();
    }
  });
  function restore() {
    doc.focus({ preventScroll: true });
    if (lastRange) { var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(lastRange); }
  }
  function topBlock(node) {
    while (node && node.parentNode !== doc) node = node.parentNode;
    return node && node.parentNode === doc ? node : null;
  }
  function currentTag() {
    var sel = window.getSelection();
    var node = sel.rangeCount ? sel.anchorNode : null;
    while (node && node !== doc) {
      if (node.nodeType === 1 && /^(P|H2|H3|BLOCKQUOTE|LI)$/.test(node.nodeName)) return node.nodeName.toLowerCase();
      node = node.parentNode;
    }
    return 'p';
  }
  function refresh() {
    toolbar.querySelectorAll('[data-cmd]').forEach(function (b) {
      if (b.hasAttribute('aria-pressed')) {
        var on = false;
        try { on = document.queryCommandState(b.dataset.cmd); } catch (e) {}
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      }
    });
    var tag = currentTag();
    var sel = window.getSelection();
    var node = sel.rangeCount ? sel.anchorNode : null;
    var quote = false;
    while (node && node !== doc) { if (node.nodeName === 'BLOCKQUOTE') quote = true; node = node.parentNode; }
    blockPick.value = quote ? 'blockquote' : (tag === 'li' ? 'p' : tag);
  }
  function run(cmd, value) {
    restore();
    document.execCommand(cmd, false, value || null);
    cleanup();
    schedule();
    refresh();
  }
  toolbar.addEventListener('pointerdown', function (e) {
    var t = e.target.closest('button, summary');
    if (t && !t.closest('form')) e.preventDefault();       // não tira o foco do texto nem desfaz a seleção
  });
  toolbar.querySelectorAll('[data-cmd]').forEach(function (b) {
    b.addEventListener('mousedown', function (e) { e.preventDefault(); });
    b.addEventListener('click', function () { run(b.dataset.cmd); });
  });
  blockPick.addEventListener('change', function () {
    var want = blockPick.value;
    run('formatBlock', want === 'blockquote' && currentTagIsQuote() ? 'p' : want);
    doc.focus();
  });
  function currentTagIsQuote() {
    var node = lastRange ? lastRange.startContainer : null;
    while (node && node !== doc) { if (node.nodeName === 'BLOCKQUOTE') return true; node = node.parentNode; }
    return false;
  }

  // marca-texto: envolve a seleção em <mark data-tone>; "sem" desembrulha
  toolbar.querySelectorAll('[data-mark]').forEach(function (b) {
    b.addEventListener('mousedown', function (e) { e.preventDefault(); });
    b.addEventListener('click', function () {
      var tone = b.dataset.mark;
      var range = lastRange && !lastRange.collapsed ? lastRange
        : (lastPicked && Date.now() - pickedAt < 30000 ? lastPicked : null);
      if (!range && lastRange) range = wordAt(lastRange);
      b.closest('details').open = false;
      if (!range) { show('Selecione um trecho do texto e escolha a cor.', 'error'); return; }
      doc.focus({ preventScroll: true });
      var sel = window.getSelection();
      sel.removeAllRanges(); sel.addRange(range);
      var marks = Array.prototype.filter.call(doc.querySelectorAll('mark'), function (m) { return range.intersectsNode(m); });
      if (!tone) {
        marks.forEach(unwrap);
      } else {
        // um grifo por bloco: se a seleção atravessa parágrafos, grifa cada pedaço
        var blocks = Array.prototype.filter.call(doc.querySelectorAll('p, h2, h3, li, blockquote'), function (el) {
          return range.intersectsNode(el) && !el.querySelector('p, li');
        });
        if (!blocks.length) blocks = [null];
        var last = null;
        blocks.forEach(function (el) {
          var part = range.cloneRange();
          if (el) {
            var inner = document.createRange(); inner.selectNodeContents(el);
            if (part.compareBoundaryPoints(Range.START_TO_START, inner) < 0) part.setStart(inner.startContainer, inner.startOffset);
            if (part.compareBoundaryPoints(Range.END_TO_END, inner) > 0) part.setEnd(inner.endContainer, inner.endOffset);
          }
          if (part.collapsed || !part.toString().trim()) return;
          var frag = part.extractContents();
          if (frag.querySelectorAll) frag.querySelectorAll('mark').forEach(unwrap);
          var mark = document.createElement('mark');
          mark.setAttribute('data-tone', tone);
          mark.appendChild(frag);
          part.insertNode(mark);
          last = mark;
        });
        if (last) { var after = document.createRange(); after.setStartAfter(last); after.collapse(true); sel.removeAllRanges(); sel.addRange(after); }
      }
      lastPicked = null;
      doc.querySelectorAll('mark:empty').forEach(function (m) { m.remove(); });
      cleanup();
      schedule();
    });
  });
  function wordAt(range) {
    var node = range.startContainer, at = range.startOffset;
    if (node.nodeType !== 3) return null;
    var text = node.data, a = at, z = at;
    while (a > 0 && /[\wÀ-ÿ]/.test(text[a - 1])) a--;
    while (z < text.length && /[\wÀ-ÿ]/.test(text[z])) z++;
    if (a === z) return null;
    var r = document.createRange(); r.setStart(node, a); r.setEnd(node, z);
    return r;
  }
  function unwrap(el) {
    var parent = el.parentNode;
    while (el.firstChild) parent.insertBefore(el.firstChild, el);
    parent.removeChild(el);
  }

  // link
  var linkForm = toolbar.querySelector('[data-nb-link]');
  var linkPop = linkForm.closest('details');
  linkPop.addEventListener('toggle', function () {
    if (linkPop.open) { var a = anchorAtCaret(); linkForm.href.value = a ? a.getAttribute('href') : ''; linkForm.href.focus(); }
  });
  function anchorAtCaret() {
    var node = lastRange ? lastRange.startContainer : null;
    while (node && node !== doc) { if (node.nodeName === 'A') return node; node = node.parentNode; }
    return null;
  }
  linkForm.addEventListener('submit', function (e) {
    e.preventDefault();
    var href = linkForm.href.value.trim();
    if (!href) return;
    if (!/^https?:\/\//i.test(href) && !href.startsWith('/')) href = 'https://' + href;
    var existing = anchorAtCaret();
    if (existing) { existing.setAttribute('href', href); schedule(); }
    else if (lastRange && !lastRange.collapsed) run('createLink', href);
    else { restore(); document.execCommand('insertHTML', false, '<a href="' + href.replace(/"/g, '&quot;') + '">' + escapeHtml(href) + '</a>'); schedule(); }
    linkPop.open = false;
  });
  toolbar.querySelector('[data-nb-unlink]').addEventListener('click', function () {
    var a = anchorAtCaret();
    if (a) { unwrap(a); schedule(); }
    linkPop.open = false;
  });
  function escapeHtml(t) { var d = document.createElement('div'); d.textContent = t; return d.innerHTML; }

  // atalhos
  doc.addEventListener('keydown', function (e) {
    var mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); save(); return; }
    if (mod && e.key.toLowerCase() === 'k') { e.preventDefault(); linkPop.open = true; return; }
    if (e.key === ' ' && !mod) markdown(e);
  });
  // "# ", "## ", "- ", "1. ", "> " no começo da linha viram título, lista e citação
  function markdown(e) {
    var sel = window.getSelection();
    if (!sel.rangeCount || !sel.isCollapsed) return;
    var block = topBlock(sel.anchorNode);
    if (!block || block.nodeName !== 'P') return;
    var text = block.textContent;
    var caret = sel.anchorOffset;
    if (sel.anchorNode.nodeType !== 3 || caret !== text.length) return;
    var map = { '#': ['formatBlock', 'h2'], '##': ['formatBlock', 'h3'], '-': ['insertUnorderedList'], '*': ['insertUnorderedList'],
                '1.': ['insertOrderedList'], '>': ['formatBlock', 'blockquote'] };
    var hit = map[text];
    if (!hit) return;
    e.preventDefault();
    block.innerHTML = '<br>';
    placeAtStart(block);
    document.execCommand(hit[0], false, hit[1] || null);
    schedule();
    refresh();
  }
  function placeAtStart(el) {
    var r = document.createRange(); r.setStart(el, 0); r.collapse(true);
    var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
  }

  // colar: só o texto (os estilos de outros sites não entram)
  doc.addEventListener('paste', function (e) {
    var text = (e.clipboardData || window.clipboardData).getData('text/plain');
    if (text == null) return;
    e.preventDefault();
    var paras = text.replace(/\r\n/g, '\n').split(/\n{2,}/);
    if (paras.length === 1) document.execCommand('insertText', false, text);
    else document.execCommand('insertHTML', false, paras.map(function (p) { return '<p>' + escapeHtml(p).replace(/\n/g, '<br>') + '</p>'; }).join(''));
  });

  // arrumação: texto solto vira parágrafo; spans e estilos do navegador saem
  function cleanup() {
    Array.prototype.slice.call(doc.childNodes).forEach(function (n) {
      if (n.nodeType === 3 && n.data.trim()) { var p = document.createElement('p'); doc.insertBefore(p, n); p.appendChild(n); }
      else if (n.nodeType === 1 && n.nodeName === 'DIV' && !n.dataset.embed) { var q = document.createElement('p'); while (n.firstChild) q.appendChild(n.firstChild); n.replaceWith(q); }
    });
    doc.querySelectorAll('span, font').forEach(function (s) { if (!s.closest('figure[data-embed]')) unwrap(s); });
    doc.querySelectorAll('[style]').forEach(function (s) { if (!s.closest('figure[data-embed]')) s.removeAttribute('style'); });
    if (!doc.firstChild) doc.innerHTML = '<p><br></p>';
    ensureTrailing();
  }
  function ensureTrailing() {
    var last = doc.lastElementChild;
    if (!last || last.matches('figure[data-embed], hr')) { var p = document.createElement('p'); p.innerHTML = '<br>'; doc.appendChild(p); }
  }
  doc.addEventListener('input', function () { requestAnimationFrame(cleanup); });

  // tirar um embutido
  doc.addEventListener('click', function (e) {
    var x = e.target.closest('[data-embed-remove]');
    if (x) { e.preventDefault(); var fig = x.closest('figure'); var next = fig.nextElementSibling; fig.remove(); if (next) placeAtStart(next); cleanup(); schedule(); }
  });

  // ───────── inserir marcação, passagem ou resposta de trilha onde está o cursor
  var dialog = document.getElementById('nb-insert');
  var form = dialog.querySelector('[data-nb-insert]');
  var error = dialog.querySelector('[data-nb-insert-error]');
  function syncKind() {
    var kind = (form.querySelector('input[name="tipo"]:checked') || {}).value;
    form.querySelectorAll('.nb-field').forEach(function (f) { f.hidden = f.dataset.for !== kind; });
  }
  form.addEventListener('change', function (e) { if (e.target.name === 'tipo') { syncKind(); error.hidden = true; } });
  syncKind();
  document.querySelector('[data-nb-insert-open]').addEventListener('mousedown', function (e) { e.preventDefault(); });
  document.querySelector('[data-nb-insert-open]').addEventListener('click', function () {
    error.hidden = true;
    dialog.showModal();
    var field = form.querySelector('.nb-field:not([hidden]) input, .nb-field:not([hidden]) select');
    if (field) field.focus();
  });
  dialog.querySelector('[data-nb-insert-close]').addEventListener('click', function () { dialog.close(); });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var kind = (form.querySelector('input[name="tipo"]:checked') || {}).value;
    if (!kind) return;
    var value = form.elements[kind].value;
    var url = doc.dataset.embedUrl + '?tipo=' + encodeURIComponent(kind) + '&valor=' + encodeURIComponent(value);
    fetch(url, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data.ok) { error.textContent = data.message; error.hidden = false; return; }
        dialog.close();
        insertEmbed(data.html);
        if (kind === 'passagem') form.elements.passagem.value = '';
      })
      .catch(function () { error.textContent = 'Não deu para buscar agora. Tente de novo.'; error.hidden = false; });
  });
  function insertEmbed(markup) {
    var holder = document.createElement('div');
    holder.innerHTML = markup.trim();
    var fig = holder.firstElementChild;
    var block = lastRange ? topBlock(lastRange.startContainer) : null;
    if (block && block.nodeName === 'P' && !block.textContent.trim() && !block.querySelector('img')) block.replaceWith(fig);
    else if (block) block.after(fig);
    else doc.appendChild(fig);
    var next = fig.nextElementSibling;
    if (!next || next.matches('figure[data-embed], hr')) { next = document.createElement('p'); next.innerHTML = '<br>'; fig.after(next); }
    doc.focus({ preventScroll: true });
    placeAtStart(next);
    fig.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    schedule();
  }
  ensureTrailing();
})();
