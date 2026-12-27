/* ── site.js ── */
/* O servidor sorteia e registra cada versículo. Este arquivo cuida da troca
   sem recarregar a página, das poses do desenho e dos controles de leitura. */
"use strict";
const root = document.documentElement;
const cookieBox = document.querySelector("#cookie-box");
const face = document.querySelector("#reader-face");
const size = document.querySelector("#reader-size");
const fonts = {classic: 'Baskervville,"Palatino Linotype",Georgia,serif', serif:'Georgia,serif', sans:'"DM Sans","Segoe UI",sans-serif'};
const sizes = {normal:"", large:"clamp(2.35rem,4vw,3.5rem)", larger:"clamp(2.8rem,5vw,4.2rem)"};
const preferenceKey = "biblia.aparencia.v1";
const themeKey = "biblia.tema.v1";
const themeOrder = ["day", "sepia", "night"];
const themeNames = {day: "Dia", sepia: "Sépia", night: "Noite"};
// O mesmo aviso atende aos favoritos e às conversas. Usar textContent impede
// que uma mensagem do servidor ou um título seja interpretado como marcação.
function showToast(message, error = false) {
  const region = document.querySelector("#site-toasts");
  const note = document.createElement("div");
  note.className = "toast-item";
  note.toggleAttribute("data-error", error);
  note.textContent = message;
  region.replaceChildren(note);
  setTimeout(() => note.remove(), 3600);
}
// Voz gravada de um versículo: o trecho dele dentro do mp3 do capítulo narrado.
// verseNarration(id) começa a buscar já ao mostrar o versículo; no toque em Ouvir o trecho
// costuma estar pronto e o som sai dentro do próprio toque (o iPhone exige isso).
// entry.clip é {src, start, end}, ou null quando o capítulo ainda não tem narração.
const narrationClips = new Map();
window.verseNarration = verseId => {
  const id = Number(verseId);
  if (!narrationClips.has(id)) {
    const entry = {done: false, clip: null};
    entry.promise = (async () => {
      // Sem narrador publicado, o servidor avisa na própria página e nenhum pedido é feito.
      if (!document.body.hasAttribute("data-verse-clips")) return null;
      try {
        const info = await fetch("/biblia/narracao/versiculo/" + id).then(r => r.ok ? r.json() : null);
        if (!info) return null;
        const times = await fetch(info.timings).then(r => r.ok ? r.json() : null);
        const marks = times && times.v;
        if (!marks) return null;
        const i = marks.findIndex(m => m[0] === info.verse);
        if (i < 0) return null;
        const start = marks[i][1], end = i + 1 < marks.length ? marks[i + 1][1] : times.d;
        return end > start ? {src: info.audio, start, end} : null;
      } catch { return null; }
    })().then(clip => { entry.done = true; entry.clip = clip; return clip; });
    narrationClips.set(id, entry);
  }
  return narrationClips.get(id);
};
// Um <audio> que toca só o trecho do versículo e para no fim dele. onEnd roda uma vez.
window.verseClipAudio = (clip, onEnd) => {
  const audio = new Audio(clip.src + "#t=" + clip.start.toFixed(2) + "," + clip.end.toFixed(2));
  let done = false;
  const finish = () => { if (done) return; done = true; audio.pause(); if (onEnd) onEnd(); };
  audio.addEventListener("loadedmetadata", () => { if (Math.abs(audio.currentTime - clip.start) > .3) audio.currentTime = clip.start; }, {once: true});
  audio.addEventListener("timeupdate", () => { if (audio.currentTime >= clip.end - .05) finish(); });
  audio.addEventListener("pause", () => { if (audio.currentTime >= clip.end - .3) finish(); });
  audio.addEventListener("ended", finish);
  return window.BibliaVoice(audio, onEnd);
};

// Controle único das vozes (narração, Ouvir, respostas lidas). Cada player se registra aqui.
// A música segue tocando e os sons de botão tocam por cima dela (sound.js); a voz só abaixa a música
// enquanto fala. Uma voz nova encerra a anterior, e esconder a aba pausa as vozes, a não ser que a
// pessoa tenha ligado "Continuar com a tela apagada" em Sons e música.
(() => {
  // <audio> → função que devolve o botão dele ao estado parado. Players de um uso só (com essa função)
  // saem daqui quando terminam ou são descartados; o da narração (sem função) é reaproveitado e fica.
  const voices = new Map();
  let speaking = 0;
  const tell = () => window.dispatchEvent(new CustomEvent("biblia:voice", {detail: speaking}));
  const halt = el => {
    if (el.paused) return;
    el.pause();
    const stop = voices.get(el);
    if (stop) stop();
  };
  const hush = except => {
    for (const el of voices.keys()) if (el !== except) halt(el);
    if ("speechSynthesis" in window && (speechSynthesis.speaking || speechSynthesis.pending)) speechSynthesis.cancel();
  };
  const keepPlaying = () => {
    try {
      const store = root.dataset.cookies === "preferences" ? localStorage : sessionStorage;
      return !!JSON.parse(store.getItem("biblia.som.v1") || "{}").background;
    } catch { return false; }
  };
  const register = (el, stop) => {
    if (!el || voices.has(el)) return el;
    voices.set(el, stop || null);
    let on = false;
    el.addEventListener("play", () => {
      // Pedido que terminou de carregar com a aba já escondida: não começa a falar no fundo.
      if (document.visibilityState === "hidden" && !keepPlaying()) { halt(el); return; }
      if (!on) { on = true; speaking++; }
      hush(el); tell();
    });
    const down = () => { if (on) { on = false; speaking = Math.max(0, speaking - 1); tell(); } };
    for (const type of ["pause", "ended", "emptied", "error"]) el.addEventListener(type, down);
    if (stop) for (const type of ["ended", "emptied", "error"]) el.addEventListener(type, () => voices.delete(el));
    return el;
  };
  register.hush = () => hush(null);    // antes de usar a voz do aparelho, que não passa por um <audio>
  register.keepPlaying = keepPlaying;
  Object.defineProperty(register, "speaking", {get: () => speaking});
  Object.defineProperty(register, "players", {get: () => voices.size});
  window.BibliaVoice = register;
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden" && !keepPlaying()) hush(null);
  });
})();
window.addEventListener("site:toast", event => {
  if (event.detail?.message) showToast(event.detail.message, Boolean(event.detail.error));
});
for (const flash of document.querySelectorAll(".toast-flash")) {
  showToast(flash.textContent.trim());
  flash.remove();
}

