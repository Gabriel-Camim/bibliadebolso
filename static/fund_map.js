/* Arrecadação, etapa 12. Tudo funciona sem este arquivo (a lista é o conteúdo, filtros e busca são links e formulários);
   ele só melhora:
   - Lista | Mapa sem recarregar, e lembra a escolha neste navegador (localStorage);
   - o MapLibre (o mesmo dos eventos, static/vendor/maplibre) só baixa quando a pessoa abre o Mapa; carregando, erro;
   - pinos em gota com a miniatura e a porcentagem, na ordem da lista (Tab passa por eles nessa ordem); tocar abre o cartão
     embaixo do mapa; campanha de local aproximado vem com um círculo (o servidor só manda o centro da região);
   - "Buscar nesta área" depois de mexer no mapa: pede os pinos do recorte e esconde da lista o que ficou fora;
   - "Perto de mim": pede a posição ao navegador e manda só ela arredondada (cerca de 1 km); negada, a lista mostra o estado;
   - na transmissão, o botão Contribuir da faixa abre a folha de contribuição num <dialog>, sem sair da sala. */
(() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const KEY = "campanhas_ver";
  const store = {get: () => { try { return localStorage.getItem(KEY); } catch { return null; } },
                 set: v => { try { localStorage.setItem(KEY, v); } catch { /* modo privado */ } }};

  // ── transmissão: a folha por cima da sala
  $$("[data-fm-live-open]").forEach(btn => {
    const sheet = $("[data-fm-live-sheet]");
    if (!sheet || typeof sheet.showModal !== "function") return;
    btn.addEventListener("click", event => {
      event.preventDefault();
      sheet.showModal();
      const first = $("input[name=valor]:checked", sheet) || $("input, button", sheet);
      if (first) first.focus();
    });
    sheet.addEventListener("close", () => btn.focus());
    sheet.addEventListener("click", event => { if (event.target === sheet) sheet.close(); });
    $$("[data-fm-live-close]", sheet).forEach(el => el.addEventListener("click", () => sheet.close()));
  });

  const page = $("[data-fm]");
  if (!page) return;

  // ── Perto de mim
  const nearStatus = $("[data-fm-near-status]");
  $$("[data-fm-near]").forEach(chip => chip.addEventListener("click", event => {
    if (!navigator.geolocation) return;                    // sem geolocalização: o link leva ao estado da pessoa
    event.preventDefault();
    if (nearStatus) nearStatus.textContent = "Procurando você…";
    const go = (lat, lng) => {
      const url = new URL(chip.href, location.href);
      if (lat !== undefined) { url.searchParams.set("lat", lat.toFixed(2)); url.searchParams.set("lng", lng.toFixed(2)); }
      location.assign(url);
    };
    navigator.geolocation.getCurrentPosition(pos => go(pos.coords.latitude, pos.coords.longitude), () => go(),
                                             {timeout: 8000, maximumAge: 600000});
  }));

  // ── Lista | Mapa
  const region = $("[data-fm-map]");
  const canvas = $("[data-fm-canvas]");
  const tabs = $$("[data-fm-to]");
  const setView = (view, push) => {
    page.dataset.fmView = view;
    if (region) region.hidden = view !== "mapa";
    $$(".fm-seg [data-fm-to]").forEach(a => { if (a.dataset.fmTo === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    store.set(view);
    if (push) {
      const url = new URL(location.href);
      if (view === "mapa") url.searchParams.set("ver", "mapa"); else url.searchParams.delete("ver");
      url.searchParams.delete("pagina");
      history.replaceState(history.state, "", url);
    }
    if (view === "mapa") startMap();
  };
  tabs.forEach(a => a.addEventListener("click", event => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    setView(a.dataset.fmTo, true);
  }));
  const asked = new URL(location.href).searchParams.get("ver");
  if (asked === "mapa" || (!asked && store.get() === "mapa")) setView("mapa", !asked);

  // ── o mapa, sob demanda
  let started = false, map = null, markers = [], ready = false;
  const loading = $("[data-fm-loading]"), error = $("[data-fm-error]"), status = $("[data-fm-map-status]");
  const here = $("[data-fm-here]"), pop = $("[data-fm-pop]"), count = $("[data-fm-count]");
  const countText = count ? count.textContent : "";
  const fail = () => {
    if (loading) loading.hidden = true;
    if (error) error.hidden = false;
    if (status) status.textContent = "O mapa não carregou. A lista continua funcionando.";
  };
  const once = (tag, attrs) => new Promise((ok, bad) => {
    const el = Object.assign(document.createElement(tag), attrs);
    el.addEventListener("load", ok);
    el.addEventListener("error", bad);
    document.head.append(el);
  });
  function startMap() {
    if (started || !canvas) return;
    started = true;
    if (status) status.textContent = "Carregando o mapa";
    const timer = setTimeout(() => { if (!map || !map.loaded()) fail(); }, 20000);
    const css = window.maplibregl ? Promise.resolve() : once("link", {rel: "stylesheet", href: canvas.dataset.libCss}).catch(() => null);
    const js = window.maplibregl ? Promise.resolve() : once("script", {src: canvas.dataset.lib});
    Promise.all([css, js]).then(() => build(timer)).catch(() => { clearTimeout(timer); fail(); });
  }

  const query = extra => {
    const q = new URLSearchParams(location.search);
    q.delete("ver"); q.delete("pagina");
    for (const [k, v] of Object.entries(extra || {})) q.set(k, v);
    return q;
  };

  function circle(lng, lat, meters) {
    const ring = [], dLat = meters / 111320, dLng = meters / (111320 * Math.cos(lat * Math.PI / 180));
    for (let i = 0; i <= 48; i++) { const a = i / 48 * 2 * Math.PI; ring.push([lng + dLng * Math.cos(a), lat + dLat * Math.sin(a)]); }
    return {type: "Feature", geometry: {type: "Polygon", coordinates: [ring]}, properties: {}};
  }

  function card(p, el) {
    markers.forEach(m => m.getElement().removeAttribute("aria-current"));
    el.setAttribute("aria-current", "true");
    const h = document.createElement("h2"); h.textContent = p.title;
    const who = document.createElement("p"); who.textContent = [p.church, p.km, p.approx ? "local aproximado" : ""].filter(Boolean).join(" · ");
    const bar = document.createElement("div"); bar.className = "fp-bar fm-bar"; bar.setAttribute("aria-hidden", "true");
    const track = document.createElement("i"), fill = document.createElement("b"); fill.style.width = p.fill + "%"; track.append(fill); bar.append(track);
    const money = document.createElement("p"); const strong = document.createElement("b"); strong.textContent = p.raised;
    money.append(strong, ` de ${p.goal} · ${p.left}`);
    const go = document.createElement("a"); go.className = "fp-btn sm"; go.href = p.url; go.textContent = "Ver campanha";
    const x = document.createElement("button"); x.type = "button"; x.className = "fm-x"; x.setAttribute("aria-label", "Fechar o cartão"); x.textContent = "×";
    x.addEventListener("click", () => { pop.hidden = true; el.removeAttribute("aria-current"); el.focus(); });
    pop.replaceChildren(h, who, bar, money, go, x);
    pop.hidden = false;
  }

  function paint(pins) {
    markers.forEach(m => m.remove());
    markers = [];
    if (pop) pop.hidden = true;
    const areas = {type: "FeatureCollection", features: pins.filter(p => p.approx).map(p => circle(p.lng, p.lat, p.radius))};
    const src = map.getSource("areas");
    if (src) src.setData(areas);
    for (const p of pins) {                                // na ordem da lista: o Tab passa pelos pinos nessa ordem
      const el = document.createElement("a");
      el.className = "fm-pin"; el.href = p.url;
      el.setAttribute("aria-label", `${p.title}, ${p.pct} por cento${p.approx ? ", local aproximado" : ""}`);
      const th = p.thumb ? Object.assign(document.createElement("img"), {src: p.thumb, alt: "", loading: "lazy"}) : Object.assign(document.createElement("span"), {className: "fm-dot", textContent: "♥"});
      const pct = document.createElement("span"); pct.textContent = p.pct + "%";
      el.append(th, pct);
      el.addEventListener("click", event => { event.preventDefault(); card(p, el); });
      markers.push(new maplibregl.Marker({element: el, anchor: "bottom"}).setLngLat([p.lng, p.lat]).addTo(map));
    }
  }

  function showList(pins, area) {
    const ids = new Set(pins.map(p => String(p.id)));
    const items = $$("[data-fm-items] > li");
    let n = 0;
    items.forEach(li => { li.hidden = area && !ids.has(li.dataset.id); n += li.hidden ? 0 : 1; });
    if (!count) return;
    if (!area) { count.textContent = countText; return; }
    count.textContent = pins.length ? `${pins.length} campanha${pins.length === 1 ? "" : "s"} nesta área` : "Nenhuma campanha nesta área";
  }

  async function pins(box) {
    const extra = box ? {w: box.getWest(), s: box.getSouth(), e: box.getEast(), n: box.getNorth()} : {};
    const r = await fetch(`${canvas.dataset.data}?${query(extra)}`, {headers: {Accept: "application/json"}, credentials: "same-origin"});
    if (!r.ok) throw new Error("dados");
    return (await r.json()).pins || [];
  }

  function build(timer) {
    const style = canvas.dataset.style || {version: 8, sources: {base: {type: "raster", tiles: [canvas.dataset.tiles], tileSize: 256, maxzoom: 19,
      attribution: canvas.dataset.attribution}}, layers: [{id: "base", type: "raster", source: "base"}]};
    try {
      map = new maplibregl.Map({container: canvas, style, center: [-52.5, -14.5], zoom: 3.6, attributionControl: {compact: true},
        cooperativeGestures: matchMedia("(pointer:coarse)").matches});
    } catch { clearTimeout(timer); fail(); return; }
    map.addControl(new maplibregl.NavigationControl({showCompass: false}), "top-right");
    const glass = map.getCanvas();                         // a lista é o conteúdo: o desenho do mapa fica fora da leitura
    glass.setAttribute("aria-hidden", "true");
    glass.tabIndex = -1;
    map.on("load", async () => {
      clearTimeout(timer);
      map.addSource("areas", {type: "geojson", data: {type: "FeatureCollection", features: []}});
      map.addLayer({id: "areas-fill", type: "fill", source: "areas", paint: {"fill-color": "#9a7a2e", "fill-opacity": 0.18}});
      map.addLayer({id: "areas-line", type: "line", source: "areas", paint: {"line-color": "#9a7a2e", "line-width": 2}});
      try {
        const all = await pins(null);
        paint(all);
        if (loading) loading.hidden = true;
        if (status) status.textContent = all.length ? `Mapa com ${all.length} campanha${all.length === 1 ? "" : "s"}.` : "Nenhuma campanha no mapa.";
        if (all.length) {
          const b = new maplibregl.LngLatBounds();
          all.forEach(p => b.extend([p.lng, p.lat]));
          map.fitBounds(b, {padding: 60, maxZoom: 12, duration: 0});
        }
      } catch { fail(); return; }
      setTimeout(() => { ready = true; }, 0);              // o enquadramento inicial não conta como "mexer no mapa"
      map.on("moveend", () => { if (ready && here) here.hidden = false; });
    });
    if (here) here.addEventListener("click", async () => {
      here.hidden = true;
      try {
        const found = await pins(map.getBounds());
        paint(found);
        showList(found, true);
        if (status) status.textContent = found.length ? `${found.length} campanha${found.length === 1 ? "" : "s"} nesta área.` : "Nenhuma campanha nesta área.";
      } catch { if (status) status.textContent = "Não consegui buscar nesta área agora."; }
    });
  }
})();
