/* Folha única de Compartilhar. Qualquer botão com [data-share-sheet] (ou uma chamada a window.shareSheet({...}))
   abre as mesmas opções: publicar no meu feed, mandar por mensagem a um amigo, WhatsApp, copiar o link e os outros apps do aparelho.
   Atributos do botão: data-url (caminho do site), data-title, data-text, data-kind (rótulo do cartão, ex.: "Quiz do dia"),
   e opcionais data-post / data-verse / data-caderno (para o feed e a mensagem levarem o próprio item),
   data-message (texto que vai para fora, no WhatsApp e nos apps), data-prepare (POST que liga um link e devolve {url,title,text}),
   data-tag-source (cada canal leva ?de=whatsapp, ?de=link ou ?de=feed no link, para a contagem por origem das campanhas). */
(() => {
  const body = document.body;
  const logged = body.hasAttribute("data-logged");
  const community = body.hasAttribute("data-community");
  const origin = body.dataset.publicOrigin || location.origin;
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const say = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));
  const el = (tag, props = {}, ...kids) => { const node = Object.assign(document.createElement(tag), props); node.append(...kids.filter(k => k != null)); return node; };
  const AUDIENCES = [["amigos", "Amigos"], ["fof", "Amigos de amigos"], ["publico", "Público"], ["eu", "Só eu"]];

  let dialog;
  const close = () => dialog?.open && dialog.close();
  // Conta o compartilhamento para fora nas conquistas (só para quem entrou). Nunca atrapalha o compartilhar.
  const counted = (canal, path) => {
    if (!logged) return;
    try { fetch("/jornada/compartilhei", {method: "POST", keepalive: true, credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-CSRF-Token": csrf()}, body: JSON.stringify({canal, url: path})}).catch(() => {}); } catch {}
  };

  const absolute = path => { try { return new URL(path || location.pathname, origin).href; } catch { return origin; } };
  // Com data-tag-source, o link de cada canal leva a origem (?de=...), que a página conta por dia, sem saber quem foi.
  const tagged = (item, canal) => {
    if (!item.tag) return item.path;
    try { const u = new URL(item.path, location.origin); u.searchParams.set("de", canal); return u.pathname + u.search + u.hash; } catch { return item.path; }
  };
  const internal = path => { try { const u = new URL(path || location.pathname, location.origin); return u.origin === location.origin || u.origin === origin ? u.pathname + u.search + u.hash : null; } catch { return null; } };

  function messageLink(item) {
    const q = new URLSearchParams();
    if (item.post) q.set("post", item.post);
    else if (item.caderno) q.set("caderno", item.caderno);
    else if (item.verse) q.set("versiculo", item.verse);
    else { q.set("url", tagged(item, "feed")); q.set("titulo", item.title); if (item.text) q.set("texto", item.text.slice(0, 500)); q.set("tipo", item.kind); }
    return "/comunidade/mensagens?" + q;
  }

  async function publish(item, form) {
    const data = new FormData(form);
    data.set("csrf_token", csrf());
    if (item.post) { data.set("url", item.path); data.set("titulo", item.title); data.set("texto", item.text || ""); data.set("tipo", item.kind); }
    else if (item.verse) data.set("versiculo", item.verse);
    else { data.set("url", tagged(item, "feed")); data.set("titulo", item.title); data.set("texto", (item.text || "").slice(0, 500)); data.set("tipo", item.kind); }
    const button = form.querySelector("button[type=submit]");
    button.disabled = true; button.textContent = "Publicando…";
    try {
      const res = await fetch("/comunidade/compartilhar", {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch", "X-CSRF-Token": csrf()}});
      const out = await res.json().catch(() => ({}));
      if (!res.ok || !out.ok) throw new Error(out.message || (res.status === 403 ? "A comunidade não está disponível para a sua conta." : "Não consegui publicar agora."));
      close();
      say("Publicado no seu feed.");
    } catch (error) {
      button.disabled = false; button.textContent = "Publicar";
      form.querySelector(".ss-error").textContent = error.message;
    }
  }

  function open(item) {
    item.path = internal(item.url) || location.pathname;
    item.title = (item.title || document.title.split(" · ")[0] || "Bíblia de Bolso").trim().slice(0, 140);
    item.kind = (item.kind || "Do site").slice(0, 40);
    item.text = (item.text || "").trim();
    const link = absolute(tagged(item, "link"));
    const outside = (item.message || [item.title, item.text].filter(Boolean).join("\n")).trim();
    const outsideFull = outside + "\n\n" + link;
    const whatsapp = outside + "\n\n" + absolute(tagged(item, "whatsapp"));

    if (!dialog) {
      dialog = el("dialog", {className: "share-sheet", ariaLabel: "Compartilhar"});
      dialog.addEventListener("click", event => { if (event.target === dialog) close(); });
      body.append(dialog);
    }
    const head = el("header", {className: "ss-head"},
      el("div", {className: "ss-card"}, el("small", {textContent: item.kind}), el("strong", {textContent: item.title}), item.text ? el("span", {textContent: item.text}) : null),
      el("button", {type: "button", className: "ss-x", ariaLabel: "Fechar", textContent: "×", onclick: close}));

    const inside = el("section", {className: "ss-group"}, el("h2", {textContent: "Na Bíblia de Bolso"}));
    if (logged && community) {
      const feedForm = el("form", {className: "ss-feed", hidden: true});
      feedForm.append(
        el("label", {className: "visually-hidden", htmlFor: "ss-note", textContent: "Escreva algo junto"}),
        el("textarea", {id: "ss-note", name: "body", rows: 2, maxLength: 2000, placeholder: "Escreva algo junto (opcional)"}),
        el("div", {className: "ss-row"},
          el("label", {className: "ss-aud"}, "Quem vê ", el("select", {name: "audience"}, ...AUDIENCES.map(([v, t]) => el("option", {value: v, textContent: t})))),
          el("button", {type: "submit", className: "button primary small", textContent: "Publicar"})),
        el("p", {className: "ss-error", role: "alert"}));
      feedForm.addEventListener("submit", event => { event.preventDefault(); publish(item, feedForm); });
      const feedButton = el("button", {type: "button", className: "ss-opt", ariaExpanded: "false"},
        el("span", {className: "ss-ico ss-ico-feed", ariaHidden: "true"}), el("span", {}, el("b", {textContent: "Publicar no meu feed"}), el("small", {textContent: "Aparece para quem você escolher."})));
      feedButton.addEventListener("click", () => {
        feedForm.hidden = !feedForm.hidden;
        feedButton.setAttribute("aria-expanded", String(!feedForm.hidden));
        if (!feedForm.hidden) feedForm.querySelector("textarea").focus();
      });
      inside.append(feedButton, feedForm,
        el("a", {className: "ss-opt", href: messageLink(item)}, el("span", {className: "ss-ico ss-ico-dm", ariaHidden: "true"}),
          el("span", {}, el("b", {textContent: "Mandar por mensagem"}), el("small", {textContent: "Escolha um amigo e envie no chat."}))));
    } else if (!logged) {
      inside.append(el("a", {className: "ss-opt", href: "/entrar?next=" + encodeURIComponent(location.pathname + location.search)},
        el("span", {className: "ss-ico ss-ico-feed", ariaHidden: "true"}), el("span", {}, el("b", {textContent: "Entrar para publicar ou mandar a um amigo"}), el("small", {textContent: "Com conta, dá para pôr no seu feed e no chat."}))));
    } else inside.hidden = true;

    const copy = el("button", {type: "button", className: "ss-ext"}, el("span", {className: "ss-ico ss-ico-link", ariaHidden: "true"}), el("span", {textContent: "Copiar link"}));
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(item.copyText ? outsideFull : link); copy.lastChild.textContent = "Copiado"; counted("link", item.path); setTimeout(close, 700); }
      catch { prompt("Copie:", outsideFull); }
    });
    const external = el("section", {className: "ss-group"}, el("h2", {textContent: "Fora daqui"}),
      el("div", {className: "ss-exts"},
        el("a", {className: "ss-ext", href: "https://wa.me/?text=" + encodeURIComponent(whatsapp), target: "_blank", rel: "noopener", onclick: () => { counted("whatsapp", item.path); setTimeout(close, 300); }},
          el("span", {className: "ss-ico ss-ico-wa", ariaHidden: "true"}), el("span", {textContent: "WhatsApp"})),
        copy,
        typeof navigator.share === "function" ? (() => {
          const more = el("button", {type: "button", className: "ss-ext"}, el("span", {className: "ss-ico ss-ico-more", ariaHidden: "true"}), el("span", {textContent: "Outros apps"}));
          more.addEventListener("click", async () => { try { await navigator.share({title: item.title, text: outside, url: link}); counted("apps", item.path); close(); } catch {} });
          return more;
        })() : null));

    dialog.replaceChildren(head, inside, external);
    if (!dialog.open) dialog.showModal();
    (inside.hidden ? external : inside).querySelector("button, a")?.focus();
  }

  async function fromButton(button) {
    const d = button.dataset;
    let item = {url: d.url, title: d.title, text: d.text, kind: d.kind, post: d.post, verse: d.verse, caderno: d.caderno, message: d.message,
                tag: "tagSource" in d};
    if (d.prepare) {
      button.disabled = true;
      try {
        const res = await fetch(d.prepare, {method: "POST", credentials: "same-origin", headers: {"X-Requested-With": "fetch", "X-CSRF-Token": csrf()}, body: new URLSearchParams({csrf_token: csrf()})});
        if (!res.ok) throw new Error();
        item = {...item, ...(await res.json())};
      } catch { say("Não consegui preparar o link agora."); return; }
      finally { button.disabled = false; }
    }
    open(item);
  }

  window.shareSheet = open;
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-share-sheet]");
    if (!button) return;
    event.preventDefault();
    button.closest("details")?.removeAttribute("open");
    fromButton(button);
  });
})();
