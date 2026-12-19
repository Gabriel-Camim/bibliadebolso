// Mapa de eventos (MapLibre). Modos: list (mapa + lista), pick (marcar o local ao criar), view (um evento).
(() => {
  const root = document.querySelector("[data-events-map]");
  const share = document.querySelector("[data-ev-share]");
  if (share) share.addEventListener("click", async () => {
    const data = {title: share.dataset.title, url: share.dataset.url};
    try { if (navigator.share) { await navigator.share(data); return; } } catch { return; }
    try { await navigator.clipboard.writeText(data.url); share.textContent = "Link copiado"; } catch { prompt("Copie o link:", data.url); }
  });
  document.querySelectorAll("[data-mode]").forEach(r => r.addEventListener("change", sync));
  // Evento que se repete: o número de datas só aparece com uma frequência escolhida.
  const repeat = document.querySelector("[data-ev-repeat]"), count = document.querySelector("[data-ev-repeat-count]");
  if (repeat && count) repeat.addEventListener("change", () => { count.hidden = !repeat.value; });
  function sync() {
    const online = (document.querySelector("[data-mode]:checked") || {}).value === "online";
    document.querySelectorAll("[data-presencial]").forEach(el => { el.hidden = online; });
    document.querySelectorAll("[data-online-only]").forEach(el => { el.hidden = !online; });
    document.querySelectorAll("[data-presencial] input[name=place]").forEach(el => { el.required = !online; });
    if (!online && window.__evMap) setTimeout(() => window.__evMap.resize(), 50);
  }
  if (document.querySelector("[data-mode]")) sync();
  // Formulário em passos: o mapa só mede o tamanho quando o passo "Onde" aparece; o último passo mostra o resumo.
  const stepForm = document.querySelector("form.ev-steps");
  if (stepForm) stepForm.addEventListener("step-change", e => {
    if (window.__evMap && e.detail.step.contains(document.querySelector("[data-events-map]"))) setTimeout(() => window.__evMap.resize(), 30);
    const review = e.detail.step.querySelector("[data-ev-review]");
    if (review) {
      const f = stepForm.elements, val = n => (f[n] && f[n].value || "").trim();
      const pick = n => { const el = f[n]; return el && el.selectedIndex >= 0 ? el.options[el.selectedIndex].text : ""; };
      const online = (stepForm.querySelector("[data-mode]:checked") || {}).value === "online";
      const date = val("date") ? new Date(val("date") + "T12:00").toLocaleDateString("pt-BR", {weekday: "long", day: "numeric", month: "long"}) : "";
      const rows = [["Evento", val("title")], ["Tipo", pick("category")], ["Organizado por", f.group ? pick("group") : ""],
        ["Quando", [date, val("time") && "às " + val("time"), val("end_time") && "até " + val("end_time")].filter(Boolean).join(" ")],
        ["Onde", online ? "Online" + (val("live_url") ? " · transmissão já definida" : " · link da transmissão depois") : [val("place"), val("address")].filter(Boolean).join(" · ")],
        ["Endereço", online ? "" : ((stepForm.querySelector("input[name=privacy]:checked") || {}).value === "confirmados" ? "Só para quem confirmar presença" : "Visível para todos")],
        ["Repete", val("repeat") ? `${pick("repeat")}, ${val("repeat_count")} datas` : ""], ["Vagas", val("capacity") || "Sem limite"]];
      review.replaceChildren(...rows.filter(r => r[1]).flatMap(([k, v]) => { const dt = document.createElement("dt"), dd = document.createElement("dd"); dt.textContent = k; dd.textContent = v; return [dt, dd]; }));
    }
  });
  const play = document.querySelector(".sp-embed .sp-play");
  if (play) play.addEventListener("click", () => {
    const box = play.closest(".sp-embed");
    const frame = Object.assign(document.createElement("iframe"), {src: box.dataset.embed + "?autoplay=1", allow: "autoplay; encrypted-media; picture-in-picture; fullscreen", allowFullscreen: true, title: "Transmissão"});
    box.replaceChildren(frame);
  });
  // Calendário: trocar um filtro já aplica, sem recarregar (o botão Aplicar fica para quem está sem JS e para fechar o painel)
  const auto = document.querySelector("[data-ev-autosubmit]");
  if (auto) auto.addEventListener("change", e => { if (e.target.matches("select, input[type=checkbox]")) auto.requestSubmit ? auto.requestSubmit() : auto.submit(); });
  if (!root || !window.maplibregl) return;

  const mode = root.dataset.mode;
  const note = document.querySelector("[data-ev-note]");
  const say = text => { if (note) note.textContent = text || ""; };
  const BRAZIL = [-52.5, -14.5];
  const style = root.dataset.style || {version: 8, sources: {base: {type: "raster", tiles: [root.dataset.tiles], tileSize: 256, maxzoom: 19, attribution: root.dataset.attribution}},
    layers: [{id: "base", type: "raster", source: "base"}]};
  const lat0 = parseFloat(root.dataset.lat), lng0 = parseFloat(root.dataset.lng);
  const hasPoint = Number.isFinite(lat0) && Number.isFinite(lng0);
  const map = new maplibregl.Map({container: root, style, center: hasPoint ? [lng0, lat0] : BRAZIL, zoom: hasPoint ? (mode === "view" ? 14 : 15) : 3.6,
    attributionControl: {compact: true}, cooperativeGestures: mode !== "pick" && matchMedia("(pointer:coarse)").matches});
  window.__evMap = map;
  map.addControl(new maplibregl.NavigationControl({showCompass: false}), "top-right");

  const pinEl = cat => { const b = document.createElement("button"); b.type = "button"; b.className = "pin"; b.dataset.cat = cat || ""; b.setAttribute("aria-label", "Evento"); return b; };
  const csrf = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  async function search(input) {
    const q = input.value.trim();
    if (q.length < 3) { say("Digite pelo menos 3 letras."); return null; }
    say("Buscando…");
    try {
      const r = await fetch(`${root.dataset.geocode}?q=${encodeURIComponent(q)}`, {headers: {Accept: "application/json"}});
      const j = await r.json();
      if (!j.results || !j.results.length) { say(j.error || "Não encontrei esse endereço. Tente a cidade ou marque direto no mapa."); return null; }
      say(""); return j.results[0];
    } catch { say("Não consegui buscar agora. Marque o local direto no mapa."); return null; }
  }
  const searchInput = document.querySelector("[data-ev-search]");
  const goBtn = document.querySelector("[data-ev-go]");

  if (mode === "view") {
    const exact = root.dataset.exact === "1";
    if (exact) { new maplibregl.Marker({element: pinEl(""), anchor: "bottom"}).setLngLat([lng0, lat0]).addTo(map); }
    else map.on("load", () => {
      const ring = [], r = 1000, dLat = r / 111320, dLng = r / (111320 * Math.cos(lat0 * Math.PI / 180));
      for (let i = 0; i <= 48; i++) { const a = i / 48 * 2 * Math.PI; ring.push([lng0 + dLng * Math.cos(a), lat0 + dLat * Math.sin(a)]); }
      map.addSource("area", {type: "geojson", data: {type: "Feature", geometry: {type: "Polygon", coordinates: [ring]}}});
      map.addLayer({id: "area-fill", type: "fill", source: "area", paint: {"fill-color": "#9a7a2e", "fill-opacity": 0.22}});
      map.addLayer({id: "area-line", type: "line", source: "area", paint: {"line-color": "#9a7a2e", "line-width": 2}});
      map.setZoom(12.6);
    });
    return;
  }

  if (mode === "pick") {
    const latIn = document.querySelector("[data-ev-lat]"), lngIn = document.querySelector("[data-ev-lng]"), hint = document.querySelector("[data-ev-hint]");
    const marker = new maplibregl.Marker({element: pinEl(""), draggable: true, anchor: "bottom"});
    const put = (lng, lat) => {
      marker.setLngLat([lng, lat]).addTo(map);
      latIn.value = lat.toFixed(6); lngIn.value = lng.toFixed(6);
      latIn.dispatchEvent(new Event("change", {bubbles: true}));
      if (hint) hint.textContent = "Local marcado. Arraste o pino para ajustar.";
    };
    if (hasPoint) put(lng0, lat0);
    // Rascunho recuperado: recoloca o pino onde a pessoa tinha marcado
    root.closest("form")?.addEventListener("draft-restored", () => {
      const la = parseFloat(latIn.value), ln = parseFloat(lngIn.value);
      if (Number.isFinite(la) && Number.isFinite(ln)) { put(ln, la); map.jumpTo({center: [ln, la], zoom: 15}); }
    });
    map.on("click", e => put(e.lngLat.lng, e.lngLat.lat));
    marker.on("dragend", () => { const p = marker.getLngLat(); put(p.lng, p.lat); });
    const go = async () => { const hit = await search(searchInput); if (hit) { map.flyTo({center: [hit.lng, hit.lat], zoom: 16}); put(hit.lng, hit.lat); } };
    goBtn && goBtn.addEventListener("click", go);
    searchInput && searchInput.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); go(); } });
    return;
  }

  // ───────── list
  const list = document.querySelector("[data-ev-list]");
  const filters = document.querySelector("[data-ev-filters]");
  const markers = [];
  let timer = null, seq = 0, first = true;
  const clearMarkers = () => { while (markers.length) markers.pop().remove(); };
  function renderList(pins) {
    list.replaceChildren();
    pins = pins.concat(window.__evOnline || []);
    if (!pins.length) { const li = document.createElement("li"); li.className = "ev-empty"; li.textContent = "Nenhum evento nesta região. Afaste o mapa ou crie o primeiro."; list.append(li); return; }
    for (const p of pins) {
      const li = document.createElement("li"), a = document.createElement("a");
      a.href = p.url;
      const w = document.createElement("span"); w.className = "ev-when"; w.textContent = p.when;
      const t = document.createElement("strong"); t.textContent = p.title;
      const m = document.createElement("span"); m.className = "ev-meta"; m.textContent = (p.online ? "Online" : p.place) + (p.by ? ` · por ${p.by}` : "") + (p.going ? ` · ${p.going} confirmado${p.going === 1 ? "" : "s"}` : "");
      a.append(w, t, m); li.append(a); li.dataset.id = p.id; list.append(li);
    }
  }
  function renderPins(pins) {
    clearMarkers();
    for (const p of pins) {
      const el = pinEl(p.cat);
      const card = document.createElement("div"); card.className = "pop";
      const t = document.createElement("strong"); t.textContent = p.title;
      const w = document.createElement("span"); w.textContent = `${p.when} · ${p.place}`;
      const a = document.createElement("a"); a.href = p.url; a.textContent = "Ver evento";
      card.append(t, w, a);
      markers.push(new maplibregl.Marker({element: el, anchor: "bottom"}).setLngLat([p.lng, p.lat]).setPopup(new maplibregl.Popup({offset: 30, closeButton: false}).setDOMContent(card)).addTo(map));
    }
  }
  async function load(fit) {
    const mine = ++seq, b = map.getBounds();
    const q = new URLSearchParams(new FormData(filters));
    q.set("w", b.getWest()); q.set("s", b.getSouth()); q.set("e", b.getEast()); q.set("n", b.getNorth());
    if (fit) { q.delete("w"); q.delete("s"); q.delete("e"); q.delete("n"); }
    try {
      const r = await fetch(`${root.dataset.data}?${q}`, {headers: {Accept: "application/json"}});
      if (!r.ok) throw Error();
      const {pins, online} = await r.json();
      if (mine !== seq) return;
      window.__evOnline = online || [];
      renderPins(pins); renderList(pins);
      const total = pins.length + window.__evOnline.length;
      say(total ? `${total} evento${total === 1 ? "" : "s"} ${fit ? "no total" : "nesta região"}.` : "");
      if (fit && pins.length) {
        const bounds = new maplibregl.LngLatBounds();
        pins.forEach(p => bounds.extend([p.lng, p.lat]));
        map.fitBounds(bounds, {padding: 60, maxZoom: 12, duration: 0});
      }
    } catch { say("Não consegui carregar os eventos agora."); }
  }
  const later = () => { clearTimeout(timer); timer = setTimeout(() => load(false), 350); };
  map.on("load", () => { load(true).then(() => { first = false; map.on("moveend", later); }); });
  filters.addEventListener("change", () => load(false));
  const words = filters.querySelector("input[name=q]");
  words && words.addEventListener("input", later);
  filters.addEventListener("submit", e => e.preventDefault());
  const go = async () => { const hit = await search(searchInput); if (hit) map.flyTo({center: [hit.lng, hit.lat], zoom: 12}); };
  goBtn && goBtn.addEventListener("click", go);
  searchInput && searchInput.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); go(); } });
  const near = document.querySelector("[data-ev-near]");
  near && near.addEventListener("click", () => {
    if (!navigator.geolocation) { say("Seu navegador não informa a localização."); return; }
    say("Procurando você…");
    navigator.geolocation.getCurrentPosition(pos => { say(""); map.flyTo({center: [pos.coords.longitude, pos.coords.latitude], zoom: 11}); },
      () => say("Não consegui sua localização. Busque por cidade."), {timeout: 8000, maximumAge: 600000});
  });
})();

