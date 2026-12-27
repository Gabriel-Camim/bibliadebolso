"""Telas de administração: métricas, perfil dos usuários e painel da IA."""
import csv
import io
import os
import re
import time

from flask import Blueprint, Response, current_app, flash, g, jsonify, redirect, render_template, request, url_for

import metrics
import plans
import search_console
import telemetry
import voice as voice_lib
from accounts import admin_required
from core import get_db

bp = Blueprint("admin_panels", __name__)
PERIODS = (7, 30, 90)


def _period():
    n = request.args.get("dias", 30, type=int)
    return n if n in PERIODS else 30


@bp.get("/ademir/metricas")
@admin_required
def overview():
    db, n = get_db(), _period()
    telemetry.flush(db)
    everyone = request.args.get("ver") == "tudo"      # o padrão conta só gente; "tudo" inclui robôs e o próprio dono
    crowd = metrics.crowd(db, n)
    who = None if everyone else crowd
    google_who = None if everyone else metrics.crowd(db, first=metrics.days_back(15)[0])      # duas semanas completas
    return render_template(
        "admin_metrics.html", n=n, periods=PERIODS, everyone=everyone, crowd=crowd, audience=metrics.audience(db, n, who), subs=metrics.subscriptions(db),
        ai=metrics.ai_summary(db, n), funnel=metrics.funnel(db, n, who), cards=metrics.card_funnel(db, n, who), shop=metrics.shop_summary(db, n),
        aff=metrics.affiliate_summary(db), top_users=metrics.top_ai_users(db, n),
        sources=metrics.breakdown(db, "source", n, who=who), mediums=metrics.breakdown(db, "medium", n, who=who),
        devices=metrics.breakdown(db, "device", n, who=who), browsers=metrics.breakdown(db, "browser", n, who=who),
        systems=metrics.breakdown(db, "os", n, who=who), langs=metrics.breakdown(db, "lang", n, who=who),
        campaigns=metrics.breakdown(db, "campaign", n, who=who), google=metrics.search_arrivals(db, metrics.today(), who=google_who),
        gsc=search_console.summary())


@bp.post("/ademir/metricas/search-console/<step>")
@admin_required
def search_console_owner(step):
    """Torna a conta de serviço proprietária do domínio pelo DNS (quando o Search Console não acha o e-mail dela)."""
    back = redirect(url_for("admin_panels.overview") + "#posicao-google")
    if step not in ("codigo", "verificar"):
        return back
    try:
        if step == "codigo":
            flash(f"Registro TXT da conta de serviço para {search_console.domain()} (nome @): {search_console.owner_txt()}")
        else:
            flash(f"Pronto: {search_console.verify_owner()} agora é proprietária de {search_console.domain()} no Search Console.")
    except search_console.Failure as error:
        flash(f"O Google recusou: {error}")
    return back


def _profile_rows(db, search, limit, offset):
    rows = metrics.user_profiles(db, search, limit, offset)
    rate = telemetry.conf("usd_brl")
    for r in rows:
        r["uf"] = telemetry.uf_from_phone(r["phone_e164"])
        r["region"] = telemetry.REGION.get(r["uf"], "")
        r["ai_cost_brl"] = r["ai_cost"] * rate
        r["ltv_cents"] = r["subscription_cents"] + r["shop_cents"]
        r["margin_cents"] = r["ltv_cents"] - int(r["ai_cost_brl"] * 100)
    return rows


@bp.get("/ademir/usuarios")
@admin_required
def users():
    db = get_db()
    search = request.args.get("q", "").strip()[:100]
    page = max(1, request.args.get("page", 1, type=int))
    rows = _profile_rows(db, search, 51, (page - 1) * 50)
    return render_template("admin_users.html", rows=rows[:50], more=len(rows) > 50, page=page, search=search,
                           segments=_segments(db))


def _segments(db):
    """ICP em números: de onde vêm e onde estão as pessoas que mais valem a pena."""
    rows = _profile_rows(db, "", 5000, 0)
    out = {}
    for key in ("source", "device", "uf", "region"):
        bucket = {}
        for r in rows:
            label = r[key] or "—"
            b = bucket.setdefault(label, dict(label=label, users=0, paid=0, ltv=0, cost=0.0))
            b["users"] += 1
            b["paid"] += 1 if r["paid"] else 0
            b["ltv"] += r["ltv_cents"]
            b["cost"] += r["ai_cost_brl"]
        out[key] = sorted(bucket.values(), key=lambda b: (-b["ltv"], -b["users"]))[:10]
        for b in out[key]:
            b["conv"] = metrics.safe_div(b["paid"], b["users"])
    return out


