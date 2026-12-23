/* Assistente da campanha: tudo funciona sem este arquivo (cada etapa é um formulário comum que grava no servidor).
   Aqui só melhora: contadores, soma ao vivo do plano, enquadrar a capa com o dedo, mostrar e esconder o que depende de
   uma escolha, enviar a foto assim que escolhida, guardar no aparelho o que foi digitado sem conexão e não perder o que
   foi digitado ao trocar de etapa pela lista. */
(() => {
  const root = document.querySelector("[data-fw]");
  const form = document.querySelector("[data-fw-form]");
  if (!root || !form) return;
  const key = `fw:${root.dataset.cid}:${root.dataset.step}`;
  const rev = root.dataset.rev;

  // ───── contadores
  const letters = s => s.replace(/\s/g, "").length;
  document.querySelectorAll("[data-count]").forEach(input => {
    const out = document.getElementById(input.dataset.count);
    if (!out) return;
    const min = input.dataset.countLetters;
    const show = () => {
      if (min) {
        const n = letters(input.value);
        out.textContent = `${n} ${n === 1 ? "letra" : "letras"} · mínimo ${min}`;
        out.classList.toggle("over", n < Number(min) && n > 0);
      } else {
        const max = Number(out.dataset.max);
        out.textContent = `${input.value.length} de ${max}`;
        out.classList.toggle("over", input.value.length >= max);
      }
    };
    input.addEventListener("input", show);
  });
  // título e resumo ao vivo nas prévias
  document.querySelectorAll("[data-live-src]").forEach(input => input.addEventListener("input", () => {
    document.querySelectorAll(`[data-live="${input.dataset.liveSrc}"]`).forEach(el => {
      el.textContent = input.value || (input.dataset.liveSrc === "title" ? "Título da campanha" : "");
    });
  }));

  // ───── mostrar e esconder o que depende de uma escolha (sem script fica tudo à mostra)
  document.querySelectorAll("[data-fw-start-hidden]").forEach(el => { el.hidden = true; });
  document.querySelectorAll("[data-fw-js-only]").forEach(el => { el.hidden = false; });
  const coords = document.querySelector("[data-fw-coords]");
  if (coords && window.maplibregl !== undefined) coords.hidden = true;
  if (window.__evMap) setTimeout(() => window.__evMap.resize(), 50);
  const toggles = {};
  document.querySelectorAll("[data-fw-toggle]").forEach(input => (toggles[input.dataset.fwToggle] ||= []).push(input));
  const syncToggle = id => {
    const target = document.getElementById(id);
    if (!target) return;
    const on = toggles[id].some(i => i.checked && !("fwOff" in i.dataset));
    target.hidden = !on;
    if (on && id === "place-other" && window.__evMap) setTimeout(() => window.__evMap.resize(), 40);
  };
  Object.keys(toggles).forEach(id => toggles[id].forEach(i => i.addEventListener("change", () => syncToggle(id))));
  document.querySelectorAll("[data-fw-select]").forEach(sel => {
    const target = document.getElementById(sel.dataset.fwSelect);
    const sync = () => { if (target) target.hidden = sel.value !== "data"; };
    sel.addEventListener("change", sync);
  });

  // ───── soma ao vivo do plano
  const parse = text => {
    let t = (text || "").replace(/[R$\s]/g, "");
    if (!t) return null;
    if (/^\d{1,3}(\.\d{3})+(,\d{1,2})?$/.test(t)) t = t.replace(/\./g, "");
    else if (t.includes(",") && t.includes(".")) return NaN;
    t = t.replace(",", ".");
    const m = /^(\d{1,9})(?:\.(\d{1,2}))?$/.exec(t);
    return m ? Number(m[1]) * 100 + Number((m[2] || "0").padEnd(2, "0")) : NaN;
  };
  const brl = (c, short) => {
    const neg = c < 0; c = Math.abs(c);
    const whole = Math.floor(c / 100).toLocaleString("pt-BR"), rest = c % 100;
    return `${neg ? "-" : ""}R$ ${whole}${short && !rest ? "" : "," + String(rest).padStart(2, "0")}`;
  };
  const sum = document.querySelector("[data-fw-sum]");
  if (sum) {
    const out = name => sum.querySelector(`[data-fw-out="${name}"]`);
    const bar = document.querySelector("[data-fw-prevbar]");
    const fixes = document.querySelector("[data-fw-fixes]");
    const recalc = () => {
      let total = 0;
      const flex = [];
      document.querySelectorAll('[data-fw-money="item"]').forEach(i => { const v = parse(i.value); if (v > 0) { total += v; flex.push(v); } });
      const reserve = parse((document.querySelector('[data-fw-money="reserve"]') || {}).value) || 0;
      const goal = parse((document.querySelector('[data-fw-money="goal"]') || {}).value);
      out("sum").textContent = brl(total);
      out("reserve").textContent = brl(reserve > 0 ? reserve : 0);
      out("goal").textContent = goal > 0 ? brl(goal) : "—";
      const row = sum.querySelector("[data-fw-diffrow]");
      if (goal > 0 && total > 0) {
        const diff = goal - total - (reserve > 0 ? reserve : 0);
        row.hidden = false;
        row.className = diff ? "diff" : "even";
        out("difflabel").textContent = diff > 0 ? "Falta no plano" : diff < 0 ? "Passa da meta" : "O plano bate com a meta";
        out("diff").textContent = diff ? brl(Math.abs(diff)) : "";
        if (fixes) fixes.hidden = !diff;
        if (bar) {
          bar.replaceChildren(...flex.concat(reserve > 0 ? [reserve] : []).map(v => { const i = document.createElement("i"); i.style.flex = v; return i; }));
          if (diff > 0) { const gap = document.createElement("i"); gap.className = "gap"; gap.style.flex = diff; bar.append(gap); }
        }
      } else row.hidden = true;
    };
    document.querySelectorAll("[data-fw-money]").forEach(i => i.addEventListener("input", recalc));
  }

  // ───── enquadrar a capa: arrastar o ponto, os recortes acompanham (mesma conta do servidor)
  const box = (w, h, ratio, fx, fy) => {
    let cw, ch;
    if (w / h > ratio) { ch = h; cw = Math.max(1, Math.round(h * ratio)); } else { cw = w; ch = Math.max(1, Math.round(w / ratio)); }
    const x = Math.min(Math.max(Math.round(fx * w - cw / 2), 0), w - cw), y = Math.min(Math.max(Math.round(fy * h - ch / 2), 0), h - ch);
    return `${w > cw ? Math.round(100 * x / (w - cw)) : 50}% ${h > ch ? Math.round(100 * y / (h - ch)) : 50}%`;
  };
  document.querySelectorAll("[data-fw-focus]").forEach(cover => {
    const pid = cover.dataset.fwFocus, w = Number(cover.dataset.w), h = Number(cover.dataset.h);
    const fx = form.querySelector(`[name="fx_${pid}"]`), fy = form.querySelector(`[name="fy_${pid}"]`), dot = cover.querySelector("[data-fw-dot]");
    const paint = () => {
      const x = Number(fx.value) / 100, y = Number(fy.value) / 100;
      dot.style.left = `${x * 100}%`; dot.style.top = `${y * 100}%`;
      document.querySelectorAll(`img[data-pid="${pid}"][data-crop]`).forEach(img => {
        img.style.objectPosition = box(w, h, img.dataset.crop === "43" ? 4 / 3 : 16 / 9, x, y);
      });
    };
    let dragging = false;
    const move = ev => {
      const r = cover.getBoundingClientRect();
      fx.value = Math.round(Math.min(Math.max((ev.clientX - r.left) / r.width, 0), 1) * 100);
      fy.value = Math.round(Math.min(Math.max((ev.clientY - r.top) / r.height, 0), 1) * 100);
      paint(); dirty = true;
    };
    cover.addEventListener("pointerdown", ev => { dragging = true; cover.classList.add("dragging"); try { cover.setPointerCapture(ev.pointerId); } catch (e) {} move(ev); });
    cover.addEventListener("pointermove", ev => { if (dragging) move(ev); });
    ["pointerup", "pointercancel"].forEach(t => cover.addEventListener(t, () => { dragging = false; cover.classList.remove("dragging"); }));
    [fx, fy].forEach(i => i.addEventListener("input", paint));
  });

  // ───── foto escolhida: envia na hora (o botão "Enviar as fotos escolhidas" é para quem está sem script)
  document.querySelectorAll("[data-fw-nojs]").forEach(el => { el.hidden = true; });
  const sending = document.querySelector("[data-fw-sending]");
  document.querySelectorAll('input[type=file][name="capa"], input[type=file][name="galeria"]').forEach(input => input.addEventListener("change", () => {
    if (!input.files.length) return;
    const newAlt = input.name === "capa" ? document.querySelector("[data-fw-newalt]") : null;
    if (newAlt && !newAlt.value.trim()) {      // campanha no ar: a capa nova só vai com a descrição
      if (sending) { sending.hidden = false; sending.textContent = "Descreva a foto nova e toque em “Gravar a mudança”."; }
      newAlt.focus();
      return;
    }
    const many = input.files.length > 1;
    if (sending) { sending.hidden = false; sending.textContent = many ? `Enviando ${input.files.length} fotos…` : "Enviando a foto…"; }
    submit("enviar_fotos");
  }));

  // ───── não perder nada: rascunho local por etapa e revisão, aviso sem conexão
  let dirty = false;
  const fields = () => [...form.elements].filter(el => el.name && !["csrf_token", "rev", "acao"].includes(el.name) && el.type !== "file" && el.type !== "submit");
  const snapshot = () => {
    const data = {};
    fields().forEach(el => { data[el.name + (el.type === "radio" ? "=" + el.value : "")] = el.type === "checkbox" || el.type === "radio" ? el.checked : el.value; });
    return data;
  };
  const initial = JSON.stringify(snapshot());
  const store = () => { try { localStorage.setItem(key, JSON.stringify({rev, at: Date.now(), data: snapshot()})); } catch (e) {} };
  const clear = () => { try { localStorage.removeItem(key); } catch (e) {} };
  form.addEventListener("input", () => { dirty = true; store(); });
  form.addEventListener("change", () => { dirty = true; store(); });
  try {
    const saved = JSON.parse(localStorage.getItem(key) || "null");
    if (saved && saved.rev === rev && JSON.stringify(saved.data) !== initial && Date.now() - saved.at < 7 * 864e5) {
      fields().forEach(el => {
        const k = el.name + (el.type === "radio" ? "=" + el.value : "");
        if (!(k in saved.data)) return;
        if (el.type === "checkbox" || el.type === "radio") el.checked = !!saved.data[k]; else el.value = saved.data[k];
        el.dispatchEvent(new Event("input", {bubbles: true}));
      });
      Object.keys(toggles).forEach(syncToggle);
      dirty = true;
      const note = document.querySelector("[data-fw-restored]");
      if (note) {
        note.hidden = false;
        note.querySelector("[data-fw-discard]").addEventListener("click", () => { clear(); location.reload(); });
      }
    } else if (saved && saved.rev !== rev) clear();
  } catch (e) {}
  const offline = document.querySelector("[data-fw-offline]");
  const net = () => { if (offline) offline.hidden = navigator.onLine; };
  window.addEventListener("online", net); window.addEventListener("offline", net); net();
  form.addEventListener("submit", ev => {
    if (!navigator.onLine) { ev.preventDefault(); store(); net(); offline && offline.scrollIntoView({block: "center"}); return; }
    clear();
  });
  const submit = action => {
    const b = document.createElement("button");
    b.name = "acao"; b.value = action; b.hidden = true;
    form.append(b); form.requestSubmit ? form.requestSubmit(b) : b.click();
  };
  // Trocar de etapa pela lista com algo digitado: grava antes de ir (sem script, os links só abrem a etapa)
  document.querySelectorAll("[data-fw-go]").forEach(a => a.addEventListener("click", ev => {
    if (!dirty || a.getAttribute("aria-current")) return;
    ev.preventDefault();
    submit(`ir:${a.dataset.fwGo}`);
  }));
  // Botão travado (aria-disabled) não envia
  form.addEventListener("click", ev => {
    const b = ev.target.closest('button[aria-disabled="true"]');
    if (b) { ev.preventDefault(); const h = document.getElementById(b.getAttribute("aria-describedby")); h && h.focus && h.scrollIntoView({block: "center"}); }
  });
})();
