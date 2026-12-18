/* Praticar: O Caminho, rota após rota (Galileia, Páscoa, Atos...).
   A página (rotas, mapa da rota atual, pedras, pegadas, companheiros) e a caminhada em tela cheia. STOPS é a lista
   global das paradas de todas as rotas; o progresso (S.reached) é o índice global. As respostas ficam no servidor:
   cada passo é conferido em /caminho/passo. O visitante guarda o progresso neste aparelho e ele entra na conta
   quando a pessoa entra (/caminho/importar). Som desligado até a pessoa ligar (mesma preferência do sound.js). */
(() => {
  "use strict";
  const root = document.getElementById("cw");
  if (!root) return;
  const DATA = JSON.parse(document.getElementById("cw-data").textContent);
  const STOPS = DATA.stops, PALS = DATA.pals, TODAY = DATA.today, ROUTES = DATA.routes, LAST = STOPS.length - 1;
  const GUEST = root.dataset.guest === "1";
  const STATIC = root.dataset.static;
  const KEY = "biblia.caminho.v1", CLOCK_KEY = "biblia.caminho.relogio";
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const reduce = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const img = name => STATIC + "personagens/" + name + ".webp";
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

  async function post(url, body) {
    const res = await fetch(url, {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf(), "X-Requested-With": "fetch"}, body: JSON.stringify(body || {})});
    if (!res.ok) { const err = new Error(String(res.status)); err.status = res.status; throw err; }
    return res.json();
  }

  /* Ícones das paradas: traço único, uma cor. */
  const IC = {
    casa: '<path d="M4 20V10l8-6 8 6v10"/><path d="M10 20v-5h4v5"/><path d="M2 20h20"/>',
    rio: '<path d="M3 8c2 0 2 1.5 4.5 1.5S10 8 12 8s2 1.5 4.5 1.5S19 8 21 8"/><path d="M3 13c2 0 2 1.5 4.5 1.5S10 13 12 13s2 1.5 4.5 1.5S19 13 21 13"/><path d="M3 18c2 0 2 1.5 4.5 1.5S10 18 12 18s2 1.5 4.5 1.5S19 18 21 18"/>',
    jarro: '<path d="M8 3h8M9 3v3c-3 1-4 4-4 7 0 4 3 8 7 8s7-4 7-8c0-3-1-6-4-7V3"/><path d="M6 12h12"/>',
    barco: '<path d="M3 15h18l-3 5H6z"/><path d="M12 3v12M12 4l6 9h-6"/>',
    cidade: '<path d="M3 20V11h4V7h4v4h2V5h4v6h4v9z"/><path d="M10 20v-3h4v3"/>',
    monte: '<path d="M2 20l7-11 4 6 3-4 6 9z"/><path d="M7.5 11.5l1.5 1 1.5-1"/>',
    onda: '<path d="M2 15c3 0 3-4 6-4s3 4 6 4 3-4 6-4"/><path d="M4 20h16"/><path d="M12 3v5"/><path d="M9 6l3-3 3 3"/>',
    pao: '<path d="M4 13a8 5 0 0 1 16 0v3a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><path d="M8 10l1 3M12 9v3M16 10l-1 3"/>',
    rocha: '<path d="M3 19l3-8 5-4 6 2 4 10z"/><path d="M9 12l2 3 3-1"/>',
    luz: '<path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"/><circle cx="12" cy="12" r="3.5"/>',
    arvore: '<path d="M12 21v-8"/><path d="M12 13c-5 0-7-3-7-6 2 0 4 0 5 2 0-3 1-5 2-6 1 1 2 3 2 6 1-2 3-2 5-2 0 3-2 6-7 6z"/>',
    tumulo: '<path d="M3 20h18"/><path d="M5 20v-6a7 7 0 0 1 14 0v6"/><circle cx="12" cy="15" r="3"/>',
    portao: '<path d="M3 21V8l3-3 3 3v13M15 21V8l3-3 3 3v13M9 11h6M9 21v-6a3 3 0 0 1 6 0v6"/>',
  };
  Object.assign(IC, DATA.icons || {});
  const icon = k => `<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${IC[k] || IC.rocha}</svg>`;
  const FOOT = '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><ellipse cx="9" cy="14" rx="3.4" ry="5"/><circle cx="7" cy="6.5" r="1.3"/><circle cx="9.6" cy="5.6" r="1.3"/><circle cx="12" cy="6.4" r="1.2"/><ellipse cx="16" cy="9" rx="2.6" ry="3.8" opacity=".55"/></svg>';
  const SPEAKER = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M16.5 9a4 4 0 0 1 0 6"/></svg>';
  const mascot = (slug, size = 56, cls = "") => {
    const t = document.getElementById("cw-m-" + slug);
    if (!t) return "";
    const svg = t.content.firstElementChild.cloneNode(true);
    svg.setAttribute("width", size); svg.setAttribute("height", size);
    if (cls) svg.classList.add(...cls.split(" ").filter(Boolean));
    return svg.outerHTML;
  };

  const routeOf = i => { const s = STOPS[Math.max(0, Math.min(i, LAST))]; return ROUTES.find(r => r.id === s.route); };
  const routeStops = route => STOPS.slice(route.start, route.end + 1);
  const helpOf = slug => (PALS[slug] && PALS[slug].help) || "Só companhia: anda junto, sem mudar nada na caminhada.";

  /* ───── Estado: conta (servidor) ou aparelho (visitante) ───── */
  const local = {
    read() { try { return JSON.parse(localStorage.getItem(KEY) || "null"); } catch { return null; } },
    write(v) { try { localStorage.setItem(KEY, JSON.stringify(v)); } catch {} },
    clear() { try { localStorage.removeItem(KEY); } catch {} },
  };
  const addDays = (iso, n) => { const d = new Date(iso + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
  const LETTERS = ["D", "S", "T", "Q", "Q", "S", "S"], NAMES = ["domingo", "segunda", "terça", "quarta", "quinta", "sexta", "sábado"];

  function guestState() {
    const g = local.read() || {reached: -1, last: "", stones: {}, days: []};
    const n = parseInt(g.reached, 10);
    const reached = Math.max(-1, Math.min(STOPS.length - 1, Number.isFinite(n) ? n : -1));
    const stones = {};
    for (const s of STOPS.slice(0, reached + 1)) {
      const st = (g.stones || {})[s.id] || {box: 0, due: TODAY};
      stones[s.id] = {box: st.box || 0, due: (st.due || TODAY) <= TODAY, dueDay: st.due || TODAY};
    }
    const days = new Set(g.days || []);
    const week = [];
    for (let back = 6; back >= 0; back--) {
      const day = addDays(TODAY, -back), wd = new Date(day + "T12:00:00Z").getUTCDay();
      week.push({date: day, letter: LETTERS[wd], name: back ? NAMES[wd] : "hoje", state: days.has(day) ? "walk" : "none", today: !back});
    }
    const past = [...days].filter(d => d < TODAY).sort();
    const away = past.length ? Math.round((Date.parse(TODAY) - Date.parse(past[past.length - 1])) / 864e5) : null;
    return {reached, walked_today: g.last === TODAY, stones, due_total: 0, week, streak: null, away,
            pals: STOPS.slice(0, reached + 1).map(s => s.pal).filter(Boolean), daysCount: days.size};
  }
  let S = GUEST ? guestState() : DATA.state;

  function saveGuest(mut) {
    const g = local.read() || {reached: -1, last: "", stones: {}, days: []};
    mut(g); local.write(g); S = guestState();
  }

  const dueStones = () => STOPS.filter(s => S.stones[s.id] && S.stones[s.id].due);
  const dueCount = () => Math.max(dueStones().length, S.due_total || 0);

  /* ───── Página ───── */
  const PREP = {de: {"": "de", o: "do", a: "da", os: "dos", as: "das"}, a: {"": "a", o: "ao", a: "à", os: "aos", as: "às"},
    em: {"": "em", o: "no", a: "na", os: "nos", as: "nas"}, para: {"": "para", o: "para o", a: "para a", os: "para os", as: "para as"}};
  const at = (stop, prep) => `${PREP[prep][stop.art || ""]} ${stop.name}`;

  /* A rota que o mapa mostra: a da próxima parada; no dia em que a pessoa chegou, a da parada de hoje. */
  const mapRoute = () => routeOf(S.walked_today || S.reached >= LAST ? S.reached : S.reached + 1);

  function heroCopy() {
    const r = S.reached, due = dueCount();
    if (r < 0) return {title: "Atravesse a Galileia, um versículo por dia.",
      lead: "Treze paradas de Nazaré a Jerusalém. Em cada uma, três minutos para completar, montar e guardar de cor a palavra dita ali.",
      go: "Dar o primeiro passo", action: "walk", note: "Primeira parada: Nazaré · 3 min" + (GUEST ? " · sem criar conta" : "")};
    const here = STOPS[r], route = routeOf(r);
    if (r >= LAST) return {title: `Você chegou ${at(here, "a")}.`,
      lead: `O caminho inteiro terminou: ${STOPS.length} paradas, ${STOPS.length} pedras. Elas continuam com você: cada uma volta no dia certo para não esquecer.`,
      go: due ? `Polir ${plural(due, "pedra", "pedras")}` : "Treino livre", action: due ? "polish" : "games", note: `${ROUTES.length} rotas, ${STOPS.length} pedras.`};
    const nxt = STOPS[r + 1], nroute = routeOf(r + 1), opens = nroute !== route;
    if (S.walked_today) {
      const n = Math.min(due, 3);
      return {title: `Você chegou ${at(here, "a")}.`,
        lead: (opens ? `${route.name} terminou. Amanhã começa ${nroute.name}, ${nroute.span}.` : `Amanhã o caminho segue ${at(nxt, "para")}.`) + " Se quiser ficar mais um pouco, tire a poeira das pedras que já tem.",
        go: n ? `Polir ${plural(n, "pedra", "pedras")}` : "Treino livre", action: n ? "polish" : "games", note: "A caminhada de hoje já conta."};
    }
    if (opens) return {title: `Você está ${at(here, "em")}.`, lead: `Hoje começa ${nroute.name}, ${nroute.span}. ${nroute.tagline}`.trim(),
      go: "Começar a nova rota", action: "walk", note: `Rota ${nroute.number} de ${ROUTES.length} · ${nxt.name} · 3 min`};
    const left = nroute.end - r;
    const lead = S.away != null && S.away >= 3
      ? `Que bom te ver de novo. Nada se perdeu: você continua ${at(here, "em")}. Hoje o caminho segue ${at(nxt, "para")}, só com a pedra mais empoeirada no trajeto.`
      : `Hoje o caminho segue ${at(nxt, "para")}${due ? `, e ${due} ${due > 1 ? "pedras pedem" : "pedra pede"} revisão no trajeto` : ""}. ${left === 1 ? "Falta" : "Faltam"} ${plural(left, "parada", "paradas")} ${nroute.until}.`;
    return {title: `Você está ${at(here, "em")}.`, lead, go: "Seguir caminhada", action: "walk", note: `${nxt.name} · 3 min`};
  }

  function renderHero() {
    const h = heroCopy();
    $("#cw-title").textContent = h.title;
    $("#cw-lead").textContent = h.lead;
    $("#cw-go-label").textContent = h.go;
    $("#cw-go").dataset.action = h.action;
    $("#cw-note").textContent = h.note;
  }

  function renderToday() {
    const r = S.reached, nx = STOPS[Math.min(r + 1, LAST)], due = dueStones(), h = heroCopy();
    const walks = S.week.filter(d => d.state === "walk").length;
    const label = S.streak ? `${plural(S.streak, "dia seguido", "dias seguidos")} de prática` : walks ? `${plural(walks, "dia", "dias")} no caminho nesta semana` : "Os seus passos da semana aparecem aqui.";
    const week = S.week.map(d => `<li class="${d.state} ${d.today ? "now" : ""}" title="${esc(d.name)}"><i>${FOOT}</i><span aria-hidden="true">${d.today ? "hoje" : d.letter}</span><span class="visually-hidden">${esc(d.name)}: ${d.state === "walk" ? "caminhou" : d.state === "practice" ? "praticou" : "sem passos"}</span></li>`).join("");
    const done = r >= LAST;
    $("#cw-today").innerHTML = `
      <h2 id="cw-today-title">${S.walked_today ? "Caminhada feita" : done ? "Caminho completo" : "Caminhada de hoje"}</h2>
      <small>${label}</small>
      <ol class="cw-week" aria-label="Últimos 7 dias">${week}</ol>
      ${done ? "" : `<div class="cw-line">${icon(nx.icon)}<span><b>${S.walked_today ? "Amanhã: " : "Destino: "}${esc(nx.name)}</b><small>${esc(nx.scene)}</small></span></div>`}
      <div class="cw-line">${icon("rocha")}<span><b>${due.length ? plural(due.length, "pedra empoeirada", "pedras empoeiradas") : "Nenhuma pedra com poeira"}</b><small>${due.length ? due.map(s => s.short).join(" · ") + (S.walked_today ? (due.length > 1 ? " podem ser polidas agora." : " pode ser polida agora.") : (due.length > 1 ? " entram na caminhada." : " entra na caminhada.")) : (r < 0 ? "Sua primeira pedra fica em Nazaré." : "Tudo em dia.")}${!GUEST && S.due_total > due.length ? ` Mais ${plural(S.due_total - due.length, "versículo", "versículos")} do baralho para revisar.` : ""}</small></span></div>
      <button class="cw-btn cw-primary cw-wide" type="button" data-action="${h.action}">${esc(h.go)}</button>
      ${(S.walked_today || done) && h.action !== "games" ? `<a class="cw-alt" href="/memorizar/jogo">Jogos livres com as suas pedras</a>` : ""}`;
  }

  /* Mapa da rota atual: estrada em SVG e marcos em HTML nas mesmas coordenadas. data-i é o índice global. */
  let geom = null, animating = false;
  function renderMap() {
    const board = $("#cw-board"), W = board.clientWidth || 360;
    const route = mapRoute(), RS = routeStops(route), base = route.start;
    const R = S.reached - base;          // parada alcançada dentro da rota (-1: ainda no começo dela)
    const lastRoute = route.number === ROUTES.length;
    root.dataset.mood = route.mood || "day";
    const shownTo = Math.min(RS.length - 2, R + 3);
    const items = RS.slice(0, shownTo + 1).map((s, k) => ({s, i: base + k}));
    const hidden = RS.length - 1 - (shownTo + 1);
    const gapY = W < 560 ? 150 : 165, top = 112;
    const xs = [0.27, 0.73];
    const pts = items.map((_, k) => ({x: W * xs[k % 2] + (k % 2 ? -1 : 1) * Math.min(18, W * .02) * (k % 3), y: top + k * gapY}));
    const fogY = pts[pts.length - 1].y + gapY * .95;
    const fogH = hidden > 0 ? 150 : 0;
    const last = {x: W * (items.length % 2 ? 0.73 : 0.27), y: hidden > 0 ? fogY + fogH + 80 : pts[pts.length - 1].y + gapY};
    pts.push(last); items.push({s: RS[RS.length - 1], i: route.end});
    const H = last.y + 110;
    board.style.height = H + "px";
    const pathTo = k => {
      let d = `M ${pts[0].x} ${pts[0].y - 60} L ${pts[0].x} ${pts[0].y}`;
      for (let j = 1; j <= k; j++) { const a = pts[j - 1], b = pts[j], my = (b.y - a.y) / 2; d += ` C ${a.x} ${a.y + my}, ${b.x} ${b.y - my}, ${b.x} ${b.y}`; }
      return d;
    };
    const d = pathTo(pts.length - 1);
    const tufts = pts.map((p, k) => `<path class="tuft" d="M${(k % 2 ? p.x - 70 : p.x + 64)} ${p.y + 46}q3-9 6 0q3-12 6 0q3-8 6 0z"/>`).join("");
    board.innerHTML = `<svg class="cw-road" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
      <path class="edge" d="${d}"/><path class="bed" d="${d}"/><path class="dash" d="${d}"/><path class="trod" d="${d}"/>${tufts}</svg>`;
    const svg = $("svg.cw-road", board), probe = document.createElementNS("http://www.w3.org/2000/svg", "path");
    svg.appendChild(probe);
    const lens = pts.map((_, k) => { probe.setAttribute("d", pathTo(k)); return probe.getTotalLength(); });
    probe.remove();
    const trod = $(".trod", board), total = trod.getTotalLength();
    const k0 = items.findIndex(it => it.i === S.reached);
    const doneLen = R < 0 ? 0 : lens[k0];
    trod.style.transition = "none"; trod.style.setProperty("--len", total); trod.style.setProperty("--off", total - doneLen);
    requestAnimationFrame(() => requestAnimationFrame(() => { trod.style.transition = ""; }));
    geom = {pts, lens, items, total, trod, route: route.id};

    items.forEach(({s, i}, k) => {
      const p = pts[k];
      const state = i <= S.reached ? "done" : i === S.reached + 1 ? "next" : "far";
      const side = k % 2 ? "l" : "r";
      const el = document.createElement(state === "far" ? "div" : "button");
      if (state !== "far") el.type = "button";
      el.className = `cw-stop ${side} ${state}${i === route.end ? " goal" : ""}`;
      el.style.left = p.x + "px"; el.style.top = p.y + "px";
      el.dataset.i = i;
      const st = S.stones[s.id];
      const sub = state === "done" ? `<span class="ref">${esc(s.short)}${st && st.due ? " · pedra empoeirada" : ""}</span>`
        : state === "next" ? `<span class="st">${S.walked_today ? "Amanhã" : "Próxima parada"} · 3 min</span>`
        : i === route.end ? `<span class="st">${lastRoute ? "Fim do caminho" : "Fim desta rota"}</span>` : `<span class="st">Logo adiante</span>`;
      const palHere = s.pal && state === "done" ? `<span class="pal">${mascot(s.pal, 34)}</span>` : "";
      el.innerHTML = `<span class="mark">${icon(s.icon)}${palHere}</span><span class="txt"><span class="nm">${esc(s.name)}</span>${sub}</span>`;
      el.setAttribute("aria-label", `${s.name}: ${state === "done" ? "parada alcançada" : state === "next" ? (S.walked_today ? "próxima parada, amanhã" : "próxima parada") : "ainda adiante"}`);
      if (state === "far") el.setAttribute("aria-hidden", "true");
      board.appendChild(el);
      el.style.maxWidth = Math.max(120, Math.min(330, side === "r" ? W - p.x + 32 - 12 : p.x + 32 - 12)) + "px";
    });
    if (hidden > 0) {
      const fog = document.createElement("div");
      fog.className = "cw-fog";
      fog.style.top = (fogY - 30) + "px"; fog.style.height = (fogH + 30) + "px";
      fog.innerHTML = `<div class="clouds" aria-hidden="true"><img class="cw-float" src="${img("nuvem-creme")}" alt="" style="left:-4%;top:0;width:58%"><img src="${img("nuvem-ocre")}" alt="" style="right:-6%;top:30%;width:48%"><img class="cw-float" src="${img("nuvem-creme")}" alt="" style="left:22%;top:46%;width:52%"><i class="band"></i><i class="band"></i><i class="band"></i></div>
        <p><b>Mais ${hidden} paradas na neblina</b>Elas aparecem conforme você chega perto.</p>`;
      board.appendChild(fog);
    }
    const w = document.createElement("img");
    w.className = "cw-walker"; w.id = "cw-walker"; w.alt = ""; w.src = img("ovelha-passo-1");
    const pos = R < 0 ? {x: pts[0].x, y: pts[0].y - 52} : pts[k0];
    w.style.left = pos.x + "px"; w.style.top = pos.y + "px";
    board.appendChild(w);
    const n = Math.max(0, R + 1);
    $("#cw-map-title").textContent = route.name;
    $("#cw-map-span").textContent = `Rota ${route.number} de ${ROUTES.length} · ${route.span[0].toUpperCase()}${route.span.slice(1)}`;
    $("#cw-map-count").textContent = `${n} de ${RS.length} paradas`;
    $("#cw-meter").style.width = (n / RS.length * 100) + "%";
  }

  /* Faixa com todas as rotas: feitas, a atual e as próximas. */
  function renderRoutes() {
    const done = Math.max(0, S.reached + 1);
    $("#cw-total").textContent = S.reached < 0 ? `${STOPS.length} paradas no caminho` : `Parada ${done} de ${STOPS.length}`;
    $("#cw-rlist").innerHTML = ROUTES.map(r => {
      const n = r.end - r.start + 1, got = Math.max(0, Math.min(n, S.reached - r.start + 1));
      const state = got >= n ? "done" : r.start <= S.reached + 1 && S.reached + 1 <= r.end ? "now" : "later";
      const label = state === "done" ? "Feita" : state === "now" ? `${got} de ${n}` : `${n} paradas`;
      return `<li class="${state}"${state === "now" ? ' aria-current="step"' : ""}><span class="num" aria-hidden="true">${state === "done" ? "✓" : r.number}</span>
        <span class="txt"><b>${esc(r.name)}</b><small>${esc(r.span[0].toUpperCase() + r.span.slice(1))}</small><em>${label}</em></span>
        ${state === "now" ? `<i class="bar" aria-hidden="true"><i style="width:${got / n * 100}%"></i></i>` : ""}</li>`;
    }).join("");
    const now = $("#cw-rlist .now");
    if (now && !animating) { const list = $("#cw-rlist"); list.scrollLeft = Math.max(0, now.offsetLeft - list.clientWidth / 2 + now.clientWidth / 2); }
  }

  /* A ovelha anda pela estrada até a parada nova. */
  function walkTo(idx, done) {
    const w = $("#cw-walker");
    if (!w || !geom) return done && done();
    const k1 = geom.items.findIndex(it => it.i === idx);
    if (k1 < 0) return done && done();
    const fromLen = k1 === 0 ? 0 : geom.lens[k1 - 1], toLen = geom.lens[k1];
    const path = geom.trod, t0 = performance.now(), dur = reduce() ? 1 : 2200;
    let frame = 0;
    animating = true;
    path.style.transition = "none";
    function tick(now) {
      const t = Math.min(1, (now - t0) / dur), e = t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      const L = fromLen + (toLen - fromLen) * e, p = path.getPointAtLength(L), p2 = path.getPointAtLength(Math.min(geom.total, L + 2));
      w.style.left = p.x + "px"; w.style.top = p.y + "px";
      w.classList.toggle("flip", p2.x < p.x);
      if (++frame % 9 === 0) w.src = img(w.src.includes("passo-1") ? "ovelha-passo-2" : "ovelha-passo-1");
      path.style.setProperty("--off", geom.total - L);
      if (t < 1) requestAnimationFrame(tick);
      else { w.src = img("ovelha-salta"); sfx.arrive(); setTimeout(() => { animating = false; w.src = img("ovelha-passo-1"); done && done(); }, 900); }
    }
    requestAnimationFrame(tick);
  }

  function stoneSVG(s) {
    const shape = ["M10 66 Q4 40 24 24 Q44 8 70 16 Q92 26 88 52 Q86 70 60 72 Z", "M8 64 Q10 34 34 20 Q60 10 80 26 Q94 44 86 66 Q50 76 8 64 Z", "M12 68 Q6 46 18 30 Q40 6 66 14 Q90 22 90 50 Q88 70 54 72 Z"][s.id.length % 3];
    return `<svg viewBox="0 0 96 80" aria-hidden="true"><ellipse cx="48" cy="72" rx="40" ry="5" fill="currentColor" opacity=".12"/><path class="rock2" d="${shape}" transform="translate(2 3)"/><path class="rock" d="${shape}"/>
      <path class="dust" d="M22 30 Q40 18 60 22 Q74 26 80 34 Q60 30 44 32 Q30 34 22 30 Z"/><circle class="dust" cx="30" cy="54" r="5"/><circle class="dust" cx="68" cy="50" r="4"/>
      <text class="carve" x="48" y="50">${esc(s.short)}</text></svg>`;
  }
  const stage = b => b >= 5 ? "guardada de cor" : b >= 3 ? "firmando" : b >= 1 ? "aprendendo" : "nova";
  function renderStones() {
    const box = $("#cw-stones"), have = STOPS.filter(s => S.stones[s.id]);
    if (!have.length) { box.innerHTML = `<p class="cw-empty">Nenhuma pedra ainda. A primeira fica em Nazaré, depois da sua primeira caminhada.</p>`; return; }
    box.innerHTML = `<div class="cw-stones">${have.map(s => { const st = S.stones[s.id];
      return `<button type="button" class="cw-stone ${st.due ? "due" : ""} ${st.box >= 5 ? "kept" : ""}" data-stone="${s.id}" aria-label="${esc(s.ref)}, ${esc(s.name)}: ${st.due ? "pede revisão" : stage(st.box)}">${stoneSVG(s)}<b>${esc(s.name)}</b>${st.due ? "pede revisão" : stage(st.box)}</button>`; }).join("")}</div>
      <div class="cw-legend"><span>nova ou aprendendo</span><span class="l2">empoeirada: volta na caminhada</span><span class="l3">guardada de cor</span></div>`;
  }
  function renderPals() {
    for (const card of document.querySelectorAll(".cw-pal")) {
      const slug = card.dataset.pal, met = S.pals.includes(slug), k = STOPS.findIndex(s => s.pal === slug), stop = k >= 0 ? {...STOPS[k], i: k} : null;
      card.classList.toggle("locked", !met);
      const svg = card.querySelector("svg.mascot");
      svg.classList.toggle("is-locked", !met); svg.classList.toggle("is-lit", met);
      const where = stop ? `${stop.name}${routeOf(stop.i).id !== mapRoute().id ? `, no ${routeOf(stop.i).name}` : ""}` : "outra parada";
      card.querySelector("b").textContent = met ? PALS[slug].name : "Ainda não";
      card.querySelector("small").textContent = met ? helpOf(slug) : `Espera por você em ${where}.`;
    }
  }
  function renderAll() { renderHero(); renderToday(); renderMap(); renderRoutes(); renderStones(); renderPals(); }

  /* ───── Som: Web Audio sintetizado, com a mesma chave do sound.js (efeitos) ───── */
  const soundStore = () => (document.documentElement.dataset.cookies === "preferences" ? localStorage : sessionStorage);
  let soundOn = false;
  try { soundOn = !!JSON.parse(soundStore().getItem("biblia.som.v1") || "{}").sfx; } catch {}
  let ac = null;
  function actx() { if (!ac) { const A = window.AudioContext || window.webkitAudioContext; if (!A) return null; ac = new A(); } if (ac.state === "suspended") ac.resume().catch(() => {}); return ac; }
  function tone(f, t, dur, peak = .12, type = "sine") {
    const c = actx(); if (!c) return;
    const o = c.createOscillator(), g = c.createGain(), t0 = c.currentTime + t;
    o.type = type; o.frequency.setValueAtTime(f, t0);
    g.gain.setValueAtTime(.0001, t0); g.gain.exponentialRampToValueAtTime(peak, t0 + .01); g.gain.exponentialRampToValueAtTime(.0001, t0 + dur);
    o.connect(g); g.connect(c.destination); o.start(t0); o.stop(t0 + dur + .05);
  }
  const SCALE = [523.25, 587.33, 659.25, 783.99, 880, 1046.5, 1174.66, 1318.5];
  const sfx = {
    tap() { soundOn && tone(660, 0, .06, .05, "triangle"); },
    right(n) { if (!soundOn) return; const b = SCALE[Math.min(n, SCALE.length - 1)]; tone(b, 0, .25, .12); tone(b * 1.5, .07, .35, .09); if (n >= 3) tone(b * 2, .14, .4, .06); },
    wrong() { if (!soundOn) return; tone(220, 0, .22, .08, "triangle"); tone(196, .1, .3, .07, "triangle"); },
    step() { soundOn && tone(392, 0, .08, .05, "triangle"); },
    arrive() { if (!soundOn) return; [523.25, 659.25, 783.99, 1046.5, 1318.5].forEach((f, i) => tone(f, i * .11, 1.2, .09)); },
  };
  const buzz = ms => { try { if (navigator.vibrate && !reduce()) navigator.vibrate(ms); } catch {} };
  function paintSound() {
    const b = $("#cw-sound");
    b.setAttribute("aria-pressed", String(soundOn));
    b.setAttribute("aria-label", soundOn ? "Som ligado" : "Som desligado");
  }
  function setSound(on) {
    soundOn = on; paintSound();
    try { const st = soundStore(), p = JSON.parse(st.getItem("biblia.som.v1") || "{}"); p.sfx = on; st.setItem("biblia.som.v1", JSON.stringify(p)); } catch {}
    if (window.BibliaSound) window.BibliaSound.setSfx(on);
    if (on) { actx(); sfx.right(2); }
  }

  /* ───── A caminhada ───── */
  let run = null, opener = null, pushed = false;
  const session = $("#cw-session"), stageEl = $("#cw-stage");
  const SCORED = new Set(["gap", "q", "build", "recall", "flash"]);
  let toastTimer;
  function toast(t) { const el = $("#cw-toast"); el.textContent = t; el.classList.add("on"); clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove("on"), 3200); }
  const siteToast = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));

  async function startSession(mode, fromHistory) {
    if (run) return;
    const body = {mode};
    if (GUEST) { body.reached = S.reached; body.due = dueStones().map(s => ({stop: s.id, box: S.stones[s.id].box})); }
    let out;
    try { out = await post("/caminho/iniciar", body); }
    catch { siteToast("Não consegui abrir a caminhada agora. Tente de novo em instantes."); if (fromHistory) history.replaceState(null, "", "/praticar"); return; }
    if (!out.ok) {
      siteToast(out.message);
      if (out.reason === "hoje" && !S.walked_today) { S.walked_today = true; renderAll(); }
      if (fromHistory) history.replaceState(null, "", "/praticar");
      return;
    }
    run = {id: out.walk, mode: out.mode, steps: out.steps, origin: out.origin, dest: out.dest, pals: out.pals || [],
           i: 0, marks: [], combo: 0, best: 0, stones: {}};
    opener = document.activeElement;
    if (!fromHistory) { history.pushState({cw: 1}, "", "/praticar/caminhada"); pushed = true; }
    session.hidden = false;
    document.body.style.overflow = "hidden";
    root.querySelectorAll(".cw-hero, .cw-layout").forEach(el => el.setAttribute("inert", ""));
    document.querySelectorAll(".masthead, .tabbar, .site-foot").forEach(el => el.setAttribute("inert", ""));
    paintSound();
    showStep();
    setTimeout(() => $("#cw-close").focus(), 60);
  }

  function closeSession(viaHistory) {
    document.querySelector("dialog.share-sheet[open]")?.close();
    if (!run && session.hidden) return;
    run = null;
    session.hidden = true;
    hideFb();
    document.body.style.overflow = "";
    root.querySelectorAll("[inert]").forEach(el => el.removeAttribute("inert"));
    document.querySelectorAll(".masthead, .tabbar, .site-foot").forEach(el => el.removeAttribute("inert"));
    try { speechSynthesis.cancel(); } catch {}
    if (!viaHistory) { if (pushed) { pushed = false; history.back(); } else history.replaceState(null, "", "/praticar"); }
    else pushed = false;
    if (opener && document.contains(opener)) opener.focus({preventScroll: true});
  }
  function askClose() {
    if (!run) return closeSession();
    const kind = run.steps[run.i].k;
    if (run.i > 0 && kind !== "arrive" && !confirm("Sair agora? A caminhada de hoje fica para depois.")) return;
    if (kind === "arrive" && run.arrived) return finish();
    closeSession();
  }

  const scoredCount = () => run.steps.filter(s => SCORED.has(s.k)).length;
  function renderTrail() {
    const n = scoredCount();
    let dots = "";
    for (let i = 0; i < n; i++) dots += `<i class="${run.marks[i] === 1 ? "ok" : run.marks[i] === 0 ? "miss" : ""}"></i>`;
    dots += `<i class="end ${run.steps[run.i].k === "arrive" ? "ok" : ""}"></i>`;
    const pos = Math.min(run.marks.length, n) / n;
    $("#cw-trail").innerHTML = `<span class="from">${esc(run.origin)}</span><span class="to">${esc(run.dest)}</span>
      <span class="cw-combo ${run.combo >= 2 ? "on" : ""}" id="cw-combo">Embalo · ${run.combo} seguidas</span>
      <div class="steps">${dots}</div><img class="lamb" src="${img(run.marks.length % 2 ? "ovelha-passo-2" : "ovelha-passo-1")}" alt="" style="left:calc(${pos * 100}% * .92 + 4%)">`;
    $("#cw-progress").textContent = `Passo ${Math.min(run.marks.length + 1, n)} de ${n}`;
  }

  function showStep() {
    hideFb();
    const st = run.steps[run.i];
    stageEl.scrollTop = 0;
    stageEl.innerHTML = VIEWS[st.k](st);
    BINDS[st.k](st);
    renderTrail();
    const h = stageEl.querySelector("h2, .cw-verse");
    if (h && run.i > 0) { h.setAttribute("tabindex", "-1"); h.focus({preventScroll: true}); }
  }
  function next() { run.i++; if (run.i < run.steps.length) showStep(); }

  const optionButtons = (options, two) => `<div class="cw-opts ${two ? "two" : ""}" id="cw-opts">${options.map((o, i) => `<button class="cw-opt" type="button" data-v="${esc(o)}"><kbd>${i + 1}</kbd>${esc(o)}</button>`).join("")}</div>`;

  const VIEWS = {
    route(s) {
      return `<div class="cw-card cw-opening" data-mood="${esc(s.mood || "day")}"><div class="vista" aria-hidden="true"></div>
        <p class="cw-kicker">Rota ${s.number} de ${s.of} · ${plural(s.stops, "parada", "paradas")}</p>
        <h2>${esc(s.name)}</h2><p class="cw-span">${esc(s.from)} → ${esc(s.to)}</p>
        ${s.tagline ? `<p class="cw-tagline">${esc(s.tagline)}</p>` : ""}
        <p class="cw-route-intro">${esc(s.intro)}</p>
      </div><div class="cw-dock"><div class="in"><button class="cw-btn cw-primary" id="cw-begin" type="button">Começar a rota</button></div></div>`;
    },
    intro(s) {
      const first = S.reached < 0 && run.mode === "walk";
      const withOld = run.steps.some(x => x.k === "recall" && x.old);
      const welcome = S.away != null && S.away >= 3 ? `<p class="cw-welcome">Que bom te ver de novo. Nada se perdeu. Hoje é uma caminhada leve.</p>` : "";
      return `<div class="cw-card">${welcome}
        <p class="cw-kicker">${first ? "Primeira parada" : "Rumo a " + esc(s.name)}</p>
        <div class="cw-scene"><span class="mark">${icon(s.icon)}</span><p>${esc(s.scene)}</p></div>
        <p class="cw-verse">${esc(s.text)}</p>
        <span class="cw-vref">${esc(s.ref)}</span><br>
        <button class="cw-listen" type="button" id="cw-listen">${SPEAKER}Ouvir</button>
        <p class="cw-kicker" style="margin-top:1rem">Leia com calma. Depois vêm cinco passos curtos com este versículo${withOld ? " e uma pedra antiga" : ""}.</p>
      </div><div class="cw-dock"><div class="in"><button class="cw-btn cw-primary" id="cw-begin" type="button">Começar a andar</button></div></div>`;
    },
    gap(s) {
      const t = esc(s.text).replace("_____", `<span class="gap" id="cw-gap">&nbsp;</span>`);
      return `<div class="cw-card"><p class="cw-kicker">Complete a palavra</p>
        <p class="cw-verse">${t}</p><span class="cw-vref">${esc(s.ref)}</span>
        ${optionButtons(s.options, true)}
        ${s.hint ? `<button class="cw-help" type="button" id="cw-hint">${mascot("pomba", 32)}Pedir a primeira letra à pomba</button>` : ""}
        ${s.fewer ? `<p class="cw-hint-book">${mascot("corca", 34)}<span>A corça afastou uma opção errada.</span></p>` : ""}</div>`;
    },
    q(s) {
      return `<div class="cw-card"><p class="cw-kicker">Pergunta do caminho</p><h2>${esc(s.prompt)}</h2>
        <p class="cw-verse" style="font-size:1.2rem;color:var(--ink-2)">“${esc(s.quote)}”</p>
        ${s.book ? `<p class="cw-hint-book">${mascot("aguia", 34)}<span>A águia viu de cima: está em <b>${esc(s.book)}</b>.</span></p>` : ""}
        ${optionButtons(s.options, false)}</div>`;
    },
    build(s) {
      const pals = [s.given ? `${mascot("cordeiro", 34)}<span>O cordeiro já pôs o primeiro pedaço no lugar.</span>` : "",
        s.tolerance > 1 ? `${mascot("boi", 34)}<span>O boi aguenta ${s.tolerance} tropeços nesta montagem.</span>` : ""].filter(Boolean);
      return `<div class="cw-card"><p class="cw-kicker">Monte o versículo</p><h2>Toque os pedaços na ordem.</h2>
        ${pals.map(p => `<p class="cw-hint-book">${p}</p>`).join("")}
        <div class="cw-built" id="cw-built" aria-live="polite"><span class="hint">${esc(s.ref)}</span></div>
        <div class="cw-chips" id="cw-chips">${s.pieces.map((t, i) => `<button class="cw-chip" type="button" data-i="${i}">${esc(t)}</button>`).join("")}</div></div>`;
    },
    recall(s) {
      const words = s.words.split(/\s+/).filter(Boolean);
      const from = STOPS.find(x => x.id === s.stop);
      const note = s.old ? `<div class="cw-scene"><span class="mark">${icon("rocha")}</span><p>${from ? `Pedra ${PREP.de[from.art || ""]}` : "Versículo de"} <b>${esc(s.name)}</b> com poeira. Ele volta hoje para não ser esquecido.</p></div>` : "";
      const shown = s.shown || 0;
      return `<div class="cw-card"><p class="cw-kicker">${s.old ? "Pedra empoeirada" : "Agora de cor"}</p><h2>${s.old ? "Você ainda lembra?" : "Diga sem olhar."}</h2>${note}
        <p class="cw-verse cw-masked" id="cw-masked">${words.map((w, i) => `<span class="w${i < shown ? "" : " hide"}" data-f="${esc(w[0])}">${esc(w)}</span>`).join("")}</p>
        <span class="cw-vref">${esc(s.ref)}</span>
        ${shown ? `<p class="cw-hint-book">${mascot("leao", 34)}<span>O leão abriu as ${shown} primeiras palavras.</span></p>` : ""}
        <p class="cw-kicker" style="margin-top:.8rem">Fale ou pense o versículo pela primeira letra de cada palavra. Depois confira.</p>
        <div id="cw-rate-box"><button class="cw-btn cw-primary cw-wide" type="button" id="cw-reveal" style="margin-top:.6rem">Conferir</button></div></div>`;
    },
    flash(s) {
      const noClock = clockOff();
      return `<div class="cw-card"><p class="cw-kicker">Trecho rápido</p><h2>Qual palavra completa?</h2>
        <div class="cw-timer" id="cw-timer" ${noClock ? "hidden" : ""}><i id="cw-tbar"></i></div>
        <p class="cw-flash" id="cw-fq" aria-live="polite"></p>
        <div class="cw-opts two" id="cw-fopts"></div>
        <p class="cw-kicker" id="cw-fcount">${noClock ? "Sem relógio: seis versículos, no seu tempo." : `Quantas você acerta em ${s.seconds} segundos?${s.seconds > 20 ? " O camelo deu dez segundos a mais." : ""}`} ${s.need < 3 ? "A formiga diz: duas já bastam." : `Três certas contam o passo.`}</p>
        <label class="cw-clock"><input type="checkbox" id="cw-noclock" ${noClock ? "checked" : ""}> Jogar sem relógio</label></div>`;
    },
    arrive() { return `<div class="cw-card cw-arrive"><p class="cw-kicker" style="padding-top:3rem">Chegando…</p></div>`; },
  };

  function feedbackMascot() {
    const p = run.pals[run.pals.length - 1];
    return p ? mascot(p, 44, "cw-hop") : `<img src="${img("ovelha-salta")}" alt="" width="46" class="cw-hop">`;
  }
  function hideFb() { $("#cw-fb").className = "cw-feedback"; }
  function showFb(ok, title, small) {
    const fb = $("#cw-fb");
    fb.className = "cw-feedback on " + (ok ? "good" : "bad");
    $("#cw-fb-msg").innerHTML = `${ok ? feedbackMascot() : ""}<span><b>${esc(title)}</b><small>${esc(small || "")}</small></span>`;
    const n = $("#cw-fb-next");
    n.textContent = run.steps[run.i + 1] && run.steps[run.i + 1].k === "arrive" ? "Chegar" : "Continuar";
    n.focus({preventScroll: true});
    n.onclick = () => { sfx.step(); next(); };
  }
  function popAt(el, text) {
    if (!el) return;
    const r = el.getBoundingClientRect(), p = document.createElement("div");
    p.className = "cw-pop"; p.textContent = text; p.style.left = (r.left + r.width / 2 - 30) + "px"; p.style.top = (r.top - 8) + "px";
    document.body.appendChild(p); setTimeout(() => p.remove(), 900);
  }
  const PRAISE = ["Isso.", "Certo.", "Passo firme.", "Muito bem.", "Caminho aberto."];
  function score(ok, el, missText, okText) {
    run.marks.push(ok ? 1 : 0);
    run.combo = ok ? run.combo + 1 : 0;
    run.best = Math.max(run.best, run.combo);
    if (ok) { sfx.right(run.combo); popAt(el, "+1 passo"); buzz(12); } else { sfx.wrong(); buzz([20, 40, 20]); }
    renderTrail();
    if (ok && run.combo >= 2) { const c = $("#cw-combo"); c.classList.remove("bump"); void c.offsetWidth; c.classList.add("bump"); }
    showFb(ok, ok ? (run.combo >= 3 ? `Embalo! ${run.combo} seguidas.` : PRAISE[run.marks.length % PRAISE.length]) : "Quase.",
      ok ? (okText || "A ovelha deu mais um passo.") : missText);
  }
  const failed = () => toast("A conexão falhou. Tente de novo.");

  const BINDS = {
    route() { $("#cw-begin").onclick = () => { sfx.step(); next(); }; },
    intro(s) {
      $("#cw-begin").onclick = () => { sfx.step(); next(); };
      const entry = window.verseNarration ? window.verseNarration(s.verse_id) : null;
      $("#cw-listen").onclick = async () => {
        try {
          const clip = entry ? (entry.done ? entry.clip : await entry.promise) : null;
          if (clip && window.verseClipAudio) { await window.verseClipAudio(clip).play(); return; }
        } catch {}
        try { const u = new SpeechSynthesisUtterance(s.text); u.lang = "pt-BR"; u.rate = .95; speechSynthesis.cancel(); speechSynthesis.speak(u); } catch {}
      };
    },
    gap: bindChoice, q: bindChoice,
    build(s) {
      // A ordem certa é a do próprio versículo, que a pessoa leu no primeiro passo.
      const intro = run.steps.find(x => x.k === "intro");
      const text = intro ? intro.text : "";
      const order = [];
      let cursor = 0;
      const left = s.pieces.map((t, i) => i);
      while (left.length) {
        let best = -1, at = Infinity;
        left.forEach(i => { const p = text.indexOf(s.pieces[i], cursor); if (p >= 0 && p < at) { at = p; best = i; } });
        if (best < 0) { order.push(...left); break; }
        order.push(best); cursor = at + s.pieces[best].length; left.splice(left.indexOf(best), 1);
      }
      let at = 0, errs = 0;
      const built = $("#cw-built"), chosen = [], me = run.i;
      const place = c => {
        if (at === 0) built.innerHTML = "";
        built.insertAdjacentHTML("beforeend", `<span>${esc(c.textContent)}</span>`);
        chosen.push(s.pieces[+c.dataset.i]);
        c.classList.add("used"); at++;
      };
      async function send() {
        try {
          const out = await post("/caminho/passo", {walk: run.id, step: me, answer: chosen, errors: errs});
          setTimeout(() => { if (run && run.i === me) score(out.ok, built, `Montado com ${plural(errs, "tropeço", "tropeços")}. Ele volta amanhã para firmar.`,
            errs ? `Montado, com ${plural(errs, "tropeço", "tropeços")} só.` : "Montado sem tropeço."); }, 250);
        } catch {
          failed();
          if (!$("#cw-resend")) {
            built.insertAdjacentHTML("afterend", `<button class="cw-btn" type="button" id="cw-resend" style="margin-top:.8rem">Tentar de novo</button>`);
            $("#cw-resend").onclick = e => { e.currentTarget.remove(); send(); };
          }
        }
      }
      if (s.given && order.length > 1) place($(`#cw-chips .cw-chip[data-i="${order[0]}"]`));   // o cordeiro pôs o primeiro pedaço
      $("#cw-chips").addEventListener("click", async e => {
        const c = e.target.closest(".cw-chip"); if (!c || c.classList.contains("used") || at >= order.length) return;
        if (+c.dataset.i === order[at]) {
          place(c); sfx.tap();
          if (at === order.length) send();
        } else {
          errs++; c.classList.remove("no"); void c.offsetWidth; c.classList.add("no"); sfx.wrong(); buzz(30);
        }
      });
    },
    recall(s) {
      const me = run.i, here = () => run && run.i === me && document.contains(rateBox);
      const rateBox = $("#cw-rate-box");
      $("#cw-reveal").onclick = e => {
        if (e.currentTarget.disabled) return;
        e.currentTarget.disabled = true;     // toque duplo não revela duas vezes
        const ws = [...document.querySelectorAll("#cw-masked .w")];
        const gap = reduce() ? 0 : 70;
        ws.forEach((w, i) => setTimeout(() => { if (!here()) return; w.classList.remove("hide"); if (i % 3 === 0) sfx.tap(); }, i * gap));
        setTimeout(() => {
          if (!here()) return;               // o passo já mudou (ou a caminhada fechou)
          rateBox.innerHTML = `<div class="cw-rate cw-opts" id="cw-rate">
            <button class="cw-opt" type="button" data-g="good"><kbd>1</kbd>Lembrei<small>inteiro</small></button>
            <button class="cw-opt" type="button" data-g="hard"><kbd>2</kbd>Quase<small>faltou um pedaço</small></button>
            <button class="cw-opt" type="button" data-g="again"><kbd>3</kbd>Não lembrei<small>sem problema</small></button></div>`;
          $("#cw-rate").querySelector("button").focus({preventScroll: true});
          $("#cw-rate").onclick = async e => {
            const b = e.target.closest(".cw-opt"), box = $("#cw-rate"); if (!b || box.classList.contains("locked")) return;
            box.classList.add("locked");
            const g = b.dataset.g;
            let out;
            try { out = await post("/caminho/passo", {walk: run.id, step: me, grade: g}); }
            catch { box.classList.remove("locked"); return failed(); }
            if (!here()) return;
            b.classList.add(g === "again" ? "wrong" : "right");
            if (s.old && out.box != null) {
              const stop = STOPS.find(x => x.verse_id === s.verse_id);
              if (stop) {
                run.stones[stop.id] = {box: out.box, due: out.due};
                if (GUEST) saveGuest(G => { G.stones = G.stones || {}; G.stones[stop.id] = {box: out.box, due: out.due}; });
                else if (S.stones[stop.id]) S.stones[stop.id] = {box: out.box, due: out.due <= TODAY};
              }
              if (!GUEST && !stop && S.due_total) S.due_total--;
            } else if (!s.old) run.recallGrade = g;
            const days = out.due ? Math.round((Date.parse(out.due) - Date.parse(TODAY)) / 864e5) : null;
            const when = days == null ? "" : days <= 1 ? "Ela volta amanhã." : `Ela volta em ${days} dias.`;
            const msg = g === "good" ? (s.old ? `Pedra limpa. ${when}` : "Ótimo começo. Ela volta em dois dias.")
              : g === "hard" ? (s.old ? `Volta mais cedo para firmar. ${when}` : "Ela volta amanhã para firmar.") : "Ela volta amanhã. Repetir é o caminho.";
            score(g !== "again", b, msg, msg);
          };
        }, ws.length * gap + 200);
      };
    },
    flash(s) {
      let k = 0, hits = 0, done = false, raf = 0, busy = false;
      const limit = () => clockOff() ? Math.min(6, s.items.length) : s.items.length;
      const T = s.seconds * 1000;
      let t0 = performance.now();
      const bar = $("#cw-tbar");
      function tick(now) {
        if (done || !run || clockOff()) return;
        const left = 1 - (now - t0) / T;
        bar.style.width = Math.max(0, left * 100) + "%";
        if (left <= 0) end(); else raf = requestAnimationFrame(tick);
      }
      function show() {
        const it = s.items[k];
        if (!it || k >= limit()) return end();
        $("#cw-fq").innerHTML = esc(it.text).replace("_____", `<span class="gap">?</span>`);
        $("#cw-fopts").innerHTML = it.options.map((x, i) => `<button class="cw-opt" type="button" data-v="${esc(x)}"><kbd>${i + 1}</kbd>${esc(x)}</button>`).join("");
      }
      $("#cw-noclock").onchange = e => {
        try { localStorage.setItem(CLOCK_KEY, e.target.checked ? "0" : "1"); } catch {}
        cancelAnimationFrame(raf);
        $("#cw-timer").hidden = e.target.checked;
        if (e.target.checked) $("#cw-fcount").textContent = `${plural(hits, "certa", "certas")} · sem relógio, no seu tempo`;
        else { t0 = performance.now(); raf = requestAnimationFrame(tick); }
        if (k >= limit()) end();
      };
      $("#cw-fopts").onclick = async e => {
        const b = e.target.closest(".cw-opt"); if (!b || done || busy) return;
        busy = true; b.classList.add("wait");
        let out;
        try { out = await post("/caminho/passo", {walk: run.id, step: run.i, item: k, answer: b.dataset.v}); }
        catch { busy = false; b.classList.remove("wait"); return failed(); }
        b.classList.remove("wait");
        b.classList.add(out.ok ? "right" : "wrong");
        if (out.ok) { hits++; sfx.right(hits); popAt(b, "+1"); buzz(10); }
        else { sfx.wrong(); [...$("#cw-fopts").children].forEach(x => { if (x.dataset.v === out.answer) x.classList.add("right"); }); }
        $("#cw-fcount").textContent = plural(hits, "certa", "certas") + (clockOff() ? " · sem relógio" : "");
        k++;
        setTimeout(() => { busy = false; if (!done) show(); }, out.ok ? 220 : 700);
      };
      async function end() {
        if (done) return; done = true;
        cancelAnimationFrame(raf);
        $("#cw-fopts").classList.add("locked");
        let out;
        try { out = await post("/caminho/passo", {walk: run.id, step: run.i, done: true}); }
        catch { done = false; return failed(); }
        const msg = clockOff() ? `${plural(out.hits, "certa", "certas")} de ${limit()}.` : `${plural(out.hits, "certa", "certas")} em ${s.seconds} segundos.`;
        score(out.ok, $("#cw-fcount"), msg + " Amanhã tem outro trecho.", msg + " Fôlego bom.");
      }
      show();
      if (!clockOff()) raf = requestAnimationFrame(tick);
    },
    arrive() { arrive(); },
  };
  function clockOff() { try { return localStorage.getItem(CLOCK_KEY) === "0"; } catch { return false; } }

  function bindChoice(st) {
    const box = $("#cw-opts"), hint = $("#cw-hint");
    if (hint) hint.onclick = () => { const g = $("#cw-gap"); if (g) g.textContent = st.hint + "…"; hint.remove(); sfx.tap(); };
    box.addEventListener("click", async e => {
      const b = e.target.closest(".cw-opt"); if (!b || box.classList.contains("locked") || b.disabled) return;
      box.classList.add("locked"); b.classList.add("wait");
      let out;
      try { out = await post("/caminho/passo", {walk: run.id, step: run.i, answer: b.dataset.v}); }
      catch { box.classList.remove("locked"); b.classList.remove("wait"); return failed(); }
      b.classList.remove("wait");
      if (out.retry) {
        b.classList.add("wrong", "dim"); b.disabled = true; sfx.wrong(); buzz(30);
        box.classList.remove("locked");
        toast(out.message || "O pardal segurou esta. Tente de novo.");
        return;
      }
      hint && hint.remove();
      [...box.children].forEach(x => { if (x.dataset.v === out.answer) x.classList.add("right"); else if (x !== b) x.classList.add("dim"); });
      if (!out.ok) b.classList.add("wrong");
      if (st.k === "gap") { const g = $("#cw-gap"); g.textContent = out.answer; g.classList.add(out.ok ? "filled" : "missed"); }
      score(out.ok, b, `A resposta é “${out.answer}”${out.ref ? ` (${out.ref})` : ""}. Este versículo volta amanhã.`);
    });
  }

  /* A chegada. O servidor guarda a caminhada pelo id: pedir de novo devolve o mesmo resumo, sem contar duas vezes. */
  async function arrive() {
    if (!run) return;
    const me = run;
    let out;
    try { out = await post("/caminho/chegar", {walk: me.id}); }
    catch (err) {
      if (run !== me) return;
      const lost = err.status === 409 || err.status === 400;
      stageEl.innerHTML = `<div class="cw-card cw-arrive"><span class="cw-bigmark" style="margin-top:1.5rem">${icon("rocha")}</span>
        <h2>${lost ? "Esta caminhada não vale mais." : "A chegada não foi registrada ainda."}</h2>
        <p class="cw-kicker">${lost ? "O dia virou ou a caminhada foi aberta de novo em outro lugar. Abra o Praticar e comece outra." : "Os seus passos continuam guardados. Confira a conexão e tente de novo."}</p>
        <div class="cw-acts">${lost ? "" : `<button class="cw-btn cw-primary" type="button" data-retry>Tentar de novo</button>`}<button class="cw-btn" type="button" data-end>Voltar ao mapa</button></div></div>`;
      const retry = stageEl.querySelector("[data-retry]");
      if (retry) { retry.onclick = () => { retry.disabled = true; retry.textContent = "Tentando…"; arrive(); }; retry.focus({preventScroll: true}); }
      stageEl.querySelector("[data-end]").onclick = () => closeSession();
      return;
    }
    if (run !== me) return;
    if (!out.ok) {
      // Hoje já há uma chegada registrada (outra aba ou outro aparelho): a página passa a mostrar o que o servidor tem.
      stageEl.innerHTML = `<div class="cw-card cw-arrive"><span class="cw-bigmark" style="margin-top:1.5rem">${icon("rocha")}</span>
        <h2>${esc(out.message || "A caminhada de hoje já foi registrada.")}</h2>
        <p class="cw-kicker">Ela foi registrada em outra aba ou outro aparelho. Amanhã o caminho segue.</p>
        <div class="cw-acts"><button class="cw-btn cw-primary" type="button" data-end>Ver no mapa</button></div></div>`;
      const end = stageEl.querySelector("[data-end]");
      end.focus({preventScroll: true});
      end.onclick = () => {
        closeSession();
        S.walked_today = true;
        if (out.reached != null && out.reached > S.reached) {
          if (GUEST) saveGuest(G => { G.reached = out.reached; G.last = TODAY; });
          else { S.reached = out.reached; S.pals = STOPS.slice(0, out.reached + 1).map(s => s.pal).filter(Boolean); }
        }
        renderAll();
      };
      return;
    }
    run.arrived = out;
    const dots = out.marks.map(m => `<i class="${m ? "" : "miss"}"></i>`).join("");
    if (out.mode === "polish") {
      for (const [verseId, [box, due]] of Object.entries(out.stones || {})) {
        const stop = STOPS.find(s => String(s.verse_id) === verseId);
        if (stop && !GUEST && S.stones[stop.id]) S.stones[stop.id] = {box, due: due <= TODAY};
      }
      stageEl.innerHTML = `<div class="cw-card cw-arrive open"><div class="vista" aria-hidden="true"></div><span class="cw-bigmark">${icon("rocha")}</span>
        <h2>Pedras limpas</h2><p class="cw-kicker">${out.right} de ${out.total} passos certos. Cada pedra volta quando estiver para ser esquecida.</p>
        <div class="cw-result" aria-label="${out.right} de ${out.total} passos certos">${dots}</div>
        <div class="cw-acts"><button class="cw-btn cw-primary" type="button" data-end>Voltar ao mapa</button><a class="cw-btn" href="/memorizar/jogo">Jogos livres</a></div></div>`;
      sfx.arrive();
      stageEl.querySelector("[data-end]").onclick = () => finish();
      stageEl.querySelector("[data-end]").focus({preventScroll: true});
      renderTrail();
      return;
    }
    const stop = STOPS.find(s => s.id === out.stop);
    const first = S.reached < 0;
    const meets = out.pal && !S.pals.includes(out.pal.slug);
    const daysOnPath = GUEST ? (S.daysCount + (S.week[6].state === "walk" ? 0 : 1)) : null;
    stageEl.innerHTML = `<div class="cw-card cw-arrive" id="cw-arr">
      <div class="vista" aria-hidden="true"><img class="c1" src="${img("nuvem-creme")}" alt=""><img class="c2" src="${img("nuvem-creme")}" alt=""></div>
      <span class="cw-bigmark">${icon(stop.icon)}</span>
      <p class="cw-kicker">Você chegou ${PREP.a[stop.art || ""]}</p><h2>${esc(stop.name)}</h2>
      <div class="cw-result" aria-label="${out.right} de ${out.total} passos certos">${dots}</div>
      <div class="cw-stones"><span class="cw-stone cw-drop">${stoneSVG(stop)}<b>Pedra nova</b>${esc(out.stone.ref)}</span></div>
      ${out.finale ? `<div class="cw-finale"><p class="cw-kicker">Rota completa · ${plural(out.finale.stops, "parada", "paradas")}</p><b>${esc(out.finale.name)}</b><p>${esc(out.finale.text)}</p>
        <p class="next">${out.finale.next ? `Amanhã começa <b>${esc(out.finale.next.name)}</b>, ${esc(out.finale.next.span)}.` : "Você andou o caminho inteiro. As pedras seguem com você."}</p></div>` : ""}
      ${meets ? `<div class="cw-meet">${mascot(out.pal.slug, 70, "is-lit cw-hop")}<p><b>${esc(out.pal.name)} entrou na caminhada</b>${out.pal.line ? `<span>${esc(out.pal.line)}</span>` : ""}<small>${esc(out.pal.company ? helpOf(out.pal.slug) : "Ajuda: " + out.pal.help)}</small></p></div>` : ""}
      <div class="cw-facts">
        <div><span>Passos certos</span><b>${out.right} de ${out.total}</b></div>
        ${run.best >= 3 ? `<div><span>Maior embalo</span><b>${run.best} seguidas</b></div>` : ""}
        ${out.streak != null ? `<div><span>Dias seguidos de prática</span><b>${out.streak}</b></div>` : `<div><span>Dias no caminho</span><b>${daysOnPath}</b></div>`}
        ${out.xp ? `<div><span>Pontos</span><b>+${out.xp}</b></div>` : ""}
        <div><span>Amanhã</span><b>${out.next ? esc(out.next) : "Fim do caminho"}</b></div>
        <div><span>No caminho todo</span><b>Parada ${out.reached + 1} de ${STOPS.length}</b></div>
      </div>
      ${GUEST ? `<div class="cw-save"><b>Seu caminho fica neste aparelho por enquanto.</b><p>Com uma conta grátis, ${first ? "a pedra de Nazaré" : "as suas pedras"} e os próximos passos ficam guardados em qualquer aparelho.</p><a class="cw-btn cw-primary cw-wide" href="/cadastro?next=/praticar">Guardar meu caminho</a></div>` : ""}
      <div class="cw-acts">
        <button class="cw-btn ${GUEST ? "" : "cw-primary"}" type="button" data-end>Ver no mapa</button>
        <button class="cw-btn" type="button" data-share>Compartilhar</button>
      </div></div>`;
    if (GUEST) saveGuest(G => {
      G.reached = out.reached; G.last = out.day; G.stones = G.stones || {};
      G.stones[out.stop] = {box: out.stone.box, due: out.stone.due};
      G.days = [...new Set([...(G.days || []), out.day])].slice(-60);
    });
    sfx.arrive(); buzz([15, 60, 15]);
    requestAnimationFrame(() => setTimeout(() => { const a = $("#cw-arr"); a && a.classList.add("open"); }, 120));
    leaves(out.finale ? 60 : 26);
    renderTrail();
    stageEl.querySelectorAll("[data-end]").forEach(b => b.onclick = () => finish());
    stageEl.querySelector("[data-share]").onclick = () => {
      const share = out.share;
      if (window.shareSheet) window.shareSheet({...share});
      else if (navigator.share) navigator.share({title: share.title, text: share.message, url: location.origin + "/praticar"}).catch(() => {});
    };
    stageEl.querySelector(".cw-arrive h2").setAttribute("tabindex", "-1");
    stageEl.querySelector(".cw-arrive h2").focus({preventScroll: true});
  }

  function finish() {
    const out = run && run.arrived;
    closeSession();
    if (!out) return;
    if (out.mode === "polish") {
      if (GUEST) S = guestState();
      renderAll();
      $("#cw-stones-title").scrollIntoView({behavior: reduce() ? "auto" : "smooth", block: "start"});
      return;
    }
    const idx = out.reached;
    if (!GUEST) {
      S.walked_today = true;
      S.reached = idx;
      S.pals = STOPS.slice(0, idx + 1).map(s => s.pal).filter(Boolean);
      S.stones[out.stop] = {box: out.stone.box, due: out.stone.due <= TODAY};
      if (out.streak != null) S.streak = out.streak;
      const t = S.week.find(d => d.today); if (t) t.state = "walk";
    } else S = guestState();
    const before = {...S, reached: idx - 1, walked_today: false};
    const after = S;
    S = before; renderMap(); S = after;
    const k = geom ? geom.items.findIndex(it => it.i === idx) : -1;
    const y = $("#cw-board").getBoundingClientRect().top + scrollY + (k >= 0 ? geom.pts[k].y : 0) - innerHeight / 2;
    window.scrollTo({top: y, behavior: reduce() ? "auto" : "smooth"});
    setTimeout(() => walkTo(idx, () => {
      renderAll();
      const m = document.querySelector(`.cw-stop[data-i="${idx}"] .mark`); m && m.classList.add("cw-hop");
      siteToast(`Pedra ${at(STOPS[idx], "de")} colocada.${out.finale && out.finale.next ? ` Amanhã começa ${out.finale.next.name}.` : out.next ? ` Amanhã: ${out.next}.` : ""}`);
    }), reduce() ? 0 : 700);
  }

  function leaves(count = 26) {
    if (reduce()) return;
    for (let i = 0; i < count; i++) {
      const l = document.createElement("i"); l.className = "cw-leaf";
      l.style.left = Math.random() * 100 + "vw"; l.style.setProperty("--dx", (Math.random() * 160 - 80) + "px"); l.style.setProperty("--r", (Math.random() * 720 - 360) + "deg");
      l.style.animationDuration = (2.4 + Math.random() * 2.2) + "s"; l.style.animationDelay = (Math.random() * .8) + "s";
      document.body.appendChild(l); setTimeout(() => l.remove(), 5600);
    }
  }

  /* ───── Eventos ───── */
  function act(action) {
    if (action === "games") { location.href = "/memorizar/jogo"; return; }
    startSession(action === "polish" ? "polish" : "walk");
  }
  root.addEventListener("click", e => {
    const a = e.target.closest("[data-action]");
    if (a && !session.contains(a)) { act(a.dataset.action); return; }
    const st = e.target.closest("[data-stone]");
    if (st) { const s = S.stones[st.dataset.stone]; if (s && s.due) startSession("polish"); else siteToast("Pedra limpa. Ela volta quando estiver para ser esquecida."); return; }
    const stop = e.target.closest("button.cw-stop");
    if (stop) {
      const i = +stop.dataset.i;
      if (i === S.reached + 1 && !S.walked_today) startSession("walk");
      else if (i <= S.reached) siteToast(`${STOPS[i].name}: ${STOPS[i].ref}.${S.stones[STOPS[i].id] && S.stones[STOPS[i].id].due ? " A pedra pede revisão." : ""}`);
      else siteToast("A caminhada de hoje já foi. Amanhã você chega lá.");
    }
  });
  $("#cw-close").onclick = askClose;
  $("#cw-sound").onclick = () => {
    setSound(!soundOn);
    if (!window.BibliaSound && root.dataset.soundSrc) {
      const sc = Object.assign(document.createElement("script"), {src: root.dataset.soundSrc, async: true});
      sc.onload = () => window.BibliaSound && window.BibliaSound.setSfx(soundOn);
      document.head.append(sc);
    }
  };
  document.addEventListener("keydown", e => {
    if (!run || session.hidden || document.querySelector("dialog[open]")) return;
    if (e.key === "Escape") { e.preventDefault(); askClose(); return; }
    if (e.key === "Tab") {   // o foco fica dentro da caminhada
      const f = [...session.querySelectorAll("button:not([disabled]), a[href], input, [tabindex='-1']")].filter(x => x.offsetParent !== null && !x.closest(".cw-feedback:not(.on)"));
      const tabbable = f.filter(x => x.getAttribute("tabindex") !== "-1");
      if (!tabbable.length) return;
      const firstEl = tabbable[0], lastEl = tabbable[tabbable.length - 1];
      if (e.shiftKey && (document.activeElement === firstEl || !session.contains(document.activeElement))) { e.preventDefault(); lastEl.focus(); }
      else if (!e.shiftKey && (document.activeElement === lastEl || !session.contains(document.activeElement))) { e.preventDefault(); firstEl.focus(); }
      return;
    }
    if (e.target.matches("input, textarea")) return;
    const n = +e.key;
    if (n >= 1 && n <= 4) {
      const o = stageEl.querySelectorAll(".cw-opts:not(.locked) .cw-opt")[n - 1];
      if (o) { e.preventDefault(); o.click(); }
    }
    if (e.key === "Enter" && $("#cw-fb").classList.contains("on") && document.activeElement === document.body) $("#cw-fb-next").click();
  });
  window.addEventListener("popstate", () => {
    if (run && !session.hidden) closeSession(true);
    else if (location.pathname === "/praticar/caminhada") startSession(S.walked_today ? "polish" : "walk", true);
  });

  // A ovelha da abertura anda parada no lugar.
  setInterval(() => {
    const h = $("#cw-sheep");
    if (!h || reduce() || document.hidden || run) return;
    h.src = img(h.src.includes("passo-1") ? "ovelha-passo-2" : "ovelha-passo-1");
  }, 520);

  let rz, lastW = 0;
  new ResizeObserver(() => { clearTimeout(rz); rz = setTimeout(() => { const w = $("#cw-board").clientWidth; if (!animating && w !== lastW) { lastW = w; renderMap(); } }, 140); }).observe($("#cw-board"));

  // Quem entrou e tinha caminhado como visitante neste aparelho: o caminho entra na conta (conferido no servidor).
  async function importGuest() {
    const g = local.read();
    if (!g || !(g.reached >= 0)) return;
    try {
      const out = await post("/caminho/importar", {reached: g.reached, stones: g.stones || {}, days: g.days || []});
      local.clear();
      if (out.imported) { siteToast("O caminho feito neste aparelho entrou na sua conta."); setTimeout(() => location.reload(), 900); }
    } catch {}
  }

  try { history.scrollRestoration = "manual"; } catch {}
  renderAll();
  if (!GUEST) importGuest();
  if (root.dataset.autostart) {
    history.replaceState({cw: 1}, "", "/praticar/caminhada");
    startSession(S.walked_today ? (dueCount() ? "polish" : "walk") : "walk", true);
  }
})();