// Tema: dia, sépia ou noite. Com o aceite das preferências a escolha fica no
// navegador. Sem o aceite, ela vale só nesta aba, para não voltar ao padrão a
// cada página aberta.
const themeToggle = document.querySelector("[data-theme-toggle]");
let themeHint = false;
function storeTheme() {
  try {
    if (root.dataset.cookies === "preferences") localStorage.setItem(themeKey, root.dataset.theme);
    else sessionStorage.setItem(themeKey, root.dataset.theme);
  } catch {}
}
function paintTheme() {
  const name = themeNames[root.dataset.theme] || "Dia";
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = getComputedStyle(root).getPropertyValue("--theme-color").trim() || meta.content;
  if (themeToggle) {
    themeToggle.setAttribute("aria-label", "Tema " + name + ". Alternar tema");
    themeToggle.title = "Tema: " + name;
  }
  for (const option of document.querySelectorAll("[data-theme-set]")) {
    option.setAttribute("aria-checked", String(option.dataset.themeSet === root.dataset.theme));
  }
}
function chooseTheme(next) {
  root.dataset.theme = next;
  storeTheme();
  paintTheme();
  if (root.dataset.cookies !== "preferences" && !themeHint) {
    themeHint = true;
    showToast("Tema " + themeNames[next] + ". Para lembrar nas próximas visitas, aceite as preferências em Cookies.");
  }
}
// No menu, o tema é uma escolha direta entre três opções (em vez de um botão que gira).
for (const group of document.querySelectorAll("[data-theme-choice]")) {
  group.hidden = false;
  group.addEventListener("click", event => {
    const option = event.target.closest("[data-theme-set]");
    if (option && themeOrder.includes(option.dataset.themeSet)) chooseTheme(option.dataset.themeSet);
  });
}
paintTheme();
if (themeToggle) {
  themeToggle.hidden = false;
  paintTheme();
  themeToggle.addEventListener("click", () => chooseTheme(themeOrder[(themeOrder.indexOf(root.dataset.theme) + 1) % themeOrder.length]));
}

function markFavorite(button, saved) {
  button.disabled = saved;
  button.setAttribute("aria-pressed", String(saved));
  button.querySelector("[data-favorite-label]").textContent = saved ? "Nos meus favoritos" : "Favoritar versículo";
}

// A delegação continua funcionando quando se vira a página da Bíblia e os
// controles antigos são substituídos. Não há navegação ao salvar um marcador.
document.addEventListener("submit", async event => {
  const form = event.target.closest("form[data-favorite-form]");
  if (!form || !window.fetch) return;
  event.preventDefault();
  const button = form.querySelector("[data-favorite-button]");
  if (button.disabled) return;
  const data = new FormData(form);
  const verseId = form.dataset.verseId;
  button.disabled = true;
  try {
    const response = await fetch(form.action, {method:"POST", body:data, headers:{Accept:"application/json"}});
    if (!response.ok || !response.headers.get("Content-Type")?.includes("application/json")) throw Error();
    const result = await response.json();
    if (!result.saved) throw Error();
    for (const visible of document.querySelectorAll("[data-favorite-form]")) {
      // Uma pessoa pode já ter sorteado outro verso enquanto este POST viajava.
      if (visible.dataset.verseId === String(result.verse_id)) {
        markFavorite(visible.querySelector("[data-favorite-button]"), true);
      }
    }
    showToast(result.message);
  } catch {
    if (form.isConnected && form.dataset.verseId === verseId && button.getAttribute("aria-pressed") !== "true") {
      button.disabled = false;
    }
    showToast("Não foi possível salvar o versículo. Confira sua sessão e tente novamente.", true);
  }
});

// Fechar o menu compacto ao sair dele facilita alternar entre o menu do site
// e as conversas do chat em uma tela pequena. O elemento details funciona sem JS.
const compactMenu = document.querySelector(".mobile-nav");
if (compactMenu) {
  document.addEventListener("click", event => {
    if (compactMenu.open && !compactMenu.contains(event.target)) compactMenu.open = false;
  });
  compactMenu.addEventListener("keydown", event => {
    if (event.key === "Escape") { compactMenu.open = false; compactMenu.querySelector("summary").focus(); }
  });
}

function applyReading(save) {
  if (!face || !size) return;
  root.style.setProperty("--reading-face", fonts[face.value]);
  root.style.setProperty("--reading-size", sizes[size.value]);
  // Bloquear o armazenamento opcional pelo navegador não impede a leitura.
  if (save && root.dataset.cookies === "preferences") {
    try { localStorage.setItem(preferenceKey, JSON.stringify([face.value, size.value])); } catch {}
  }
}
if (face && size) {
  try {
    const options = root.dataset.cookies === "preferences" && JSON.parse(localStorage.getItem(preferenceKey));
    if (Array.isArray(options) && Object.hasOwn(fonts,options[0]) && Object.hasOwn(sizes,options[1])) {
      [face.value, size.value] = options;
    }
  } catch { /* O navegador pode apagar os dados entre duas visitas. */ }
  applyReading(false);
  [face,size].forEach(select => select.addEventListener("change", () => applyReading(true)));
}

document.querySelector("[data-cookies-open]").addEventListener("click", () => {
  cookieBox.hidden = false;
  cookieBox.querySelector("button").focus();
});
cookieBox.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form, event.submitter);
  try {
    const response = await fetch(form.action, {method:"POST",body:data,headers:{Accept:"application/json"}});
    if (!response.ok) throw Error();
    root.dataset.cookies = (await response.json()).choice;
    if (root.dataset.cookies === "essential") {
      try { localStorage.removeItem(preferenceKey); localStorage.removeItem(themeKey); } catch {}
    } else { applyReading(true); storeTheme(); }
    cookieBox.hidden = true;
  } catch {
    // O envio HTML mantém o formulário usável se a atualização em segundo plano falhar.
    const choice = document.createElement("input");
    choice.type = "hidden"; choice.name = "choice"; choice.value = data.get("choice");
    form.append(choice); form.submit();
  }
});

// A paisagem do versículo segue a hora de Brasília. O servidor já manda o
// período certo; aqui só atualizamos se a aba ficar aberta ou voltar do cache.
// Os limites são os mesmos de scene_time.py.
const sceneClock = document.querySelector("#illustration[data-period]");
if (sceneClock) {
  let labels = {};
  try { labels = JSON.parse(sceneClock.dataset.periodLabels || "{}"); } catch {}
  const periodOf = hour => hour >= 5 && hour < 8 ? "amanhecer" : hour >= 8 && hour < 16 ? "dia"
    : hour >= 16 && hour < 19 ? "entardecer" : "noite";
  const updateScene = () => {
    try {
      const hour = Number(new Intl.DateTimeFormat("en-US", {timeZone:"America/Sao_Paulo", hour:"numeric", hourCycle:"h23"}).format(new Date()));
      const period = periodOf(hour % 24);
      if (sceneClock.dataset.period === period) return;
      sceneClock.dataset.period = period;
      if (labels[period]) sceneClock.setAttribute("aria-label", labels[period]);
    } catch {}
  };
  updateScene();
  setInterval(updateScene, 5 * 60 * 1000);
  addEventListener("pageshow", updateScene);
}

