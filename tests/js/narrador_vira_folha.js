// Roda o narrador (static/narrator.js) num navegador de mentira, com a dupla de folhas como no celular
// (a folha da direita existe na página, mas está escondida), e imprime o que aconteceu em JSON.
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const mobile = process.argv[3] !== "desktop";

class El {
  constructor(tag, attrs = {}, kids = []) {
    this.tag = tag; this.attrs = {...attrs}; this.kids = []; this.parent = null; this.on = {};
    this.classes = new Set((attrs.class || "").split(" ").filter(Boolean));
    this.hiddenBox = false;
    const self = this;
    this.classList = {
      add: c => self.classes.add(c), remove: c => self.classes.delete(c), contains: c => self.classes.has(c),
      toggle: (c, on) => { if (on === undefined ? !self.classes.has(c) : on) self.classes.add(c); else self.classes.delete(c); }
    };
    this.dataset = new Proxy({}, {
      get: (_, k) => self.attrs["data-" + String(k).replace(/[A-Z]/g, m => "-" + m.toLowerCase())],
      set: (_, k, v) => { self.attrs["data-" + String(k).replace(/[A-Z]/g, m => "-" + m.toLowerCase())] = String(v); return true; }
    });
    kids.forEach(k => this.append(k));
  }
  append(k) { k.parent = this; this.kids.push(k); }
  get lastChild() { return this.kids[this.kids.length - 1] || null; }
  set textContent(v) { this.text = v; }
  get textContent() { return this.text || ""; }
  set hidden(v) { this.attrs.hidden = v; }
  get hidden() { return !!this.attrs.hidden; }
  addEventListener(t, f) { (this.on[t] ||= []).push(f); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  matches(sel) {
    const m = sel.match(/^([a-z]*)((?:\.[\w-]+)*)((?:\[[^\]]+\])*)$/);
    if (!m) throw new Error("seletor não previsto: " + sel);
    if (m[1] && m[1] !== this.tag) return false;
    for (const c of m[2].split(".").filter(Boolean)) if (!this.classes.has(c)) return false;
    for (const a of m[3].match(/\[[^\]]+\]/g) || []) {
      const [, k, v] = a.match(/^\[([\w-]+)(?:="([^"]*)")?\]$/);
      if (!(k in this.attrs)) return false;
      if (v !== undefined && String(this.attrs[k]) !== v) return false;
    }
    return true;
  }
  *walk() { for (const k of this.kids) if (k instanceof El) { yield k; yield* k.walk(); } }
  querySelectorAll(sel) { return [...this.walk()].filter(e => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { for (let e = this; e; e = e.parent) if (e.matches && e.matches(sel)) return e; return null; }
  // Algo escondido (ou dentro de algo escondido, como a folha que não é a atual no celular) não tem caixa na tela.
  getClientRects() { for (let e = this; e; e = e.parent) if (e.hiddenBox) return []; return [{}]; }
  getBoundingClientRect() { return this.getClientRects().length ? {top: 200, bottom: 240} : {top: 0, bottom: 0}; }
  scrollIntoView() { scrolled.push(this.attrs.id); }
}
const scrolled = [], dispatched = [], docOn = {};

function page(number, verses) {
  return new El("article", {class: "volume-page", "data-page-number": number},
    [new El("ol", {}, verses.map(v => new El("li", {id: "v" + v},
      [new El("a", {"data-note-book": "GEN", "data-note-chapter": "1", "data-note-start": v})])))]);
}
// Gênesis 1: folha 1 com os versículos 1 a 13, folha 2 com 14 a 31. A dupla do celular mostra só a folha 1.
const left = page(1, Array.from({length: 13}, (_, i) => i + 1));
const right = page(2, Array.from({length: 18}, (_, i) => i + 14));
right.hiddenBox = mobile;
const desk = new El("div", {"data-book-desk": "", "data-open-book": "GEN", "data-open-chapter": "1",
  "data-chapter-leaves": JSON.stringify([[1, 1, 13, 1], [2, 14, 31, 2]])}, [left, right]);

class Audio extends El {
  constructor() { super("audio"); this.paused = true; this.ended = false; this.currentTime = 0; this.duration = 300; this.playbackRate = 1; }
  fire(t) { (this.on[t] || []).forEach(f => f()); }
  play() { this.paused = false; this.fire("play"); return Promise.resolve(); }
  pause() { this.paused = true; this.fire("pause"); }
}
const audio = new Audio();
const nr = name => new El("button", {"data-nr": name});
const bar = new El("div", {"data-narrator": "", hidden: true},
  [audio, nr("play"), nr("prev"), nr("next"), nr("speed"), nr("close"), new El("input", {"data-nr": "seek"}),
   new El("span", {"data-nr-title": ""}), new El("span", {"data-nr-time": ""})]);
const word = {nodeType: 3, textContent: " Ouvir"};
const toggle = new El("button", {"data-narrate-toggle": ""});
toggle.kids.push(word);
const reader = new El("div", {"data-book-reader": "", "data-narration": "/biblia/audio", "data-narration-map": "/biblia/paginas.json"},
  [toggle, bar, desk]);

const timings = {v: Array.from({length: 31}, (_, i) => [i + 1, i * 9])};       // versículo n começa em 9·(n-1) s
const answers = {
  "/biblia/audio/index.json": {GEN: {"1": 1, "2": 1}},
  "/biblia/paginas.json": {books: [["GEN", "Gênesis", [[1, 2], [2, 2]]]]},
  "/biblia/audio/GEN/001.json": timings
};
global.fetch = url => Promise.resolve({json: () => Promise.resolve(answers[url])});
global.innerHeight = 800;
global.CustomEvent = class { constructor(type, opts) { this.type = type; this.detail = opts.detail; } };
global.window = {};
global.document = {
  querySelector: sel => (reader.matches(sel) ? reader : reader.querySelector(sel)),
  addEventListener: (t, f) => { (docOn[t] ||= []).push(f); },
  dispatchEvent: e => dispatched.push({type: e.type, ...e.detail})
};

eval(src);
const tick = () => new Promise(r => setTimeout(r, 0));
(async () => {
  await tick(); await tick();                         // índice da narração e mapa das folhas
  toggle.on.click[0]();                               // Ouvir
  await tick(); await tick();                         // tempos do capítulo
  const out = {};
  audio.currentTime = 9 * 4 + 1;                      // versículo 5: está na folha que aparece
  audio.fire("timeupdate");
  out.v5 = {destacado: left.querySelector(".narrating")?.attrs.id || null, viradas: dispatched.length};
  audio.currentTime = 9 * 19 + 1;                     // versículo 20: está na folha 2
  audio.fire("timeupdate");
  out.v20 = {folha2Destacada: !!right.querySelector(".narrating"), viradas: dispatched.map(d => [d.url, d.direction])};
  console.log(JSON.stringify(out));
})();
