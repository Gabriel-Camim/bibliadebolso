// Roda o controle único das vozes (static/site.js) num navegador de mentira e imprime o que aconteceu em JSON.
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const a = src.indexOf("// Controle único das vozes"), b = src.indexOf("})();", a) + 5;
const ducks = [], stopped = [];
let onVisibility = null, visibility = "visible", saved = {}, cancelled = 0;
global.window = {dispatchEvent: e => ducks.push(e.detail)};
global.CustomEvent = class { constructor(type, opts) { this.type = type; this.detail = opts.detail; } };
global.document = {addEventListener: (t, f) => { if (t === "visibilitychange") onVisibility = f; }, get visibilityState() { return visibility; }};
global.sessionStorage = global.localStorage = {getItem: k => saved[k] || null};
global.speechSynthesis = window.speechSynthesis = {speaking: true, pending: false, cancel() { cancelled++; }};
const root = {dataset: {}};
class Player {
  constructor() { this.paused = true; this.on = {}; }
  addEventListener(t, f) { (this.on[t] ||= []).push(f); }
  fire(t) { (this.on[t] || []).forEach(f => f()); }
  play() { this.paused = false; this.fire("play"); }
  pause() { if (!this.paused) { this.paused = true; this.fire("pause"); } }
}
eval(src.slice(a, b));
const voice = window.BibliaVoice;
const ouvir = voice(new Player(), () => stopped.push("ouvir")), nota = voice(new Player(), () => stopped.push("nota"));
const narracao = voice(new Player());
const out = {};
ouvir.play(); out.primeira = {falando: voice.speaking, cancelouAparelho: cancelled};
nota.play(); out.segunda = {ouvirParou: ouvir.paused, parados: [...stopped], falando: voice.speaking};
nota.fire("ended"); nota.paused = true; out.fim = {falando: voice.speaking};
narracao.play(); visibility = "hidden"; onVisibility();
out.abaEscondida = {narracaoPausada: narracao.paused, falando: voice.speaking};
saved["biblia.som.v1"] = JSON.stringify({background: true});
visibility = "visible"; narracao.play(); visibility = "hidden"; onVisibility();
out.telaApagada = {narracaoSegue: !narracao.paused};
// Um "Ouvir" que só começa depois de a aba ir para trás (a busca demorou) não fala no fundo.
saved["biblia.som.v1"] = "{}"; narracao.pause();
const tarde = voice(new Player(), () => stopped.push("tarde"));
tarde.play(); out.comecouEscondida = {parou: tarde.paused, avisou: stopped.includes("tarde"), falando: voice.speaking};
// Players de um uso só saem do registro quando acabam ou são descartados; a narração fica.
visibility = "visible";
for (const p of [ouvir, nota, tarde]) p.fire("emptied");
out.registro = voice.players;
out.volumes = ducks;
console.log(JSON.stringify(out));
