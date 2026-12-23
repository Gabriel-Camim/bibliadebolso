/* Orações e comentários da campanha (etapa 11). Tudo funciona sem este arquivo (formulários comuns e ?aba=); ele só melhora:
   - abre a aba que o endereço pede (#comentarios, #comentario-12, #comentar, #oracao-7); se o item da âncora não está na
     página e o endereço não tem ?oracao= ou ?comentario=, pede a página de novo com ele (o servidor traz o item);
   - "Orei hoje", "Orei" e "Amém" sem recarregar (se a rede falhar, o formulário segue do jeito comum);
   - conta as letras da oração e do comentário;
   - "Só a igreja" desliga "Deixar outras pessoas compartilharem";
   - "Responder" põe o @ da pessoa no comentário;
   - "Ver mais orações" traz a próxima parte, com "Carregando…" e, se falhar, "As orações não carregaram." e "Tentar de novo";
   - "Ver comentários anteriores" põe os de antes no alto da lista do mesmo jeito.
   Um item que já está na página (a oração ou o comentário do link) não entra de novo. */
(() => {
  const root = document.querySelector("[data-ft]");
  if (!root) return;
  const tabOr = root.querySelector("#ft-aba-or");
  const tabCm = root.querySelector("#ft-aba-cm");

  function openFor(hash) {
    if (!hash) return;
    const cm = /^#(comentarios|comentar|comentario-\d+)$/.test(hash);
    const or = /^#(oracao-\d+|orar)$/.test(hash);
    if (!cm && !or) return;
    (cm ? tabCm : tabOr).checked = true;
    const target = document.getElementById(hash.slice(1));
    if (target && target.id !== "comentarios") target.scrollIntoView({ block: "center" });
    const item = /^#(oracao|comentario)-(\d+)$/.exec(hash);
    if (!target && item) {
      const url = new URL(location.href);
      if (url.searchParams.get(item[1]) === item[2]) return;      // o servidor já tentou: a pessoa não vê esse item
      url.searchParams.set(item[1], item[2]);
      location.replace(url.href);
    }
  }
  openFor(location.hash);
  window.addEventListener("hashchange", () => openFor(location.hash));

  const headers = { "X-Requested-With": "fetch", Accept: "application/json" };

  // Orei hoje, Orei numa oração, Amém num comentário
  root.addEventListener("submit", async event => {
    const form = event.target.closest("form[data-ft-toggle]");
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector("button");
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    let answer;
    try {
      const response = await fetch(form.action, { method: "POST", body: new FormData(form), headers, credentials: "same-origin" });
      answer = await response.json();
    } catch (problem) {
      form.submit();          // sem rede ou resposta estranha: o caminho comum, com a página de volta
      return;
    } finally {
      button.removeAttribute("aria-busy");
    }
    if (!answer.ok) {
      if (answer.login || answer.go) { location.href = answer.login || answer.go; return; }
      say(answer.message || "Não deu certo agora. Tente de novo.", true);
      return;
    }
    const text = form.querySelector("[data-ft-text]");
    if (form.hasAttribute("data-ft-today")) {
      button.setAttribute("aria-pressed", "true");
      button.disabled = true;
      if (text) text.textContent = "Você orou hoje";
      const people = root.querySelector("[data-ft-people]");
      if (people && answer.people_count) {
        people.replaceChildren();
        const strong = document.createElement("b");
        strong.textContent = answer.people_count;
        people.append(strong, ` ${answer.people_verb} por esta campanha.`);
      }
      say(answer.message, false);
      return;
    }
    button.setAttribute("aria-pressed", answer.on ? "true" : "false");
    if (text) text.textContent = form.dataset.label + (answer.count ? ` · ${answer.count}` : "");
  });

  // mensagens curtas (lidas pelo leitor de tela) no painel aberto
  function say(message, bad) {
    const pane = (tabCm && tabCm.checked) ? root.querySelector(".ft-cm") : root.querySelector(".ft-or");
    let box = pane.querySelector("[data-ft-say]");
    if (!box) {
      box = document.createElement("p");
      box.className = "ft-status";
      box.setAttribute("role", "status");
      box.setAttribute("data-ft-say", "");
      pane.prepend(box);
    }
    box.classList.toggle("bad", !!bad);
    box.textContent = message || "";
  }

  // contador de letras
  root.querySelectorAll("[data-ft-count-src]").forEach(area => {
    const help = area.parentElement.querySelector("[data-ft-count]");
    if (!help) return;
    const max = Number(help.dataset.max) || 500;
    const rest = help.textContent.replace(/^Até \d+ letras\.\s*/, "");
    const update = () => { help.textContent = `${area.value.length} de ${max}` + (rest ? `. ${rest}` : ""); };
    area.addEventListener("input", update);
    update();
  });

  // "Só a igreja" não se compartilha
  const share = root.querySelector("[data-ft-share]");
  const sync = () => {
    const onlyChurch = root.querySelector("[data-ft-vis][value=igreja]:checked");
    if (!share) return;
    share.disabled = !!onlyChurch;
    if (onlyChurch) share.checked = false;
  };
  root.querySelectorAll("[data-ft-vis]").forEach(radio => radio.addEventListener("change", sync));
  sync();

  // Responder: o @ da pessoa no comentário
  root.addEventListener("click", event => {
    const link = event.target.closest("[data-ft-reply]");
    if (!link) return;
    const area = root.querySelector("[data-ft-comment]");
    if (!area) return;
    event.preventDefault();
    const tag = `@${link.dataset.ftReply} `;
    if (!area.value.includes(tag.trim())) area.value = tag + area.value;
    area.focus();
    area.setSelectionRange(area.value.length, area.value.length);
    area.dispatchEvent(new Event("input"));
  });

  // Ver mais orações (no fim da lista) e Ver comentários anteriores (no alto)
  function pager({ list, status, button, url, loading, failed, place, next }) {
    if (!list || !status || !button) return;
    async function load() {
      status.classList.remove("bad");
      status.replaceChildren(document.createTextNode(loading));
      button.hidden = true;
      list.setAttribute("aria-busy", "true");
      try {
        const address = new URL(url, location.href);
        address.searchParams.set("antes", button.dataset.before);
        const response = await fetch(address, { headers, credentials: "same-origin" });
        if (!response.ok) throw new Error(String(response.status));
        const answer = await response.json();
        const box = document.createElement("template");
        box.innerHTML = answer.html;
        box.content.querySelectorAll(".ft-msg").forEach(item => { if (document.getElementById(item.id)) item.remove(); });
        const added = box.content.querySelectorAll(".ft-msg").length;
        if (place === "start") list.prepend(box.content); else list.append(box.content);
        status.replaceChildren();
        if (!next(answer, added)) button.remove(); else button.hidden = false;
      } catch (problem) {
        status.classList.add("bad");
        const text = document.createElement("span");
        text.textContent = failed;
        const again = document.createElement("button");
        again.type = "button";
        again.className = "fp-btn sec sm";
        again.textContent = "Tentar de novo";
        again.addEventListener("click", load);
        status.replaceChildren(text, again);
        again.focus();
      } finally {
        list.removeAttribute("aria-busy");
      }
    }
    button.addEventListener("click", event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      load();
    });
  }

  const more = root.querySelector("[data-ft-more]");
  pager({ list: root.querySelector("[data-ft-list]"), status: root.querySelector("[data-ft-status]"), button: more,
          url: root.dataset.moreUrl, loading: "Carregando orações…", failed: "As orações não carregaram.", place: "end", next: (answer, added) => {
    const left = Math.max(0, Number(more.dataset.left || 0) - added);
    if (!(answer.more && answer.last && left > 0)) return false;
    more.dataset.before = answer.last;
    more.dataset.left = String(left);
    more.textContent = `Ver mais ${left} ${left === 1 ? "oração" : "orações"}`;
    return true;
  } });

  const older = root.querySelector("[data-ft-older]");
  pager({ list: root.querySelector("[data-ft-comments]"), status: root.querySelector("[data-ft-older-status]"), button: older,
          url: root.dataset.olderUrl, loading: "Carregando comentários…", failed: "Os comentários não carregaram.", place: "start", next: answer => {
    if (!(answer.more && answer.first)) return false;
    older.dataset.before = answer.first;
    return true;
  } });
})();
