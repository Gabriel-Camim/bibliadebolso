"""Entrada do bibliadebolso.com. Execute "python app.py" para abrir a versão local."""
import gzip
import hashlib
import os
import re
import secrets
import time
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from dotenv import load_dotenv
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException, NotFound, RequestEntityTooLarge

ROOT = Path(__file__).resolve().parent
# Incremente ao acrescentar uma migração em qualquer init_* abaixo. A versão
# só é registrada após todas as tabelas, colunas e índices ficarem prontos.
# Um banco que já registrou a versão atual pula todas as migrações.
# O 18 já foi gravado no banco do site principal por deploys de 15 e 16/12
# (rede social e modo prévia), então não pode ser reusado. O teste
# tests/test_schema_version.py falha quando o esquema muda sem subir a versão.
SCHEMA_VERSION = 63
# Em produção, as variáveis fornecidas pela hospedagem têm prioridade sobre o .env.
load_dotenv(ROOT / ".env")

# Carregamos os módulos só depois das variáveis locais. Assim um cliente que
# leia a configuração ao ser importado também recebe os valores desta instalação.
import accounts
import ai_context
import caminho
import affiliates
import facebook_auth
import password_auth
import bible_browser
import bible_jump
import bible_notes
import notebook
import bible_search
import billing
import core
import corpus
import journey
import library
import reading_plans
import retrospective
import robots_guard
import scene_time
import seo
import community
import social
import friends
import chat
import achievements
import social_mail
import staging as staging_demo
import donations
import fundraising
import fund_sign
import fund_connect
import fund_campaigns
import fund_states
import fund_page
import fund_give
import fund_refunds
import fund_notices
import fund_talk
import fund_map
import fund_panel
import fund_proofs
import fund_recon
import fund_moderation
import fund_close
import fund_amend
import events
import shop
import study
import admin_panels
import crm
import panel
import plans
import realtime
import telemetry
import voice
import prayer
import gifts
import melhor_envio
import helpme
import notify
import tutorial
import verse_quality
import verse_card
import card_art          # acervo de fundos dos cartões (rotas no blueprint do cartão)
import render_gate
render_gate.tune()        # menos áreas de memória do malloc: o servidor tem 512 MB e 16 threads


CONSENT_COOKIE = "biblia_cookies"          # escolha de cookies (essencial): "essential" ou "preferences"
CONSENT_MAX_AGE = 60 * 60 * 24 * 365

def session_key(directory):
    """Preserva sessões locais após reiniciar. Em produção configure SECRET_KEY."""
    configured = os.getenv("SECRET_KEY")
    if configured:
        return configured
    path = directory / "session.key"
    # A instalação cria este arquivo só uma vez, fora do diretório público.
    if not path.exists():
        with NamedTemporaryFile(dir=directory, mode="w", delete=False, encoding="ascii") as draft:
            draft.write(secrets.token_hex(32))
        try:
            # No Windows, rename falha se o destino já existe. Em sistemas
            # Unix, link oferece essa mesma garantia. Só publicamos a chave completa.
            if os.name == "nt":
                os.rename(draft.name, path)
            else:
                os.link(draft.name, path)
        except FileExistsError:
            pass
        finally:
            Path(draft.name).unlink(missing_ok=True)
    return path.read_text(encoding="ascii").strip()


def render_origin(on_render):
    """Aceita somente o endereço HTTPS que a própria Render atribuiu ao serviço."""
    assigned = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/").lower()
    if on_render and re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com", assigned):
        return assigned
    return ""


def public_origin(configured, assigned):
    """Define o endereço canônico usado nos links públicos de compartilhamento."""
    local = "http://127.0.0.1:5050"
    chosen = (configured or "").strip().rstrip("/")
    if assigned:
        host = (urlsplit(chosen).hostname or "").rstrip(".")
        try:
            loopback = ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost" or host.endswith(".localhost")
        # A URL de desenvolvimento às vezes vem junto na importação do .env.
        # Só a substituímos pela origem HTTPS gerada pela plataforma. Depois
        # de ativar o domínio próprio, a configuração dele terá precedência.
        if not chosen or loopback:
            return assigned
    return chosen or local