const draw = document.querySelector("#draw");
if (draw) {
  const scene = document.querySelector("#illustration");
  const jesus = scene.querySelector("#shepherd");
  const lamb = scene.querySelector(".lamb-one");
  const studyLink = document.querySelector("#study-link");
  const bookmark = document.querySelector("[data-draw-bookmark]");
  const bookmarkForm = bookmark?.querySelector("form");
  const indexLink = bookmark?.querySelector("a");
  function displayBookmark(saved) {
    bookmarkForm.hidden = saved;
    indexLink.hidden = !saved;
    bookmarkForm.querySelector("button").disabled = false;
  }
  bookmarkForm?.addEventListener("submit", async event => {
    // Se o usuário sortear de novo durante a gravação, o recibo de sucesso
    // continua referente à página anterior. Nunca mudamos a fita do novo verso.
    event.preventDefault();
    const verseId = bookmark.dataset.verseId;
    const button = bookmarkForm.querySelector("button");
    if (button.disabled) return;
    const hadFocus = document.activeElement === button;
    button.disabled = true;
    try {
      const reply = await fetch(bookmarkForm.action, {method:"POST", body:new FormData(bookmarkForm),
        headers:{Accept:"application/json"}});
      if (!reply.ok) throw Error();
      const result = await reply.json();
      if (!result.note?.quick) throw Error();
      if (bookmark.dataset.verseId === verseId) {
        displayBookmark(true);
        if (hadFocus && (document.activeElement === document.body || document.activeElement === button))
          indexLink.focus({preventScroll:true});
      }
      showToast(result.message);
    } catch {
      if (bookmark.dataset.verseId === verseId) button.disabled = false;
      showToast("Não foi possível salvar o marca-página. Tente novamente.", true);
    }
  });
  let settleTimer;
  // Uma resposta tardia não pode substituir uma leitura mais recente. O botão
  // aguarda a operação, e o link de estudo passa a apontar para o mesmo texto.
  draw.addEventListener("click", async () => {
    clearTimeout(settleTimer);
    draw.disabled = true;
    document.querySelector("#draw-error").textContent = "";
    jesus.src = "/static/personagens/jesus-le.webp";
    try {
      const response = await fetch("/leitor/novo", {method:"POST",headers:{"X-CSRF-Token":draw.dataset.token}});
      if (!response.ok) throw Error();
      const verse = await response.json();
      document.querySelector("#verse-text").textContent = verse.text;
      document.querySelector("#verse-reference").textContent = verse.reference;
      document.querySelectorAll("[data-reader-daily]").forEach(el => { el.hidden = !verse.is_daily; });
      document.querySelectorAll("[data-reader-other]").forEach(el => { el.hidden = verse.is_daily; });
      const mission = document.querySelector("[data-reader-mission]");
      if (mission) {
        mission.href = verse.is_daily ? "#reading" : mission.dataset.dailyUrl;
        if (verse.is_daily) mission.dataset.scrollTo = "verse-text";
        else delete mission.dataset.scrollTo;
      }
      studyLink.href = verse.study_url;
      document.dispatchEvent(new CustomEvent("verse:changed", {detail:{id:verse.verse_id, study_url:verse.study_url}}));
      const noteLink = document.querySelector("#annotate-link");
      if (noteLink) noteLink.href = verse.annotate_url;
      const giftLink = document.querySelector("#gift-link");
      if (giftLink && verse.gift_url) giftLink.href = verse.gift_url;
      const cardLink = document.querySelector("#card-link");
      if (cardLink && verse.card_url) cardLink.href = verse.card_url;
      const communityLink = document.querySelector("#community-link");
      if (communityLink) communityLink.href = "/comunidade?versiculo=" + verse.verse_id + "#publicar";
      const storyLink = document.querySelector("#story-link");
      if (storyLink) storyLink.href = "/comunidade/stories/novo?versiculo=" + verse.verse_id;
      const friendLink = document.querySelector("#friend-link");
      if (friendLink) friendLink.href = "/comunidade/mensagens?versiculo=" + verse.verse_id;
      // Passagem, favorito e estudo mudam juntos. O recibo preserva o instante
      // deste sorteio para que o perfil exiba a data correta ao salvar.
      document.querySelector("#bible-link").href = verse.bible_url;
      if (bookmark) {
        bookmark.hidden = !verse.draw_token;
        bookmark.dataset.verseId = String(verse.verse_id);
        bookmarkForm.elements.book.value = verse.book;
        bookmarkForm.elements.chapter.value = verse.chapter;
        bookmarkForm.elements.start_verse.value = verse.start_verse;
        indexLink.href = verse.bookmark_index_url;
        displayBookmark(verse.bookmarked);
      }
      const favoriteReceipt = document.querySelector("#favorite-receipt");
      if (favoriteReceipt) {
        favoriteReceipt.value = verse.draw_token || "";
        favoriteReceipt.form.dataset.verseId = String(verse.verse_id);
        markFavorite(favoriteReceipt.form.querySelector("[data-favorite-button]"), verse.saved);
        // A pessoa pode ter saído da conta em outra aba entre dois sorteios.
        favoriteReceipt.form.hidden = !verse.draw_token;
      }
      const reading = document.querySelector("#reading");
      // O sorteio reaproveita o mesmo botão. Reiniciamos o halo quando a
      // referência muda. Na Bíblia o botão já nasce novo a cada seleção.
      studyLink.classList.remove("ai-attention");
      void studyLink.offsetWidth;
      studyLink.classList.add("ai-attention");
      reading.classList.remove("reading-new");
      requestAnimationFrame(() => reading.classList.add("reading-new"));
      jesus.src = "/static/personagens/jesus-ensina.webp";
      lamb.src = "/static/personagens/ovelha-salta.webp";
      scene.classList.add("drawing");
    } catch {
      document.querySelector("#draw-error").textContent = "O sorteio falhou. Tente novamente.";
    } finally {
      draw.disabled = false;
      settleTimer = setTimeout(() => {
        scene.classList.remove("drawing");
        jesus.src = "/static/personagens/jesus-acolhe.webp";
        lamb.src = "/static/personagens/ovelha-passo-1.webp";
      },1100);
    }
  });
}

// Modo offline: registra o service worker (só arquivos estáticos e uma página de aviso).
// O Chrome avisa uma vez que o site pode ser instalado; guardamos o aviso para a faixa da página inicial
// (static/app_install.js) abrir a instalação no toque, mesmo que o script dela carregue depois.
window.addEventListener("beforeinstallprompt", event => {
  event.preventDefault();
  window.__installPrompt = event;
  window.dispatchEvent(new Event("installprompt:ready"));
});
if ("serviceWorker" in navigator && location.protocol.startsWith("http")) {
  window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
}

// Olho para mostrar ou esconder a senha em todos os campos de senha (login, cadastro, troca e recuperação).
(() => {
  const eye = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  const eyeOff = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3l18 18"/><path d="M10.6 5.2A10.5 10.5 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.5 6.6A17 17 0 0 0 2 12s3.6 7 10 7c1.6 0 3-.4 4.3-1"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>';
  document.querySelectorAll('input[type="password"]').forEach(input => {
    if (input.closest(".pw-field")) return;
    const wrap = document.createElement("span");
    wrap.className = "pw-field";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pw-toggle";
    button.setAttribute("aria-pressed", "false");
    const paint = shown => {
      input.type = shown ? "text" : "password";
      button.setAttribute("aria-pressed", String(shown));
      button.setAttribute("aria-label", shown ? "Esconder a senha" : "Mostrar a senha");
      button.title = shown ? "Esconder a senha" : "Mostrar a senha";
      button.innerHTML = shown ? eyeOff : eye;
    };
    paint(false);
    button.addEventListener("click", () => {
      const end = input.selectionStart;
      paint(input.type === "password");
      input.focus({ preventScroll: true });
      try { input.setSelectionRange(end, end); } catch {}
    });
    // A senha nunca fica visível ao enviar o formulário nem ao voltar para a página pelo histórico.
    input.form?.addEventListener("submit", () => paint(false));
    window.addEventListener("pagehide", () => paint(false));
    wrap.appendChild(button);
  });
})();

