/* Tutorial em tela cheia ("A jornada"). Oito etapas com demonstrações em que a pessoa mexe de verdade e uma despedida.
   O número de etapas sai da lista CHAPTERS (LAST = a despedida); o céu tem 7 fases e acompanha o avanço.
   Nada aqui altera dados do leitor: tudo acontece na miniatura. Só registramos que o tutorial foi apresentado. */
(() => {
  "use strict";
  const dialog = document.querySelector("#welcome-tour");
  if (!dialog || window.BibliaTour) return;
  const ART = JSON.parse(dialog.dataset.art);
  const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;

  const PATHS = {
    book:"M3 4.5c3.8-.9 6.8-.4 9 1.6 2.2-2 5.2-2.5 9-1.6v14c-3.7-.8-6.8-.4-9 1.6-2.2-2-5.3-2.4-9-1.6z M12 6.2v13",
    refresh:"M20 9a8 8 0 0 0-14-3L3 9m0-5v5h5 M4 15a8 8 0 0 0 14 3l3-3m0 5v-5h-5",
    bookmark:"M6 4h12v17l-6-4-6 4V4z", spark:"M11 2c0 5-2.4 7.4-7 8 4.6.6 7 3 7 8 0-5 2.4-7.4 7-8-4.6-.6-7-3-7-8z M19 15v5m-2.5-2.5h5",
    flame:"M12 2c1 4 5 5.5 5 10a5 5 0 0 1-10 0c0-2 1-3 2-4 0 2 1 3 2 3 0-3-1-6 1-9z",
    heart:"M12 20s-8-5-8-11a4.5 4.5 0 0 1 8-2.5A4.5 4.5 0 0 1 20 9c0 6-8 11-8 11z", copy:"M9 9h11v11H9z M5 15H4V4h11v1",
    chat:"M4 5h16v11H9l-5 4z", send:"m21 3-9 18-2-8-8-2z M21 3 10 13", link:"M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1 M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
    share:"M12 15V3m-4 4 4-4 4 4 M6 10H4v11h16V10h-2", image:"M4 5h16v14H4z M4 16l4.5-4.5L12 15l3-3 5 5 M8.5 9.5h.01",
    headphones:"M4 15v-3a8 8 0 0 1 16 0v3 M4 15h3v5H5a1 1 0 0 1-1-1z M20 15h-3v5h2a1 1 0 0 0 1-1z",
    mic:"M9 4a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0z M5 11a7 7 0 0 0 14 0 M12 18v3 M9 21h6", check:"m4 12 5 5L20 6",
    calendar:"M4 6h16v14H4z M4 10h16 M8 3v4 M16 3v4", trophy:"M8 4h8v5a4 4 0 0 1-8 0V4z M8 6H4v2a3 3 0 0 0 4 3 M16 6h4v2a3 3 0 0 1-4 3 M12 13v4 M8 21h8 M9 17h6",
    nfc:"M7 7c3 3 3 7 0 10 M11 5c4.5 4 4.5 10 0 14 M15 3c6 5.5 6 12.5 0 18", close:"M6 6l12 12M18 6L6 18",
    emblem:"M2.5 9.3c3.4-.5 6.6.3 9.5 2.4 2.9-2.1 6.1-2.9 9.5-2.4v10.3c-3.5-.6-6.7.2-9.5 2.1-2.8-1.9-6-2.7-9.5-2.1z M12 12v9 M12 2v4 M7.1 3.5l1.6 2.8 M16.9 3.5l-1.6 2.8",
    star:"M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z", path:"M4 5h10a3.5 3.5 0 0 1 0 7H9a3.5 3.5 0 0 0 0 7h10 M16 16l3 3-3 3",
    compass:"M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M15 9l-2 6-4 2 2-6z",
    target:"M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M12 12h.01"
  };
  const ic = (name, size = 18) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${PATHS[name]}"/></svg>`;
  const html = (markup) => { const t = document.createElement("template"); t.innerHTML = markup.trim(); return t.content.firstElementChild; };
  const wait = (fn, ms) => setTimeout(fn, REDUCED ? Math.min(ms, 60) : ms);

  const KEYCHAIN = `<svg width="62" height="104" viewBox="0 0 62 104" aria-hidden="true">
    <ellipse cx="31" cy="11" rx="9" ry="9.5" fill="none" stroke="#c9a24a" stroke-width="3"/><path d="M31 20v10" stroke="#c9a24a" stroke-width="3"/>
    <rect x="6" y="30" width="50" height="70" rx="6" fill="#2e4a3a" stroke="#e9c46a" stroke-width="2"/><rect x="11" y="35" width="40" height="60" rx="3" fill="none" stroke="#e9c46a99" stroke-width="1"/>
    <path d="M31 50v26M22 58h18" stroke="#f4e3b0" stroke-width="3.2" stroke-linecap="round"/><path d="M14 86h34" stroke="#e9c46a" stroke-width="1.6"/></svg>`;

  // ───────── Conteúdo ─────────
  const STOPS = ["Chaveiro", "Versículo", "Bíblia", "Trilhas", "Praticar", "Estudo", "Oração", "Jornada", "Pronto"];
  const COMMUNITY = dialog.dataset.community === "1";
  // Trilhas de verdade do site (título, primeira lição e passagem), com a capa ilustrada de cada uma.
  const TRAILS = [
    ["paz-para-a-mente", "Ansiedade", "Aquietem-se: paz para a cabeça que não desliga", "Um coração sem pretensão", "Salmos 131:1–3"],
    ["aprender-a-perdoar", "Perdão", "Setenta vezes sete", "José diante dos irmãos", "Gênesis 50:15–21"],
    ["coragem-para-seguir", "Coragem", "Para um momento como este", "Seja forte e corajoso", "Josué 1:1–9"]
  ];
  const SAMPLE = [
    ["João 1:5", "A luz brilha nas trevas, e as trevas não a venceram."], ["Salmos 23:1", "O Senhor é o meu pastor; nada me faltará."],
    ["Filipenses 4:13", "Tudo posso naquele que me fortalece."], ["Provérbios 3:5", "Confie no Senhor de todo o seu coração."],
    ["Isaías 41:10", "Não temas, porque eu sou contigo."], ["Josué 1:9", "Seja forte e corajoso. O Senhor está com você."]
  ];
  const TILES = [
    ["listen", "Ouvir", "headphones", "A voz natural lê o versículo e a nota de estudo em voz alta, com a primeira palavra saindo em instantes."],
    ["copy", "Copiar", "copy", "Copia o texto já com a referência, pronto para colar onde quiser."],
    ["whats", "WhatsApp", "chat", "Abre o WhatsApp com o versículo escrito. É só escolher quem vai receber."],
    ["share", "Compartilhar", "share", "Usa o menu de compartilhar do seu aparelho: mensagem, e-mail, redes."],
    ["image", "Salvar imagem", "image", "Gera uma imagem do versículo, bonita, para guardar ou postar."],
    ["go", "Ir ao capítulo", "link", "Leva ao capítulo na Bíblia, já no versículo certo, para ler o que vem antes e depois."],
    ["fav", "Favoritar", "heart", "Guarda na sua Biblioteca. Dá para voltar a ele quando quiser."],
    ["mem", "Memorizar", "spark", "Cria um cartão de memorização que volta no dia certo para você lembrar."],
    ["mark", "Marcar página", "bookmark", "Deixa um marca-página no ponto da leitura, para continuar de onde parou."]
  ];
  const GENESIS = [["1", "No princípio, Deus criou os céus e a terra."], ["2", "A terra estava sem forma e vazia; as trevas cobriam o abismo, e o Espírito de Deus se movia sobre as águas."], ["3", "Disse Deus: “Haja luz”, e houve luz."]];
  const SWATCHES = [["#ffe08a", "Amarelo"], ["#b9e6a8", "Verde"], ["#ffc2cf", "Rosa"], ["#b7dcff", "Azul"]];
  const ANSWERS = {
    ctx: ["Gênesis 1:1 abre a Bíblia afirmando que tudo tem um começo e que esse começo é Deus. Para o povo que recebeu o texto, cercado por mitos de deuses em disputa, é um anúncio ousado: há um só Criador, soberano e bom. Vale ler junto com João 1:1-3.", ["Gn 1:1", "Jo 1:1-3", "Sl 33:6"]],
    rel: ["João 1:1-3 retoma o “princípio” e diz que tudo foi feito por meio do Verbo. O Salmo 33:6 lembra que os céus vieram da palavra do Senhor, e Hebreus 11:3 convida a entender isso pela fé.", ["Jo 1:1-3", "Sl 33:6", "Hb 11:3"]],
    app: ["Se tudo começa em Deus, a sua vida também tem origem e propósito. Hoje, escolha uma coisa simples que você recebeu e pergunte o que ela ensina sobre quem Deus é. Termine com uma frase de gratidão.", ["Gn 1:31", "Sl 139:14"]]
  };

  // ───────── Estado ─────────
  let root, card, demoBox, trail, lamb, bubble, confetti, dust, toastEl;
  let index = 0, opener = null, recorded = false, cleanup = [], stopDust = null, walker = null, bubbleTimer = null, toastTimer = null, started = false;
  const done = new Set();
  const burstsList = [];
  let confettiRun = false;

  // ───────── Efeitos ─────────
  function startDust(canvas) {
    const g = canvas.getContext("2d");
    let w = 0, h = 0, raf = 0, alive = true;
    const dpr = Math.min(devicePixelRatio || 1, 2);
    const resize = () => { w = canvas.clientWidth; h = canvas.clientHeight; canvas.width = w * dpr; canvas.height = h * dpr; g.setTransform(dpr, 0, 0, dpr, 0, 0); };
    resize();
    addEventListener("resize", resize);
    const N = w < 700 ? 26 : 48;
    const flies = Array.from({length:N}, () => ({x:Math.random() * w, y:h * (.25 + Math.random() * .7), r:1 + Math.random() * 2.4, s:.15 + Math.random() * .4, a:Math.random() * 6.28, t:Math.random() * 6.28}));
    function frame() {
      if (!alive) return;
      g.clearRect(0, 0, w, h);
      g.globalCompositeOperation = "lighter";
      for (const f of flies) {
        f.t += .018; f.a += (Math.random() - .5) * .08;
        f.x += Math.cos(f.a) * f.s; f.y += Math.sin(f.a) * f.s - .12;
        if (f.y < -10) { f.y = h + 10; f.x = Math.random() * w; }
        if (f.x < -10) f.x = w + 10; if (f.x > w + 10) f.x = -10;
        const glow = .35 + .35 * Math.sin(f.t);
        const grad = g.createRadialGradient(f.x, f.y, 0, f.x, f.y, f.r * 7);
        grad.addColorStop(0, `rgba(255,226,140,${glow})`); grad.addColorStop(1, "rgba(255,226,140,0)");
        g.fillStyle = grad; g.beginPath(); g.arc(f.x, f.y, f.r * 7, 0, 6.283); g.fill();
      }
      raf = requestAnimationFrame(frame);
    }
    if (!REDUCED) frame(); else { alive = false; }
    return () => { alive = false; cancelAnimationFrame(raf); removeEventListener("resize", resize); };
  }

  // Pedido de som: só toca se a pessoa ligou os efeitos em "Sons e música" (sound.js escuta este evento).
  const snd = name => window.dispatchEvent(new CustomEvent("biblia:sound", {detail: name}));

  function burst(x, y, n = 36, power = 1) {
    if (REDUCED || !confetti) return;
    const colors = ["#ffd34d", "#fff1b8", "#e9b949", "#7ccf9a", "#ffffff", "#f08a8a", "#8ec5ff"];
    for (let i = 0; i < n; i++) {
      const a = Math.random() * 6.283, v = (3 + Math.random() * 7) * power;
      burstsList.push({x, y, vx:Math.cos(a) * v, vy:Math.sin(a) * v - 4 * power, g:.22 + Math.random() * .1, r:3 + Math.random() * 5, c:colors[i % colors.length], rot:Math.random() * 6, vr:(Math.random() - .5) * .4, life:90 + Math.random() * 50, shape:Math.random() < .5});
    }
    runConfetti();
  }
  function rain() {
    if (REDUCED) return;
    const w = confetti.clientWidth;
    for (let k = 0; k < 6; k++) wait(() => burst(Math.random() * w, -10, 22, .5), k * 260);
  }
  function runConfetti() {
    if (confettiRun) return;
    confettiRun = true;
    const g = confetti.getContext("2d"), dpr = Math.min(devicePixelRatio || 1, 2);
    const fit = () => { confetti.width = confetti.clientWidth * dpr; confetti.height = confetti.clientHeight * dpr; g.setTransform(dpr, 0, 0, dpr, 0, 0); };
    fit();
    (function step() {
      if (!confetti || !confetti.isConnected) { confettiRun = false; return; }
      g.clearRect(0, 0, confetti.clientWidth, confetti.clientHeight);
      for (let i = burstsList.length - 1; i >= 0; i--) {
        const p = burstsList[i];
        p.vy += p.g; p.vx *= .985; p.x += p.vx; p.y += p.vy; p.rot += p.vr; p.life--;
        if (p.life <= 0 || p.y > confetti.clientHeight + 20) { burstsList.splice(i, 1); continue; }
        g.save(); g.translate(p.x, p.y); g.rotate(p.rot); g.globalAlpha = Math.min(1, p.life / 30); g.fillStyle = p.c;
        if (p.shape) g.fillRect(-p.r, -p.r / 2, p.r * 2, p.r); else { g.beginPath(); g.arc(0, 0, p.r / 1.4, 0, 6.283); g.fill(); }
        g.restore();
      }
      if (burstsList.length) requestAnimationFrame(step); else { confettiRun = false; g.clearRect(0, 0, confetti.clientWidth, confetti.clientHeight); }
    })();
  }
  const centerOf = el => { const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };

  function toast(message) {
    toastEl.textContent = message;
    toastEl.classList.add("on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("on"), 2200);
  }
  function say(text, ms = 5200) {
    if (!text) { bubble.classList.remove("on"); return; }
    bubble.textContent = text;
    bubble.classList.add("on");
    clearTimeout(bubbleTimer);
    bubbleTimer = setTimeout(() => bubble.classList.remove("on"), ms);
  }
  const typeInto = (el, text, step = 70) => {
    const words = text.split(" ");
    el.textContent = "";
    words.forEach((word, i) => wait(() => { el.textContent += (i ? " " : "") + word; }, i * step));
  };
  function task(text) {
    const line = html(`<p class="tz-task pulse"><i>${ic("check", 12)}</i><span>${text}</span></p>`);
    demoBox.after(line);
    return line;
  }

  // ───────── Etapas ─────────
  const CHAPTERS = [
    { pose:"welcome", kicker:"Chaveiro", title:"Aproxime e leia", copy:"Encoste o chaveiro no celular e o versículo se abre. Sem aplicativo e sem senha. Experimente: toque no chaveiro ou arraste até o celular.",
      says:"Vamos começar pelo toque mais importante?", target:"#draw, .reading-heading, .verse-card", spot:"Seu versículo aparece aqui, a cada visita.",
      mount(demo, c) {
        demo.innerHTML = `<div class="d-nfc"><div class="d-phone"><div class="d-screen"><div class="d-idle">${ic("nfc", 26)}Aproxime o chaveiro<br>do celular</div><div class="d-verse"><small>João 1:5</small><p></p></div></div></div>
          <div class="d-waves"><i></i><i></i><i></i></div><button type="button" class="d-key" aria-label="Aproximar o chaveiro do celular">${KEYCHAIN}</button></div>`;
        const scene = demo.querySelector(".d-nfc"), key = demo.querySelector(".d-key"), phone = demo.querySelector(".d-phone"), text = demo.querySelector(".d-verse p");
        let tapped = false, drag = null, moved = false;
        function tap() {
          if (tapped) return;
          tapped = true; key.classList.remove("drag"); key.style.transform = "";
          scene.classList.add("tapped");
          if (navigator.vibrate) try { navigator.vibrate(35); } catch (e) { /* aparelho sem vibração */ }
          typeInto(text, SAMPLE[0][1], 85);
          wait(() => { const [x, y] = centerOf(phone); burst(x, y, 30); }, 500);
          say("É assim: um toque e o versículo se abre na hora.");
          c.done();
        }
        key.addEventListener("click", () => { if (!moved) tap(); });
        key.addEventListener("pointerdown", e => { if (tapped) return; drag = {x:e.clientX, y:e.clientY}; moved = false; key.setPointerCapture(e.pointerId); key.classList.add("drag"); });
        key.addEventListener("pointermove", e => {
          if (!drag) return;
          const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
          if (Math.abs(dx) + Math.abs(dy) > 6) moved = true;
          key.style.transform = `translate(${dx}px,${dy}px) rotate(${Math.max(-20, Math.min(20, dx / 6))}deg)`;
        });
        key.addEventListener("pointerup", () => {
          if (!drag) return;
          drag = null; key.classList.remove("drag");
          const a = key.getBoundingClientRect(), b = phone.getBoundingClientRect();
          const near = a.right > b.left - 4 && a.left < b.right + 4 && a.bottom > b.top - 4 && a.top < b.bottom + 4;
          if (moved && near) tap(); else { key.style.transform = ""; if (!moved) return; }
          setTimeout(() => { moved = false; }, 0);
        });
        return task("Toque no chaveiro ou arraste até o celular");
      }
    },
    { pose:"teaching", kicker:"Versículo", title:"Um versículo, muitos caminhos", copy:"Cada versículo vem com ações para ouvir, guardar e compartilhar. Experimente três: sortear outro, ouvir, favoritar, o que quiser.",
      says:"Cada botão aqui faz uma coisa útil.", target:".vact", spot:"Estas são as ações de cada versículo.",
      mount(demo, c) {
        demo.innerHTML = `<div class="d-verse-card"><div class="d-flip"><div class="d-face front"><small></small><p></p></div><div class="d-face back"><small></small><p></p></div></div></div>
          <button type="button" class="d-new">${ic("refresh", 15)}Novo versículo</button>
          <div class="d-tiles">${TILES.map(([key, label, icon]) => `<button type="button" class="d-tile" data-tile="${key}">${ic(icon, 18)}<span class="eq" aria-hidden="true"><i></i><i></i><i></i><i></i></span><span>${label}</span></button>`).join("")}</div>
          <p class="d-caption" aria-live="polite">Toque numa ação para ver o que ela faz.</p>`;
        const flip = demo.querySelector(".d-flip"), faces = [...demo.querySelectorAll(".d-face")], caption = demo.querySelector(".d-caption"), newBtn = demo.querySelector(".d-new");
        let current = 0, side = 0; const touched = new Set();
        const fill = (face, n) => { face.querySelector("small").textContent = SAMPLE[n][0] + " · exemplo"; face.querySelector("p").textContent = SAMPLE[n][1]; };
        fill(faces[0], 0);
        const progress = () => { c.progress(touched.size, 3); if (touched.size >= 3) c.done(); };
        newBtn.addEventListener("click", () => {
          current = (current + 1) % SAMPLE.length;
          fill(faces[1 - side], current);
          side = 1 - side; flip.classList.toggle("turn", side === 1);
          newBtn.classList.add("spin"); wait(() => newBtn.classList.remove("spin"), 650);
          caption.innerHTML = "<b>Novo versículo</b>: sorteia outra passagem, sem recarregar a página.";
          touched.add("new"); progress();
        });
        demo.querySelectorAll(".d-tile").forEach(tile => tile.addEventListener("click", () => {
          const info = TILES.find(t => t[0] === tile.dataset.tile);
          caption.innerHTML = `<b>${info[1]}</b>: ${info[3]}`;
          tile.classList.add("used");
          if (info[0] === "listen") { tile.classList.add("speaking"); wait(() => tile.classList.remove("speaking"), 2600); }
          if (info[0] === "fav") tile.classList.toggle("fav");
          if (info[0] === "copy") toast("Copiado: " + SAMPLE[current][0]);
          if (info[0] === "mark") toast("Página marcada");
          touched.add(info[0]); progress();
          const [x, y] = centerOf(tile); burst(x, y, 8, .45);
        }));
        return task("Experimente 3 ações (<span data-count>0</span>/3)");
      }
    },
    { pose:"reading", kicker:"Bíblia", title:"Abra o livro e grife", copy:"A Bíblia inteira está no site, com índice, busca e notas. Abra a capa, toque numa palavra e depois em outra para selecionar o trecho, e escolha uma cor.",
      says:"Gênesis, capítulo 1. Toque nas palavras!", target:".main-nav a[href^='/biblia']", spot:"A Bíblia completa fica aqui.",
      mount(demo, c) {
        const verses = GENESIS.map(([n, t]) => `<sup>${n}</sup>` + t.split(" ").map(w => `<span class="d-w" role="presentation">${w}</span>`).join(" ")).join(" ");
        demo.innerHTML = `<div class="d-book-wrap"><div class="d-book"><div class="d-pages"><h4>Gênesis · Capítulo 1</h4><p>${verses}</p></div>
          <button type="button" class="d-cover" aria-label="Abrir a capa do livro"><strong>Bíblia Sagrada</strong><small>toque para abrir</small></button></div></div>
          <div class="d-colors"><span>Cor</span>${SWATCHES.map(([hex, name]) => `<button type="button" class="d-sw" style="--c:${hex}" data-c="${hex}" aria-label="${name}"></button>`).join("")}
          <button type="button" class="d-new" style="margin:0 0 0 auto;min-height:34px;font-size:.74rem">Verso 1</button></div>`;
        const book = demo.querySelector(".d-book"), words = [...demo.querySelectorAll(".d-w")], colors = demo.querySelector(".d-colors");
        let anchor = null, selected = [];
        demo.querySelector(".d-cover").addEventListener("click", () => { book.classList.add("open"); colors.classList.add("on"); say("Toque numa palavra e depois em outra para marcar o trecho."); });
        const mark = (a, b) => { const [lo, hi] = a < b ? [a, b] : [b, a]; words.forEach(w => w.classList.remove("sel")); selected = words.slice(lo, hi + 1); selected.forEach(w => w.classList.add("sel")); };
        words.forEach((w, i) => w.addEventListener("click", () => {
          if (!book.classList.contains("open")) return;
          if (anchor === null) { words.forEach(x => { if (!x.dataset.painted) x.classList.remove("sel"); }); anchor = i; mark(i, i); }
          else { mark(anchor, i); anchor = null; }
        }));
        demo.querySelector(".d-colors .d-new").addEventListener("click", () => { mark(0, words.findIndex(w => w.textContent.endsWith("terra."))); anchor = null; });
        demo.querySelectorAll(".d-sw").forEach(sw => sw.addEventListener("click", () => {
          if (!selected.length) { toast("Primeiro selecione algumas palavras"); return; }
          demo.querySelectorAll(".d-sw").forEach(s => s.classList.remove("picked")); sw.classList.add("picked");
          selected.forEach(w => { w.style.setProperty("--hl", sw.dataset.c); w.dataset.painted = "1"; w.classList.add("sel"); });
          const [x, y] = centerOf(selected[0]); burst(x, y, 16, .6);
          selected = []; anchor = null; say("Pronto! No site, o grifo fica salvo na sua conta.");
          c.done();
        }));
        return task("Abra a capa, selecione um trecho e escolha uma cor");
      }
    },
    { pose:"teaching", kicker:"Trilhas", title:"Um caminho para o que você vive", copy:"As trilhas são estudos curtos, um passo por dia, organizados por necessidade, por tema e por livro da Bíblia. Escolha como você chega hoje e conclua a primeira lição.",
      says:"Diga como você chega e eu mostro por onde começar.", target:".main-nav a[href^='/trilhas']", spot:"As trilhas de estudo ficam aqui.",
      mount(demo, c) {
        demo.innerHTML = `<div class="d-chips" role="group" aria-label="Como você chega hoje">${TRAILS.map((t, i) => `<button type="button" class="d-chip${i ? "" : " on"}" data-t="${i}">${t[1]}</button>`).join("")}</div>
          <div class="d-trail"><img alt="" width="750" height="500"><div><small>Trilha · lição 1</small><strong></strong><span></span></div></div>
          <div class="d-quests">${[["Ler a passagem", "book"], ["Responder à pergunta do dia", "chat"], ["Levar uma prática para hoje", "check"]].map(([l, icon], i) => `<button type="button" class="d-q" data-i="${i}"><span class="ic">${ic(icon, 16)}</span><span><b>${l}</b><small>Toque para fazer</small></span></button>`).join("")}</div>`;
        const cover = demo.querySelector(".d-trail img"), name = demo.querySelector(".d-trail strong"), lesson = demo.querySelector(".d-trail span");
        const show = n => { const t = TRAILS[n]; cover.src = (ART.covers || {})[t[0]] || ART.hills; name.textContent = t[2]; lesson.textContent = t[3] + " · " + t[4]; };
        show(0);
        demo.querySelectorAll(".d-chip").forEach(chip => chip.addEventListener("click", () => { demo.querySelectorAll(".d-chip").forEach(x => x.classList.toggle("on", x === chip)); show(Number(chip.dataset.t)); }));
        let count = 0;
        demo.querySelectorAll(".d-q").forEach(q => q.addEventListener("click", () => {
          if (q.classList.contains("ok")) return;
          q.classList.add("ok"); q.querySelector("small").textContent = "Feito"; count++;
          const [x, y] = centerOf(q); burst(x, y, 12, .55);
          c.progress(count, 3);
          if (count === 3) { say("Lição concluída. Amanhã a próxima espera por você."); c.done(); }
        }));
        return task("Faça os 3 passos da lição (<span data-count>0</span>/3)");
      },
      note:"No site, suas respostas ficam guardadas no caderno e cada lição concluída conta na sua jornada."
    },
    { pose:"reading", kicker:"Praticar", title:"Guarde e nunca esqueça", copy:"Em Praticar você caminha pela Galileia com um desafio por dia, faz o quiz e memoriza. Transforme um versículo em cartão: ele volta no dia certo, cada vez mais espaçado.",
      says:"Repetir na hora certa faz o versículo ficar.", target:".main-nav a[href*='praticar']", spot:"Memorize e pratique aqui.",
      mount(demo, c) {
        demo.innerHTML = `<div class="d-mem"><div class="d-mark-row"><div class="d-page">Provérbios 3:5<span class="d-ribbon"></span></div><button type="button" class="d-mark" aria-pressed="false">${ic("bookmark", 15)}Marcar página</button></div>
          <div class="d-card-wrap"><button type="button" class="d-fc" aria-label="Virar o cartão"><span class="face front"><small>Complete o versículo · toque para virar</small><p>Confie no <i class="d-blank">Senhor</i> de todo o seu <i class="d-blank">coração</i>.</p></span>
          <span class="face back"><small>Resposta</small><p>Confie no Senhor de todo o seu coração.</p><span class="hint">Como foi?</span></span></button></div>
          <div class="d-rate"><button type="button" data-r="0" disabled>Errei</button><button type="button" data-r="1" disabled>Quase</button><button type="button" data-r="2" disabled>Acertei</button></div>
          <div class="d-boxes">${[1, 2, 3, 4, 5].map(n => `<div data-b="${n}">${n}</div>`).join("")}</div><p class="d-next-rev"></p></div>`;
        const page = demo.querySelector(".d-page"), mk = demo.querySelector(".d-mark"), fc = demo.querySelector(".d-fc"), rates = [...demo.querySelectorAll(".d-rate button")], next = demo.querySelector(".d-next-rev");
        mk.addEventListener("click", () => { const on = mk.getAttribute("aria-pressed") !== "true"; mk.setAttribute("aria-pressed", String(on)); page.classList.toggle("marked", on); if (on) toast("Página marcada"); });
        fc.addEventListener("click", () => { fc.classList.toggle("turn"); rates.forEach(b => { b.disabled = !fc.classList.contains("turn"); }); });
        rates.forEach(b => b.addEventListener("click", () => {
          const r = Number(b.dataset.r), box = [1, 3, 4][r];
          rates.forEach(x => { x.disabled = true; });
          fc.classList.add("gone");
          wait(() => { fc.parentElement.hidden = true; }, 620);
          wait(() => { demo.querySelector(`[data-b="${box}"]`).classList.add("has"); next.textContent = ["Volta amanhã", "Volta em 3 dias", "Volta em 1 semana"][r] + ": quanto mais você acerta, mais espaçado."; }, 520);
          const [x, y] = centerOf(b); burst(x, y, r === 2 ? 26 : 10, .7);
          say(r === 2 ? "Muito bem! Esse volta só daqui a uma semana." : "Sem problema. Ele volta logo para você fixar.");
          c.done();
        }));
        return task("Vire o cartão e diga como foi");
      }
    },
    { pose:"listening", kicker:"Estudo guiado", title:"Pergunte à IA sobre a passagem", copy:"A IA lê o capítulo, consulta a Bíblia do site e responde mostrando as fontes. Todo mês você tem uma cota grátis de IA. Escolha uma pergunta e envie.",
      says:"Pode perguntar. Eu mostro de onde veio a resposta.", target:"#study-link, .verse-study, .main-nav a[href='/estudo']", spot:"O Estudo guiado começa aqui.",
      mount(demo, c) {
        demo.innerHTML = `<div class="d-chat"><div class="d-thread" aria-live="polite"></div>
          <div class="d-chips">${[["ctx", "Contexto histórico"], ["rel", "Passagens relacionadas"], ["app", "Aplicar na vida"]].map(([k, l], i) => `<button type="button" class="d-chip${i ? "" : " on"}" data-k="${k}">${l}</button>`).join("")}</div>
          <div class="d-compose"><textarea rows="2" aria-label="Sua pergunta">Quero estudar Gênesis 1:1. Qual é o contexto desta passagem?</textarea><button type="button" class="d-send" aria-label="Enviar">${ic("send", 16)}</button></div>
          <div class="d-live"><button type="button" class="d-orb" aria-pressed="false" aria-label="Chat de voz">${ic("mic", 18)}</button><div><small>Chat de voz</small><span>Fale e interrompa quando quiser. Toque para ver.</span></div><div class="d-bars" aria-hidden="true">${"<i style='height:30%'></i><i style='height:80%'></i><i style='height:50%'></i><i style='height:95%'></i><i style='height:40%'></i><i style='height:70%'></i>"}</div></div></div>`;
        const thread = demo.querySelector(".d-thread"), area = demo.querySelector("textarea"), send = demo.querySelector(".d-send"), chips = [...demo.querySelectorAll(".d-chip")];
        const PROMPT = {ctx:"Quero estudar Gênesis 1:1. Qual é o contexto desta passagem?", rel:"Quais passagens se relacionam com Gênesis 1:1?", app:"Como posso aplicar Gênesis 1:1 na minha vida hoje?"};
        let kind = "ctx", busy = false, asked = false;
        chips.forEach(chip => chip.addEventListener("click", () => { chips.forEach(x => x.classList.toggle("on", x === chip)); kind = chip.dataset.k; area.value = PROMPT[kind]; }));
        function ask() {
          const question = area.value.trim();
          if (busy || !question) return;
          busy = true; send.disabled = true;
          thread.append(html(`<div class="d-me"></div>`)); thread.lastChild.textContent = question; area.value = "";
          const bot = html(`<div class="d-ai"><span class="think"><span class="d-dots"><i></i><i></i><i></i></span><span data-step>Lendo o capítulo…</span></span></div>`);
          thread.append(bot); thread.scrollTop = thread.scrollHeight;
          const steps = ["Lendo o capítulo…", "Buscando passagens na Bíblia…", "Escrevendo a resposta…"];
          steps.forEach((s, i) => wait(() => { const el = bot.querySelector("[data-step]"); if (el) el.textContent = s; }, i * 750));
          wait(() => {
            const [text, sources] = ANSWERS[kind];
            const words = text.split(" ");
            bot.textContent = "";
            const body = document.createElement("span"); bot.append(body);
            words.forEach((w, i) => wait(() => { body.textContent += (i ? " " : "") + w; thread.scrollTop = thread.scrollHeight; }, i * 38));
            wait(() => {
              const row = html(`<div class="d-src">${sources.map(s => `<span>${s}</span>`).join("")}</div>`); bot.append(row);
              thread.scrollTop = thread.scrollHeight; busy = false; send.disabled = false;
              if (!asked) { asked = true; const [x, y] = centerOf(bot); burst(x, y, 24, .8); say("Viu as fontes? Você confere cada passagem."); c.done(); }
            }, words.length * 38 + 150);
          }, steps.length * 750);
        }
        send.addEventListener("click", ask);
        area.addEventListener("keydown", e => { e.stopPropagation(); if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } });
        const live = demo.querySelector(".d-live"), orb = demo.querySelector(".d-orb");
        orb.addEventListener("click", () => { const on = !live.classList.contains("on"); live.classList.toggle("on", on); orb.setAttribute("aria-pressed", String(on)); live.querySelector("span").textContent = on ? "Ouvindo… pode falar. Toque de novo para encerrar." : "Fale e interrompa quando quiser. Toque para ver."; });
        return task("Envie a pergunta e veja a resposta com as fontes");
      },
      note:"Demonstração: no site, a IA responde com base nas passagens da Bíblia e pode errar. Confira sempre as referências."
    },
    { pose:"listening", kicker:"Oração", title:"Um lugar para orar", copy:COMMUNITY ? "O ambiente de oração tem vela, silêncio com tempo e um diário para pedidos e gratidão. Na comunidade, amigos, grupos e igrejas oram uns pelos outros. Acenda a vela e diga amém ao pedido." : "O ambiente de oração tem vela, silêncio com tempo e um diário para guardar pedidos e gratidão. Acenda a vela e guarde um pedido.",
      says:"Sem pressa. Aqui o silêncio também é oração.", target:COMMUNITY ? ".main-nav a[href^='/comunidade']" : "", spot:"Amigos, grupos, igrejas e pedidos de oração ficam aqui.",
      mount(demo, c) {
        demo.innerHTML = `<div class="d-pray"><button type="button" class="d-candle" aria-pressed="false"><span class="d-wick" aria-hidden="true"><i></i></span><span class="d-wax" aria-hidden="true"></span><b>Acender a vela</b></button>
          <div class="d-ask">${COMMUNITY ? `<small>Beto pediu oração</small><p>Pela cirurgia da minha mãe na quinta-feira.</p><button type="button" class="d-amen" aria-pressed="false">${ic("heart", 15)}<span>Amém</span> · <b>2</b></button>`
            : `<small>Diário de oração</small><p>Pela cirurgia da minha mãe na quinta-feira.</p><button type="button" class="d-amen" aria-pressed="false">${ic("bookmark", 15)}<span>Guardar no diário</span></button>`}</div></div>`;
        const candle = demo.querySelector(".d-candle"), amen = demo.querySelector(".d-amen");
        let lit = false, said = false;
        const check = () => { c.progress(Number(lit) + Number(said), 2); if (lit && said) { say(COMMUNITY ? "Ele vai saber que alguém orou." : "Quando Deus responder, você marca aqui."); c.done(); } };
        candle.addEventListener("click", () => {
          if (lit) return;
          lit = true; candle.setAttribute("aria-pressed", "true"); candle.querySelector("b").textContent = "Vela acesa";
          const [x, y] = centerOf(candle.querySelector(".d-wick")); burst(x, y, 14, .5); check();
        });
        amen.addEventListener("click", () => {
          if (said) return;
          said = true; amen.setAttribute("aria-pressed", "true");
          if (COMMUNITY) { amen.querySelector("b").textContent = "3"; toast("Beto recebe um aviso de que você orou"); }
          else { amen.querySelector("span").textContent = "Guardado"; toast("Pedido guardado no diário"); }
          check();
        });
        return task("Acenda a vela e " + (COMMUNITY ? "diga amém" : "guarde o pedido") + " (<span data-count>0</span>/2)");
      }
    },
    { pose:"welcome", kicker:"Jornada", title:"Um hábito que cresce", copy:"Cada dia tem três missões pequenas. Elas mantêm a sequência acesa, somam pontos e abrem conquistas, níveis e mascotes. No fim do ano, tudo vira a sua retrospectiva. Toque nas missões para cumprir.",
      says:"Um pouco por dia vale mais do que muito de vez em quando.", target:".streak-chip, .main-nav a[href*='hoje']", spot:"Sua sequência de dias aparece aqui.",
      mount(demo, c) {
        const QUESTS = [["Ler o versículo do dia", "book", 10], ["Fazer o quiz", "target", 15], ["Memorizar um cartão", "spark", 10]];
        demo.innerHTML = `<div class="d-jour"><div class="d-streak"><div class="d-flame">${ic("flame", 34)}</div><div><strong data-days>6</strong><span>dias seguidos</span></div>
          <div class="d-xp"><span data-xp>0</span> pontos hoje<div class="d-bar"><i></i></div></div></div>
          <div class="d-quests">${QUESTS.map(([l, icon, xp], i) => `<button type="button" class="d-q" data-i="${i}"><span class="ic">${ic(icon, 16)}</span><span><b>${l}</b><small>Toque para cumprir</small></span><em>+${xp}</em></button>`).join("")}</div>
          <div class="d-bonus">${ic("trophy", 18)}Missões completas! +20 de bônus, 7 dias seguidos e uma conquista nova</div>
          <div class="d-trails"><div>${ic("trophy", 14)}Conquistas, níveis e um mascote que cresce com você</div></div></div>`;
        let xp = 0, count = 0;
        const bar = demo.querySelector(".d-xp .d-bar i"), xpEl = demo.querySelector("[data-xp]"), flame = demo.querySelector(".d-flame");
        demo.querySelectorAll(".d-q").forEach(q => q.addEventListener("click", () => {
          if (q.classList.contains("ok")) return;
          q.classList.add("ok"); q.querySelector("small").textContent = "Cumprida"; count++;
          xp += QUESTS[Number(q.dataset.i)][2]; xpEl.textContent = xp; bar.style.setProperty("--w", Math.round(100 * xp / 55) + "%");
          const [x, y] = centerOf(q); burst(x, y, 14, .6);
          c.progress(count, 3);
          if (count === 3) {
            xp += 20; xpEl.textContent = xp; bar.style.setProperty("--w", "100%");
            demo.querySelector(".d-bonus").classList.add("on"); flame.classList.add("big"); demo.querySelector("[data-days]").textContent = "7";
            wait(() => { const [bx, by] = centerOf(flame); burst(bx, by, 60, 1.1); }, 250);
            say("Sequência de 7 dias! Esse é o poder de um passo por dia.");
            c.done();
          }
        }));
        return task("Cumpra as 3 missões (<span data-count>0</span>/3)");
      }
    },
    { pose:"welcome", kicker:"Pronto", title:"Agora é com você", copy:"Você já conhece o caminho. Leia seu versículo, siga uma trilha, pratique, ore e volte amanhã. A leitura é sempre gratuita; a IA tem uma cota grátis todo mês, e há planos para quem quiser mais. Em qualquer tela, a lupa (ou Ctrl+K) leva direto a um livro, trilha ou página.",
      says:"Boa leitura! Estarei aqui quando precisar.", target:"", spot:"",
      mount(demo, c) {
        const lit = STOPS.slice(0, LAST).filter((_, n) => done.has(n)).length;
        demo.innerHTML = `<div class="d-end"><div class="d-badge">${ic("star", 44)}<span>${lit} de ${LAST} luzes</span></div>
          <ul class="d-recap">${STOPS.slice(0, LAST).map((s, i) => `<li class="${done.has(i) ? "yes" : ""}"><i>${done.has(i) ? "●" : "○"}</i>${s}</li>`).join("")}</ul>
          <div class="d-ctas"><a class="d-cta main" href="/" data-go>${ic("book", 16)}Ler meu versículo</a><a class="d-cta" href="/hoje" data-go>${ic("flame", 15)}Missões de hoje</a><a class="d-cta" href="/trilhas" data-go>${ic("path", 15)}Escolher uma trilha</a><a class="d-cta" href="/estudo" data-go>${ic("spark", 15)}Estudar com a IA</a><a class="d-cta" href="/oracao" data-go>${ic("heart", 15)}Orar agora</a><a class="d-cta" href="/loja" data-go>${ic("nfc", 15)}Conhecer o chaveiro</a></div>
          <button type="button" class="d-again">Rever do início</button></div>`;
        demo.querySelector(".d-again").addEventListener("click", () => present(0));
        demo.querySelectorAll("[data-go]").forEach(a => a.addEventListener("click", e => { if (a.getAttribute("href") === location.pathname) { e.preventDefault(); finish(); } }));
        wait(() => { rain(); }, 400);
        c.done();
        return null;
      }
    }
  ];

  const LAST = CHAPTERS.length - 1;                       // a despedida; as etapas com luz são 0..LAST-1
  const phase = position => Math.round(position * 6 / LAST);      // 7 fases de céu (amanhecer à noite estrelada)

  // ───────── Montagem do palco ─────────
  function build() {
    dialog.innerHTML = `<div class="tz" data-ch="0" style="--i:0">
      <div class="tz-sky" aria-hidden="true">${"<i></i>".repeat(7)}</div><div class="tz-stars" aria-hidden="true"></div><div class="tz-sun" aria-hidden="true"></div>
      <div class="tz-clouds" aria-hidden="true"><img src="${ART.cloud1}" alt=""><img src="${ART.cloud2}" alt=""><img src="${ART.cloud1}" alt=""></div>
      <div class="tz-hills" aria-hidden="true"><div class="far"></div><img class="photo" src="${ART.hills}" alt=""><div class="near"></div></div>
      <div class="tz-tint" aria-hidden="true"></div><canvas class="tz-dust" aria-hidden="true"></canvas>
      <header class="tz-top"><span class="tz-brand">${ic("emblem", 22)}<span>Primeiros passos</span></span>
        <div class="tz-lamps" role="img" aria-label="Luzes acesas"><span>Luz</span><ol>${"<li></li>".repeat(LAST)}</ol></div>
        <button type="button" class="tz-close" data-end>${ic("close", 14)}<span>Sair</span></button></header>
      <div class="tz-main"><section class="tz-scene" aria-hidden="true"><div class="tz-aura"></div><img class="tz-guide" alt="" src="${ART.welcome}"><p class="tz-bubble"></p></section>
        <section class="tz-card" aria-live="polite" aria-labelledby="tz-title"><p class="tz-kicker"></p><h2 id="tz-title" tabindex="-1"></h2><p class="tz-copy"></p><div class="tz-demo"></div><p class="d-caption tz-note" hidden></p></section></div>
      <nav class="tz-trail" aria-label="Etapas do tutorial"><div class="tz-track"><ol>${STOPS.map((s, i) => `<li><button type="button" class="tz-stop" data-stop="${i}" aria-label="Etapa ${i + 1}: ${s}"><span>${s}</span></button></li>`).join("")}</ol><img class="tz-lamb" alt="" src="${ART.lamb1}"></div></nav>
      <footer class="tz-bar"><button type="button" class="tz-back" data-back aria-label="Etapa anterior">←</button><button type="button" class="tz-find" data-find hidden>${ic("compass", 16)}<span>Mostrar no site</span></button>
        <span class="tz-keys">← → navegar · Esc sair</span><button type="button" class="tz-next" data-next><span>Continuar</span><span aria-hidden="true">→</span></button></footer>
      <div class="tz-splash"><div class="tz-splash-in">${ic("emblem", 54)}<h1>Sua Bíblia de bolso, em movimento</h1><p>Uma volta de três minutos pelo que o site faz. Aqui você toca, arrasta e experimenta de verdade.</p>
        <button type="button" class="tz-start" data-start><span>Começar a jornada</span><span aria-hidden="true">→</span></button><button type="button" class="tz-skip" data-end>Agora não</button></div></div>
      <canvas class="tz-confetti" aria-hidden="true"></canvas><div class="tz-toast" role="status" aria-live="polite"></div></div>`;
    root = dialog.querySelector(".tz");
    card = root.querySelector(".tz-card"); demoBox = root.querySelector(".tz-demo"); trail = root.querySelector(".tz-track"); lamb = root.querySelector(".tz-lamb");
    bubble = root.querySelector(".tz-bubble"); confetti = root.querySelector(".tz-confetti"); dust = root.querySelector(".tz-dust"); toastEl = root.querySelector(".tz-toast");
    root.querySelector(".tz-sky i").classList.add("on");
    root.querySelectorAll("[data-stop]").forEach(b => b.addEventListener("click", () => { if (started) present(Number(b.dataset.stop)); }));
    root.querySelector("[data-back]").addEventListener("click", () => present(index - 1));
    root.querySelector("[data-next]").addEventListener("click", forward);
    root.querySelectorAll("[data-next],[data-stop]").forEach(b => { b.dataset.sfx = "none"; });    // o som de página toca em present()
    root.querySelector("[data-find]").addEventListener("click", findOnPage);
    root.querySelector("[data-start]").addEventListener("click", begin);
    root.querySelectorAll("[data-end]").forEach(b => b.addEventListener("click", () => finish()));
    stopDust = startDust(dust);
  }

  // Cada demonstração recebe um contexto preso à sua etapa: respostas que chegam depois de a pessoa seguir adiante
  // ainda acendem a luz certa.
  function lightUp() { [...root.querySelectorAll(".tz-lamps li")].forEach((li, i) => li.classList.toggle("lit", done.has(i))); }
  function makeCtx(chapter) {
    return {
      done() {
        if (done.has(chapter) && chapter < LAST) return;
        done.add(chapter); lightUp();
        if (chapter !== index) return;
        const line = root.querySelector(".tz-task"); if (line) { line.classList.add("ok"); line.classList.remove("pulse"); }
        demoBox.classList.add("done");
        snd(chapter < LAST ? "chime" : "level");
        root.querySelector("[data-next]").classList.add("ready");
        lamb.classList.remove("hop"); void lamb.offsetWidth; lamb.classList.add("hop");
        toast(chapter < LAST ? "Luz acesa! Você concluiu esta etapa." : "Jornada completa!");
      },
      progress(now, total) { if (chapter !== index) return; const n = root.querySelector("[data-count]"); if (n) n.textContent = Math.min(now, total); },
      burst, say, toast
    };
  }

  function present(position) {
    position = Math.max(0, Math.min(CHAPTERS.length - 1, position));
    const direction = position - index;
    const first = !card.dataset.ready;
    const apply = () => {
      cleanup.forEach(fn => { try { fn(); } catch (e) { /* já removido */ } }); cleanup = [];
      index = position;
      const chapter = CHAPTERS[index];
      root.dataset.ch = String(phase(index)); root.style.setProperty("--i", String(index));
      root.querySelectorAll(".tz-sky i").forEach((el, i) => el.classList.toggle("on", i === phase(index)));
      card.querySelector(".tz-kicker").innerHTML = `<b>${index + 1}</b>${chapter.kicker}`;
      const title = card.querySelector("h2"); title.textContent = chapter.title;
      card.querySelector(".tz-copy").textContent = chapter.copy;
      root.querySelectorAll(".tz-task").forEach(n => n.remove());
      demoBox.classList.remove("done"); demoBox.replaceChildren();
      const note = card.querySelector(".tz-note"); note.hidden = !chapter.note; note.textContent = chapter.note || "";
      chapter.mount(demoBox, makeCtx(index));
      demoBox.querySelectorAll(".d-sw").forEach(el => { el.dataset.sfx = "mark"; });
      demoBox.querySelectorAll(".d-fc").forEach(el => { el.dataset.sfx = "flip"; });
      if (!first && direction) snd("page");
      if (done.has(index) && index < LAST) { const t = root.querySelector(".tz-task"); if (t) { t.classList.add("ok"); t.classList.remove("pulse"); } }
      // guia
      const guide = root.querySelector(".tz-guide");
      if (guide.getAttribute("src") !== ART[chapter.pose]) { guide.src = ART[chapter.pose]; guide.classList.remove("swap"); void guide.offsetWidth; guide.classList.add("swap"); }
      say(""); wait(() => say(chapter.says), 700);
      // trilha
      root.querySelectorAll("[data-stop]").forEach((b, i) => { b.toggleAttribute("data-past", i < index); if (i === index) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current"); });
      trail.style.setProperty("--p", String(index / (CHAPTERS.length - 1)));
      walk(direction);
      // botões
      root.querySelector("[data-back]").disabled = index === 0;
      const next = root.querySelector("[data-next]"); next.classList.toggle("ready", done.has(index));
      next.firstElementChild.textContent = index === CHAPTERS.length - 1 ? "Concluir" : "Continuar";
      root.querySelector(".tz-find").hidden = !visibleTarget();
      lightUp();
      card.classList.remove("out"); card.classList.add("in"); card.scrollTop = 0;
      card.dataset.ready = "1";
      if (started) title.focus({preventScroll:true});
    };
    if (first || REDUCED || !started) { apply(); return; }
    card.classList.remove("in"); card.classList.add("out");
    setTimeout(apply, 220);
  }

  function walk(direction) {
    clearInterval(walker);
    lamb.style.scale = direction < 0 ? "-1 1" : "1 1";
    if (REDUCED || !direction) return;
    let n = 0;
    walker = setInterval(() => { lamb.src = n++ % 2 ? ART.lamb1 : ART.lamb2; if (n > 7) { clearInterval(walker); lamb.src = ART.lamb1; lamb.style.scale = "1 1"; } }, 130);
  }

  function forward() { if (index + 1 < CHAPTERS.length) present(index + 1); else finish(); }

  function begin() {
    started = true;
    const splash = root.querySelector(".tz-splash");
    splash.classList.add("gone");
    setTimeout(() => splash.remove(), 700);
    card.querySelector("h2").focus({preventScroll:true});
    say(CHAPTERS[index].says);
  }

  function visibleTarget() {
    const selector = CHAPTERS[index].target;
    if (!selector) return null;
    return [...document.querySelectorAll(selector)].find(node => {
      if (dialog.contains(node)) return false;
      const rect = node.getBoundingClientRect();
      if (node.closest("[hidden], [inert], [aria-hidden='true']") || !rect.width || !rect.height || rect.right <= 0 || rect.left >= document.documentElement.clientWidth) return false;
      return getComputedStyle(node).visibility === "visible";
    }) || null;
  }

  function findOnPage() {
    const target = visibleTarget(), label = CHAPTERS[index].spot;
    finish();
    if (target) spotlight(target, label);
  }

  function spotlight(target, label) {
    document.querySelectorAll(".tz-spot,.tz-spot-tip").forEach(n => n.remove());
    target.scrollIntoView({block:"center", behavior:"instant"});
    const spot = document.createElement("div"); spot.className = "tz-spot";
    const tip = html(`<div class="tz-spot-tip" role="status"></div>`);
    tip.textContent = label; tip.insertAdjacentHTML("beforeend", "<small>Toque em qualquer lugar para fechar</small>");
    document.body.append(spot, tip);
    const place = () => {
      const r = target.getBoundingClientRect(), pad = 7;
      spot.style.left = r.left - pad + "px"; spot.style.top = r.top - pad + "px"; spot.style.width = r.width + pad * 2 + "px"; spot.style.height = r.height + pad * 2 + "px";
      const room = innerHeight - r.bottom, tipH = tip.offsetHeight || 70;
      tip.style.top = (room > tipH + 24 ? r.bottom + 14 : Math.max(8, r.top - tipH - 14)) + "px";
      tip.style.left = Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, r.left + r.width / 2 - tip.offsetWidth / 2)) + "px";
    };
    place();
    const timer = setInterval(place, 250);
    const end = () => { clearInterval(timer); spot.remove(); tip.remove(); removeEventListener("keydown", onKey, true); removeEventListener("pointerdown", end, true); };
    const onKey = e => { if (e.key === "Escape") end(); };
    addEventListener("keydown", onKey, true);
    setTimeout(() => addEventListener("pointerdown", end, true), 350);
    setTimeout(end, 12000);
  }

  function remember() {
    if (recorded) return;
    recorded = true;
    fetch(dialog.dataset.seenUrl, {method:"POST", headers:{"X-CSRF-Token":dialog.dataset.token, Accept:"application/json"}, keepalive:true})
      .then(r => { if (!r.ok) recorded = false; }).catch(() => { recorded = false; });
  }

  function open(button) {
    if (dialog.open) return;
    opener = button; index = 0; started = false; done.clear(); burstsList.length = 0;
    build();
    document.documentElement.classList.add("tour-active");
    dialog.showModal();
    present(0);
    root.querySelector("[data-start]").focus({preventScroll:true});
    button.title = "Rever tutorial"; button.setAttribute("aria-label", "Rever tutorial");
    remember();
  }

  function finish() {
    if (!dialog.open) return;
    dialog.close();
  }

  dialog.addEventListener("close", () => {
    cleanup.forEach(fn => { try { fn(); } catch (e) { /* já removido */ } }); cleanup = [];
    if (stopDust) stopDust(); stopDust = null;
    clearInterval(walker); clearTimeout(bubbleTimer); clearTimeout(toastTimer);
    burstsList.length = 0;
    dialog.replaceChildren();
    document.documentElement.classList.remove("tour-active");
    const back = opener && opener.isConnected ? opener : document.querySelector("main h1") || document.querySelector(".brand");
    if (back) { if (!back.matches("a,button,input,textarea,[tabindex]")) back.tabIndex = -1; back.focus({preventScroll:true}); }
  });
  dialog.addEventListener("cancel", e => { e.preventDefault(); finish(); });
  dialog.addEventListener("keydown", e => {
    if (!started || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    if (/^(TEXTAREA|INPUT|SELECT)$/.test(e.target.tagName)) return;
    if (e.key === "ArrowRight") { e.preventDefault(); forward(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); present(index - 1); }
  });
  // Deslizar sobre a cena troca de etapa no celular.
  let swipe = null;
  dialog.addEventListener("touchstart", e => { swipe = e.target.closest(".tz-scene, .tz-top, .tz-trail") ? e.touches[0].clientX : null; }, {passive:true});
  dialog.addEventListener("touchend", e => {
    if (swipe === null || !started) return;
    const dx = e.changedTouches[0].clientX - swipe; swipe = null;
    if (Math.abs(dx) > 70) (dx < 0 ? forward : () => present(index - 1))();
  }, {passive:true});

  window.BibliaTour = {open};
})();
