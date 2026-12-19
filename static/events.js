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
  // Calendário: trocar um filtro já aplica (o botão Filtrar fica para o campo de cidade e para quem está sem JS)
  const auto = document.querySelector("[data-ev-autosubmit]");
  if (auto) auto.addEventListener("change", e => { if (e.target.matches("select")) auto.requestSubmit ? auto.requestSubmit() : auto.submit(); });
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
