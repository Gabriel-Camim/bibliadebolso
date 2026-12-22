// Exercita o clique real servido em core.js, com DOM e resposta JSON isolados.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(require.resolve("../../static/core.js"), "utf8");
const els = {};
function el(key) {
  return els[key] ??= {dataset:{}, classList:{add(){},remove(){}}, querySelector:el,
    addEventListener(event, fn){ this[event] = fn; }};
}
el("[data-reader-mission]").dataset.dailyUrl = "/hoje#daily-title";
const document = {querySelector(key){if (key === "#favorite-receipt") return null; return key.startsWith("#") || key === "[data-reader-mission]" ? el(key) : null;},
  querySelectorAll(key){return [el(key)];}, dispatchEvent(){}};
let daily;
vm.runInNewContext(source.slice(source.indexOf("const draw = "), source.indexOf("// Modo offline:")), {
  document, clearTimeout(){},setTimeout(){},requestAnimationFrame(fn){fn()},CustomEvent:class {},
  fetch:async (url, opts) => {assert.equal(url,"/leitor/novo");assert.equal(opts.method,"POST");
    return {ok:true,json:async()=>({is_daily:daily,verse_id:1,text:"Texto", reference:"Referência", gift_url:"/presentear?v=1"})};}
});
(async()=>{
  for (daily of [false,true,false]) {
    await el("#draw").click();
    assert.equal(el("#draw-error").textContent,"");
    assert.equal(el("[data-reader-daily]").hidden,!daily);
    assert.equal(el("[data-reader-other]").hidden,daily);
    assert.equal(el("[data-reader-mission]").href,daily ? "#reading" : "/hoje#daily-title");
    assert.equal(el("[data-reader-mission]").dataset.scrollTo,daily ? "verse-text" : undefined);
    assert.equal(el("#gift-link").href,"/presentear?v=1");
  }
})().catch(err=>{console.error(err);process.exitCode=1;});