@bp.get("/ademir/usuarios.csv")
@admin_required
def users_csv():
    rows = _profile_rows(get_db(), request.args.get("q", "").strip()[:100], 20000, 0)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "nome", "email", "celular", "cadastro", "UF", "regiao", "origem", "meio", "campanha", "afiliado", "dispositivo",
                     "idioma", "pagante", "perguntas_ia", "custo_ia_brl", "receita_assinatura_brl", "receita_loja_brl", "pedidos_loja", "visitas"])
    for r in rows:
        def cell(value):    # evita que uma planilha execute fórmulas colocadas em nome ou e-mail
            text = str(value)
            return "'" + text if text[:1] in "=+-@\t\r" else text
        writer.writerow([r["id"], cell(r["name"]), cell(r["email"]), r["phone_e164"] or "", r["created_at"][:10], r["uf"], r["region"],
                         cell(r["source"]), cell(r["medium"]), cell(r["campaign"]), cell(r["affiliate"]), r["device"], r["lang"],
                         "sim" if r["paid"] else "não", r["prompts"], f"{r['ai_cost_brl']:.2f}", f"{r['subscription_cents'] / 100:.2f}",
                         f"{r['shop_cents'] / 100:.2f}", r["shop_orders"], r["views"]])
    return Response("﻿" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=usuarios-bibliadebolso.csv"})


# ───────────────────────── Painel da IA ─────────────────────────
import os
import re
import sqlite3
import time
from contextlib import closing

from flask import current_app, flash, redirect, url_for

# Modelos de texto que o painel deixa escolher. Janela de contexto e saída máxima vêm da documentação pública da
# OpenAI (conferida em 16/12/2026) e podem mudar; por isso aparecem como referência, não como limite aplicado pelo site.
# gpt-4.1-mini, gpt-4.1 e gpt-4o-mini saíram da lista: a OpenAI desliga os três em 14/01/2027.
MODELS = {
    "gpt-6-luna": dict(context=1_050_000, output=128_000, note="Padrão do site; substituto indicado pela OpenAI para o gpt-4.1-mini."),
}
INTS = dict(max_output_tokens=(100, 4000), max_output_tokens_voice=(100, 2000), free_prompts=(0, 500),
            context_pairs=(0, 40), context_chars=(2000, 200000))


def _db_footprint(db):
    """Tamanho do banco e das tabelas principais. Cada consulta é opcional: o Turso não expõe todos os recursos do SQLite."""
    out = dict(bytes=None, tables=[])
    try:
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        size = db.execute("PRAGMA page_size").fetchone()[0]
        out["bytes"] = pages * size
    except Exception:
        pass
    for table in ("users", "study_chats", "study_turns", "study_cache", "ai_usage", "site_events", "shop_orders", "journey_events",
                  "billing_orders", "billing_invoices", "memo_cards", "affiliates", "coupons"):
        try:
            out["tables"].append((table, db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]))
        except Exception:
            continue
    return out


def _corpus_dimensions():
    """A busca da Bíblia usa um espaço vetorial esparso (TF-IDF): cada palavra do vocabulário é uma dimensão."""
    try:
        import corpus
        with closing(corpus._connect()) as c:
            return dict(terms=c.execute("SELECT count(*) FROM terms").fetchone()[0],
                        postings=c.execute("SELECT count(*) FROM postings").fetchone()[0],
                        verses=c.execute("SELECT count(*) FROM verses").fetchone()[0])
    except Exception:
        return dict(terms=0, postings=0, verses=0)


def _context_data_exists():
    try:
        import ai_context
        return ai_context.context_total()
    except Exception:
        return None


