// Roda static/fund_map.js num navegador de mentira (DOM mínimo, sem instalar nada) e imprime, em JSON, o que aconteceu em
// cada caso: se o script lançou, a vista, o que foi baixado e, com um MapLibre de mentira, o "Buscar nesta área".
// Uso: node tests/js/mapa_campanhas.js static/fund_map.js
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");

class El {
  constructor(tag, props = {}) {
    Object.assign(this, {tag, attrs: {}, dataset: {}, hidden: false, textContent: "", childNodes: [], listeners: {}, style: {},
                         registry: {}}, props);
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : (k === "href" ? this.href : null); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  fire(t, ev = {}) { return Promise.all((this.listeners[t] || []).map(f => f(Object.assign({button: 0, preventDefault() {}}, ev)))); }
  append(...nodes) { this.childNodes.push(...nodes); }
  prepend(...nodes) { this.childNodes.unshift(...nodes); }
  replaceChildren(...nodes) { this.childNodes = nodes; }
  remove() { this.removed = true; }
  focus() {}
  querySelector(sel) { const all = this.querySelectorAll(sel); return all.length ? all[0] : null; }
  querySelectorAll(sel) { const v = this.registry[sel]; return v === undefined ? [] : (Array.isArray(v) ? v : [v]); }
}

function flush() { return new Promise(ok => setImmediate(ok)); }

async function run({href, saved, withMap = false, clickHere = false}) {
  const out = {error: null, fetched: [], replaced: [], head: []};
  const timers = [];
  const store = {campanhas_ver: saved};
  const loc = new URL(href);
  const location = {get href() { return loc.href; }, get search() { return loc.search; }, assign: u => out.replaced.push("assign " + u)};
  const history = {state: null, replaceState: (s, t, u) => { const n = new URL(String(u), loc.href); loc.href = n.href; out.replaced.push(n.pathname + n.search); }};

  const page = new El("div", {dataset: {fmView: "lista"}});
  const region = new El("section", {hidden: true});
  const canvas = new El("div", {dataset: {data: "/campanhas/dados", lib: "/static/vendor/maplibre/maplibre-gl.js",
                                          libCss: "/static/vendor/maplibre/maplibre-gl.css", tiles: "https://t/{z}/{x}/{y}.png"}});
  const tabs = [new El("a", {dataset: {fmTo: "lista"}, href: "/campanhas"}), new El("a", {dataset: {fmTo: "mapa"}, href: "/campanhas?ver=mapa"})];
  const status = new El("p"), loading = new El("div"), error = new El("div", {hidden: true}), here = new El("button", {hidden: true});
  const pop = new El("div", {hidden: true}), list = new El("section", {childNodes: [new El("h2", {textContent: "31 campanhas abertas"})]});
  const chip = new El("a", {href: "/campanhas?quase=1"});
  const oldHidden = new El("input", {name: "ver"});
  const form = new El("form", {registry: {"input[type=hidden]": [oldHidden]}, childNodes: [oldHidden]});
  const head = new El("head", {append: (...nodes) => out.head.push(...nodes.map(n => n.tag + " " + (n.src || n.href)))});
  const document = new El("document", {head, createElement: tag => new El(tag), importNode: n => n, registry: {
    "[data-fm]": page, "[data-fm-map]": region, "[data-fm-canvas]": canvas, "[data-fm-to]": tabs, ".fm-seg [data-fm-to]": tabs,
    "[data-fm-loading]": loading, "[data-fm-error]": error, "[data-fm-map-status]": status, "[data-fm-here]": here, "[data-fm-pop]": pop,
    "#lista": list, ".fm-filters a": [chip], ".fm-seg a": tabs, ".fm-search": form}});

  // o servidor: os pinos em JSON e a página da lista em HTML (o DOMParser de mentira devolve a lista nova)
  const freshItem = new El("li", {dataset: {id: "31"}});
  const fresh = new El("document", {registry: {
    "#lista": new El("section", {childNodes: [new El("h2", {textContent: "1 campanha aberta nesta área"}), freshItem]}),
    ".fm-filters a": [new El("a", {attrs: {href: "/campanhas?quase=1&w=-47.12346"}})],
    ".fm-seg a": [new El("a", {attrs: {href: "/campanhas?w=-47.12346"}}), new El("a", {attrs: {href: "/campanhas?ver=mapa&w=-47.12346"}})],
    ".fm-search": new El("form", {registry: {"input[type=hidden]": [new El("input", {name: "w"})]}})}});
  const fetch = async url => {
    out.fetched.push(String(url).replace(/^https:\/\/biblia\.test/, ""));
    if (String(url).includes("/campanhas/dados"))
      return {ok: true, json: async () => ({pins: [{id: 31, title: "Na área", lat: -22.9, lng: -47.06, pct: 10, url: "/campanhas/31-x?de=mapa"}]})};
    return {ok: true, text: async () => "<html></html>"};
  };
  class DOMParser { parseFromString() { return fresh; } }

  let theMap = null;
  const maplibregl = withMap ? {
    Map: class { constructor() { theMap = this; this.handlers = {}; } addControl() {} getCanvas() { return new El("canvas"); }
                 on(t, f) { this.handlers[t] = f; if (t === "load") Promise.resolve().then(f); } loaded() { return true; }
                 addSource() {} addLayer() {} getSource() { return {setData() {}}; } fitBounds(b) { this.fitted = b; }
                 getBounds() { return {getWest: () => -47.123456789, getSouth: () => -22.95, getEast: () => -47.0, getNorth: () => -22.85}; } },
    Marker: class { constructor({element}) { this.el = element; } setLngLat() { return this; } addTo() { return this; } remove() {} getElement() { return this.el; } },
    LngLatBounds: class { extend() {} },
    NavigationControl: class {},
  } : undefined;

  const ctx = {document, location, history, fetch, DOMParser, URL, URLSearchParams, console, Promise,
               navigator: {}, matchMedia: () => ({matches: false}),
               localStorage: {getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = v; }},
               setTimeout: (f, ms) => { timers.push({f, ms}); return timers.length; }, clearTimeout: id => { if (timers[id - 1]) timers[id - 1].f = null; }};
  if (maplibregl) ctx.maplibregl = maplibregl;
  ctx.window = ctx;
  const rejected = [];
  const onRejection = e => rejected.push(String(e && e.stack || e));
  process.on("unhandledRejection", onRejection);
  try {
    vm.runInNewContext(src, vm.createContext(ctx), {filename: "fund_map.js"});
  } catch (e) {
    out.error = `${e.name}: ${e.message}`;
  }
  for (let i = 0; i < 5; i++) await flush();
  if (clickHere && theMap) {
    timers.filter(t => t.f && t.ms === 0).forEach(t => { const f = t.f; t.f = null; f(); });      // o enquadramento inicial passou
    theMap.handlers.moveend();                                                                      // a pessoa mexeu no mapa
    out.hereShownAfterMove = !here.hidden;
    await here.fire("click");
    for (let i = 0; i < 5; i++) await flush();
    out.listAfter = list.childNodes.map(n => n.textContent || (n.dataset && n.dataset.id));
    out.chipHref = chip.href;
    out.tabHrefs = tabs.map(a => a.href);
    out.formHidden = form.childNodes.filter(n => !n.removed).map(n => n.name);
  }
  process.off("unhandledRejection", onRejection);
  if (rejected.length && !out.error) out.error = rejected.join("; ");
  Object.assign(out, {view: page.dataset.fmView, regionHidden: region.hidden, status: status.textContent, saved: store.campanhas_ver,
                      fitted: theMap ? theMap.fitted || null : null});
  return out;
}

(async () => {
  console.log(JSON.stringify({
    preferenciaSalva: await run({href: "https://biblia.test/campanhas", saved: "mapa"}),
    pedidoNoEndereco: await run({href: "https://biblia.test/campanhas?ver=mapa", saved: null}),
    preferenciaLista: await run({href: "https://biblia.test/campanhas", saved: "lista"}),
    comMapa: await run({href: "https://biblia.test/campanhas?ver=mapa", saved: null, withMap: true, clickHere: true}),
    voltaComArea: await run({href: "https://biblia.test/campanhas?ver=mapa&w=-47.2&s=-23&e=-47&n=-22.8", saved: null, withMap: true}),
  }));
})();