// Convidar amigos: filtro por nome na lista.
(() => {
  const filter = document.querySelector("[data-invite-filter]");
  if (!filter) return;
  const fold = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  filter.addEventListener("input", () => {
    const wanted = fold(filter.value.trim());
    filter.closest("form").querySelectorAll(".ev-friend-list li").forEach(li => { li.hidden = !!wanted && !fold(li.dataset.name || "").includes(wanted); });
  });
})();

// Calendário e Minha agenda sem recarregar a página: ‹ › Hoje, dias, filtros e "Limpar" buscam a página nova por fetch e trocam
// só os blocos marcados com data-swap. A URL muda (voltar/avançar funcionam), o scroll fica onde estava, o foco volta para o
// botão equivalente e o mês novo é anunciado para leitores de tela. Sem JavaScript os links levam direto ao calendário (#calendario).
(() => {
  if (!document.querySelector("[data-swap-announce]") || !window.fetch || !window.DOMParser || !history.pushState) return;
  const live = document.querySelector("[data-swap-live]");
  const form = document.querySelector("form[data-swap-form]");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let ctl = null;
  const sameDoc = url => { const u = new URL(url, location.href); return u.origin === location.origin && u.pathname === location.pathname; };

  async function go(url, {push = true, key = "", to = ""} = {}) {
    if (ctl) ctl.abort();
    ctl = new AbortController();
    const regions = [...document.querySelectorAll("[data-swap]")];
    regions.forEach(el => el.setAttribute("aria-busy", "true"));
    try {
      const r = await fetch(url, {signal: ctl.signal, credentials: "same-origin", headers: {Accept: "text/html"}});
      if (!r.ok || !sameDoc(r.url)) throw new Error("http");
      const doc = new DOMParser().parseFromString(await r.text(), "text/html");
      const y = window.scrollY;
      for (const el of document.querySelectorAll("[data-swap]")) {
        const fresh = doc.querySelector(`[data-swap="${el.dataset.swap}"]`);
        if (fresh) el.replaceWith(document.importNode(fresh, true));
      }
      // Campos do formulário de filtros acompanham a página nova. Só o texto que a pessoa está digitando agora fica como está,
      // e nem ele ao voltar/avançar no histórico: aí todos os campos precisam bater com os resultados mostrados.
      const freshForm = doc.querySelector("form[data-swap-form]");
      if (form && freshForm) for (const el of form.elements) {
        const typing = el === document.activeElement && !["checkbox", "radio"].includes(el.type) && el.tagName !== "SELECT";
        if (!el.name || (push && typing)) continue;
        const twin = freshForm.elements.namedItem(el.name);
        if (!twin || twin instanceof RadioNodeList) continue;
        if (el.type === "checkbox") el.checked = twin.checked; else el.value = twin.value;
      }
      if (doc.title) document.title = doc.title;
      if (push) history.pushState({swap: true}, "", url);
      window.scrollTo(0, y);
      const region = document.querySelector("[data-swap-announce]");
      if (live && region) { live.textContent = ""; setTimeout(() => { live.textContent = region.dataset.swapAnnounce; }, 60); }
      // Foco: no botão equivalente (‹ continua em ‹), senão no título do mês; "dia" leva à lista do dia.
      const target = to ? document.getElementById(to) : null;
      if (target) {
        const heading = target.querySelector("h2[tabindex]") || target;
        heading.focus({preventScroll: true});
        const top = target.getBoundingClientRect().top;
        if (top < 70 || top > innerHeight * 0.7) target.scrollIntoView({behavior: reduce ? "auto" : "smooth", block: "start"});
      } else if (key) {
        const same = document.querySelector(`[data-swap-key="${CSS.escape(key)}"]`) || document.querySelector('[data-swap-key="title"]');
        if (same) same.focus({preventScroll: true});
      }
    } catch (e) {
      if (e.name !== "AbortError") location.assign(url);
    } finally {
      document.querySelectorAll("[aria-busy]").forEach(el => el.removeAttribute("aria-busy"));
    }
  }

  document.addEventListener("click", e => {
    const a = e.target.closest("a[data-swap-link]");
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || !sameDoc(a.href)) return;
    e.preventDefault();
    go(a.href, {key: a.dataset.swapKey || "", to: a.dataset.swapTo || ""});
  });

  if (form) {
    form.addEventListener("submit", e => {
      e.preventDefault();
      const q = new URLSearchParams();
      for (const [k, v] of new FormData(form)) if (String(v).trim()) q.append(k, v);
      const details = form.querySelector("details[open]");
      go(`${form.action}?${q}`, {});
      // "Aplicar" fecha o painel; trocar um campo mantém o painel aberto para escolher outro.
      if (e.submitter && e.submitter.matches(".ev-apply") && details) details.open = false;
    });
  }

  history.replaceState({swap: true}, "", location.href);
  addEventListener("popstate", e => { if (e.state && e.state.swap) go(location.href, {push: false}); });
})();

