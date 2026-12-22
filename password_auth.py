"""Contas locais por usuário ou e-mail e senha, com cadastro independente do OAuth.

O cadastro público continua em `users` para que favoritos, assinatura e conversas
usem o mesmo ID. Só este módulo lê a tabela privada de credenciais.
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
from time import time
from uuid import uuid4
from urllib.parse import urlsplit

import requests
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.exceptions import ServiceUnavailable, TooManyRequests
from werkzeug.security import check_password_hash, generate_password_hash

import accounts
from core import client_ip, get_db

bp = Blueprint("password_auth", __name__)

# O Werkzeug gera um salt aleatório para cada hash. Fixamos o custo para que
# uma atualização da biblioteca não altere silenciosamente o orçamento do servidor.
HASH_METHOD = "scrypt:32768:8:1"
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(32), method=HASH_METHOD)
WINDOW = 900
LOGIN_BY_ACCOUNT = 10
LOGIN_BY_ADDRESS = 120
SIGNUP_BY_ADDRESS = 12
RENDER_BURST = {"signup":24, "login":120, "recovery":30}
RESET_LIFETIME = 30 * 60
# A resposta pública não espera o provedor de e-mail. A fila tem um limite
# para um pico de solicitações não consumir a memória disponível.
# Cada hash scrypt usa cerca de 32 MiB. Com 16 linhas de atendimento, uma
# rajada de entradas e cadastros passaria dos 512 MB do servidor. Só dois
# hashes rodam ao mesmo tempo; quem espera demais recebe "tente de novo".
HASH_SLOTS = BoundedSemaphore(int(os.getenv("PASSWORD_HASH_SLOTS") or 2))
HASH_WAIT = 15
# Campo que fica invisível para pessoas. Robôs que preenchem tudo o completam.
TRAP_FIELD = "endereco_do_site"
MAIL_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="recuperacao")
MAIL_SLOTS = BoundedSemaphore(16)
LOCAL_PART = re.compile(r"[a-zA-Z0-9!#$%&'*+\/=?^_`{|}~.-]+")
DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def init_password_auth(db):
    """Cria as credenciais e o limitador sem modificar contas Google existentes."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS password_credentials (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            email_key TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS password_limits (
            bucket TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS password_limit_expiration ON password_limits(expires);
    """)


def _email_key(value):
    """Aceita endereços com + e domínios internacionais; a busca ignora caixa."""
    if len(value) > 254 or value.count("@") != 1:
        return None
    local, domain = value.split("@")
    if (len(local) > 64 or not LOCAL_PART.fullmatch(local) or local.startswith(".")
            or local.endswith(".") or ".." in local):
        return None
    try:
        labels = domain.encode("idna").decode("ascii").lower().split(".")
    except UnicodeError:
        return None
    if len(labels) < 2 or not all(DOMAIN_LABEL.fullmatch(label) for label in labels):
        return None
    normalized = f"{local.lower()}@{'.'.join(labels)}"
    return normalized if len(normalized) <= 254 else None


def _username_key(value):
    """O leitor pode usar um nome como 'João Silva' e digitar maiúsculas ao entrar."""
    name = unicodedata.normalize("NFC", value.strip())
    if not 3 <= len(name) <= 32 or not name[0].isalnum():
        return None
    # Uma marca combinante permite acentos escritos como caracteres separados.
    # O SQLite compara ASCII sem diferença de caixa; casefold cuida do Unicode.
    if any(not (char.isalnum() or char in " ._-" or unicodedata.category(char).startswith("M"))
           for char in name[1:]):
        return None
    return " ".join(name.split()).casefold()


def _with_hash_slot(work, *args, **options):
    """Roda um hash caro dentro do limite de memória do servidor."""
    if not HASH_SLOTS.acquire(timeout=HASH_WAIT):
        raise ServiceUnavailable(description="Muitas pessoas entrando ao mesmo tempo. Tente novamente em instantes.")
    try:
        return work(*args, **options)
    finally:
        HASH_SLOTS.release()


def _hash_password(password):
    return _with_hash_slot(generate_password_hash, password, method=HASH_METHOD)


def _password_matches(hashed, password):
    return _with_hash_slot(check_password_hash, hashed, password)


def _cloudflare_ip():
    """IP do visitante quando o pedido passou pela Cloudflare; vazio se não passou."""
    for name in ("CF-Connecting-IP", "True-Client-IP"):
        value = (request.headers.get(name) or "").strip()
        if value and len(value) <= 45:
            return value
    return ""


def _bucket(kind, value):
    """A janela de tentativas armazena uma chave opaca, sem IP ou e-mail em claro."""
    secret = current_app.secret_key
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    return hmac.new(secret, f"{kind}\x00{value}".encode("utf-8"), hashlib.sha256).hexdigest()


def _origin_limits(action, maximum):
    """Distribui o orçamento entre sessões quando a Render compartilha um proxy."""
    if os.environ.get("RENDER") == "true":
        # A sessão assinada separa leitores legítimos. Um teto geral curto
        # limita o custo de gerar hashes e cadastros mesmo com cookies novos.
        limits = [(_bucket(action + "-session", session["_csrf"]), maximum, WINDOW),
                  (_bucket(action + "-service", "render"), RENDER_BURST[action], 60)]
        # Sem um teto por IP, um robô que troca de sessão gasta sozinho o teto
        # geral e trava o cadastro e a entrada de todo mundo.
        address = _cloudflare_ip()
        if address:
            limits.insert(0, (_bucket(action + "-address", address), maximum, WINDOW))
        return limits
    return [(_bucket(action + "-address", client_ip()), maximum, WINDOW)]


def _consume(limits):
    """Reserva a tentativa antes do hash caro, inclusive com vários workers.

    As entradas vencidas são removidas no próximo uso. Requisições bloqueadas
    não estendem a janela. O limite por conta vale inclusive em outra sessão.
    """
    db = get_db()
    now = int(time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM password_limits WHERE expires<=?", (now,))
        for bucket, maximum, _ in limits:
            row = db.execute("SELECT attempts,expires FROM password_limits WHERE bucket=?", (bucket,)).fetchone()
            if row and row["attempts"] >= maximum:
                return max(1, row["expires"] - now)
        for bucket, _, duration in limits:
            db.execute("""INSERT INTO password_limits(bucket,attempts,expires) VALUES(?,1,?)
                          ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1""", (bucket, now + duration))
    return 0


def _limited(seconds):
    error = TooManyRequests(description="Muitas tentativas em pouco tempo. Aguarde alguns minutos e tente novamente.")
    return render_template("error.html", error=error), 429, {"Retry-After":str(seconds)}


def _return_to(endpoint, message, destination, **params):
    """Redireciona depois do POST sem colocar usuários, e-mails ou senhas na URL."""
    flash(message)
    return redirect(url_for(endpoint, next=destination, **params), code=303)


def _start_session(user_id, version):
    """Uma troca de senha muda a versão e invalida sessões de senha mais antigas."""
    accounts._renew_session(entering=True)
    session["user_id"] = user_id
    session.permanent = True
    session["password_version"] = version
    accounts.mark_sign_in("senha")


def _reset_signer():
    """Um contexto de assinatura exclusivo impede usar cookies de login como links."""
    return URLSafeTimedSerializer(current_app.secret_key, salt="recuperacao-senha-v1",
                                  signer_kwargs={"digest_method": hashlib.sha256})


def _mail_settings():
    """Lê os segredos só no servidor. O link usa a origem pública configurada."""
    key = current_app.config.get("RESEND_API_KEY", os.getenv("RESEND_API_KEY", ""))
    sender = current_app.config.get("PASSWORD_EMAIL_FROM", os.getenv("PASSWORD_EMAIL_FROM", ""))
    origin = current_app.config["PUBLIC_BASE_URL"].rstrip("/")
    parsed = urlsplit(origin)
    local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not key or not sender or current_app.config.get("HOMOLOGACAO") or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment or not (parsed.scheme == "https" or local_http)):
        return None
    return key, sender, origin + url_for("password_auth.reset"), origin


PROVIDER_NAMES = {"google": "Google", "facebook": "Facebook"}


def _send_mail(app, key, sender, recipient, subject, body, kind):
    """Entrega pelo Resend. O log diz só o tipo e o resultado, nunca endereço ou link."""
    response = requests.post(
        "https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"},
        json={"from": sender, "to": [recipient], "subject": subject, "text": body},
        timeout=(4, 10), allow_redirects=False,
    )
    receipt = response.json() if response.status_code == 200 else None
    if not isinstance(receipt, dict) or not receipt.get("id"):
        app.logger.warning("E-mail de recuperação sem confirmação do provedor (HTTP %d).", response.status_code)
    else:
        app.logger.warning("Recuperação: e-mail (%s) aceito pelo provedor.", kind)


def _social_reminder(origin, providers):
    """Conta Google/Facebook não tem senha aqui: o e-mail ensina o caminho de volta."""
    names = " ou ".join(PROVIDER_NAMES[p] for p in providers)
    return (f"Recebemos um pedido para redefinir a senha da sua conta na Bíblia de Bolso.\n\n"
            f"Sua conta não usa senha: você entra com o {names}. Para entrar, abra o link abaixo "
            f"e toque no botão {names}:\n\n{origin}/entrar\n\n"
            f"Se você perdeu o acesso à sua conta do {names}, recupere-a pelo próprio {names} "
            f"ou fale conosco pelo canal de atendimento: {origin}/privacidade#contato\n\n"
            "Se você não fez o pedido, pode ignorar esta mensagem.")


def _deliver_if_registered(app, email, settings):
    """Pesquisa e entrega fora da requisição para manter a resposta pública uniforme."""
    try:
        key, sender, base, origin = settings
        with app.app_context():
            # A tabela de credenciais contém apenas cadastros por senha. Uma
            # conta de provedor social pode ter o mesmo e-mail e permanece separada.
            db = get_db()
            row = db.execute("""SELECT p.user_id,p.version,u.email FROM password_credentials p
                                JOIN users u ON u.id=p.user_id
                                WHERE p.email_key=? AND u.auth_provider='password'""", (email,)).fetchone()
            social = [] if row is not None else db.execute(
                """SELECT auth_provider,email FROM users WHERE lower(email)=?
                   AND auth_provider IN ('google','facebook') ORDER BY auth_provider DESC""",
                (email,)).fetchall()
            if row is not None:
                token = _reset_signer().dumps([row["user_id"], row["version"], secrets.token_urlsafe(16)])
                # A comparação aceita variação de caixa no formulário, mas o
                # destinatário conserva a parte local do e-mail original da conta.
                recipient = row["email"].split("@")[0] + "@" + email.split("@")[1]
        if row is None and not social:
            app.logger.warning("Recuperação: pedido para e-mail sem conta.")
            return
        if row is None:
            # O e-mail vai ao endereço confirmado pelo provedor. Só o dono da
            # caixa lê; a tela continua igual para qualquer endereço.
            providers = list(dict.fromkeys(r["auth_provider"] for r in social))
            _send_mail(app, key, sender, social[0]["email"], "Como entrar na sua conta da Bíblia de Bolso",
                       _social_reminder(origin, providers), "conta " + "/".join(providers))
            return
        # O fragmento (#) nunca vai para a URL dos logs HTTP do nosso site.
        # A página coloca o código no formulário e o envia no corpo do POST.
        body = ("Recebemos um pedido para redefinir sua senha na Bíblia de Bolso.\n\n"
                f"{base}#{token}\n\nAbra o link em até 30 minutos. Se precisar digitar o código, "
                f"copie a parte após o sinal #.\n\nSe você não fez o pedido, pode ignorar esta mensagem.")
        _send_mail(app, key, sender, recipient, "Redefina sua senha na Bíblia de Bolso", body, "senha")
    except (requests.RequestException, ValueError, sqlite3.Error):
        # Corpos de respostas, e-mail, token de recuperação e chaves não devem
        # aparecer nos logs. Quem não receber a mensagem pode repetir o pedido.
        app.logger.warning("Falha ao processar o envio de um e-mail de recuperação.")


def _queue_recovery(email, settings):
    """Limita entregas simultâneas e devolve a vaga mesmo quando o envio falha."""
    if not MAIL_SLOTS.acquire(blocking=False):
        return False
    try:
        task = MAIL_POOL.submit(_deliver_if_registered, current_app._get_current_object(), email, settings)
    except RuntimeError:
        MAIL_SLOTS.release()
        return False
    task.add_done_callback(lambda _future: MAIL_SLOTS.release())
    return True


@bp.route("/esqueci-a-senha", methods=["GET", "POST"])
def forgot():
    """Recebe pedidos sem revelar quais endereços possuem uma conta local."""
    settings = _mail_settings()
    if settings is None:
        return render_template("account_recovery.html", reset=False, unavailable=True,
                               error="A recuperação por e-mail está indisponível no momento. "
                                     "Você pode usar o canal de atendimento abaixo."), 503
    if request.method == "GET":
        return render_template("account_recovery.html", reset=False)
    email = _email_key(request.form.get("email", "").strip())
    if not email:
        return render_template("account_recovery.html", reset=False, error="Confira o endereço de e-mail."), 400
    remaining = _consume(_origin_limits("recovery", 20))
    if remaining:
        return _limited(remaining)
    # Aplicamos o mesmo limite de três mensagens por endereço em 15 minutos,
    # inclusive para endereços inexistentes. Uma repetição recebe o mesmo aviso.
    if not _consume([(_bucket("recovery-email", email), 3, WINDOW)]) and not _queue_recovery(email, settings):
        return render_template("account_recovery.html", reset=False,
                               error="O serviço está ocupado. Tente novamente em instantes."), 503
    flash("Se o endereço tiver uma conta, você vai receber um e-mail com o próximo passo. "
          "Confira também a pasta de spam.")
    return redirect(url_for("password_auth.forgot"), code=303)


@bp.route("/redefinir-senha", methods=["GET", "POST"])
def reset():
    """Valida o link e substitui a senha uma única vez, sem abrir uma sessão."""
    if request.method == "GET":
        return render_template("account_recovery.html", reset=True)
    token = request.form.get("token", "").strip()
    invalid = "Este link é inválido, já foi usado ou expirou. Solicite outro link."
    if not token or len(token) > 512:
        return render_template("account_recovery.html", reset=True, error=invalid), 400
    try:
        user_id, version, _nonce = _reset_signer().loads(token, max_age=RESET_LIFETIME)
    except (BadData, TypeError, ValueError):
        return render_template("account_recovery.html", reset=True, error=invalid), 400
    db = get_db()
    credential = db.execute("SELECT password_hash FROM password_credentials WHERE user_id=? AND version=?",
                            (user_id, version)).fetchone()
    if credential is None:
        return render_template("account_recovery.html", reset=True, error=invalid), 400
    password = request.form.get("new_password", "")
    if (not 12 <= len(password) <= 128 or password != request.form.get("repeat_password")
            or _password_matches(credential["password_hash"], password)):
        return render_template("account_recovery.html", reset=True, token=token,
                               error="Use uma senha nova de 12 a 128 caracteres e repita-a nos dois campos."), 400

    # O UPDATE verifica a versão no instante de gravar. Mesmo duas abas com
    # links válidos da mesma conta só conseguem trocar aquela versão uma vez.
    hashed = _hash_password(password)
    with db:
        changed = db.execute("UPDATE password_credentials SET password_hash=?,version=version+1 "
                             "WHERE user_id=? AND version=?", (hashed, user_id, version)).rowcount
        if not changed:
            return render_template("account_recovery.html", reset=True, error=invalid), 400
        db.execute("DELETE FROM password_limits WHERE bucket=?", (_bucket("login-account", f"id:{user_id}"),))
    accounts.forget_user(user_id)
    accounts._renew_session()
    flash("Senha redefinida. Entre com a nova senha para continuar.")
    return redirect(url_for("accounts.login"), code=303)


@bp.post("/auth/senha/cadastro")
def signup():
    """Cria usuário, credencial e aceite juntos. Basta o leitor ter uma sessão CSRF."""
    destination = accounts._safe_destination(request.form.get("next"))
    username = request.form.get("username", "").strip()
    username_key = _username_key(username)
    email = request.form.get("email", "").strip()
    email_key = _email_key(email)
    phone = accounts.normalized_mobile(request.form.get("phone"))
    password = request.form.get("password", "")
    errors = {}
    if not username_key:
        errors["username"] = "Use de 3 a 32 caracteres, começando com uma letra ou número. Espaços, acentos, ponto, hífen e sublinhado são aceitos."
    if not email_key:
        errors["email"] = "Confira o e-mail, por exemplo nome@exemplo.com."
    if not phone:
        errors["phone"] = accounts.PHONE_HINT
    if not 12 <= len(password) <= 128:
        errors["password"] = "Crie uma senha de 12 a 128 caracteres."
    if request.form.get("accept_policies") != "yes":
        errors["accept_policies"] = "Leia e marque o aceite dos termos e da política de privacidade."
    if errors:
        return _signup_problem(errors, 422)
    if request.form.get(TRAP_FIELD):
        # Não gasta o teto geral de cadastros nem calcula hash para um robô.
        return _signup_problem({"wait": "Não foi possível concluir o cadastro. Tente novamente."}, 422)

    # Corrigir um campo não consome o orçamento de cadastros. O limite ainda
    # é reservado antes de calcular o hash caro e antes de gravar o usuário.
    remaining = _consume(_origin_limits("signup", SIGNUP_BY_ADDRESS))
    if remaining:
        minutes = max(1, (remaining + 59) // 60)
        html, status = _signup_problem({"wait": f"Limite temporário de cadastros. Tente novamente em {minutes} min."}, 429)
        return html, status, {"Retry-After": str(remaining)}

    # O identificador interno aleatório cabe na tabela original. Ele não usa
    # o e-mail como prova de identidade e não concede acesso administrativo.
    display_name = request.form.get("name", "").strip()[:200] or username
    hashed = _hash_password(password)
    db = get_db()
    try:
        with db:
            user_id = db.execute("""INSERT INTO users(google_sub,auth_provider,email,name,phone_e164)
                                    VALUES(?,'password',?,?,?)""",
                                 (f"local:{uuid4().hex}", email, display_name, phone)).lastrowid
            db.execute("""INSERT INTO password_credentials(user_id,username,email_key,password_hash)
                          VALUES(?,?,?,?)""", (user_id, username_key, email_key, hashed))
            db.execute("INSERT INTO account_consents(user_id,version) VALUES(?,?)", (user_id, accounts.POLICY_VERSION))
    except sqlite3.IntegrityError as error:
        # Uma corrida entre dois cadastros com os mesmos dados termina aqui.
        # O rollback desfaz também o incremento do contador de contas criadas.
        if error.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise
        return _signup_problem({"conflict": "O nome de usuário ou o e-mail já está cadastrado."}, 409)
    _start_session(user_id, 1)
    return redirect(destination, code=303)


def _signup_problem(errors, status):
    """Mantém os valores de correção só no HTML da resposta, nunca a senha nem o cookie."""
    fields = {name: request.form.get(name, "")[:limit] for name, limit in
              (("username", 32), ("email", 254), ("phone", 32))}
    fields["accept_policies"] = request.form.get("accept_policies") == "yes"
    return render_template("account_access.html", signup=True, signup_values=fields, signup_errors=errors,
                           next_url=accounts._safe_destination(request.form.get("next")),
                           google_ready=bool(accounts._setting("GOOGLE_CLIENT_ID") and
                                             accounts._setting("GOOGLE_CLIENT_SECRET"))), status


@bp.errorhandler(sqlite3.OperationalError)
def temporarily_unavailable(error):
    """Uma falha de transporte do Turso pode deixar o resultado da gravação indeterminado."""
    current_app.logger.warning("Banco indisponível em %s (%s)", request.endpoint,
                               getattr(error, "sqlite_errorname", "transporte"))
    if request.endpoint == "password_auth.signup":
        return _signup_problem({"database": "A confirmação do cadastro está demorando. Tente entrar com seus dados. Se ainda não houver conta, tente o cadastro novamente."}, 503)
    problem = ServiceUnavailable(description="A conexão com o banco está indisponível. Tente novamente em instantes.")
    return render_template("error.html", error=problem), 503


@bp.post("/auth/senha/entrar")
def login():
    """Autentica exclusivamente na credencial local, nunca pelo e-mail do Google."""
    destination = accounts._safe_destination(request.form.get("next"))
    identifier = request.form.get("login", "").strip()
    password = request.form.get("password", "")
    db = get_db()
    if "@" in identifier:
        column, key = "email_key", _email_key(identifier) or ""
    else:
        column, key = "username", _username_key(identifier) or ""
    # Só as duas constantes acima entram no SQL. A entrada da pessoa é sempre
    # um parâmetro. A mesma credencial tem um único limite, mesmo usando o alias.
    user = db.execute(f"""SELECT p.user_id,p.password_hash,p.version,u.disabled,u.phone_e164
                         FROM password_credentials p JOIN users u ON u.id=p.user_id
                         WHERE p.{column}=? AND u.auth_provider='password'""", (key,)).fetchone()
    account_bucket = _bucket("login-account", f"id:{user['user_id']}" if user else f"key:{key}")
    remaining = _consume([(account_bucket, LOGIN_BY_ACCOUNT, WINDOW)] + _origin_limits("login", LOGIN_BY_ADDRESS))
    if remaining:
        return _limited(remaining)
    # Mesmo um usuário inexistente passa pela verificação de um hash válido.
    # Evitamos assim uma resposta rápida que denunciaria quais e-mails existem.
    valid = 0 < len(password) <= 128 and _password_matches(user["password_hash"] if user else DUMMY_HASH, password)
    if not valid or user is None:
        return _return_to("accounts.login", "Usuário, e-mail ou senha incorretos.", destination)
    with db:
        db.execute("DELETE FROM password_limits WHERE bucket=?", (account_bucket,))
        if request.form.get("accept_policies") == "yes":
            db.execute("INSERT OR IGNORE INTO account_consents(user_id,version) VALUES(?,?)",
                       (user["user_id"], accounts.POLICY_VERSION))
        elif user["phone_e164"] and not db.execute("SELECT 1 FROM account_consents WHERE user_id=? AND version=?",
                            (user["user_id"], accounts.POLICY_VERSION)).fetchone():
            return _return_to("accounts.login", "Leia e aceite os documentos atualizados para continuar.", destination, aceite=1)
    _start_session(user["user_id"], user["version"])
    if not user["phone_e164"]:
        return redirect(url_for("accounts.phone", next=destination), code=303)
    if user["disabled"]:
        flash("Os estudos desta conta estão suspensos. Você pode gerenciar a conta e a assinatura.")
        return redirect(url_for("accounts.profile"), code=303)
    return redirect(destination, code=303)


@bp.post("/conta/senha")
@accounts.login_required
def change_password():
    """Exige a senha em uso. A mudança encerra as outras sessões deste login."""
    user = accounts.current_user()
    if user["auth_provider"] != "password":
        abort(403, description="A senha desta conta é gerenciada pelo provedor de login.")
    new = request.form.get("new_password", "")
    old = request.form.get("current_password", "")
    return_path = url_for("accounts.profile")
    if not 12 <= len(new) <= 128 or old == new:
        flash("Escolha uma senha diferente da atual, com 12 a 128 caracteres.")
        return redirect(return_path, code=303)

    bucket = _bucket("change-account", str(user["id"]))
    remaining = _consume([(bucket, LOGIN_BY_ACCOUNT, WINDOW)])
    if remaining:
        return _limited(remaining)
    db = get_db()
    credential = db.execute("SELECT password_hash,version FROM password_credentials WHERE user_id=?", (user["id"],)).fetchone()
    if not credential or not 0 < len(old) <= 128 or not _password_matches(credential["password_hash"], old):
        flash("Confira a sua senha atual.")
        return redirect(return_path, code=303)
    hashed = _hash_password(new)
    with db:
        # A versão impede que duas abas usando a senha antiga substituam uma
        # a alteração da outra. Cada gravação bem-sucedida avança a versão.
        changed = db.execute("""UPDATE password_credentials SET password_hash=?,version=version+1
                                WHERE user_id=? AND version=?""",
                             (hashed, user["id"], credential["version"])).rowcount
        if changed:
            db.execute("DELETE FROM password_limits WHERE bucket=?", (bucket,))
    if changed:
        accounts.forget_user(user["id"])
        _start_session(user["id"], credential["version"] + 1)
        flash("Senha alterada. Os outros dispositivos precisam entrar novamente.")
    else:
        flash("A senha foi alterada em outra sessão. Entre novamente.")
    return redirect(return_path, code=303)
