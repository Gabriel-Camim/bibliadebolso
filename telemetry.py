"""Telemetria própria: uso e custo de IA, eventos de visitantes e configuração dos serviços de IA.

Princípios de privacidade
  * Nenhum texto de pergunta, resposta ou áudio é gravado aqui, só contagens (tokens, caracteres, segundos).
  * Visitantes sem conta são contados por um identificador que muda todo dia e vem de um hash (IP + navegador
    + segredo). O IP em si nunca é guardado e nenhum cookie novo é criado para isso.
  * Quem envia o sinal "Do Not Track" ou "Sec-GPC" não gera eventos de visita.
Custos são estimativas calculadas com a tabela de preços editável em /ademir/ia. Confira sempre a fatura da OpenAI.
"""
import hashlib
import os
import hmac
import json
import re
import threading
import time
from datetime import datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from flask import current_app, g, request, session

from core import client_ip, get_db

BRT = ZoneInfo("America/Sao_Paulo")

# Preços em US$ por 1 milhão de tokens (texto) ou por minuto (voz). São PONTOS DE PARTIDA: o dono ajusta em /ademir/ia.
DEFAULT_PRICES = {
    "gpt-4.1-mini": {"in": 0.40, "cached": 0.10, "out": 1.60},
    "gpt-4.1": {"in": 2.00, "cached": 0.50, "out": 8.00},
    "gpt-4o-mini": {"in": 0.15, "cached": 0.075, "out": 0.60},
    "gpt-5-mini": {"in": 0.25, "cached": 0.025, "out": 2.00},
    "gpt-4o-mini-tts": {"per_minute": 0.015},
    "tts-1-hd": {"per_minute": 0.030},
    # Conversa ao vivo: estimativa por minuto (áudio de entrada contínuo + fala da IA metade do tempo). Confira na sua fatura e ajuste.
    "gpt-realtime-2.1": {"per_minute": 0.06},
    "gpt-realtime-2": {"per_minute": 0.06},
    "gpt-realtime-2.1-mini": {"per_minute": 0.02},
    # Agente de voz da ElevenLabs: por minuto de conversa (referência; o valor real depende do seu plano e da LLM do agente).
    "elevenlabs-agent": {"per_minute": 0.10},
    # ElevenLabs cobra por caractere. Valor de referência da tabela de API; seu plano pode custar diferente. Ajuste em /ademir/ia.
    "eleven_v4": {"per_1k_chars": 0.10},
    "eleven_multilingual_v2": {"per_1k_chars": 0.10},
    "eleven_v3": {"per_1k_chars": 0.10},
    "eleven_flash_v2_5": {"per_1k_chars": 0.05},
    "gpt-4o-mini-transcribe": {"per_minute": 0.003},
}
DEFAULT_SETTINGS = {
    "model": "gpt-4.1-mini",
    "max_output_tokens": 900,
    "max_output_tokens_voice": 450,
    "free_prompts": 5,
    "context_pairs": 12,
    "context_chars": 32000,
    "tts_enabled": 1,
    "stt_enabled": 1,
    "plan_fee_pct": 3.99,                   # taxa do cartão (Stripe Brasil, valor de referência: confira o seu contrato)
    "plan_fee_fixed_cents": 39,
    "plan_tax_pct": 6.0,                    # imposto sobre o faturamento (ajuste ao seu regime)
    "realtime_enabled": 1,
    "realtime_model": "gpt-realtime-2.1",   # o gpt-realtime-2 funciona até 1/jun/2027; o 2.1 é o sucessor direto
    "realtime_voice": "marin",
    "live_provider": "openai",              # openai | elevenlabs (agente de voz da ElevenLabs)
    "eleven_agent_id": os.getenv("ELEVENLABS_AGENT_ID", ""),
    "eleven_live_voice_id": "",             # vazio = usa a voz escolhida em "Voz: leitura em voz alta"
    "realtime_minutes_paid": 60,            # minutos de conversa ao vivo por mês para quem assina (e o dono)
    "realtime_minutes_free": 0,
    "realtime_minutes_by_plan": {},         # {"plus": 120}: minutos por mês de cada plano; plano ausente usa "quem assina"
    "realtime_max_session_min": 10,         # teto de cada conversa
    "tts_provider": "auto",            # auto | elevenlabs | openai
    "tts_model": os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
    "tts_voice": os.getenv("OPENAI_TTS_VOICE", "marin"),
    "eleven_model": os.getenv("ELEVENLABS_MODEL", "eleven_v4"),
    "eleven_voice_id": os.getenv("ELEVENLABS_VOICE_ID", ""),
    "eleven_stability": 0.5,
    "eleven_style": 0.2,
    "eleven_speed": 0.95,
    "usd_brl": 5.50,
    "budget_brl_month": 0,          # 0 = sem teto; acima disso o painel avisa
    "chars_per_minute_speech": 900,
}
SAVED_KEYS = tuple(DEFAULT_SETTINGS) + ("prices",)
_cache = {"at": 0.0, "values": None}
_lock = threading.Lock()
_buffer = []
_flushed_at = [time.monotonic()]