@bp.get("/ademir/ia")
@admin_required
def ai_panel():
    import billing
    import study
    db = get_db()
    now = int(time.time())
    month = study._quota_month(now)
    n = _period()
    cfg = telemetry.settings(db, fresh=True)
    first = metrics.days_back(n)[0]
    chat = db.execute("""SELECT count(*) calls, avg(input_tokens) avg_in, avg(output_tokens) avg_out, max(input_tokens) max_in,
                         sum(input_tokens) tin, sum(cached_tokens) tcached, sum(output_tokens) tout, avg(history_pairs) pairs,
                         avg(passages) passages, avg(latency_ms) latency, avg(CASE WHEN first_token_ms>0 THEN first_token_ms END) ttft,
                         sum(CASE WHEN status!='ok' THEN 1 ELSE 0 END) errors, sum(voice) voice_calls
                         FROM ai_usage WHERE kind='chat' AND day>=?""", (first,)).fetchone()
    chat = dict(chat)
    window = MODELS.get(cfg["model"], dict(context=0, output=0, note=""))
    avg_in = chat["avg_in"] or 0
    # Quantos usuários ainda têm perguntas grátis neste mês, e quantas.
    free_rows = db.execute("""SELECT u.id, u.name, u.email, count(p.reservation) used FROM users u
                              LEFT JOIN study_free_prompts p ON p.user_id=u.id AND p.month=? AND p.chat_id IS NULL
                              WHERE u.disabled=0 GROUP BY u.id ORDER BY used DESC, u.id DESC LIMIT 40""", (month,)).fetchall()
    free_limit = int(cfg["free_prompts"])
    people = []
    for r in free_rows:
        paid = billing.has_study_license(db, r["id"])
        people.append(dict(name=r["name"], email=r["email"], used=r["used"], left=None if paid else max(0, free_limit - r["used"]), paid=paid))
    attribution = metrics._rows(db, """SELECT kind, voice, is_paid, count(*) calls, sum(input_tokens) tin, sum(cached_tokens) tcached,
                                       sum(output_tokens) tout, sum(cost_usd) cost FROM ai_usage WHERE day>=? GROUP BY kind, voice, is_paid
                                       ORDER BY cost DESC""", (first,))
    by_model = metrics._rows(db, """SELECT model, count(*) calls, sum(input_tokens+output_tokens) tokens, sum(cost_usd) cost
                                    FROM ai_usage WHERE day>=? AND model!='' GROUP BY model ORDER BY cost DESC""", (first,))
    tts = db.execute("SELECT count(*), sum(cache_hit), sum(chars) FROM ai_usage WHERE kind='tts' AND day>=?", (first,)).fetchone()
    tts_dir = os.path.join(current_app.config.get("APP_DATA_DIR") or os.getenv("APP_DATA_DIR") or "instance", "tts")
    tts_bytes = tts_files = 0
    if os.path.isdir(tts_dir):
        for name in os.listdir(tts_dir):
            try:
                tts_bytes += os.path.getsize(os.path.join(tts_dir, name))
                tts_files += 1
            except OSError:
                pass
    cache_rows = db.execute("SELECT count(*), coalesce(sum(length(value)),0) FROM study_cache WHERE expires>?", (now,)).fetchone()
    return render_template(
        "admin_ai.html", cfg=cfg, models=MODELS, reasoning_models=telemetry.REASONING_MODELS, price_notes=telemetry.PRICE_NOTES, prices_checked=telemetry.PRICES_CHECKED, window=window, chat=chat, n=n, periods=PERIODS, ai=metrics.ai_summary(db, n),
        subs=metrics.subscriptions(db), people=people, free_limit=free_limit, month=month, attribution=attribution, by_model=by_model,
        footprint=_db_footprint(db), dims=_corpus_dimensions(), tts=dict(calls=tts[0] or 0, hits=tts[1] or 0, chars=tts[2] or 0, bytes=tts_bytes, files=tts_files),
        convo_cache=dict(rows=cache_rows[0], bytes=cache_rows[1]), prompt_fill=(avg_in / window["context"]) if window["context"] else 0,
        context_notes=_context_data_exists(), top_users=metrics.top_ai_users(db, n), prompt_cache=metrics.safe_div(chat["tcached"] or 0, chat["tin"] or 0),
        study_cfg=db.execute("SELECT system_message, temperature FROM study_config WHERE id=1").fetchone(),
        live=dict(models=realtime_models(), voices=realtime_voices(), voice_notes=realtime_voice_notes(), plans=plans.catalog(db),
                  usage=metrics._rows(db, """SELECT count(*) sessions, sum(CASE WHEN status='open' THEN 0 ELSE seconds END) seconds, sum(cost_usd) cost,
                                             count(DISTINCT user_id) people FROM ai_usage WHERE kind='realtime' AND day>=?""", (first,))),
        vz=dict(has_eleven=voice_lib.has_key("elevenlabs"), eleven_models=voice_lib.ELEVEN_MODELS,
                eleven_voices=voice_lib.eleven_voices(), voices_error=voice_lib.last_error['voices'], default_voice=voice_lib.DEFAULT_ELEVEN_VOICE,
                usage=metrics._rows(db, """SELECT model, status, count(*) calls, sum(cache_hit) hits, sum(chars) chars, sum(cost_usd) cost
                                           FROM ai_usage WHERE kind='tts' AND day>=? GROUP BY model, status ORDER BY calls DESC""", (first,)),
                sample=_voice_sample(db)))