// Sons e música: o painel e os efeitos (sound.js) só são baixados quando alguém abre o botão ou já deixou os sons ligados.
(() => {
  const buttons = [...document.querySelectorAll("[data-sound-open]")];
  if (!buttons.length) return;
  let loading = null;
  const load = () => loading || (loading = new Promise((resolve, reject) => {
    const script = Object.assign(document.createElement("script"), { src: buttons[0].dataset.src, async: true });
    script.onload = () => window.BibliaSound ? resolve(window.BibliaSound) : reject(new Error("sound"));
    script.onerror = () => { loading = null; reject(new Error("sound")); };
    document.head.append(script);
  }));
  for (const button of buttons) {
    button.hidden = false;
    for (const type of ["pointerenter", "touchstart", "focus"]) button.addEventListener(type, () => { load().catch(() => {}); }, { once: true, passive: true });
    button.addEventListener("click", () => {
      const menu = button.closest("details"); if (menu) menu.removeAttribute("open");
      load().then(sound => sound.toggle(button)).catch(() => { button.title = "Não consegui abrir os sons agora."; });
    });
  }
  let saved = {};
  try { saved = JSON.parse((document.documentElement.dataset.cookies === "preferences" ? localStorage : sessionStorage).getItem("biblia.som.v1") || "{}"); } catch {}
  // Com a música ligada o arquivo carrega já, para a faixa seguir de uma página para outra sem silêncio; só os efeitos esperam o navegador ficar livre.
  if (saved.music) load().catch(() => {});
  else if (saved.sfx) (window.requestIdleCallback || (fn => setTimeout(fn, 600)))(() => load().catch(() => {}));
})();

