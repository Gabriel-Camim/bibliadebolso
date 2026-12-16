"""Conversa ao vivo por voz (OpenAI Realtime).

Como funciona
  1. O navegador pede uma sessão em POST /api/realtime/sessao.
  2. O servidor confere conta, consentimento e minutos do mês, e pede à OpenAI uma CHAVE TEMPORÁRIA
     (client secret) já com as instruções, a voz e a ferramenta de busca bíblica. A chave real
     nunca sai do servidor.
  3. O navegador fala direto com a OpenAI por WebRTC (microfone e áudio de resposta em tempo real).
  4. Quando a IA precisa citar a Bíblia, ela chama a ferramenta buscar_passagens; o navegador pergunta
     a POST /api/realtime/buscar (que usa o mesmo banco do chat) e devolve o resultado à IA.
  5. Ao terminar, POST /api/realtime/fim fecha a sessão. O tempo cobrado é o medido pelo SERVIDOR
     (início menos fim), não o que o navegador disser.

Custo: o Realtime cobra por tokens de áudio; o painel estima por minuto (preço editável em /ademir/ia).
Só assinantes (e o dono) têm minutos por padrão; veja os ajustes "realtime_*" no painel.
"""
import hashlib
import json
import os
import time
from datetime import datetime

import requests
from flask import Blueprint, current_app, g, jsonify, request, url_for

import billing
import corpus
import plans
import study
import telemetry
import voice as voice_lib
from accounts import _is_owner, login_required
from core import get_db

bp = Blueprint("realtime", __name__)
REALTIME_MODELS = ("gpt-realtime-2.1", "gpt-realtime-2.1-mini", "gpt-realtime-2")
REALTIME_VOICES = ("cedar", "ash", "echo", "verse", "ballad", "marin", "coral", "sage", "shimmer", "alloy")
# O timbre vem da voz; o jeito de falar (calma, ritmo, tom de pastor) vem das instruções abaixo.
VOICE_NOTES = {"cedar": "masculina, recomendada pela OpenAI", "ash": "masculina", "echo": "masculina", "verse": "masculina",
               "ballad": "masculina", "marin": "feminina, recomendada pela OpenAI", "coral": "feminina", "sage": "feminina",
               "shimmer": "feminina", "alloy": "neutra"}
TRANSCRIBE_MODEL = "gpt-4o-mini-transcribe"
_last_search = {}

LIVE_RULES = (
    "CONVERSA AO VIVO POR VOZ: você está falando com a pessoa agora, por áudio. Fale em português do Brasil, como em uma "
    "conversa calma entre amigos: frases curtas, tom acolhedor, sem listas, sem títulos e sem Markdown. Respostas de uns "
    "15 a 40 segundos, no máximo; se o assunto pedir mais, ofereça continuar. Diga as referências por extenso ('João, "
    "capítulo 3, versículo 16'). Deixe a pessoa interromper e responda ao que ela disser por último. Se não entender, "
    "peça para repetir em vez de adivinhar.\n"
    "TOM: fale como um pastor experiente e acolhedor conversando com alguém da igreja: voz grave e serena, ritmo pausado, "
    "com calma e ternura, sem pressa, sem empolgação de locutor e sem pregar sermão. Faça pequenas pausas entre as ideias.\n"
    "FERRAMENTA: antes de citar ou explicar qualquer versículo que não esteja no contexto abaixo, chame buscar_passagens "
    "com a pergunta da pessoa e use SÓ o texto devolvido. Nunca cite de memória nem invente referências."
)

TOOL = {
    "type": "function", "name": "buscar_passagens",
    "description": "Busca versículos na Bíblia Portuguesa Mundial para fundamentar a resposta. Use sempre que for citar a Bíblia.",
    "parameters": {"type": "object", "properties": {
        "consulta": {"type": "string", "description": "A pergunta da pessoa ou a referência, por exemplo 'Salmos 23:1' ou 'o que a Bíblia diz sobre ansiedade'."}},
        "required": ["consulta"]},
}


ELEVEN_AGENT_MODEL = "elevenlabs-agent"