def realtime_models():
    import realtime
    return realtime.REALTIME_MODELS


def realtime_voices():
    import realtime
    return realtime.REALTIME_VOICES


def realtime_voice_notes():
    import realtime
    return realtime.VOICE_NOTES


def _voice_sample(db):
    return ("O Senhor é o meu pastor; nada me faltará. Em verdes pastos me faz repousar; "
            "guia-me mansamente a águas tranquilas. Salmos 23:1-2.")


def _save_voice(db, form):
    import re
    eleven_model = form.get("eleven_model", "")
    if eleven_model not in voice_lib.ELEVEN_MODELS:
        raise ValueError("Modelo da ElevenLabs inválido.")
    voice_id = (form.get("eleven_voice_id") or "").strip()
    if voice_id and not re.fullmatch(r"[A-Za-z0-9]{10,40}", voice_id):
        raise ValueError("O código da voz da ElevenLabs tem só letras e números (de 10 a 40 caracteres).")
    numbers = {}
    for key, low, high in (("eleven_stability", 0, 1), ("eleven_style", 0, 1), ("eleven_speed", 0.7, 1.2)):
        number = float((form.get(key) or "").replace(",", "."))
        if not low <= number <= high:
            raise ValueError(f"{key.replace('eleven_', '')}: use um valor entre {low} e {high}.")
        numbers[key] = number
    for key, value in (("eleven_model", eleven_model), ("eleven_voice_id", voice_id), *numbers.items()):
        telemetry.save_setting(db, key, value)


@bp.post("/ademir/ia/voz-teste")
@admin_required
def voice_test():
    """Gera um áudio de teste na ElevenLabs, usando a voz já salva. Para ouvir antes de decidir."""
    provider = request.form.get("provider", "elevenlabs")
    text = (request.form.get("text") or "").strip()[:900]
    if provider != "elevenlabs" or not text:
        return jsonify(message="Escreva um texto para testar."), 400
    if not voice_lib.has_key(provider):
        return jsonify(message="Falta a chave deste provedor no .env."), 503
    started = time.monotonic()
    try:
        audio, cached, model = voice_lib.synthesize(text, provider=provider, strict=True)
    except RuntimeError:
        detail = voice_lib.last_error["eleven"]
        return jsonify(message="O provedor recusou o pedido. Confira a chave, o crédito e o código da voz."
                               + (f" Resposta da ElevenLabs: {detail}" if detail else "")), 502
    telemetry.record_ai(get_db(), "tts", user_id=g.user["id"], model=model, chars=len(voice_lib.speakable(text)),
                        seconds=len(text) / max(1, telemetry.conf("chars_per_minute_speech")) * 60, cache_hit=cached,
                        latency_ms=int((time.monotonic() - started) * 1000))
    return Response(audio, mimetype="audio/mpeg", headers={"X-Voice-Model": model, "Cache-Control": "no-store"})


