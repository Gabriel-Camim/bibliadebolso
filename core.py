"""Recursos compartilhados entre leitor, login, estudos e cobranças.

Cada requisição ganha uma conexão própria. Assim as alterações de um usuário
não são misturadas com a transação em andamento de outro usuário.
"""
import atexit
import hmac
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from flask import abort, current_app, g, has_request_context, request, session


def session_origin(canonical):
    """Retorna ao host que possui o cookie ao sair do Google, da Meta ou da Stripe."""
    if has_request_context():
        # O proxy da Render termina o TLS. Comparamos o host com sua origem HTTPS
        # validada na inicialização e devolvemos o valor configurado pelo servidor.
        # Um host desconhecido ou um cabeçalho encaminhado nunca vira destino.
        assigned = current_app.config.get("RENDER_SERVICE_ORIGIN")
        if assigned and request.host.lower() == urlsplit(assigned).netloc:
            return assigned
    return canonical


def get_db():
    """Cada requisição tem a própria conexão ao banco privado, local ou remoto."""
    if "db" not in g:
        if current_app.config["DATABASE_BACKEND"] == "turso":
            from turso_db import connect
            db = connect(current_app.config["TURSO_DATABASE_URL"], current_app.config["TURSO_AUTH_TOKEN"])
            _plan_reads(db)
        else:
            db = sqlite3.connect(current_app.config["DATABASE"], timeout=15)
            db.row_factory = sqlite3.Row  # Permite ler colunas pelo nome, como pessoa["email"].
            db.execute("PRAGMA foreign_keys=ON")  # Aplica as regras de exclusão em cascata.
        g.db = db
    return g.db


def close_db(_error):
    """Libera a conexão mesmo se o visitante sair ou a página apresentar erro."""
    db = g.pop("db", None)
    if db is not None:
        try:
            _learn_reads(db)
        finally:
            db.close()


# ---- Plano de leituras por página (só no banco remoto) ------------------------------------------------------
# O banco fica em outro servidor: cada leitura é uma viagem pela rede. Guardamos, por tipo de página, a lista das
# leituras que ela fez da última vez. Na visita seguinte, a primeira leitura leva a lista inteira na mesma viagem
# (turso_db.Connection.read_ahead) e a página monta com o que já chegou. O que é guardado aqui é só o formato das
# perguntas, nunca as respostas: quem pede a página recebe sempre dados lidos naquele pedido, para aquela pessoa.
# Os valores que mudam de pessoa para pessoa e de endereço para endereço (o id da conta, o trecho do endereço, os
# campos de ?busca=) entram como marcadores e são trocados pelos valores do pedido atual.
_read_plans = {}
_plan_lock = threading.Lock()
READ_PLANS = 600          # tipos de página lembrados


def _plan_context():
    """(chave da página, {(tipo, valor): marcador}) ou None quando não vale a pena planejar."""
    if not has_request_context() or request.method != "GET" or not request.endpoint or request.endpoint == "static":
        return None
    if not current_app.config.get("READ_AHEAD", True):
        return None
    user_id = session.get("user_id")
    marks = {}
    for name in sorted(request.args.keys())[:12]:
        value = request.args.get(name)
        if value:
            marks.setdefault((str, value), ("q", name))
            if value.isascii() and value.isdigit() and len(value) < 18:
                marks.setdefault((int, int(value)), ("qi", name))
    for name, value in (request.view_args or {}).items():
        if isinstance(value, (int, str)) and not isinstance(value, bool):
            marks[(type(value), value)] = ("v", name)
    if isinstance(user_id, int):
        marks[(int, user_id)] = ("u",)
    key = (request.endpoint, bool(user_id), tuple(sorted(request.args.keys()))[:12])
    return key, marks


def _plan_reads(db):
    context = _plan_context()
    if context is None:
        return
    key, marks = context
    db.read_log = []
    db.plan_context = context      # o pedido já foi desmontado quando a conexão fecha
    plan = _read_plans.get(key)
    if not plan:
        return
    values = {mark: value for (_kind, value), mark in marks.items()}

    def guesses():
        out = []
        for sql, names, molds in plan:
            params = []
            for mold in molds:
                if mold[0] == "=":
                    params.append(mold[1])
                elif mold in values:
                    params.append(values[mold])
                else:
                    break
            else:
                out.append((sql, dict(zip(names, params)) if names is not None else tuple(params)))
        return out
    db.plan = guesses