def init_telemetry(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS ai_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_usage(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL, day TEXT NOT NULL,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            kind TEXT NOT NULL,                -- chat | tts | stt | context | embedding | realtime
            model TEXT NOT NULL DEFAULT '',
            input_tokens INTEGER NOT NULL DEFAULT 0, cached_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0, chars INTEGER NOT NULL DEFAULT 0,
            seconds REAL NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0,
            latency_ms INTEGER NOT NULL DEFAULT 0, first_token_ms INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'ok', cache_hit INTEGER NOT NULL DEFAULT 0,
            is_paid INTEGER NOT NULL DEFAULT 0, voice INTEGER NOT NULL DEFAULT 0,
            history_pairs INTEGER NOT NULL DEFAULT 0, passages INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS ai_usage_day ON ai_usage(day, kind);
        CREATE INDEX IF NOT EXISTS ai_usage_user ON ai_usage(user_id, day);
        CREATE TABLE IF NOT EXISTS site_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL, day TEXT NOT NULL, hour INTEGER NOT NULL,
            visitor TEXT NOT NULL, user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            kind TEXT NOT NULL DEFAULT 'view', path TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'direto', medium TEXT NOT NULL DEFAULT '', campaign TEXT NOT NULL DEFAULT '',
            device TEXT NOT NULL DEFAULT '', browser TEXT NOT NULL DEFAULT '', os TEXT NOT NULL DEFAULT '',
            lang TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS site_events_day ON site_events(day, kind);
        CREATE INDEX IF NOT EXISTS site_events_user ON site_events(user_id, ts);
        -- Primeira origem conhecida de cada conta (de onde a pessoa veio quando chegou).
        CREATE TABLE IF NOT EXISTS user_acquisition(
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            first_seen TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'direto', medium TEXT NOT NULL DEFAULT '',
            campaign TEXT NOT NULL DEFAULT '', landing TEXT NOT NULL DEFAULT '', device TEXT NOT NULL DEFAULT '',
            lang TEXT NOT NULL DEFAULT '', affiliate TEXT NOT NULL DEFAULT ''
        );
    """)


# ───────────────────────── Configuração ─────────────────────────

def settings(db=None, fresh=False):
    """Configuração efetiva: padrão + o que o dono salvou. Cache de 20 s por processo."""
    with _lock:
        if not fresh and _cache["values"] is not None and time.monotonic() - _cache["at"] < 20:
            return _cache["values"]
    db = db or get_db()
    values = dict(DEFAULT_SETTINGS)
    values["prices"] = json.loads(json.dumps(DEFAULT_PRICES))
    try:
        for key, raw in db.execute("SELECT key,value FROM ai_settings"):
            try:
                loaded = json.loads(raw)
            except ValueError:
                continue
            if key == "prices" and isinstance(loaded, dict):
                for model, row in loaded.items():
                    values["prices"].setdefault(model, {}).update(row)
            elif key in DEFAULT_SETTINGS:
                values[key] = loaded
    except Exception:
        pass   # banco ainda sem a tabela (primeira inicialização)
    with _lock:
        _cache.update(at=time.monotonic(), values=values)
    return values


def save_setting(db, key, value):
    if key not in SAVED_KEYS:
        raise KeyError(key)
    with db:
        db.execute("INSERT INTO ai_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, json.dumps(value)))
    with _lock:
        _cache["values"] = None


def conf(name):
    return settings()[name]


# ───────────────────────── Custos ─────────────────────────

def text_cost(model, input_tokens, cached_tokens, output_tokens):
    price = settings()["prices"].get(model) or settings()["prices"].get(conf("model")) or {}
    fresh = max(0, input_tokens - cached_tokens)
    return (fresh * price.get("in", 0) + cached_tokens * price.get("cached", price.get("in", 0))
            + output_tokens * price.get("out", 0)) / 1e6


def minutes_cost(model, seconds, chars=0):
    """Voz: por minuto (OpenAI) ou por mil caracteres (ElevenLabs), conforme a tabela de preços."""
    price = settings()["prices"].get(model, {})
    if "per_1k_chars" in price:
        return price["per_1k_chars"] * chars / 1000
    return price.get("per_minute", 0) * seconds / 60


def record_ai(db, kind, *, user_id=None, model="", input_tokens=0, cached_tokens=0, output_tokens=0, chars=0, seconds=0.0,
              latency_ms=0, first_token_ms=0, status="ok", cache_hit=False, voice=False, history_pairs=0, passages=0,
              is_paid=None):
    """Grava um uso de IA. Nunca interrompe a resposta ao usuário se o registro falhar."""
    try:
        if kind in ("chat", "context"):
            cost = text_cost(model, input_tokens, cached_tokens, output_tokens)
        elif kind in ("tts", "stt"):
            cost = 0.0 if cache_hit else minutes_cost(model, seconds, chars)
        else:
            cost = 0.0
        if is_paid is None:
            is_paid = 0
            if user_id:
                import billing
                is_paid = int(billing.has_study_license(db, user_id))
        now = int(time.time())
        with db:
            db.execute("""INSERT INTO ai_usage(ts,day,user_id,kind,model,input_tokens,cached_tokens,output_tokens,chars,seconds,
                          cost_usd,latency_ms,first_token_ms,status,cache_hit,is_paid,voice,history_pairs,passages)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (now, datetime.fromtimestamp(now, BRT).strftime("%Y-%m-%d"), user_id, kind, model, input_tokens,
                        cached_tokens, output_tokens, chars, seconds, cost, latency_ms, first_token_ms, status,
                        int(cache_hit), int(is_paid), int(voice), history_pairs, passages))
    except Exception as error:   # telemetria jamais derruba o serviço
        current_app.logger.warning("Falha ao registrar uso de IA: %s", type(error).__name__)


# ───────────────────────── Eventos de visitantes ─────────────────────────

SEARCH_ENGINES = {"google": "google", "bing": "bing", "duckduckgo": "duckduckgo", "yahoo": "yahoo", "ecosia": "ecosia",
                  "facebook": "facebook", "instagram": "instagram", "l.instagram": "instagram", "t.co": "x", "twitter": "x",
                  "x.com": "x", "youtube": "youtube", "tiktok": "tiktok", "whatsapp": "whatsapp", "wa.me": "whatsapp",
                  "t.me": "telegram", "telegram": "telegram", "linkedin": "linkedin", "pinterest": "pinterest",
                  "chatgpt": "chatgpt", "openai": "chatgpt", "perplexity": "perplexity"}
SKIP_PREFIXES = ("/static/", "/ademir", "/api/", "/saude", "/sw.js", "/robots.txt", "/sitemap.xml", "/webhooks/", "/loja/midia",
                 "/cookies", "/offline", "/p/", "/presente/acompanhar/", "/loja/cep/", "/loja/frete")


def parse_agent(agent):
    agent = agent or ""
    low = agent.lower()
    device = "tablet" if ("ipad" in low or "tablet" in low) else "mobile" if ("mobi" in low or "android" in low or "iphone" in low) else "desktop"
    if "bot" in low or "spider" in low or "crawl" in low or "preview" in low or "headless" in low:
        device = "bot"
    browser = ("edge" if "edg/" in low else "opera" if "opr/" in low else "chrome" if "chrome" in low or "crios" in low
               else "firefox" if "firefox" in low or "fxios" in low else "safari" if "safari" in low else "outro")
    os_name = ("android" if "android" in low else "ios" if ("iphone" in low or "ipad" in low) else "windows" if "windows" in low
               else "macos" if "mac os" in low else "linux" if "linux" in low else "outro")
    return device, browser, os_name


def classify_source(args, referrer, own_host):
    source = (args.get("utm_source") or "").strip().lower()[:40]
    medium = (args.get("utm_medium") or "").strip().lower()[:40]
    campaign = (args.get("utm_campaign") or "").strip().lower()[:60]
    if source:
        return source, medium or "campanha", campaign
    ref = args.get("ref") or ""
    if ref:
        return "afiliado", "afiliado", ref.lower()[:40]
    if referrer:
        host = (urlparse(referrer).hostname or "").lower()
        if host and host != own_host and not host.endswith("." + own_host):
            for needle, name in SEARCH_ENGINES.items():
                if needle in host:
                    return name, ("busca" if name in ("google", "bing", "duckduckgo", "yahoo", "ecosia") else "social"), ""
            return host.removeprefix("www.")[:60], "referencia", ""
    return "direto", "", ""


def _visitor_id():
    day = datetime.now(BRT).strftime("%Y-%m-%d")
    secret = str(current_app.config.get("SECRET_KEY") or "")
    ip = client_ip()
    raw = f"{day}|{ip}|{request.headers.get('User-Agent', '')}"
    return hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()[:16]


def _tracking_allowed():
    return not (request.headers.get("DNT") == "1" or request.headers.get("Sec-GPC") == "1")


def record_event(kind, path="", detail="", user_id=None):
    """Enfileira um evento. Em testes grava na hora; em produção grava em lote para não atrasar a página."""
    if not _tracking_allowed():
        return
    device, browser, os_name = parse_agent(request.headers.get("User-Agent"))
    if device == "bot":
        return
    touch = session.get("touch") or {}
    now = int(time.time())
    local = datetime.fromtimestamp(now, BRT)
    row = (now, local.strftime("%Y-%m-%d"), local.hour, _visitor_id(), user_id, kind, path[:200],
           touch.get("source") or "direto", touch.get("medium", ""), touch.get("campaign", ""),
           device, browser, os_name, (request.accept_languages.best or "")[:5], detail[:200])
    with _lock:
        _buffer.append(row)
        overflow = len(_buffer) >= 500
    if current_app.config.get("TESTING") or overflow:
        flush()
    else:
        import core      # em produção, o gravador em segundo plano leva o lote ao banco
        core._ensure_flusher()


def flush(db=None):
    with _lock:
        rows = _buffer[:]
        _buffer.clear()
        _flushed_at[0] = time.monotonic()
    if not rows:
        return
    try:
        db = db or get_db()
        with db:
            db.executemany("""INSERT INTO site_events(ts,day,hour,visitor,user_id,kind,path,source,medium,campaign,device,browser,
                              os,lang,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    except Exception as error:
        current_app.logger.warning("Falha ao gravar eventos: %s", type(error).__name__)


def install(app):
    """Liga a captura de origem, as visitas e a atribuição da conta à sua primeira origem."""
    with _lock:
        _cache["values"] = None      # cada aplicação começa lendo a própria configuração
        _buffer.clear()
    @app.before_request
    def capture_touch():
        if request.method != "GET" or request.path.startswith(SKIP_PREFIXES) or not _tracking_allowed():
            return
        if "touch" not in session:
            source, medium, campaign = classify_source(request.args, request.referrer, request.host.split(":")[0])
            # Só cria cookie de sessão quando há uma origem a lembrar (UTM, indicação ou site de fora).
            if source != "direto":
                session["touch"] = {"source": source, "medium": medium, "campaign": campaign,
                                    "landing": request.path[:120], "day": datetime.now(BRT).strftime("%Y-%m-%d")}

    @app.after_request
    def log_view(response):
        try:
            # Carregamento antecipado do navegador (prefetch) ainda não é uma visita: só conta quando a pessoa abre de fato.
            if "prefetch" in request.headers.get("Sec-Purpose", "").lower():
                return response
            if (request.method == "GET" and response.status_code == 200 and not request.path.startswith(SKIP_PREFIXES)
                    and response.mimetype == "text/html"):
                user = getattr(g, "user", None)
                record_event("view", request.path, user_id=user["id"] if user else None)
        except Exception as error:
            app.logger.warning("Falha ao registrar visita: %s", type(error).__name__)
        return response

    @app.before_request
    def attach_acquisition():
        user = getattr(g, "user", None)
        if not user or session.get("acq") == user["id"]:
            return
        db = get_db()
        if not db.execute("SELECT 1 FROM user_acquisition WHERE user_id=?", (user["id"],)).fetchone():
            touch = session.get("touch") or {}
            device, _, _ = parse_agent(request.headers.get("User-Agent"))
            with db:
                db.execute("""INSERT OR IGNORE INTO user_acquisition(user_id,first_seen,source,medium,campaign,landing,device,lang,affiliate)
                              VALUES(?,?,?,?,?,?,?,?,?)""",
                           (user["id"], datetime.now(BRT).strftime("%Y-%m-%d"), touch.get("source", "direto"),
                            touch.get("medium", ""), touch.get("campaign", ""), touch.get("landing", request.path[:120]), device,
                            (request.accept_languages.best or "")[:5], session.get("ref", "") or ""))
        session["acq"] = user["id"]


# ───────────────────────── DDD → UF (perfil regional) ─────────────────────────

_UF = {}
for _uf, _ddds in {
    "SP": "11 12 13 14 15 16 17 18 19", "RJ": "21 22 24", "ES": "27 28", "MG": "31 32 33 34 35 37 38",
    "PR": "41 42 43 44 45 46", "SC": "47 48 49", "RS": "51 53 54 55", "DF": "61", "GO": "62 64", "TO": "63",
    "MT": "65 66", "MS": "67", "AC": "68", "RO": "69", "BA": "71 73 74 75 77", "SE": "79", "PE": "81 87", "AL": "82",
    "PB": "83", "RN": "84", "CE": "85 88", "PI": "86 89", "MA": "98 99", "PA": "91 93 94", "AP": "96", "AM": "92 97",
    "RR": "95"}.items():
    for _d in _ddds.split():
        _UF[_d] = _uf
REGION = {"SP": "Sudeste", "RJ": "Sudeste", "ES": "Sudeste", "MG": "Sudeste", "PR": "Sul", "SC": "Sul", "RS": "Sul",
          "DF": "Centro-Oeste", "GO": "Centro-Oeste", "MT": "Centro-Oeste", "MS": "Centro-Oeste", "TO": "Norte", "AC": "Norte",
          "RO": "Norte", "AM": "Norte", "RR": "Norte", "PA": "Norte", "AP": "Norte", "BA": "Nordeste", "SE": "Nordeste",
          "PE": "Nordeste", "AL": "Nordeste", "PB": "Nordeste", "RN": "Nordeste", "CE": "Nordeste", "PI": "Nordeste", "MA": "Nordeste"}


def uf_from_phone(phone):
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("55") and len(digits) >= 12:
        digits = digits[2:]
    return _UF.get(digits[:2], "")


# ───────────────────────── Filtros de formatação para os painéis ─────────────────────────

def _num(value):
    return f"{int(round(value or 0)):,}".replace(",", ".")


def _money(value):
    """Reais com centavos a partir de um número em reais (float)."""
    text = f"{(value or 0):,.2f}"
    return "R$ " + text.replace(",", "X").replace(".", ",").replace("X", ".")


def _money_small(value):
    """Valores minúsculos (custo de uma resposta) precisam de mais casas."""
    value = value or 0
    if abs(value) >= 0.1:
        return _money(value)
    return "R$ " + f"{value:.4f}".replace(".", ",")


def _pct(value, digits=1):
    return f"{(value or 0) * 100:.{digits}f}".replace(".", ",") + "%"


def register_filters(app):
    app.add_template_filter(_num, "num")
    app.add_template_filter(_money, "reais")
    app.add_template_filter(_money_small, "reais_fino")
    app.add_template_filter(_pct, "pct")
    app.add_template_filter(lambda ts: datetime.fromtimestamp(ts, BRT).strftime("%d/%m/%Y %H:%M") if ts else "—", "quando")
