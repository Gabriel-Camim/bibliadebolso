// Caderno: escolher o tipo de bloco, inserir entre blocos, copiar o link e escolher a página de destino.
(function () {
  var add = document.getElementById('nb-add');
  if (add) {
    var form = add.querySelector('form');
    var home = add.parentNode, homeNext = add.nextSibling;
    var after = add.querySelector('[data-nb-after-field]');
    var title = add.querySelector('[data-nb-add-title]');
    var reset = add.querySelector('[data-nb-add-reset]');
    var sync = function () {
      var kind = (form.querySelector('input[name="kind"]:checked') || {}).value;
      add.querySelectorAll('.nb-field').forEach(function (f) {
        var on = f.dataset.for === kind;
        f.hidden = !on;
        f.querySelectorAll('textarea, input, select').forEach(function (el) { el.disabled = !on; });
      });
      var main = add.querySelector('.nb-field[data-for="' + kind + '"] textarea, .nb-field[data-for="' + kind + '"] input');
      if (main) main.required = true;
    };
    form.addEventListener('change', function (e) { if (e.target.name === 'kind') { sync(); var f = add.querySelector('.nb-field:not([hidden]) textarea, .nb-field:not([hidden]) input, .nb-field:not([hidden]) select'); if (f) f.focus(); } });
    sync();
    document.querySelectorAll('[data-nb-after]').forEach(function (btn) {
      btn.hidden = false;
      btn.addEventListener('click', function () {
        after.value = btn.dataset.nbAfter;
        btn.closest('.nb-gap').after(add);
        add.classList.add('is-inline');
        title.textContent = 'Inserir aqui';
        reset.hidden = false;
        var f = add.querySelector('.nb-field:not([hidden]) textarea, .nb-field:not([hidden]) input');
        if (f) f.focus();
      });
    });
    reset.addEventListener('click', function () {
      after.value = '';
      home.insertBefore(add, homeNext);
      add.classList.remove('is-inline');
      title.textContent = 'Adicionar ao fim da página';
      reset.hidden = true;
    });
  }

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
})();