def _learn_reads(db):
    log = getattr(db, "read_log", None)
    if not log:
        return
    context = getattr(db, "plan_context", None)
    if context is None:
        return
    key, marks = context
    old = {}
    seen = {}
    from turso_db import Named
    for sql, _names, molds in _read_plans.get(key, ()):
        position = seen[sql] = seen.get(sql, -1) + 1
        old[(sql, position)] = molds
    seen = {}
    plan = []
    for sql, params in log:
        if any(isinstance(v, (bytes, bytearray)) or (isinstance(v, str) and len(v) > 300)
               for v in (params if not isinstance(params, Named) else [x[1] for x in params])):
            continue          # textos longos e arquivos não ficam na memória do plano
        position = seen[sql] = seen.get(sql, -1) + 1
        before = old.get((sql, position))
        names = None
        if isinstance(params, Named):
            names = tuple(name for name, _value in params)
            params = tuple(value for _name, value in params)
        molds = []
        for index, value in enumerate(params):
            mark = marks.get((type(value), value))
            if mark is not None and before is not None and index < len(before) and before[index] == ("=", value):
                mark = None      # já vimos este mesmo valor com outra pessoa ou outro endereço: é um valor fixo
            molds.append(mark or ("=", value))
        plan.append((sql, names, tuple(molds)))
    with _plan_lock:
        if len(_read_plans) >= READ_PLANS and key not in _read_plans:
            _read_plans.clear()
        _read_plans[key] = tuple(plan)


def write_one(sql, parameters):
    """Confirma uma instrução autônoma no banco ativo da requisição."""
    db = get_db()
    if db.in_transaction:
        return db.execute(sql, parameters)
    if current_app.config.get("DATABASE_BACKEND") == "turso":
        return db.execute_atomic(sql, parameters)
    with db:
        return db.execute(sql, parameters)


def page_memo(key, compute):
    """A mesma pergunta pequena feita várias vezes ao montar UMA página de leitura (preferências de alguém, "há
    bloqueio entre os dois?") vai ao banco só na primeira. Vale apenas durante um pedido GET: em pedidos que
    gravam, ou fora de um pedido, sempre pergunta de novo."""
    if not has_request_context() or request.method != "GET":
        return compute()
    memo = g.setdefault("_page_memo", {})
    if key not in memo:
        memo[key] = compute()
    return memo[key]


def query_many(db, statements):
    """Várias leituras em uma só viagem quando o banco é remoto; em SQLite local, uma após a outra."""
    statements = list(statements)
    if hasattr(db, "query_many"):
        return db.query_many(statements)
    return [db.execute(sql, params) for sql, params in statements]


def run_batch(db, statements):
    """Várias escritas independentes em uma só viagem (Turso) ou em uma transação (SQLite)."""
    statements = list(statements)
    if hasattr(db, "execute_batch"):
        return db.execute_batch(statements)
    with db:
        return [db.execute(sql, params) for sql, params in statements]


# Escritas que não precisam atrasar a resposta (contadores, histórico). Em produção vão para uma fila e um
# thread as grava em lote a cada poucos segundos; nos testes gravam na hora para os resultados serem determinísticos.
_deferred = []
_visits = {}
_defer_lock = threading.Lock()
_flusher = {"thread": None, "app": None}
FLUSH_EVERY = 4.0


def defer_write(sql, parameters=()):
    if current_app.config.get("TESTING") or not current_app.config.get("DEFER_WRITES", True):
        return write_one(sql, parameters)
    with _defer_lock:
        _deferred.append((sql, tuple(parameters)))
        overflow = len(_deferred) >= 200
    _ensure_flusher()
    if overflow:
        flush_deferred()


def _ensure_flusher():
    _flusher["app"] = current_app._get_current_object()      # sempre o app mais recente (testes criam vários)
    if _flusher["thread"] is not None and _flusher["thread"].is_alive():
        return
    _flusher["app"] = current_app._get_current_object()

    def loop():
        while True:
            waited = 0.0
            while waited < FLUSH_EVERY:        # passos curtos: mudar FLUSH_EVERY vale na hora
                time.sleep(0.1)
                waited += 0.1
            app = _flusher["app"]
            if app is None:          # nenhum app ativo (testes desligam o gravador assim): o thread termina,
                with _defer_lock:    # e o próximo defer_write começa outro. Sem isso, um gravador antigo
                    if _flusher["app"] is None:      # continuava gravando no meio dos testes seguintes.
                        _flusher["thread"] = None
                        return
                continue
            try:
                with app.app_context():
                    flush_deferred()
            except Exception:       # o gravador nunca morre por causa de um erro de rede
                app.logger.warning("Falha ao gravar a fila em segundo plano.")
    thread = threading.Thread(target=loop, name="gravador", daemon=True)
    _flusher["thread"] = thread
    thread.start()
    atexit.register(_flush_at_exit)


def _flush_at_exit():
    app = _flusher["app"]
    if app is not None:
        try:
            with app.app_context():
                flush_deferred()
        except Exception:
            pass