// Confirmações e pequenos gestos declarados no HTML (data-confirm, data-print, data-scroll-to...).
// Nenhuma página usa mais onclick/onsubmit embutido: o texto vindo de pessoas (nomes) nunca vira código.
document.addEventListener("submit", event => {
  const form = event.target;
  const message = form.dataset && form.dataset.confirm;
  if (!message) return;
  const when = form.dataset.confirmWhen;
  if (when) {
    const [name, value] = when.split("=");
    const field = form.elements[name];
    if (!field || field.value !== value) return;
  }
  if (!window.confirm(message)) { event.preventDefault(); event.stopPropagation(); }
}, true);
document.addEventListener("click", event => {
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;
  const ask = target.closest("button[data-confirm], a[data-confirm], input[data-confirm]");
  if (ask && !window.confirm(ask.dataset.confirm)) { event.preventDefault(); event.stopPropagation(); return; }
  if (target.closest("[data-print]")) { window.print(); return; }
  const scroll = target.closest("[data-scroll-to]");
  if (scroll) {
    const goal = document.getElementById(scroll.dataset.scrollTo);
    if (goal) { event.preventDefault(); goal.scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center"}); }
    return;
  }
  const opener = target.closest("[data-open-details]");
  if (opener) { const box = document.getElementById(opener.dataset.openDetails); if (box) box.open = true; }
}, true);
document.addEventListener("focusin", event => {
  if (event.target instanceof HTMLInputElement && event.target.hasAttribute("data-select-all")) event.target.select();
});

// Busca rápida: Ctrl+K, ⌘K ou "/" abrem uma caixa para ir a qualquer lugar. O arquivo só é baixado no primeiro uso;
// sem JS (ou sem <dialog>), os mesmos botões continuam levando à página /buscar.
(() => {
  const source = document.querySelector("[data-quick-src]");
  if (!source || !window.HTMLDialogElement) return;
  let loading = null;
  const open = () => {
    if (window.quickSearch) { window.quickSearch(); return; }
    loading = loading || new Promise((resolve, reject) => {
      document.head.append(Object.assign(document.createElement("link"), {rel: "stylesheet", href: source.dataset.quickCss}));
      document.head.append(Object.assign(document.createElement("script"), {src: source.dataset.quickSrc, onload: resolve, onerror: reject}));
    });
    loading.then(() => window.quickSearch && window.quickSearch(), () => { loading = null; location.href = source.href; });
  };
  document.addEventListener("keydown", event => {
    const typing = event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable]");
    const combo = (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k";
    // No caderno, Ctrl+K dentro do texto continua sendo "inserir link".
    if (combo && !(event.target instanceof Element && event.target.closest("[contenteditable]"))) { event.preventDefault(); open(); return; }
    if (event.key === "/" && !typing && !event.ctrlKey && !event.metaKey && !event.altKey && !document.querySelector("dialog[open]")) { event.preventDefault(); open(); }
  });
  document.addEventListener("click", event => {
    const link = event.target instanceof Element && event.target.closest("[data-quick-open]");
    if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault(); open();
  });
})();

// Rascunho de formulário em passos (form_steps.js): depois do envio, se a página que abriu não tem mais o formulário,
// o envio foi aceito e o rascunho pode sair do aparelho. Se voltou com erro ou a conexão caiu, ele fica.
(() => {
  let sent = null;
  try { sent = sessionStorage.getItem("rascunho:enviado"); } catch { return; }
  if (!sent) return;
  try {
    sessionStorage.removeItem("rascunho:enviado");
    const still = [...document.querySelectorAll("form[data-draft]")].some(f => "rascunho:" + f.dataset.draft === sent);
    if (!still) localStorage.removeItem(sent);
  } catch {}
})();

// Faixas de abas roláveis (data-scroll-current): a aba atual aparece na tela, mesmo quando fica no fim da faixa.
document.querySelectorAll("[data-scroll-current]").forEach(strip => {
  const on = strip.querySelector("[aria-current]");
  if (!on || strip.scrollWidth <= strip.clientWidth) return;
  strip.scrollLeft = Math.max(0, on.offsetLeft - strip.offsetLeft - (strip.clientWidth - on.offsetWidth) / 2);
});

// Formulários de filtro (data-submit-on-change): escolher numa lista já filtra; o botão fica só para quem não tem JavaScript.
document.querySelectorAll("form[data-submit-on-change]").forEach(form => {
  form.querySelectorAll("[data-hide-with-js]").forEach(b => { b.hidden = true; });
  form.addEventListener("change", () => form.requestSubmit ? form.requestSubmit() : form.submit());
});

// Gente ou robô: avisa ao site, uma vez por página, que alguém está usando (toque, tecla, rolagem ou 8 segundos com a
// página na tela). Vai só o aviso, sem o que foi tocado ou digitado. O painel do dono conta como gente quem deu esse sinal.
(() => {
  const token = document.querySelector('meta[name="csrf-token"]')?.content;
  if (!token || navigator.webdriver || navigator.doNotTrack === "1" || navigator.globalPrivacyControl) return;
  const signs = ["pointerdown", "touchstart", "keydown", "wheel"];
  let seconds = 0;
  const tell = event => {
    if (event && !event.isTrusted) return;
    clearInterval(clock);
    signs.forEach(name => removeEventListener(name, tell, true));
    fetch("/visita", {method: "POST", keepalive: true, credentials: "same-origin", headers: {"X-CSRF-Token": token}}).catch(() => {});
  };
  const clock = setInterval(() => { if (document.visibilityState === "visible" && ++seconds >= 8) tell(); }, 1000);
  signs.forEach(name => addEventListener(name, tell, {capture: true, passive: true}));
})();

/* ── share_sheet.js ── */
/* Folha única de Compartilhar. Qualquer botão com [data-share-sheet] (ou uma chamada a window.shareSheet({...}))
   abre as mesmas opções: publicar no meu feed, mandar por mensagem a um amigo, WhatsApp, copiar o link e os outros apps do aparelho.
   Atributos do botão: data-url (caminho do site), data-title, data-text, data-kind (rótulo do cartão, ex.: "Quiz do dia"),
   e opcionais data-post / data-verse / data-caderno (para o feed e a mensagem levarem o próprio item),
   data-message (texto que vai para fora, no WhatsApp e nos apps), data-prepare (POST que liga um link e devolve {url,title,text}). */
(() => {
  const body = document.body;
  const logged = body.hasAttribute("data-logged");
  const community = body.hasAttribute("data-community");
  const origin = body.dataset.publicOrigin || location.origin;
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const say = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));
  const el = (tag, props = {}, ...kids) => { const node = Object.assign(document.createElement(tag), props); node.append(...kids.filter(k => k != null)); return node; };
  const AUDIENCES = [["amigos", "Amigos"], ["fof", "Amigos de amigos"], ["publico", "Público"], ["eu", "Só eu"]];

  let dialog;
  const close = () => dialog?.open && dialog.close();
  // Conta o compartilhamento para fora nas conquistas (só para quem entrou). Nunca atrapalha o compartilhar.
  const counted = (canal, path) => {
    if (!logged) return;
    try { fetch("/jornada/compartilhei", {method: "POST", keepalive: true, credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-CSRF-Token": csrf()}, body: JSON.stringify({canal, url: path})}).catch(() => {}); } catch {}
  };

  const absolute = path => { try { return new URL(path || location.pathname, origin).href; } catch { return origin; } };
  const internal = path => { try { const u = new URL(path || location.pathname, location.origin); return u.origin === location.origin || u.origin === origin ? u.pathname + u.search + u.hash : null; } catch { return null; } };

  function messageLink(item) {
    const q = new URLSearchParams();
    if (item.post) q.set("post", item.post);
    else if (item.caderno) q.set("caderno", item.caderno);
    else if (item.verse) q.set("versiculo", item.verse);
    else { q.set("url", item.path); q.set("titulo", item.title); if (item.text) q.set("texto", item.text.slice(0, 500)); q.set("tipo", item.kind); }
    return "/comunidade/mensagens?" + q;
  }

  async function publish(item, form) {
    const data = new FormData(form);
    data.set("csrf_token", csrf());
    if (item.post) { data.set("url", item.path); data.set("titulo", item.title); data.set("texto", item.text || ""); data.set("tipo", item.kind); }
    else if (item.verse) data.set("versiculo", item.verse);
    else { data.set("url", item.path); data.set("titulo", item.title); data.set("texto", (item.text || "").slice(0, 500)); data.set("tipo", item.kind); }
    const button = form.querySelector("button[type=submit]");
    button.disabled = true; button.textContent = "Publicando…";
    try {
      const res = await fetch("/comunidade/compartilhar", {method: "POST", body: data, credentials: "same-origin", headers: {"X-Requested-With": "fetch", "X-CSRF-Token": csrf()}});
      const out = await res.json().catch(() => ({}));
      if (!res.ok || !out.ok) throw new Error(out.message || (res.status === 403 ? "A comunidade não está disponível para a sua conta." : "Não consegui publicar agora."));
      close();
      say("Publicado no seu feed.");
    } catch (error) {
      button.disabled = false; button.textContent = "Publicar";
      form.querySelector(".ss-error").textContent = error.message;
    }
  }

  function open(item) {
    item.path = internal(item.url) || location.pathname;
    item.title = (item.title || document.title.split(" · ")[0] || "Bíblia de Bolso").trim().slice(0, 140);
    item.kind = (item.kind || "Do site").slice(0, 40);
    item.text = (item.text || "").trim();
    const link = absolute(item.path);
    const outside = (item.message || [item.title, item.text].filter(Boolean).join("\n")).trim();
    const outsideFull = outside + "\n\n" + link;

    if (!dialog) {
      dialog = el("dialog", {className: "share-sheet", ariaLabel: "Compartilhar"});
      dialog.addEventListener("click", event => { if (event.target === dialog) close(); });
      body.append(dialog);
    }
    const head = el("header", {className: "ss-head"},
      el("div", {className: "ss-card"}, el("small", {textContent: item.kind}), el("strong", {textContent: item.title}), item.text ? el("span", {textContent: item.text}) : null),
      el("button", {type: "button", className: "ss-x", ariaLabel: "Fechar", textContent: "×", onclick: close}));

    const inside = el("section", {className: "ss-group"}, el("h2", {textContent: "Na Bíblia de Bolso"}));
    if (logged && community) {
      const feedForm = el("form", {className: "ss-feed", hidden: true});
      feedForm.append(
        el("label", {className: "visually-hidden", htmlFor: "ss-note", textContent: "Escreva algo junto"}),
        el("textarea", {id: "ss-note", name: "body", rows: 2, maxLength: 2000, placeholder: "Escreva algo junto (opcional)"}),
        el("div", {className: "ss-row"},
          el("label", {className: "ss-aud"}, "Quem vê ", el("select", {name: "audience"}, ...AUDIENCES.map(([v, t]) => el("option", {value: v, textContent: t})))),
          el("button", {type: "submit", className: "button primary small", textContent: "Publicar"})),
        el("p", {className: "ss-error", role: "alert"}));
      feedForm.addEventListener("submit", event => { event.preventDefault(); publish(item, feedForm); });
      const feedButton = el("button", {type: "button", className: "ss-opt", ariaExpanded: "false"},
        el("span", {className: "ss-ico ss-ico-feed", ariaHidden: "true"}), el("span", {}, el("b", {textContent: "Publicar no meu feed"}), el("small", {textContent: "Aparece para quem você escolher."})));
      feedButton.addEventListener("click", () => {
        feedForm.hidden = !feedForm.hidden;
        feedButton.setAttribute("aria-expanded", String(!feedForm.hidden));
        if (!feedForm.hidden) feedForm.querySelector("textarea").focus();
      });
      inside.append(feedButton, feedForm,
        el("a", {className: "ss-opt", href: messageLink(item)}, el("span", {className: "ss-ico ss-ico-dm", ariaHidden: "true"}),
          el("span", {}, el("b", {textContent: "Mandar por mensagem"}), el("small", {textContent: "Escolha um amigo e envie no chat."}))));
    } else if (!logged) {
      inside.append(el("a", {className: "ss-opt", href: "/entrar?next=" + encodeURIComponent(location.pathname + location.search)},
        el("span", {className: "ss-ico ss-ico-feed", ariaHidden: "true"}), el("span", {}, el("b", {textContent: "Entrar para publicar ou mandar a um amigo"}), el("small", {textContent: "Com conta, dá para pôr no seu feed e no chat."}))));
    } else inside.hidden = true;

    const copy = el("button", {type: "button", className: "ss-ext"}, el("span", {className: "ss-ico ss-ico-link", ariaHidden: "true"}), el("span", {textContent: "Copiar link"}));
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(item.copyText ? outsideFull : link); copy.lastChild.textContent = "Copiado"; counted("link", item.path); setTimeout(close, 700); }
      catch { prompt("Copie:", outsideFull); }
    });
    const external = el("section", {className: "ss-group"}, el("h2", {textContent: "Fora daqui"}),
      el("div", {className: "ss-exts"},
        el("a", {className: "ss-ext", href: "https://wa.me/?text=" + encodeURIComponent(outsideFull), target: "_blank", rel: "noopener", onclick: () => { counted("whatsapp", item.path); setTimeout(close, 300); }},
          el("span", {className: "ss-ico ss-ico-wa", ariaHidden: "true"}), el("span", {textContent: "WhatsApp"})),
        copy,
        typeof navigator.share === "function" ? (() => {
          const more = el("button", {type: "button", className: "ss-ext"}, el("span", {className: "ss-ico ss-ico-more", ariaHidden: "true"}), el("span", {textContent: "Outros apps"}));
          more.addEventListener("click", async () => { try { await navigator.share({title: item.title, text: outside, url: link}); counted("apps", item.path); close(); } catch {} });
          return more;
        })() : null));

    dialog.replaceChildren(head, inside, external);
    if (!dialog.open) dialog.showModal();
    (inside.hidden ? external : inside).querySelector("button, a")?.focus();
  }

  async function fromButton(button) {
    const d = button.dataset;
    let item = {url: d.url, title: d.title, text: d.text, kind: d.kind, post: d.post, verse: d.verse, caderno: d.caderno, message: d.message};
    if (d.prepare) {
      button.disabled = true;
      try {
        const res = await fetch(d.prepare, {method: "POST", credentials: "same-origin", headers: {"X-Requested-With": "fetch", "X-CSRF-Token": csrf()}, body: new URLSearchParams({csrf_token: csrf()})});
        if (!res.ok) throw new Error();
        item = {...item, ...(await res.json())};
      } catch { say("Não consegui preparar o link agora."); return; }
      finally { button.disabled = false; }
    }
    open(item);
  }

  window.shareSheet = open;
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-share-sheet]");
    if (!button) return;
    event.preventDefault();
    button.closest("details")?.removeAttribute("open");
    fromButton(button);
  });
})();

