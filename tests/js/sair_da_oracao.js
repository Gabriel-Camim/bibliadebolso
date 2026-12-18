// Roda o "Sair" do ambiente de oração (static/oracao.js) num navegador de mentira e imprime, em JSON, para onde cada caso foi.
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const a = src.indexOf("/* ───── Sair"), b = src.indexOf("/* ─────", a + 5);
const block = src.slice(a, b);

function run(referrer, historyLength, how) {
  const went = [];
  const links = [], keys = [];
  const location = {origin: "https://biblia.test", pathname: "/oracao", assign: url => went.push("assign " + url)};
  const history = {length: historyLength, back: () => went.push("back")};
  const document = {referrer, fullscreenElement: null, querySelectorAll: () => [{addEventListener: (t, f) => links.push(f)}]};
  const addEventListener = (t, f) => { if (t === "keydown") keys.push(f); };
  const $ = () => null;
  new Function("location", "history", "document", "addEventListener", "$", block)(location, history, document, addEventListener, $);
  if (how === "esc") keys.forEach(f => f({key: "Escape"}));
  else {
    const ev = {button: 0, prevented: false, preventDefault() { this.prevented = true; }, ...(how === "ctrl" ? {ctrlKey: true} : {})};
    links.forEach(f => f(ev));
    if (!ev.prevented) went.push("link normal");
  }
  return went.join(", ");
}

const site = "https://biblia.test";
console.log(JSON.stringify({
  vindoDaBiblia: run(site + "/biblia/joao/3", 3, "click"),
  escVindoDaBiblia: run(site + "/biblia/joao/3", 3, "esc"),
  abaNovaVindoDoSite: run(site + "/hoje", 1, "click"),
  semOrigem: run("", 1, "click"),
  escSemOrigem: run("", 2, "esc"),
  deOutroSite: run("https://google.com/search", 2, "click"),
  recarregouAPropriaPagina: run(site + "/oracao", 2, "click"),
  ctrlCliqueAbreNovaAba: run(site + "/hoje", 3, "ctrl"),
}));