def _eleven_key():
    return current_app.config.get("ELEVENLABS_API_KEY") or os.getenv("ELEVENLABS_API_KEY")


def provider():
    """Quem fala na conversa ao vivo. A ElevenLabs só vale com chave E agente configurado; senão cai na OpenAI."""
    if telemetry.conf("live_provider") == "elevenlabs" and _eleven_key() and (telemetry.conf("eleven_agent_id") or "").strip():
        return "elevenlabs"
    return "openai"


def available():
    if not telemetry.conf("realtime_enabled"):
        return False
    return bool(provider() == "elevenlabs" or current_app.config.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY"))


def _key():
    return current_app.config.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")


def _month_prefix(now):
    return datetime.fromtimestamp(now, telemetry.BRT).strftime("%Y-%m")


def seconds_used(db, user_id, now):
    """Segundos de conversa ao vivo no mês. Sessão aberta e esquecida conta até o limite de uma sessão."""
    cap = int(telemetry.conf("realtime_max_session_min")) * 60
    row = db.execute("""SELECT coalesce(sum(CASE WHEN status='open' THEN min(?, ?-ts) ELSE seconds END), 0)
                        FROM ai_usage WHERE kind='realtime' AND user_id=? AND day LIKE ?""",
                     (cap, now, user_id, _month_prefix(now) + "%")).fetchone()
    return float(row[0] or 0)


def plan_minutes(code):
    """Minutos mensais de conversa ao vivo do plano; o padrão de "quem assina" vale quando o plano não tem número próprio."""
    own = telemetry.conf("realtime_minutes_by_plan") or {}
    value = own.get(code)
    return int(value) if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else int(telemetry.conf("realtime_minutes_paid"))


def allowance_seconds(db, user):
    if _is_owner(user):
        return int(telemetry.conf("realtime_minutes_paid")) * 60, True
    order = plans.active_order(db, user["id"])
    if order:                                            # assinatura: vale o número do plano contratado
        return plan_minutes(order["plan"] or plans.BASE) * 60, True
    if billing.has_study_license(db, user["id"]):        # licença manual: conta como o plano base
        return plan_minutes(plans.BASE) * 60, True
    return int(telemetry.conf("realtime_minutes_free")) * 60, False


def _instructions(db, verse):
    base = db.execute("SELECT system_message FROM study_config WHERE id=1").fetchone()["system_message"]
    context = ""
    if verse:
        context = (f"\n\nCONTEXTO: a pessoa está estudando {verse['reference']}: \"{verse['text']}\". "
                   "Comece cumprimentando com uma frase curta e perguntando o que ela quer saber sobre essa passagem.")
    return f"{base}\n\n{study.GROUNDING}\n{LIVE_RULES}{context}"


def _eleven_session(db, verse):
    """Pede à ElevenLabs uma URL assinada (curta) para o navegador falar direto com o agente. A chave fica no servidor."""
    agent = telemetry.conf("eleven_agent_id").strip()
    response = requests.get("https://api.elevenlabs.io/v1/convai/conversation/get-signed-url",
                            params={"agent_id": agent}, headers={"xi-api-key": _eleven_key()}, timeout=(5, 15))
    if response.status_code != 200:
        current_app.logger.warning("ElevenLabs recusou a sessão ao vivo (HTTP %s): %s", response.status_code,
                                   voice_lib._why(response))
        raise RuntimeError("eleven_session")
    url = response.json().get("signed_url")
    if not url:
        raise RuntimeError("eleven_session")
    first = (f"Oi! Vamos conversar sobre {verse['reference']}? O que você quer saber?" if verse
             else "Oi! Sobre o que você quer conversar hoje?")
    return {"signed_url": url, "overrides": {
        "prompt": _instructions(db, verse), "first_message": first, "language": "pt",
        "voice_id": (telemetry.conf("eleven_live_voice_id") or telemetry.conf("eleven_voice_id") or voice_lib.DEFAULT_ELEVEN_VOICE).strip()}}


def _mint(session):
    safety = hashlib.sha256(f"{current_app.secret_key}|{g.user['id']}".encode()).hexdigest()[:32]
    return requests.post(
        "https://api.openai.com/v1/realtime/client_secrets",
        headers={"Authorization": f"Bearer {_key()}", "OpenAI-Safety-Identifier": safety},
        json={"expires_after": {"anchor": "created_at", "seconds": 120}, "session": session}, timeout=(5, 20))


def _close_open_sessions(db, user_id, now):
    """Sessões esquecidas ou abertas em paralelo contavam só o teto, sem somar a duração de cada uma."""
    cap = int(telemetry.conf("realtime_max_session_min")) * 60 + 60
    rows = db.execute("SELECT id, ts, model FROM ai_usage WHERE user_id=? AND kind='realtime' AND status='open'", (user_id,)).fetchall()
    with db:
        for row in rows:
            seconds = max(0, min(cap, now - row["ts"]))
            db.execute("UPDATE ai_usage SET seconds=?, cost_usd=?, status='ok', latency_ms=? WHERE id=?",
                       (seconds, telemetry.minutes_cost(row["model"], seconds), int(seconds * 1000), row["id"]))


@bp.post("/api/realtime/sessao")
@login_required
def start():
    db = get_db()
    if not available():
        return jsonify(message="A conversa ao vivo está indisponível agora."), 503
    if g.user["disabled"]:
        return jsonify(message="Conta suspensa."), 403
    payload = request.get_json(silent=True) or {}
    if not study._consented(db):
        if payload.get("consent") is not True:
            return jsonify(code="consent", message="Confirme a autorização de uso da sua voz e das suas mensagens para começar."), 403
        with db:
            db.execute("INSERT OR REPLACE INTO study_consents(user_id,version) VALUES(?,?)", (g.user["id"], study.CONSENT_VERSION))
    now = int(time.time())
    _close_open_sessions(db, g.user["id"], now)       # uma conversa por vez: a anterior fecha pelo tempo real que durou
    verse = corpus.verse_by_id(int(payload.get("verse_id") or 0)) if payload.get("verse_id") else None
    allowance, paid = allowance_seconds(db, g.user)
    left = allowance - seconds_used(db, g.user["id"], now)
    wallet = plans.usage(db, g.user["id"], g.user, now)
    if wallet and not wallet["unlimited"]:
        # O saldo de créditos do plano também limita: converte os créditos restantes em segundos de conversa.
        per_second = telemetry.minutes_cost(ELEVEN_AGENT_MODEL if provider() == "elevenlabs" else telemetry.conf("realtime_model"), 1) \
            * float(telemetry.conf("usd_brl")) * 100
        if wallet["exhausted"] or (per_second and wallet["left"] / per_second < 20):
            return jsonify(**plans.exhausted_reply(wallet)), 402
        if per_second:
            left = min(left, wallet["left"] / per_second)
    if left < 20:
        message = ("Você usou os minutos de conversa ao vivo deste mês. Eles renovam no dia 1º." if allowance
                   else "A conversa ao vivo faz parte do plano de IA.")
        return jsonify(code="no_minutes", message=message, url=url_for("billing.offer", verse_id=verse["id"] if verse else None)), 402
    max_seconds = int(min(left, int(telemetry.conf("realtime_max_session_min")) * 60))
    if provider() == "elevenlabs":
        try:
            extra = _eleven_session(db, verse)
        except (RuntimeError, requests.RequestException, ValueError):
            return jsonify(message="Não consegui abrir a conversa ao vivo agora."), 502
        with db:
            cursor = db.execute("""INSERT INTO ai_usage(ts,day,user_id,kind,model,status,is_paid,voice)
                                   VALUES(?,?,?,?,?,?,?,1)""",
                                (now, datetime.fromtimestamp(now, telemetry.BRT).strftime("%Y-%m-%d"), g.user["id"], "realtime",
                                 ELEVEN_AGENT_MODEL, "open", int(paid)))
        return jsonify(id=cursor.lastrowid, provider="elevenlabs", model=ELEVEN_AGENT_MODEL, max_seconds=max_seconds, **extra)
    model = telemetry.conf("realtime_model")
    session = {
        "type": "realtime", "model": model, "instructions": _instructions(db, verse),
        "output_modalities": ["audio"], "max_output_tokens": 700,
        "audio": {"input": {"transcription": {"model": TRANSCRIBE_MODEL, "language": "pt"},
                            "turn_detection": {"type": "semantic_vad"}, "noise_reduction": {"type": "near_field"}},
                  "output": {"voice": telemetry.conf("realtime_voice")}},
        "tools": [TOOL], "tool_choice": "auto",
    }
    try:
        response = _mint(session)
        if response.status_code in (400, 422):
            # Se algum campo opcional não for aceito, tenta de novo só com o essencial (sem legenda do que a pessoa disse).
            lean = {k: session[k] for k in ("type", "model", "instructions", "tools", "tool_choice")}
            lean["audio"] = {"output": session["audio"]["output"]}
            current_app.logger.warning("Realtime recusou a sessão completa (HTTP %s); tentando a versão simples", response.status_code)
            response = _mint(lean)
        if response.status_code != 200:
            current_app.logger.warning("Realtime recusou a sessão (HTTP %s)", response.status_code)
            return jsonify(message="Não consegui abrir a conversa ao vivo agora."), 502
        secret = response.json().get("value")
    except (requests.RequestException, ValueError):
        return jsonify(message="Não consegui abrir a conversa ao vivo agora."), 502
    if not secret:
        return jsonify(message="Não consegui abrir a conversa ao vivo agora."), 502
    with db:
        cursor = db.execute("""INSERT INTO ai_usage(ts,day,user_id,kind,model,status,is_paid,voice)
                               VALUES(?,?,?,?,?,?,?,1)""",
                            (now, datetime.fromtimestamp(now, telemetry.BRT).strftime("%Y-%m-%d"), g.user["id"], "realtime",
                             model, "open", int(paid)))
    return jsonify(id=cursor.lastrowid, provider="openai", secret=secret, model=model, max_seconds=max_seconds)


@bp.post("/api/realtime/fim")
@login_required
def finish():
    db = get_db()
    payload = request.get_json(silent=True) or {}
    row = db.execute("SELECT id, ts, model FROM ai_usage WHERE id=? AND user_id=? AND kind='realtime' AND status='open'",
                     (int(payload.get("id") or 0), g.user["id"])).fetchone()
    if row is None:
        return jsonify(ok=True)       # já fechada, ou não é desta pessoa
    cap = int(telemetry.conf("realtime_max_session_min")) * 60 + 60
    seconds = max(0, min(cap, int(time.time()) - row["ts"]))
    cost = telemetry.minutes_cost(row["model"], seconds)
    with db:
        db.execute("UPDATE ai_usage SET seconds=?, cost_usd=?, status='ok', latency_ms=? WHERE id=?",
                   (seconds, cost, int(seconds * 1000), row["id"]))
    return jsonify(ok=True, seconds=seconds)


@bp.post("/api/realtime/buscar")
@login_required
def search():
    """Ferramenta da IA: devolve versículos do banco do site para ela citar com fidelidade."""
    payload = request.get_json(silent=True) or {}
    query = str(payload.get("consulta") or "").strip()[:300]
    if not query:
        return jsonify(passagens=[])
    now = time.monotonic()
    if now - _last_search.get(g.user["id"], 0) < 0.8:      # no máximo ~1 busca por segundo por pessoa
        return jsonify(message="Aguarde um instante."), 429
    _last_search[g.user["id"]] = now
    try:
        verse_id = int(payload.get("verse_id") or 0) or None
    except (TypeError, ValueError):
        verse_id = None
    found = corpus.search_passages(query, verse_id, limit=5)
    return jsonify(passagens=[{"referencia": p["reference"], "texto": p["text"]} for p in found],
                   aviso="Cite somente estas passagens. Se nenhuma responder, diga isso.")


def install(app):
    app.jinja_env.globals["live_available"] = lambda: available()
    app.jinja_env.globals["live_provider"] = lambda: provider()
