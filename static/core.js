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
}
if (themeToggle) {
  themeToggle.hidden = false;
  paintTheme();
  themeToggle.addEventListener("click", () => {
    const next = themeOrder[(themeOrder.indexOf(root.dataset.theme) + 1) % themeOrder.length];
    root.dataset.theme = next;
    storeTheme();
    paintTheme();
    if (root.dataset.cookies !== "preferences" && !themeHint) {
      themeHint = true;
      showToast("Tema " + themeNames[next] + ". Para lembrar nas próximas visitas, aceite as preferências em Cookies.");
    }
  });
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
      studyLink.href = verse.study_url;
      document.dispatchEvent(new CustomEvent("verse:changed", {detail:{id:verse.verse_id, study_url:verse.study_url}}));
      const noteLink = document.querySelector("#annotate-link");
      if (noteLink) noteLink.href = verse.annotate_url;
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
if ("serviceWorker" in navigator && location.protocol.startsWith("http")) {
  window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
}

/* ── tutorial.js ── */
/* Um ensaio de leitura dentro de um diálogo nativo. As ações demonstrativas
   acontecem só na miniatura: não mudam o versículo, as marcações nem o chat
   que o leitor deixou aberto por trás. */
(() => {
  "use strict";
  const dialog = document.querySelector("#welcome-tour");
  if (!dialog || typeof dialog.showModal !== "function") return;

  const steps = [
    {tab:"Versículo", title:"Um versículo para começar", pose:"welcome", kind:"reading",
      copy:"Aproxime o chaveiro ou abra o site para ler uma passagem. Toque em “Novo versículo” quando quiser descobrir outra.",
      label:"João 1:5", excerpt:"A luz brilha nas trevas, e as trevas não a venceram.",
      action:"Novo versículo", afterLabel:"Gênesis 1:1", afterText:"No princípio, Deus criou os céus e a terra.", afterAction:"Sortear de novo",
      target:"#draw"},
    {tab:"Bíblia", title:"Abra o livro", pose:"reading", kind:"bible",
      copy:"A aba Bíblia abre a capa em Gênesis. Para ler o capítulo do seu sorteio, use “Navegar até o versículo”. Toque nas palavras para selecionar a passagem.",
      label:"Bíblia Sagrada", excerpt:"Abra a capa para chegar à primeira página.",
      action:"Abrir a capa", afterLabel:"Gênesis · Capítulo 1", afterText:"¹ No princípio, Deus criou os céus e a terra.", afterAction:"Fechar a capa",
      target:"#bible-link, .main-nav a[href^='/biblia'], .scripture-verses a[data-select-passage]"},
    {tab:"Marcar", title:"Guarde a passagem", pose:"teaching", kind:"bookmark",
      copy:"Use “Anotar” para escrever sobre o versículo e escolher uma cor. Se quiser só guardar o ponto da leitura, toque em “Marcar página”. Sua conta reúne tudo no índice da Bíblia.",
      label:"Gênesis 1:1", excerpt:"No princípio, Deus criou os céus e a terra.",
      action:"Marcar página", afterLabel:"Marca-página de exemplo", afterText:"Gênesis 1:1 ficou marcado. O índice reúne as passagens que você guardar.", afterAction:"Desfazer exemplo",
      target:"#annotate-link, .verse-annotate, [data-bookmark-shortcut]"},
    {tab:"Índice", title:"Volte ao ponto marcado", pose:"reading", kind:"index",
      copy:"Na Bíblia, abra “Índice” e escolha “Marca-páginas”. Selecione uma referência para voltar àquela página. No computador, o índice fica à esquerda.",
      label:"Índice da Bíblia", excerpt:"Encontre o ponto que você guardou.",
      action:"Abrir marca-páginas", afterLabel:"Marca-páginas › Gênesis", afterText:"Capítulo 1 › Gênesis 1:1", afterAction:"Voltar ao índice",
      target:"#index-notes-tab, [data-open-bible-index].index-open, [data-draw-bookmark] a"},
    {tab:"Estudo", title:"Leve sua pergunta ao guia", pose:"listening", kind:"study",
      copy:"“Estudar com a IA” prepara uma pergunta sobre o versículo. Entre na sua conta, ajuste a mensagem e envie quando quiser. Você tem cinco perguntas grátis por mês.",
      label:"Estudo guiado", excerpt:"Prepare uma pergunta sobre a passagem que acabou de ler.",
      action:"Estudar com a IA", afterLabel:"Rascunho de exemplo", afterText:"Quero estudar Gênesis 1:1. Qual é o contexto desta passagem?", afterAction:"Voltar à passagem",
      target:"#study-link, .verse-study, #question, .main-nav a[href='/estudo']"}
  ];
  const title = dialog.querySelector("#tour-title");
  const portrait = dialog.querySelector("[data-tour-portrait]");
  const example = dialog.querySelector("[data-tour-example]");
  const demo = dialog.querySelector("[data-try-example]");
  const locate = dialog.querySelector("[data-find-action]");
  const route = dialog.querySelector(".tour-route ol");
  const next = dialog.querySelector("[data-tour-next]");
  const back = dialog.querySelector("[data-tour-back]");
  const replayButtons = document.querySelectorAll("[data-replay-tutorial]");
  let index = 0, tried = false, opener = null, recorded = false;

  // Os cinco nomes do percurso estão sempre visíveis. Os botões são nativos
  // para que teclado e leitor de tela também possam ir direto a uma lição.
  const stops = steps.map((step, position) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = step.tab;
    button.setAttribute("aria-label", "Etapa " + (position + 1) + ", " + step.tab);
    button.addEventListener("click", () => present(position));
    item.append(button);
    route.append(item);
    return button;
  });

  function visibleTarget() {
    // Os menus para desktop e telefone coexistem no HTML. Só oferecemos
    // a ação quando o elemento correspondente está disponível nessa tela.
    return [...document.querySelectorAll(steps[index].target)].find(node => {
      const rect = node.getBoundingClientRect();
      if (node.disabled || node.closest("[hidden], [inert], [aria-hidden='true']") ||
          !rect.width || !rect.height || rect.right <= 0 || rect.left >= document.documentElement.clientWidth) return false;
      return getComputedStyle(node).visibility === "visible";
    });
  }

  function showExample() {
    const step = steps[index];
    example.dataset.kind = step.kind;
    example.toggleAttribute("data-tried", tried);
    example.querySelector("[data-example-label]").textContent = tried ? step.afterLabel : step.label;
    example.querySelector("[data-example-content]").textContent = tried ? step.afterText : step.excerpt;
    demo.textContent = tried ? step.afterAction : step.action;
    demo.setAttribute("aria-pressed", String(tried));
    // A luz da última lição é o mesmo efeito que aponta para o estudo real.
    demo.classList.toggle("ai-attention", step.kind === "study" && !tried);
  }

  function present(position) {
    index = position;
    tried = false;
    const step = steps[index];
    dialog.querySelector("[data-tour-phase]").textContent = "Etapa " + (index + 1) + " de " + steps.length + " · " + step.tab;
    title.textContent = step.title;
    dialog.querySelector("#tour-copy").textContent = step.copy;
    const image = dialog.dataset[step.pose];
    if (portrait.getAttribute("src") !== image) {
      portrait.src = image;
      portrait.classList.remove("tour-pose-enter");
      requestAnimationFrame(() => portrait.classList.add("tour-pose-enter"));
    }
    stops.forEach((stop, n) => {
      if (n === position) stop.setAttribute("aria-current", "step");
      else stop.removeAttribute("aria-current");
      stop.toggleAttribute("data-past", n < position);
    });
    back.disabled = position === 0;
    next.firstChild.textContent = position === steps.length - 1 ? "Concluir " : "Continuar ";
    locate.hidden = !visibleTarget();
    showExample();
    title.focus({preventScroll:true});
    dialog.scrollTop = 0;
  }

  function remember() {
    if (recorded) return;
    recorded = true;
    // O servidor lembra apenas que este guia foi apresentado. keepalive
    // deixa o pedido terminar mesmo quando o leitor segue imediatamente.
    fetch(dialog.dataset.seenUrl, {
      method:"POST", headers:{"X-CSRF-Token":dialog.dataset.token, Accept:"application/json"}, keepalive:true
    }).then(response => { if (!response.ok) recorded = false; }).catch(() => { recorded = false; });
  }

  function openTour(button) {
    if (dialog.open) return;
    opener = button;
    document.documentElement.classList.add("tour-active");
    dialog.showModal();
    present(0);
    button.title = "Rever tutorial";
    button.setAttribute("aria-label", "Rever tutorial");
    remember();
  }

  function finish(target = null) {
    dialog.close();
    document.documentElement.classList.remove("tour-active");
    // Uma repetição manual devolve o foco ao botão que chamou o guia.
    // “Mostrar na página” só destaca o controle: a pessoa escolhe ativá-lo.
    const fallback = document.querySelector("main h1") || document.querySelector(".brand");
    const focus = target || opener || fallback;
    if (!focus) return;
    if (!focus.matches("a,button,input,textarea,[tabindex]")) focus.tabIndex = -1;
    focus.focus({preventScroll:true});
    if (target) {
      focus.scrollIntoView({block:"center", behavior:"instant"});
      focus.classList.add("tour-target");
      setTimeout(() => focus.classList.remove("tour-target"), 2600);
    }
  }

  const forward = () => index + 1 < steps.length ? present(index + 1) : finish();
  back.addEventListener("click", () => present(Math.max(0, index - 1)));
  next.addEventListener("click", forward);
  dialog.querySelector("[data-skip-stage]").addEventListener("click", forward);
  dialog.querySelector("[data-end-tour]").addEventListener("click", () => finish());
  demo.addEventListener("click", () => { tried = !tried; showExample(); });
  locate.addEventListener("click", () => finish(visibleTarget()));
  dialog.addEventListener("cancel", event => { event.preventDefault(); finish(); });
  for (const button of replayButtons) {
    button.hidden = false;
    button.addEventListener("click", () => openTour(button));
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
  const deviceVoice = (button, text) => {
    if (!("speechSynthesis" in window)) { toast("A leitura em voz alta não está disponível agora."); return; }
    const speech = new SpeechSynthesisUtterance(text);
    speech.lang = "pt-BR"; speech.rate = .92;
    const voice = speechSynthesis.getVoices().find(v => v.lang === "pt-BR");
    if (voice) speech.voice = voice;
    speech.onend = speech.onerror = stopSpeaking;
    button.setAttribute("aria-pressed", "true");
    playing = {button};
    speechSynthesis.speak(speech);
    toast("Usando a voz do aparelho. A voz natural está indisponível agora.");
  };
  speakButtons.forEach(button => {
    button.hidden = false;
    button.addEventListener("click", async () => {
      if (button.getAttribute("aria-pressed") === "true") { stopSpeaking(); return; }
      stopSpeaking();
      button.setAttribute("aria-pressed", "true");
      playing = {button};
      const text = [...document.querySelectorAll(button.dataset.speak)].map(n => n.textContent.trim()).join(". ");
      try {
        if (!button.dataset.speakToken) throw new Error("sem texto assinado");
        // O áudio começa a tocar assim que chegam os primeiros bytes (GET em fluxo): sem esperar o arquivo inteiro.
        const audio = new Audio("/api/voz/fluxo?t=" + encodeURIComponent(button.dataset.speakToken));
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
          playing.audio.onended = stopSpeaking;
          await playing.audio.play();
        }
        audio.onerror = () => { if (playing && playing.button === button && audio.currentTime === 0) { stopSpeaking(); deviceVoice(button, text); } };
      } catch {
        if (playing && playing.button === button) { playing = null; deviceVoice(button, text); }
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
  const share = async text => {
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
      location.reload();
    } catch { button.disabled = false; toast("Não foi possível registrar agora."); }
  });

  // Adicionar ao baralho sem sair da página
  document.querySelectorAll("form[data-memo-add]").forEach(form => form.addEventListener("submit", async event => {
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
      if (data.added) toast("Versículo guardado para memorizar: +5 pontos.");
    } catch { button.disabled = false; form.submit(); }
  }));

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
        shareButton.addEventListener("click", () => share(data.share));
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
          el("a", {className: "button", href: "/hoje", textContent: "Voltar para Hoje"})));
        return;
      }
      practice(cards[position]);
    };
    const rate = async (card, grade) => {
      if (!guest) {
        try { const r = await post(memo.dataset.rateUrl, {verse_id: card.id, grade}); gained += r.xp; }
        catch { toast("Não foi possível salvar esta revisão."); }
      }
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