@bp.post("/ademir/ia")
@admin_required
def ai_save():
    db = get_db()
    form = request.form
    section = form.get("section")
    try:
        if section == "config":
            model = form.get("model", "")
            if model not in MODELS:
                raise ValueError("Modelo inválido.")
            telemetry.save_setting(db, "model", model)
            for key, (low, high) in INTS.items():
                value = int(form.get(key, ""))
                if not low <= value <= high:
                    raise ValueError(f"{key}: use um valor entre {low} e {high}.")
                telemetry.save_setting(db, key, value)
            telemetry.save_setting(db, "tts_enabled", int(form.get("tts_enabled") == "1"))
            telemetry.save_setting(db, "stt_enabled", int(form.get("stt_enabled") == "1"))
        elif section == "voice":
            _save_voice(db, form)
        elif section == "realtime":
            import realtime
            if form.get("realtime_model") not in realtime.REALTIME_MODELS or form.get("realtime_voice") not in realtime.REALTIME_VOICES:
                raise ValueError("Modelo ou voz do chat de voz inválidos.")
            limits = dict(realtime_minutes_paid=(0, 1000), realtime_minutes_free=(0, 1000), realtime_max_session_min=(1, 60))
            numbers = {}
            for key, (low, high) in limits.items():
                value = int(form.get(key, ""))
                if not low <= value <= high:
                    raise ValueError(f"{key}: use um valor entre {low} e {high}.")
                numbers[key] = value
            if form.get("live_provider", "openai") not in ("openai", "elevenlabs"):
                raise ValueError("Provedor da conversa ao vivo inválido.")
            agent = (form.get("eleven_agent_id") or "").strip()
            live_voice = (form.get("eleven_live_voice_id") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_\-]{0,80}", agent) or not re.fullmatch(r"[A-Za-z0-9]{0,40}", live_voice):
                raise ValueError("Código do agente ou da voz com caracteres inválidos.")
            if form.get("live_provider") == "elevenlabs" and not agent:
                raise ValueError("Para usar a ElevenLabs na conversa ao vivo, cole o código do agente (Agent ID).")
            by_plan = {}
            for plan in plans.catalog(db):
                raw = (form.get("rtmin_" + plan["code"]) or "").strip()
                if raw:
                    if not (raw.isdigit() and 0 <= int(raw) <= 1000):
                        raise ValueError(f"Minutos do plano {plan['name']}: use um valor entre 0 e 1000.")
                    by_plan[plan["code"]] = int(raw)
            telemetry.save_setting(db, "realtime_minutes_by_plan", by_plan)
            telemetry.save_setting(db, "live_provider", form.get("live_provider", "openai"))
            telemetry.save_setting(db, "eleven_agent_id", agent)
            telemetry.save_setting(db, "eleven_live_voice_id", live_voice)
            telemetry.save_setting(db, "realtime_enabled", int(form.get("realtime_enabled") == "1"))
            telemetry.save_setting(db, "realtime_model", form["realtime_model"])
            telemetry.save_setting(db, "realtime_voice", form["realtime_voice"])
            for key, value in numbers.items():
                telemetry.save_setting(db, key, value)
        elif section == "money":
            rate = float(form.get("usd_brl", "").replace(",", "."))
            budget = float(form.get("budget_brl_month", "0").replace(",", ".") or 0)
            if not 1 <= rate <= 50 or budget < 0:
                raise ValueError("Cotação ou teto fora do intervalo.")
            telemetry.save_setting(db, "usd_brl", rate)
            telemetry.save_setting(db, "usd_brl_auto", int(form.get("usd_brl_auto") == "1"))
            telemetry.save_setting(db, "budget_brl_month", budget)
            prices = {}
            for key, value in form.items():
                if key.startswith("price|") and value.strip():
                    _, model, field = key.split("|", 2)
                    if field not in ("in", "cached", "out", "per_minute", "per_1k_chars"):
                        continue
                    number = float(value.replace(",", "."))
                    if not 0 <= number <= 1000:
                        raise ValueError("Preço fora do intervalo.")
                    # Só grava o que difere do código: assim, quando o código atualiza um preço, ele vale aqui também.
                    if abs(number - telemetry.DEFAULT_PRICES.get(model, {}).get(field, -1)) > 1e-9:
                        prices.setdefault(model, {})[field] = number
            telemetry.save_setting(db, "prices", prices)
            telemetry.save_setting(db, "prices_version", 2)
        else:
            raise ValueError("Seção desconhecida.")
        flash("Configuração salva.")
    except (ValueError, KeyError) as error:
        flash(f"Não salvei: {error}")
    return redirect(url_for("admin_panels.ai_panel"))