// Mapa: o contador do botão Filtros e o "Limpar" acompanham as escolhas (o mapa recarrega os pinos sozinho).
(() => {
  const form = document.querySelector("form[data-ev-filters]");
  if (!form) return;
  const badge = form.querySelector("[data-ev-fcount]"), clear = form.querySelector("[data-ev-clear]");
  const update = () => {
    let n = 0;
    for (const el of form.querySelectorAll(".ev-panel [name]")) n += el.type === "checkbox" ? el.checked : !!el.value.trim();
    if (badge) { badge.hidden = !n; badge.firstChild.textContent = n; badge.querySelector(".visually-hidden").textContent = n === 1 ? " ativo" : " ativos"; }
    if (clear) clear.hidden = !n && !form.querySelector("input[type=hidden][name=local]");
  };
  form.addEventListener("change", update);
  form.addEventListener("input", update);
})();

// Painel de filtros: Esc, toque fora ou "Ver no mapa" fecham e devolvem o foco ao botão Filtros.
(() => {
  const box = document.querySelector("details.ev-filters");
  if (!box) return;
  const close = () => { if (!box.open) return; box.open = false; box.querySelector("summary").focus({preventScroll: true}); };
  box.addEventListener("keydown", e => { if (e.key === "Escape") { e.preventDefault(); close(); } });
  box.addEventListener("click", e => { if (e.target.closest("[data-ev-close]")) close(); });
  document.addEventListener("click", e => { if (box.open && !box.contains(e.target)) box.open = false; });
  box.addEventListener("toggle", () => { if (box.open) { const first = box.querySelector(".ev-panel input, .ev-panel select"); if (first && matchMedia("(pointer:fine)").matches) first.focus({preventScroll: true}); } });
})();