def initialize_database(backend):
    """Reaproveita o esquema instalado quando o serviço gratuito volta a acordar."""
    db = core.get_db()
    if backend == "sqlite":
        db.execute("PRAGMA journal_mode=WAL")
    # Olhar o catálogo também funciona na primeira instalação. Um banco que
    # já foi atualizado requer só duas leituras, sem repetir as migrações
    # de cada módulo pela rede a cada reinício.
    has_versions = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='site_schema_versions'"
    ).fetchone()
    if has_versions and db.execute("SELECT 1 FROM site_schema_versions WHERE version=?", (SCHEMA_VERSION,)).fetchone():
        if staging_demo.active():
            staging_demo.seed(db)
            staging_demo.seed_social(db)
        staging_demo.fundraising_on(db)     # só com HOMOLOGACAO=1 e STAGING=1: arrecadação ligada para o dono testar
        return
    db.executescript("""
        CREATE TABLE IF NOT EXISTS site_schema_versions(version INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS daily_metrics(
            day TEXT PRIMARY KEY, visits INTEGER NOT NULL, verses INTEGER NOT NULL);
    """)
    accounts.init_accounts(db)
    reading_plans.init_reading_plans(db)
    password_auth.init_password_auth(db)
    bible_notes.init_notes(db)
    notebook.init(db)
    library.init_library(db)
    billing.init_billing(db)
    study.init_study(db)
    journey.init_journey(db)
    affiliates.init_affiliates(db)
    shop.init_shop(db)
    donations.init_donations(db)
    fundraising.init(db)
    fund_sign.init(db)
    fund_connect.init(db)
    fund_campaigns.init(db)
    fund_states.init(db)
    fund_page.init(db)
    fund_give.init(db)
    fund_refunds.init(db)
    fund_notices.init(db)
    fund_talk.init(db)
    fund_map.init(db)
    fund_panel.init(db)
    fund_proofs.init(db)
    fund_recon.init(db)
    fund_moderation.init(db)
    fund_close.init(db)
    fund_amend.init(db)
    community.init_community(db)
    events.init_events(db)
    melhor_envio.init_oauth(db)
    telemetry.init_telemetry(db)
    crm.init_crm(db)
    plans.init_plans(db)
    panel.init_panel(db)
    import verse_mail
    verse_mail.init(db)
    import reading_reminder
    reading_reminder.init(db)
    gifts.init_gifts(db)
    prayer.init_prayer(db)
    helpme.init_helpme(db)
    notify.init_notify(db)
    social.init_social(db)          # depois do painel: usa o perfil único user_profiles
    friends.init_friends(db)
    achievements.init_achievements(db)   # depois da comunidade: achievement_posts aponta para posts
    social_mail.init(db)
    caminho.init_caminho(db)
    verse_card.init(db)             # receitas do cartão do versículo (endereço curto /c/<código>)
    card_art.init(db)               # acervo de fundos dos cartões (artes prontas, aprovadas uma a uma)
    with db:
        db.execute("INSERT OR IGNORE INTO site_schema_versions(version) VALUES(?)", (SCHEMA_VERSION,))
    if staging_demo.active():
        staging_demo.seed(db)
        staging_demo.seed_social(db)
    staging_demo.fundraising_on(db)         # só com HOMOLOGACAO=1 e STAGING=1: arrecadação ligada para o dono testar