/* ── tutorial.js ── */
/* Abre o tutorial. A jornada em si (tour.js + tour.css, uns 60 KB) só é baixada quando alguém toca no botão,
   ou quando o dedo/mouse se aproxima dele; as demais páginas não pagam por isso. */
(() => {
  "use strict";
  const dialog = document.querySelector("#welcome-tour");
  if (!dialog || typeof dialog.showModal !== "function") return;
  let loading = null;

  function load() {
    if (window.BibliaTour) return Promise.resolve(window.BibliaTour);
    if (loading) return loading;
    loading = new Promise((resolve, reject) => {
      const css = Object.assign(document.createElement("link"), {rel:"stylesheet", href:dialog.dataset.style});
      const js = Object.assign(document.createElement("script"), {src:dialog.dataset.script, async:true});
      let pending = 2;
      const arrived = () => { if (--pending === 0) window.BibliaTour ? resolve(window.BibliaTour) : reject(new Error("tour")); };
      css.onload = arrived; js.onload = arrived;
      css.onerror = js.onerror = () => { loading = null; reject(new Error("tour")); };
      document.head.append(css, js);
    });
    return loading;
  }

  for (const button of document.querySelectorAll("[data-replay-tutorial]")) {
    button.hidden = false;
    for (const type of ["pointerenter", "touchstart", "focus"]) button.addEventListener(type, () => { load().catch(() => {}); }, {once:true, passive:true});
    button.addEventListener("click", () => {
      const menu = button.closest("details"); if (menu) menu.removeAttribute("open");
      load().then(tour => tour.open(button)).catch(() => {
        button.title = "Não consegui abrir o tutorial agora. Tente de novo.";
      });
    });
  }
})();

/* ── journey.js ── */
/* Jornada: ouvir, copiar, marcar leitura, quiz e memorização.
   Tudo funciona sem JavaScript como leitura. O JS acrescenta a interação. */
