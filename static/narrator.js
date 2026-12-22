/* Narrador da Bíblia: toca o capítulo na voz gravada, destaca o versículo falado e vira as páginas sozinho. */
(() => {
  "use strict";
  const reader = document.querySelector("[data-book-reader]");
  if (!reader || !reader.dataset.narration) return;
  const base = reader.dataset.narration;
  const bar = reader.querySelector("[data-narrator]");
  const toggle = reader.querySelector("[data-narrate-toggle]");
  if (!bar || !toggle) return;
  const audio = bar.querySelector("audio");
  if (window.BibliaVoice) window.BibliaVoice(audio);      // entra no controle único: abaixa a música e cala outras vozes
  const ctl = name => bar.querySelector('[data-nr="' + name + '"]');
  const playBtn = ctl("play"), seek = ctl("seek"), speedBtn = ctl("speed");
  const titleEl = bar.querySelector("[data-nr-title]"), timeEl = bar.querySelector("[data-nr-time]");
  const SPEEDS = [1, 1.25, 1.5, 0.85];
  let speedIx = 0, index = null, flat = null, now = null, timings = null, last = -1, busyUntil = 0, dragging = false, started = false;

  const desk = () => reader.querySelector("[data-book-desk]");
  const here = () => { const d = desk(); return d ? { book: d.dataset.openBook, chapter: Number(d.dataset.openChapter) } : null; };
  const has = c => !!(c && index && index[c.book] && index[c.book][String(c.chapter)]);
  const same = (a, b) => !!a && !!b && a.book === b.book && a.chapter === b.chapter;
  const pad = n => String(n).padStart(3, "0");
  const clock = s => { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
  const nameOf = c => { const e = flat && flat.find(x => x.code === c.book); return (e ? e.name : c.book) + " " + c.chapter; };

  function refresh() {
    const c = here();
    toggle.hidden = !has(c);
    toggle.classList.toggle("on", !bar.hidden && !audio.paused);
  }

  async function boot() {
    try {
      const [a, b] = await Promise.all([fetch(base + "/index.json").then(r => r.json()), fetch(reader.dataset.narrationMap).then(r => r.json())]);
      index = a; flat = [];
      for (const [code, name, chapters] of b.books) for (const [chapter] of chapters) flat.push({ code, name, chapter });
    } catch { return; }
    refresh();
  }

  async function load(c, autoplay) {
    now = c; timings = null; last = -1; started = false;
    audio.src = base + "/" + c.book + "/" + pad(c.chapter) + ".mp3";
    audio.playbackRate = SPEEDS[speedIx];
    titleEl.textContent = nameOf(c);
    seek.value = 0; timeEl.textContent = "0:00";
    fetch(base + "/" + c.book + "/" + pad(c.chapter) + ".json").then(r => r.json()).then(t => { if (same(now, c)) { timings = t; follow(true); } }).catch(() => {});
    if (autoplay) { try { await audio.play(); } catch {} }
    paint();
  }

  function paint() {
    const playing = !audio.paused && !audio.ended;
    // Pausada no meio (pela pessoa ou porque a aba foi para trás): o botão oferece continuar de onde parou.
    const resumable = !playing && started && audio.currentTime > 0 && !audio.ended;
    playBtn.textContent = playing ? "⏸" : "▶";
    playBtn.setAttribute("aria-label", playing ? "Pausar" : resumable ? "Continuar" : "Ouvir");
    const word = toggle.lastChild;
    if (word && word.nodeType === 3) word.textContent = resumable && same(now, here()) ? " Continuar" : " Ouvir";
    toggle.classList.toggle("on", !bar.hidden && playing);
  }

  const visible = el => !el.closest(".turning-sheet") && el.getClientRects().length > 0;

  function verseAt(t) {
    const v = timings && timings.v; if (!v || !v.length) return -1;
    let lo = 0, hi = v.length - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (v[mid][1] <= t) lo = mid; else hi = mid - 1; }
    return v[lo][0];
  }

  // Destaca o versículo; se a página dele não está aberta, pede ao leitor para virar até ela.
  function follow(force) {
    const d = desk(), c = here();
    if (!d || !same(now, c) || !timings) return;
    const verse = verseAt(audio.currentTime);
    if (verse === last && !force) return;
    last = verse;
    d.querySelectorAll(".narrating").forEach(x => x.classList.remove("narrating"));
    if (verse > 0) {
      // No celular a dupla de folhas está inteira na página, mas só a folha atual aparece (a outra fica escondida).
      // Um versículo da folha escondida não conta como "na tela": aí a página vira até ele, como no computador.
      const link = [...d.querySelectorAll('a[data-note-book="' + now.book + '"][data-note-chapter="' + now.chapter + '"][data-note-start="' + verse + '"]')]
        .find(visible);
      const li = link && link.closest("li");
      if (li) {
        li.classList.add("narrating");
        const r = li.getBoundingClientRect();
        if (r.top < 70 || r.bottom > innerHeight - 90) li.scrollIntoView({ block: "center", behavior: "smooth" });
        return;
      }
    }
    let ranges = [];
    try { ranges = JSON.parse(d.dataset.chapterLeaves || "[]"); } catch {}
    const hit = ranges.find(r => verse >= r[1] && verse <= r[2]) || ranges[0];
    if (!hit || Date.now() < busyUntil) return;
    const shown = [...d.querySelectorAll("[data-page-number]")].filter(visible).map(x => Number(x.dataset.pageNumber));
    if (!shown.length) return;
    if (shown.includes(hit[3])) return;
    busyUntil = Date.now() + 1800;
    const url = "/biblia/" + now.book + "/" + now.chapter + (hit[0] > 1 ? "?folha=" + hit[0] : "");
    document.dispatchEvent(new CustomEvent("bible:go", { detail: { url, direction: hit[3] > Math.max(...shown) ? "next" : "previous" } }));
  }
  document.addEventListener("bible:opened", () => { busyUntil = 0; refresh(); setTimeout(() => follow(true), 60); });

  function neighbor(step) {
    if (!flat || !now) return null;
    const i = flat.findIndex(x => x.code === now.book && x.chapter === now.chapter);
    for (let j = i + step; j >= 0 && j < flat.length; j += step) {
      const c = { book: flat[j].code, chapter: flat[j].chapter };
      if (has(c)) return c;
      if (flat[j].code !== now.book) break;      // não pula para um livro sem narração
    }
    return null;
  }
  function go(c, autoplay) {
    if (!c) return;
    document.dispatchEvent(new CustomEvent("bible:go", { detail: { url: "/biblia/" + c.book + "/" + c.chapter, direction: "next" } }));
    load(c, autoplay);
  }

  toggle.addEventListener("click", () => {
    if (!bar.hidden && !audio.paused) { bar.hidden = true; audio.pause(); paint(); return; }
    bar.hidden = false;
    const c = here();
    if (!now || (audio.paused && !same(now, c) && has(c))) load(c, true);
    else audio.play().catch(() => {});
  });
  bar.addEventListener("click", event => {
    const b = event.target.closest("[data-nr]"); if (!b) return;
    const kind = b.dataset.nr;
    if (kind === "play") {
      const c = here();
      if (!now) load(c, true);
      else if (audio.paused && audio.ended) { audio.currentTime = 0; audio.play(); }
      else if (audio.paused) { if (!started && !same(now, c) && has(c)) load(c, true); else audio.play().catch(() => {}); }
      else audio.pause();
    } else if (kind === "prev") { if (audio.currentTime > 4) audio.currentTime = 0; else go(neighbor(-1), !audio.paused); }
    else if (kind === "next") go(neighbor(1), !audio.paused);
    else if (kind === "speed") { speedIx = (speedIx + 1) % SPEEDS.length; audio.playbackRate = SPEEDS[speedIx]; speedBtn.textContent = SPEEDS[speedIx] + "×"; }
    else if (kind === "close") { audio.pause(); bar.hidden = true; const d = desk(); if (d) d.querySelectorAll(".narrating").forEach(x => x.classList.remove("narrating")); paint(); }
  });
  seek.addEventListener("input", () => { dragging = true; if (audio.duration) timeEl.textContent = clock(seek.value / 1000 * audio.duration) + " / " + clock(audio.duration); });
  seek.addEventListener("change", () => { dragging = false; if (audio.duration) { audio.currentTime = seek.value / 1000 * audio.duration; last = -1; follow(true); } });

  audio.addEventListener("play", () => { started = true; paint(); });
  audio.addEventListener("pause", paint);
  audio.addEventListener("timeupdate", () => {
    if (!dragging && audio.duration) { seek.value = Math.round(audio.currentTime / audio.duration * 1000); timeEl.textContent = clock(audio.currentTime) + " / " + clock(audio.duration); }
    follow(false);
  });
  audio.addEventListener("seeked", () => follow(true));
  audio.addEventListener("ended", () => { const next = neighbor(1); if (next) go(next, true); else paint(); });
  audio.addEventListener("error", () => { titleEl.textContent = "Narração indisponível para este capítulo"; paint(); });
  boot();
})();