def flush_deferred():
    """Grava, em uma ida ao banco, tudo que está na fila (inclusive os eventos de visitantes)."""
    import telemetry
    with _defer_lock:
        batch, _deferred[:] = _deferred[:], []
        visits = dict(_visits)
        _visits.clear()
    statements = list(batch)
    for day, (opened, verses) in visits.items():
        statements.append(("""INSERT INTO daily_metrics(day, visits, verses) VALUES (?, ?, ?)
                              ON CONFLICT(day) DO UPDATE SET visits=visits+excluded.visits, verses=verses+excluded.verses""",
                           (day, opened, verses)))
    db = get_db()
    if statements:
        try:
            run_batch(db, statements)
        except Exception:
            with _defer_lock:      # não perde: tenta de novo no próximo ciclo (limitado para não crescer sem fim)
                if len(_deferred) < 2000:
                    _deferred[:0] = batch
                for day, (opened, verses) in visits.items():
                    entry = _visits.setdefault(day, [0, 0]); entry[0] += opened; entry[1] += verses
            raise
    telemetry.flush(db)


# Imagens públicas com endereço fixo (o cartão do versículo): não tocam na sessão, para nunca saírem com Set-Cookie.
# A Cloudflare não guarda em cache uma resposta com Set-Cookie, e a mesma imagem serve a todos os visitantes.
SESSIONLESS_ENDPOINTS = frozenset({"static", "health", "billing.webhook", "fund_connect.webhook", "cartao.image",
                                   "cartao.short_image", "cartao.text_layer"})


def csrf_token():
    """O navegador devolve este valor no formulário para confirmar sua origem."""
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]



def require_cron_token():
    """Libera as rotas do agendador. O token vem no cabeçalho X-Cron-Token, que não entra nos registros
    de acesso; o ?token= antigo continua aceito para não quebrar um agendador já configurado."""
    expected = os.environ.get("CRON_TOKEN", "")
    given = request.headers.get("X-Cron-Token") or request.args.get("token", "")
    if not expected or not secrets.compare_digest(given.encode(), expected.encode()):
        abort(404)

# Rotas que recebem arquivo maior que o teto geral (MAX_CONTENT_LENGTH, 1 MB). A folga cobre o
# envelope do formulário (campos, cabeçalhos das partes) além do próprio arquivo. Os comprovantes
# (fund_proofs.team_page) aceitam um arquivo por envio: PDF até 5 MB ou foto até 15 MB (fund_proofs.read_file).
UPLOAD_LIMITS = {"panel.avatar_upload": 4 * 1024 * 1024 + 64 * 1024, "fund_campaigns.step": 48 * 1024 * 1024 + 64 * 1024,
                 "fund_proofs.team_page": 15 * 1024 * 1024 + 64 * 1024}


def protect_forms():
    """Os webhooks usam a assinatura do provedor (Stripe, Melhor Envio). Os formulários usam o token de sessão.
    Sair dos e-mails (comunidade, oração, versículo, lembrete de leitura) usa o token secreto do link (o clique único do Gmail chega sem sessão)."""
    if request.endpoint in UPLOAD_LIMITS:          # antes de ler o formulário, senão o teto geral já recusa
        request.max_content_length = UPLOAD_LIMITS[request.endpoint]
    if request.method in {"GET", "HEAD", "OPTIONS"} or request.endpoint in ("billing.webhook", "fund_connect.webhook", "shop.melhor_envio_webhook", "social_mail.unsubscribe", "prayer.reminder_off", "panel.verse_mail_off",
                                                                                     "panel.verse_whatsapp_off", "panel.reading_reminder_off"):
        return
    supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    expected = session.get("_csrf", "")
    if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
        abort(400, description="A sessão do formulário expirou. Atualize a página e tente novamente.")


def record_reading(*, opened):
    """Soma totais por dia, sem persistir IP, identificador de tag ou lista de leitores."""
    if has_request_context() and request.environ.get("biblia.health_check"):     # a saúde do mapa (seo.py) não lê
        return
    today = datetime.now(timezone(timedelta(hours=-3))).date().isoformat()
    if current_app.config.get("TESTING") or not current_app.config.get("DEFER_WRITES", True):
        # O incremento acontece dentro do banco para não perder contagens simultâneas.
        write_one("""
            INSERT INTO daily_metrics(day, visits, verses) VALUES (?, ?, 1)
            ON CONFLICT(day) DO UPDATE SET visits=visits+excluded.visits, verses=verses+1
        """, (today, int(opened)))
        return
    with _defer_lock:         # várias aberturas viram uma única gravação por dia
        entry = _visits.setdefault(today, [0, 0])
        entry[0] += int(opened)
        entry[1] += 1
    _ensure_flusher()


def client_ip():
    """IP real de quem pediu. Na Render o tráfego chega pela Cloudflare, que sobrescreve CF-Connecting-IP e True-Client-IP,
    então o cliente não consegue forjá-los. X-Forwarded-For não é usado: a hospedagem apenas acrescenta valores a ele."""
    for name in ("CF-Connecting-IP", "True-Client-IP"):
        value = (request.headers.get(name) or "").strip()
        if value and len(value) <= 45:
            return value
    return request.remote_addr or "?"