(() => {
  "use strict";
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const toast = message => window.dispatchEvent(new CustomEvent("site:toast", {detail: {message}}));
  const post = (url, body, raw = false) => fetch(url, {
    method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf()},
    body: JSON.stringify(body)
  }).then(r => { if (raw) return r; if (!r.ok) throw new Error(r.status); return r.json(); });
  const el = (tag, attrs = {}, ...kids) => {
    const node = Object.assign(document.createElement(tag), attrs);
    for (const kid of kids) node.append(kid);
    return node;
  };
  const norm = s => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]/g, "");
  const seeded = seed => { let x = seed || 1; return () => (x = (x * 1664525 + 1013904223) % 4294967296) / 4294967296; };

  // Ouvir: voz neural do servidor (ElevenLabs/OpenAI). Se ela estiver indisponível, usa a voz do aparelho.
  const speakButtons = [...document.querySelectorAll("[data-speak]")];
  let playing = null;   // {button, audio, url}
  const stopSpeaking = () => {
    if (playing) {
      if (playing.audio) { playing.audio.pause(); playing.audio.removeAttribute("src"); playing.audio.load(); }
      if (playing.url) URL.revokeObjectURL(playing.url);
      playing.button.setAttribute("aria-pressed", "false");
      playing = null;
    }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    speakButtons.forEach(b => b.setAttribute("aria-pressed", "false"));
  };
  const deviceVoice = (button, text, needsLogin) => {
    if (!("speechSynthesis" in window)) { toast("A leitura em voz alta não está disponível agora."); return; }
    const speech = new SpeechSynthesisUtterance(text);
    speech.lang = "pt-BR"; speech.rate = .92;
    const voice = speechSynthesis.getVoices().find(v => v.lang === "pt-BR");
    if (voice) speech.voice = voice;
    speech.onend = speech.onerror = stopSpeaking;
    button.setAttribute("aria-pressed", "true");
    playing = {button};
    if (window.BibliaVoice) window.BibliaVoice.hush();
    speechSynthesis.speak(speech);
    // 401: visitante sem conta só ouve o que já está gravado; a voz natural nova pede a conta.
    toast(needsLogin ? "Usando a voz do aparelho. Entre na sua conta para ouvir com a voz natural."
                     : "Usando a voz do aparelho. A voz natural está indisponível agora.");
  };
  speakButtons.forEach(button => {
    button.hidden = false;
    // Versículo com narração gravada: já busca o trecho para tocar na hora do toque.
    const narration = () => button.dataset.speakVerse && window.verseNarration ? window.verseNarration(button.dataset.speakVerse) : null;
    narration();
    button.addEventListener("click", async () => {
      if (button.getAttribute("aria-pressed") === "true") { stopSpeaking(); return; }
      stopSpeaking();
      button.setAttribute("aria-pressed", "true");
      playing = {button};
      const text = [...document.querySelectorAll(button.dataset.speak)].map(n => n.textContent.trim()).join(". ");
      const entry = narration();
      const clip = entry ? (entry.done ? entry.clip : await entry.promise) : null;
      if (!playing || playing.button !== button) return;
      if (clip) {
        const audio = window.verseClipAudio(clip, stopSpeaking);
        playing.audio = audio;
        try { await audio.play(); return; }
        catch { if (!playing || playing.button !== button) return; audio.pause(); playing.audio = null; }
      }
      try {
        if (!button.dataset.speakToken) throw new Error("sem texto assinado");
        // O áudio começa a tocar assim que chegam os primeiros bytes (GET em fluxo): sem esperar o arquivo inteiro.
        const audio = new Audio("/api/voz/fluxo?t=" + encodeURIComponent(button.dataset.speakToken));
        if (window.BibliaVoice) window.BibliaVoice(audio, stopSpeaking);
        playing.audio = audio;
        audio.onended = stopSpeaking;
        try { await audio.play(); }
        catch (error) {
          if (!playing || playing.button !== button) return;
          // Alguns navegadores (iOS) não tocam fluxo sem tamanho: cai no modo de arquivo inteiro.
          const response = await post("/api/voz/texto", {token: button.dataset.speakToken}, true);
          if (!response.ok) throw new Error(String(response.status));
          const blob = await response.blob();
          if (!playing || playing.button !== button) return;
          playing.url = URL.createObjectURL(blob);
          playing.audio = new Audio(playing.url);
          if (window.BibliaVoice) window.BibliaVoice(playing.audio, stopSpeaking);
          playing.audio.onended = stopSpeaking;
          await playing.audio.play();
        }
        audio.onerror = () => { if (playing && playing.button === button && audio.currentTime === 0) { stopSpeaking(); deviceVoice(button, text); } };
      } catch (error) {
        if (playing && playing.button === button) { playing = null; deviceVoice(button, text, error && error.message === "401"); }
      }
    });
  });
  window.addEventListener("pagehide", stopSpeaking);

  document.querySelectorAll("[data-select-all]").forEach(i => i.addEventListener("focus", () => i.select()));
  document.querySelectorAll("[data-copy]").forEach(b => b.addEventListener("click", async () => {
    const input = document.querySelector(b.dataset.copy);
    try { await navigator.clipboard.writeText(input.value); toast("Copiado."); }
    catch { input.select(); }
  }));
  const share = async (text, card) => {
    if (window.shareSheet) { window.shareSheet({...(card || {}), message: text}); return; }
    if (navigator.share) { try { await navigator.share({text}); return; } catch (e) { if (e.name === "AbortError") return; } }
    try { await navigator.clipboard.writeText(text); toast("Resultado copiado."); } catch { prompt("Copie:", text); }
  };
  document.querySelectorAll("[data-share-text]").forEach(b => b.addEventListener("click", () => share(b.dataset.shareText)));

  // Li hoje
  document.querySelector("[data-mark-read]")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await post("/hoje/li", {});
      toast(result.gained ? "Leitura registrada: +" + result.gained + " pontos." : "Leitura já registrada hoje.");
      // Sem recarregar: no Início, recarregar sortearia outro versículo.
      const badge = document.createElement("span");
      badge.className = "done-badge";
      badge.textContent = "✓ Lido hoje";
      button.replaceWith(badge);
      const quest = document.querySelector('[data-quest="read"]');
      if (quest && !quest.classList.contains("is-done")) {
        quest.classList.add("is-done");
        const ring = document.querySelector(".hoje-quests .ring, .hoje-glance .ring");
        const label = ring?.querySelector("strong");
        const n = label ? Math.min(3, parseInt(label.textContent, 10) + 1) : 0;
        if (label) { label.textContent = n + "/3"; ring.style.setProperty("--p", Math.round(n * 100 / 3)); }
      }
    } catch { button.disabled = false; toast("Não foi possível registrar agora."); }
  });

  // Adicionar ao baralho sem sair da página. Por delegação: a Bíblia troca de folha sem recarregar.
  document.addEventListener("submit", async event => {
    const form = event.target.closest?.("form[data-memo-add]");
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const response = await fetch(form.action, {
        method: "POST", credentials: "same-origin", body: new FormData(form),
        headers: {"X-Requested-With": "fetch"}
      });
      const data = await response.json();
      button.textContent = data.added ? "No baralho ✓" : "Já no baralho";
      if (data.added) { toast("Versículo guardado para memorizar: +5 pontos."); window.dispatchEvent(new CustomEvent("biblia:sound", {detail: "spark"})); }
    } catch { button.disabled = false; form.submit(); }
  });

  // Copiar um versículo (texto e referência) declarado no HTML: data-copy-verse="texto — referência"
  document.addEventListener("click", async event => {
    const button = event.target.closest?.("[data-copy-verse]");
    if (!button) return;
    try { await navigator.clipboard.writeText(button.dataset.copyVerse); toast("Versículo copiado."); }
    catch { prompt("Copie:", button.dataset.copyVerse); }
  });

  // Memorizar o versículo que está na tela da página inicial
  document.querySelector("[data-memo-current]")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    const id = document.querySelector("[data-favorite-form]")?.dataset.verseId;
    if (!id) return;
    button.disabled = true;
    const body = new FormData();
    body.set("verse_id", id); body.set("csrf_token", csrf());
    try {
      const data = await (await fetch("/memorizar/adicionar", {method: "POST", credentials: "same-origin", body, headers: {"X-Requested-With": "fetch"}})).json();
      toast(data.added ? "Versículo guardado para memorizar: +5 pontos." : "Este versículo já está no seu baralho.");
      if (data.added) window.dispatchEvent(new CustomEvent("biblia:sound", {detail: "spark"}));
    } catch { toast("Não foi possível guardar agora."); }
    button.disabled = false;
  });

  // ───── Quiz ─────
  const quiz = document.getElementById("quiz-root");
  if (quiz) {
    const questions = JSON.parse(document.getElementById("quiz-data").textContent);
    const stage = document.getElementById("quiz-stage"), dots = document.getElementById("quiz-dots");
    const answers = [];
    dots.replaceChildren(...questions.map(() => el("i")));
    const show = index => {
      [...dots.children].forEach((d, i) => d.className = i < index ? "is-ok" : i === index ? "is-now" : "");
      const q = questions[index];
      const text = el("p", {className: "question-text"});
      q.text.split("_____").forEach((part, i, all) => { text.append(part); if (i < all.length - 1) text.append(el("mark", {textContent: "_____"})); });
      const list = el("div", {className: "options", role: "group", ariaLabel: q.prompt});
      q.options.forEach((option, i) => {
        const button = el("button", {type: "button", className: "option"}, el("kbd", {textContent: "ABCD"[i]}), option);
        button.addEventListener("click", () => {
          list.querySelectorAll("button").forEach(b => b.disabled = true);
          button.classList.add("is-picked");
          answers.push(option);
          setTimeout(() => index + 1 < questions.length ? show(index + 1) : finish(), 380);
        });
        list.append(button);
      });
      stage.replaceChildren(el("p", {className: "tag", textContent: "Pergunta " + (index + 1) + " de " + questions.length}),
                            el("h2", {textContent: q.prompt, style: "margin-top:.7rem"}), text, list);
      stage.querySelector("h2").focus?.();
    };
    const finish = async () => {
      stage.replaceChildren(el("p", {className: "muted", textContent: "Conferindo suas respostas…"}));
      try {
        const data = await post(quiz.dataset.url, {answers});
        [...dots.children].forEach((d, i) => d.className = data.results[i].ok ? "is-ok" : "is-bad");
        const review = el("div", {className: "review"}, ...data.results.map((r, i) =>
          el("p", {className: r.ok ? "is-ok" : "is-bad", textContent: (i + 1) + ". " + (r.ok ? "Acertou" : "Resposta: " + r.answer) + " — " + r.reference})));
        const actions = el("div", {className: "btn-row", style: "justify-content:center"});
        const shareButton = el("button", {type: "button", className: "button", textContent: "Compartilhar resultado"});
        shareButton.addEventListener("click", () => share(data.share, {kind: "Quiz do dia", url: "/quiz", title: "Acertei " + data.score + " de 5 no Quiz do dia", text: data.grid}));
        actions.append(shareButton, el("a", {className: "button secondary", href: "/memorizar", textContent: "Memorizar agora"}));
        stage.replaceChildren(el("div", {className: "pop", style: "text-align:center"},
          el("p", {className: "result-score", textContent: data.score + "/5"}),
          el("p", {className: "result-grid", textContent: data.grid}),
          el("p", {className: "muted", textContent: data.counted ? "+" + data.xp + " pontos" + (data.xp ? "" : "") : "Resultado já registrado hoje."}),
          actions), review);
      } catch { stage.replaceChildren(el("p", {textContent: "Não foi possível conferir agora. Atualize a página e tente de novo."})); }
    };
    show(0);
  }

  // ───── Memorização ─────
  const memo = document.getElementById("memo-root");
  if (memo) {
    const cards = JSON.parse(document.getElementById("memo-data").textContent);
    const guest = memo.dataset.guest === "true";
    const stage = document.getElementById("memo-stage"), bar = document.getElementById("memo-bar");
    let position = 0, gained = 0;
    const GRADES = [["again", "Errei", "amanhã"], ["hard", "Difícil", "em breve"], ["good", "Bom", "mais adiante"], ["easy", "Fácil", "bem adiante"]];
    const next = () => {
      bar.style.width = (100 * position / cards.length) + "%";
      if (position >= cards.length) {
        stage.replaceChildren(el("div", {className: "pop", style: "text-align:center"},
          el("h2", {textContent: "Sessão concluída"}),
          el("p", {className: "muted", textContent: guest ? "Entre na sua conta para guardar o progresso." : "+" + gained + " pontos hoje. As próximas revisões já foram agendadas."}),
          el("div", {className: "btn-row", style: "justify-content:center"},
            el("a", {className: "button", href: "/hoje", textContent: "Voltar para Hoje"}),
            (() => { const b = el("button", {type: "button", className: "button secondary", textContent: "Compartilhar"});
              const title = "Revisei " + cards.length + (cards.length === 1 ? " versículo" : " versículos") + " de memória";
              b.addEventListener("click", () => share(title + " · bibliadebolso.com", {kind: "Memorizar", url: "/memorizar", title, text: cards.map(c => c.reference).slice(0, 6).join(" · ")}));
              return b; })())));
        return;
      }
      practice(cards[position]);
    };
    const rate = async (card, grade) => {
      if (!guest) {
        try { const r = await post(memo.dataset.rateUrl, {verse_id: card.id, grade}); gained += r.xp; }
        catch { toast("Não foi possível salvar esta revisão."); }
      }
      window.dispatchEvent(new CustomEvent("biblia:sound", {detail: grade >= 3 ? "chime" : "flip"}));
      position += 1; next();
    };
    const practice = card => {
      const tokens = card.text.split(/(\s+)/);
      const words = tokens.map((t, i) => ({t, i})).filter(x => !/^\s+$/.test(x.t));
      const level = card.box <= 1 ? .3 : card.box <= 3 ? .6 : 1;
      const rng = seeded(card.id * 31 + card.box);
      const candidates = words.filter(w => norm(w.t).length >= 4);
      const pool = (candidates.length >= 3 ? candidates : words).slice();
      const wanted = level === 1 ? pool.length : Math.max(2, Math.round(pool.length * level));
      const hidden = new Set(pool.sort(() => rng() - .5).slice(0, wanted).map(w => w.i));
      const blanks = [];
      const line = el("p", {className: "memo-verse"});
      let mistakes = 0, filled = 0;
      const header = el("p", {className: "tag", textContent: card.reference});
      const finishRow = () => {
        const suggestion = mistakes === 0 ? 2 : mistakes <= 2 ? 1 : 0;
        const row = el("div", {className: "rate-row"}, ...GRADES.map(([grade, label, hint], i) => {
          const b = el("button", {type: "button"}, label, el("small", {textContent: hint}));
          if (i === suggestion) b.style.borderColor = "var(--gold)";
          b.addEventListener("click", () => rate(card, grade));
          return b;
        }));
        stage.append(el("p", {className: "muted", textContent: "Como foi?"}), row);
      };
      tokens.forEach((t, i) => {
        if (hidden.has(i) && level < 1) { const b = el("span", {className: "blank", textContent: t}); blanks.push({node: b, word: norm(t)}); line.append(b); }
        else if (level === 1) { line.append(t); }
        else line.append(t);
      });
      if (level === 1) {
        stage.replaceChildren(header, el("p", {className: "memo-hidden", textContent: "Recite o versículo de memória, em voz alta ou em silêncio."}));
        const reveal = el("button", {type: "button", className: "button", textContent: "Mostrar o versículo"});
        reveal.addEventListener("click", () => { stage.replaceChildren(header, line); finishRow(); });
        stage.append(reveal);
        return;
      }
      blanks[0]?.node.classList.add("is-active");
      const bank = el("div", {className: "word-bank", role: "group", ariaLabel: "Palavras para completar"});
      const order = blanks.map(b => b.node.textContent).sort(() => rng() - .5);
      order.forEach(word => {
        const button = el("button", {type: "button", textContent: word});
        button.addEventListener("click", () => {
          const current = blanks[filled];
          if (!current) return;
          if (norm(word) === current.word) {
            current.node.classList.remove("is-active"); current.node.classList.add("is-filled");
            button.disabled = true; filled += 1;
            blanks[filled]?.node.classList.add("is-active");
            if (filled === blanks.length) { bank.remove(); finishRow(); }
          } else { mistakes += 1; button.classList.add("is-wrong"); setTimeout(() => button.classList.remove("is-wrong"), 320); }
        });
        bank.append(button);
      });
      stage.replaceChildren(header, line, el("p", {className: "muted", textContent: "Toque nas palavras, na ordem em que aparecem."}), bank);
    };
    next();
  }
})();