def create_app(config=None):
    """Monta os módulos e permite usar um banco temporário durante os testes."""
    app = Flask(__name__)
    options = config or {}
    private = Path(os.getenv("APP_DATA_DIR") or (ROOT / "instance")).resolve()
    # A Render informa a URL HTTPS do serviço antes mesmo de configurar o domínio.
    # A mesma origem precisa ser usada pelo cookie e pelos retornos dos provedores.
    on_render = os.getenv("RENDER") == "true"
    # Homologação: cópia de ensaio, fora do Google, sem mensagens a clientes e com dados descartáveis.
    staging = os.getenv("HOMOLOGACAO") == "1"
    assigned = render_origin(on_render)
    public_url = public_origin(options.get("PUBLIC_BASE_URL") or os.getenv("PUBLIC_BASE_URL"), assigned)
    # O disco da Render gratuita é temporário. Exigimos o banco remoto nesse
    # ambiente para que uma falha de configuração não crie contas descartáveis.
    backend = options.get("DATABASE_BACKEND") or os.getenv("DATABASE_BACKEND")
    if "DATABASE" in options and "DATABASE_BACKEND" not in options:
        backend = "sqlite"  # Bancos temporários passados pelos testes são locais.
    backend = backend or ("turso" if on_render else "sqlite")
    if backend not in {"sqlite", "turso"}:
        raise ValueError("DATABASE_BACKEND deve ser sqlite ou turso.")
    if staging_demo.active() and backend == "turso":
        # A demonstração da comunidade entra como o dono com um toque: nunca perto de um banco com dados reais.
        raise RuntimeError("STAGING=1 só funciona com banco SQLite local e descartável.")
    secret = options.get("SECRET_KEY") or os.getenv("SECRET_KEY")
    if backend == "sqlite":
        # Uma pasta gravável não prova que ela sobreviverá ao próximo deploy.
        # Em um serviço Render com disco pago, APP_DATA_DIR pode apontar
        # diretamente para o ponto de montagem escolhido no painel.
        if on_render and not staging and not ("DATABASE" in options and options.get("TESTING")):
            if not os.getenv("APP_DATA_DIR") or private == Path(private.anchor) or not private.is_mount():
                raise RuntimeError("No plano Render Free, defina DATABASE_BACKEND=turso. "
                                   "Para SQLite na Render, APP_DATA_DIR deve apontar para o disco montado.")
        private.mkdir(parents=True, exist_ok=True)
        secret = secret or session_key(private)
    elif not secret:
        raise RuntimeError("Configure SECRET_KEY permanente no serviço que usa Turso.")
    app.config.update(
        SECRET_KEY=secret, DATABASE_BACKEND=backend, DATABASE=str(private / "site.sqlite3"),
        TURSO_DATABASE_URL=os.getenv("TURSO_DATABASE_URL", ""),
        TURSO_AUTH_TOKEN=os.getenv("TURSO_AUTH_TOKEN", ""),
        PUBLIC_BASE_URL=public_url, RENDER_SERVICE_ORIGIN=assigned, SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=urlsplit(public_url).scheme == "https",
        SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=60*60*24*30, SESSION_REFRESH_EACH_REQUEST=False, MAX_CONTENT_LENGTH=1024*1024,
        PRIVACY_CONTACT=os.getenv("PRIVACY_CONTACT", ""),
        CONTROLLER_NAME=os.getenv("CONTROLLER_NAME", ""),
        HOMOLOGACAO=staging,
        # READ_AHEAD=0 desliga as leituras adiantadas do banco remoto (saída de emergência; veja core._plan_reads).
        READ_AHEAD=os.getenv("READ_AHEAD", "1") != "0",
    )
    if config:
        app.config.update(config)
        app.config["PUBLIC_BASE_URL"] = public_url
    if backend == "turso" and not all(app.config[k] for k in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN")):
        raise RuntimeError("Configure TURSO_DATABASE_URL e TURSO_AUTH_TOKEN no servidor.")

    # Cada blueprint agrupa páginas de um assunto. A proteção de formulários
    # também cobre as rotas administrativas e as que apagam dados.
    # Primeiro: recusa robôs de treino de IA antes de qualquer outro trabalho e conta o tráfego (já comprimido).
    robots_guard.install(app)
    app.before_request(core.protect_forms)
    app.teardown_appcontext(core.close_db)
    app.jinja_env.globals["csrf_token"] = core.csrf_token

    def csp_nonce():
        """Um valor novo a cada página: só os <script> escritos por nós (que o carregam) podem rodar."""
        if "csp_nonce" not in g:
            g.csp_nonce = secrets.token_urlsafe(16)
        return g.csp_nonce
    app.jinja_env.globals["csp_nonce"] = csp_nonce
    # CSP_MODE=report só avisa no console do navegador; CSP_MODE=off desliga (saída de emergência).
    csp_mode = (options.get("CSP_MODE") or os.getenv("CSP_MODE") or "enforce").strip().lower()
    import bible_narration
    app.jinja_env.globals["narration_on"] = lambda: bool(bible_narration.base_url())
    community.init_app(app)
    staging_demo.init_app(app)
    social.init_app(app)
    friends.init_app(app)
    chat.init_app(app)
    import timeline
    timeline.init_app(app)
    for blueprint in (accounts.bp, facebook_auth.bp, password_auth.bp, billing.bp, study.bp,
                      bible_browser.bp, library.bp, bible_notes.bp, bible_jump.bp, bible_search.bp,
                      reading_plans.bp, reading_plans.legacy, notebook.bp, tutorial.bp, prayer.bp, gifts.bp, helpme.bp, journey.bp, affiliates.bp, shop.bp, donations.bp, fundraising.bp, fund_sign.bp, fund_connect.bp, fund_campaigns.bp, fund_states.bp, fund_page.bp, fund_give.bp, fund_refunds.bp, fund_notices.bp, fund_talk.bp, fund_map.bp, fund_panel.bp, fund_proofs.bp, fund_recon.bp, fund_moderation.bp, fund_amend.bp, community.bp, events.bp, social.bp, friends.bp, social_mail.bp, achievements.bp, staging_demo.bp, ai_context.bp, seo.bp, admin_panels.bp, crm.bp, realtime.bp, plans.bp, panel.bp, caminho.bp, retrospective.bp, verse_card.bp):
        app.register_blueprint(blueprint)
    telemetry.install(app)
    voice.install(app)
    realtime.install(app)
    plans.install(app)
    telemetry.register_filters(app)

    with app.app_context():
        initialize_database(backend)

    # O navegador reaproveita os arquivos públicos entre telas. Cada arquivo leva no endereço
    # a impressão do próprio conteúdo: uma publicação só faz baixar de novo o que mudou nela,
    # e o resto (fontes, imagens, música, estilos) continua vindo do cache do aparelho.
    asset_version = os.getenv("RENDER_GIT_COMMIT", "")[:12]
    app.config["ASSET_VERSION"] = asset_version or "dev"
    # Os pacotes core.css/core.js/night-all.css saem dos arquivos-fonte; se alguém editou um fonte, regrava.
    import assets_build
    assets_build.ensure()
    file_versions = {}

    def file_version(filename):
        """Impressão curta do conteúdo de um arquivo de static/ (lida uma vez por processo).

        Sem RENDER_GIT_COMMIT (desenvolvimento), a data do arquivo também entra na conta: quem edita um arquivo
        com o site rodando recebe o endereço novo sem reiniciar."""
        mtime = None
        if not asset_version and filename in file_versions:
            try:
                mtime = (Path(app.static_folder) / filename).stat().st_mtime_ns
            except (OSError, ValueError):
                mtime = None
            if file_versions[filename][1] != mtime:
                del file_versions[filename]
        if filename not in file_versions:
            stamp = ""
            try:
                root = Path(app.static_folder).resolve()
                path = (root / filename).resolve()
                if path.is_relative_to(root) and path.is_file():
                    stamp = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
                    mtime = path.stat().st_mtime_ns if not asset_version else None
            except (OSError, ValueError):
                stamp = ""
            if stamp and filename.endswith(".css"):
                # A folha de estilo vai ao navegador com o endereço completo (com impressão) de cada fonte e imagem
                # que ela cita; a impressão dela é a do texto já reescrito, então trocar uma imagem renova a folha.
                stamp = hashlib.sha256(linked_css(filename)).hexdigest()[:12]
            if len(file_versions) > 2000:
                file_versions.clear()
            file_versions[filename] = (stamp, mtime)
        return file_versions[filename][0] or asset_version

    css_link = re.compile(r"""url\(\s*(['"]?)([^'")\s]+)\1\s*\)""")
    linked = {}

    def linked_css(filename):
        """O CSS com ?v=<impressão> em cada arquivo local citado em url(...).

        Sem isso a fonte e as imagens do CSS eram baixadas duas vezes (a pré-carga pede o endereço com impressão,
        o CSS pedia sem) e ficavam só um dia no cache do aparelho, em vez de um ano."""
        root = Path(app.static_folder).resolve()
        path = (root / filename).resolve()
        raw = path.read_bytes()
        key = hashlib.sha256(raw).digest()
        hit = linked.get(filename)
        if hit and hit[0] == key and asset_version:
            return hit[1]

        def stamp_link(match):
            target = match.group(2)
            if target.startswith(("data:", "http:", "https:", "/", "#")) or "?" in target:
                return match.group(0)
            try:
                found = (path.parent / target).resolve()
                if not (found.is_relative_to(root) and found.is_file()):
                    return match.group(0)
                version = file_version(found.relative_to(root).as_posix())
            except (OSError, ValueError):
                return match.group(0)
            return f"url({match.group(1)}{target}?v={version}{match.group(1)})" if version else match.group(0)
        text = css_link.sub(stamp_link, raw.decode("utf-8")).encode("utf-8")
        if len(linked) > 300:
            linked.clear()
        linked[filename] = (key, text)
        return text

    @app.url_defaults
    def version_static_assets(endpoint, values):
        # Também sem RENDER_GIT_COMMIT (o site rodando no computador): sem a impressão no endereço, o service
        # worker serviria para sempre a cópia antiga de um arquivo que mudou. Os cabeçalhos de cache longo
        # continuam só na publicação (veja response_headers).
        if endpoint == "static" and values.get("filename"):
            version = file_version(values["filename"])
            if version:
                values.setdefault("v", version)

    def draw_verse(opened):
        """Emite o recibo do sorteio junto com o texto que o leitor vai ver."""
        verse = verse_quality.random_presentable(session.get("last_verse"))
        session["last_verse"] = verse["id"]
        core.record_reading(opened=opened)
        # Para um leitor já autenticado, o recibo comprova de qual sorteio
        # veio o favorito e a hora em que a leitura foi gerada.
        return verse, library.record_draw(verse)

    def draw_marks_query(verse):
        owner = accounts.current_user()["id"]
        key = bible_notes.quick_key(verse["book_code"], verse["chapter"], verse["start_verse"], verse["end_verse"])
        return ("""SELECT EXISTS(SELECT 1 FROM library_favorites WHERE user_id=? AND verse_id=?),
                          EXISTS(SELECT 1 FROM bible_notes WHERE user_id=? AND request_id=?)""", (owner, verse["id"], owner, key))

    def draw_marks(verse, receipt):
        """Lê os dois estados privados da folha em uma só viagem ao Turso."""
        if not receipt:
            return False, False
        owner = accounts.current_user()["id"]
        key = bible_notes.quick_key(verse["book_code"], verse["chapter"],
                                   verse["start_verse"], verse["end_verse"])
        flags = core.get_db().execute("""
            SELECT EXISTS(SELECT 1 FROM library_favorites WHERE user_id=? AND verse_id=?),
                   EXISTS(SELECT 1 FROM bible_notes WHERE user_id=? AND request_id=?)
        """, (owner, verse["id"], owner, key)).fetchone()
        return bool(flags[0]), bool(flags[1])

    def bookmark_index_url(verse):
        """Abre a aba de marca-páginas junto ao capítulo que originou a fita."""
        return url_for("bible.chapter", book_code=verse["book_code"], chapter=verse["chapter"],
                       versiculo=verse["start_verse"], indice="notas", _anchor="indice-biblico")

    @app.get("/saude")
    def health():
        """A hospedagem confere a conexão SQLite sem contar uma visita ou sortear um verso."""
        ready = core.get_db().execute("SELECT 1 FROM account_totals WHERE id=1").fetchone()
        return ("ok", 200) if ready else ("indisponível", 503)

    @app.get("/")
    def reader():
        # A tag NFC contém somente a URL. O servidor sorteia a cada abertura.
        if request.method == "HEAD":
            return "", 200
        resume = session.pop("saved_reading", None)
        user = accounts.current_user()
        today = journey.today().isoformat()
        daily = False
        if resume and user and user["id"] == resume[0]:
            verse, receipt = corpus.verse_by_id(resume[1]), resume[2]
        elif session.get("daily_seen") != today:
            # Início e Hoje são uma tela só: a primeira abertura do dia mostra o versículo do dia (o mesmo
            # para todos e o que o chaveiro promete); as aberturas seguintes e "Novo versículo" sorteiam.
            verse, daily = journey.daily_verse(), True
            session["daily_seen"] = today
            session["last_verse"] = verse["id"]
            core.record_reading(opened=True)
            receipt = library.record_draw(verse)
        else:
            verse, receipt = draw_verse(opened=True)
        daily = daily or verse["id"] == journey.daily_verse()["id"]
        # As marcas da folha viajam junto com o painel de Hoje: uma ida só ao banco.
        marks_query = draw_marks_query(verse) if receipt else None
        panel = journey.hoje_context(user, extra=[marks_query] if marks_query else ())
        if marks_query and panel["extra_rows"]:
            flags = panel["extra_rows"][0].fetchone()
            saved, bookmarked = bool(flags[0]), bool(flags[1])
        else:
            saved, bookmarked = draw_marks(verse, receipt)
        period = scene_time.period()
        return render_template("reader.html", verse=verse, draw_token=receipt, saved=saved,
                               bookmarked=bookmarked, bookmark_index_url=bookmark_index_url(verse),
                               period=period, scene_label=scene_time.LABELS[period],
                               scene_labels=scene_time.LABELS, is_daily=daily, moods=journey.MOODS,
                               prayer=journey.daily_prayer(), **panel)

    @app.post("/leitor/novo")
    def next_verse():
        verse, receipt = draw_verse(opened=False)
        saved, bookmarked = draw_marks(verse, receipt)
        return jsonify(text=verse["text"], reference=verse["reference"], verse_id=verse["id"],
                       is_daily=verse["id"] == journey.daily_verse()["id"],
                       saved=saved, bookmarked=bookmarked, draw_token=receipt,
                       book=verse["book_code"], chapter=verse["chapter"], start_verse=verse["start_verse"],
                       bookmark_index_url=bookmark_index_url(verse),
                       bible_url=url_for("bible.locate", verse_id=verse["id"]),
                       annotate_url=url_for("bible.annotate", verse_id=verse["id"]),
                       gift_url=url_for("gifts.create", v=verse["id"]),
                       card_url=url_for("cartao.page", verse_id=verse["id"]),
                       study_url=url_for("study.start", verse_id=verse["id"]))

    @app.get("/sobre")
    @app.get("/privacidade")
    @app.get("/termos")
    def information():
        return render_template("information.html", page=request.path.strip("/"))

    @app.post("/cookies")
    def cookies():
        # A leitura mantém contadores anônimos. Só a preferência de aparência
        # usa armazenamento opcional, habilitado após escolha explícita.
        choice = request.form.get("choice")
        if choice not in {"essential", "preferences"}:
            abort(400)
        session["cookie_choice"] = choice
        target = request.form.get("back", "/")
        # Voltamos só a um caminho deste site (nunca a outro domínio).
        safe = (target.startswith("/") and not target.startswith("//") and "\\" not in target
                and len(target) <= 300 and not any(ord(ch) < 32 for ch in target))
        if request.accept_mimetypes.best == "application/json":
            response = jsonify(choice=choice)
        else:
            response = redirect(target if safe else "/")
        # A sessão de quem não tem conta acaba ao fechar o navegador; a escolha fica guardada por 12 meses.
        response.set_cookie(CONSENT_COOKIE, choice, max_age=CONSENT_MAX_AGE, path="/", samesite="Lax",
                            secure=app.config["SESSION_COOKIE_SECURE"], httponly=True)
        return tutorial.sync_preference_cookie(response)

    @app.before_request
    def restore_cookie_choice():
        # Recupera a escolha guardada quando a sessão é nova (navegador reaberto).
        # Arquivos estáticos e imagens públicas (cartão) ficam de fora para continuarem sem Set-Cookie e cacheáveis.
        if request.endpoint not in core.SESSIONLESS_ENDPOINTS and "cookie_choice" not in session:
            saved = request.cookies.get(CONSENT_COOKIE)
            if saved in {"essential", "preferences"}:
                session["cookie_choice"] = saved

    compressible = ("text/html", "text/css", "application/javascript", "text/javascript", "application/json",
                    "image/svg+xml", "application/manifest+json", "text/plain")
    squeezed = {}

    @app.after_request
    def compress(response):
        # gzip reduz páginas e arquivos de estilo em 70-85 %; no celular isso é a maior parte da espera.
        if (response.status_code != 200 or response.is_streamed and not response.direct_passthrough
                or "Content-Encoding" in response.headers or "gzip" not in request.headers.get("Accept-Encoding", "")
                or not (response.mimetype or "").startswith(compressible) and response.mimetype not in compressible):
            return response
        response.headers.add("Vary", "Accept-Encoding")
        key = None
        if request.endpoint == "static":
            key = (request.path, response.headers.get("ETag"))
            if key[1] and key in squeezed:
                response.direct_passthrough = False
                response.set_data(squeezed[key])
                response.headers["Content-Encoding"] = "gzip"
                return response
        response.direct_passthrough = False
        raw = response.get_data()
        if len(raw) < 600:
            return response
        packed = gzip.compress(raw, compresslevel=6 if key else 4, mtime=0)
        if key and key[1]:
            if len(squeezed) > 300:
                squeezed.clear()
            squeezed[key] = packed
        response.set_data(packed)
        response.headers["Content-Encoding"] = "gzip"
        return response

    @app.before_request
    def start_clock():
        g.started_at = time.perf_counter()

    @app.after_request
    def server_timing(response):
        # Só o dono do site recebe: tempo do servidor e idas ao banco de cada página, para medir a produção
        # (aba Rede do navegador, coluna "Server Timing"). Ninguém mais vê esses números.
        started = g.get("started_at")
        user = getattr(g, "user", None)
        # Na homologação (dados de ensaio, sem login do Google) vale para qualquer conta aberta.
        allowed = accounts._is_owner(user) or bool(user is not None and app.config.get("HOMOLOGACAO"))
        if started is not None and request.endpoint != "static" and allowed:
            parts = [f"app;dur={(time.perf_counter() - started) * 1000:.0f}"]
            trips = getattr(g.get("db"), "trips", None)
            if trips is not None:
                parts.append(f'db;desc="{trips} idas ao banco"')
                # Cada ida com quem a pediu e quanto demorou: diz o que cortar primeiro.
                for i, (origin, ms) in enumerate(getattr(g.get("db"), "trip_log", ())):
                    parts.append(f'db{i + 1};dur={ms:.0f};desc="{origin}"')
            response.headers["Server-Timing"] = ", ".join(parts)
        return response

    @app.after_request
    def response_headers(response):
        # O navegador deve pedir um novo versículo após o refresh e não deve
        # guardar uma cópia em cache das páginas privadas.
        if request.endpoint != "static":
            # Só respostas que se declaram públicas (mapa de páginas, imagens da loja) mantêm o cache que pediram.
            kept = response.headers.get("Cache-Control", "")
            # Fotos de perfil: o endereço leva ?v=<versão da foto>, então o navegador pode guardar a imagem (só nele,
            # "private") em vez de pedi-la de novo a cada página. Trocar a foto muda o endereço.
            face = request.endpoint in ("social.photo", "panel.avatar") and response.status_code == 200 and "max-age" in kept
            # Quem já pediu no-store (páginas com código secreto no endereço, como a volta do pagamento) fica assim.
            if "public" not in kept and not face and "no-store" not in kept:
                # Visitante sem conta: a página pode ficar na memória do navegador para o "voltar"
                # (mantém a rolagem), mas é sempre conferida de novo ao abrir ou recarregar e nunca
                # fica guardada em servidores no caminho. Com conta aberta, nada fica guardado.
                anonymous_page = (request.method == "GET" and response.status_code == 200
                                  and response.mimetype == "text/html" and getattr(g, "user", None) is None)
                response.headers["Cache-Control"] = "private, no-cache" if anonymous_page else "no-store"
        elif response.status_code in (200, 206, 304) and asset_version:       # 206: o navegador pede o áudio aos pedaços (Range)
            if request.args.get("v") == file_version((request.view_args or {}).get("filename", "")):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif request.path.endswith((".png", ".jpg", ".ttf", ".woff2", ".webp", ".svg", ".webmanifest", ".m4a", ".mp3")):
                response.headers["Cache-Control"] = "public, max-age=86400"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if csp_mode != "off" and response.mimetype == "text/html" and "Content-Security-Policy" not in response.headers:
            # Política de conteúdo: scripts só os do próprio site ou os que levam o nonce desta página. Um texto
            # malicioso que escape de algum filtro não consegue rodar código nem mandar a sessão para outro lugar.
            # Estilos embutidos continuam aceitos (o site usa style="" em vários pontos); imagens, áudio e conexões
            # aceitam https (CDN do áudio, mapas, OpenAI/ElevenLabs ao vivo). blob: cobre os workers do mapa e da voz.
            nonce = g.get("csp_nonce")
            policy = "; ".join((
                "default-src 'self'",
                "script-src 'self' blob: 'inline-speculation-rules'" + (f" 'nonce-{nonce}'" if nonce else ""),
                "style-src 'self' 'unsafe-inline'",
                "img-src 'self' data: blob: https:",
                "media-src 'self' data: blob: https:",
                "font-src 'self' data:",
                "connect-src 'self' https: wss:",
                "worker-src 'self' blob:",
                "child-src 'self' blob:",
                "frame-src 'self' https:",
                "object-src 'none'",
                "base-uri 'self'",
                "frame-ancestors 'none'",
            ))
            response.headers["Content-Security-Policy-Report-Only" if csp_mode == "report" else "Content-Security-Policy"] = policy
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
        if app.config.get("HOMOLOGACAO"):
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self), payment=(), usb=()")
        if app.config["SESSION_COOKIE_SECURE"] or request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=15552000")   # 180 dias, sem includeSubDomains
        return response

    @app.after_request
    def link_css_assets(response):
        # Registrado por último, roda primeiro: o texto reescrito ainda passa pelos cabeçalhos e pelo gzip.
        if request.endpoint == "static" and response.status_code == 200 and response.mimetype == "text/css":
            filename = (request.view_args or {}).get("filename", "")
            try:
                body = linked_css(filename)
            except (OSError, ValueError, UnicodeDecodeError):
                return response
            response.direct_passthrough = False
            response.set_data(body)
            response.set_etag(hashlib.sha256(body).hexdigest()[:16])
            response.make_conditional(request)
        return response

    @app.errorhandler(OverflowError)
    def number_too_large(error):
        return readable_error(NotFound())

    @app.errorhandler(RequestEntityTooLarge)
    def upload_too_large(error):
        if request.endpoint == "panel.avatar_upload":        # foto de celular grande: volta ao perfil com o motivo
            flash("A foto passa de 4 MB. Escolha uma menor ou tire um print dela.")
            return redirect(url_for("panel.profile_edit"), code=303)
        if request.endpoint == "fund_campaigns.step":           # fotos ou orçamento da campanha: volta à etapa com o limite
            flash("Os arquivos passam do limite deste envio (15 MB cada foto, 48 MB no total). Envie menos de uma vez.")
            return redirect(request.full_path.rstrip("?"), code=303)
        if (request.endpoint or "").startswith("social."):   # fotos da comunidade: volta ao formulário dizendo o limite
            flash("As imagens passam do limite deste envio (15 MB cada, 48 MB no total). Escolha arquivos menores.")
            return redirect(request.full_path.rstrip("?"), code=303)
        return readable_error(error)

    @app.errorhandler(HTTPException)
    def readable_error(error):
        # Pedido feito por script (fetch): responde curto e em JSON. Antes ia a página de erro inteira (18 kB),
        # que o script não sabia ler, e a pessoa via só "tente de novo" em vez do motivo.
        if request.headers.get("Sec-Fetch-Dest") == "empty" and "text/html" not in request.headers.get("Accept", ""):
            reason = error.description if error.description != type(error).description else ""
            return jsonify(ok=False, message=reason or "Não foi possível continuar.", status=error.code), error.code
        return render_template("error.html", error=error), error.code

    return app


def warm_up(app):
    """Aquece, antes do primeiro visitante, o que seria resolvido na primeira requisição."""
    import threading

    def work():
        try:
            with app.app_context():
                import daily_verses
                daily_verses.daily_refs()      # ~350 consultas ao texto bíblico, uma vez só por processo
        except Exception:
            app.logger.warning("Aquecimento incompleto.")
    threading.Thread(target=work, name="aquecimento", daemon=True).start()


def serve_site():
    """Inicia o mesmo servidor usado no PowerShell e na Render."""
    from waitress import serve
    on_render = os.getenv("RENDER") == "true"
    # O proxy da Render conecta pela interface pública do contêiner. No PC,
    # o padrão é restrito ao próprio computador, salvo configuração explícita.
    host = "0.0.0.0" if on_render else (os.getenv("BIND_HOST") or "127.0.0.1")
    port = int(os.getenv("PORT") or ("10000" if on_render else "5050"))
    print(f"Servidor escutando em {host}:{port}", flush=True)
    app = create_app()
    warm_up(app)
    serve(app, host=host, port=port, threads=int(os.getenv("WEB_THREADS") or 16), connection_limit=200,
          channel_timeout=60, cleanup_interval=10)


if __name__ == "__main__":
    serve_site()
