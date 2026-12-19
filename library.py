"""Biblioteca pessoal de leituras. O acervo bíblico público continua em corpus.py.

Um favorito representa uma passagem. O histórico, quando autorizado, representa
cada sorteio ou abertura. Assim, sortear duas vezes o mesmo texto mantém dois
horários, mas não duplica o marcador na lista de favoritos.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from time import time

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer

from accounts import current_user, login_required
from core import defer_write, csrf_token, get_db, query_many, write_one
from corpus import BOOKS, verse_by_id


bp = Blueprint("library", __name__, url_prefix="/biblioteca")
PAGE_SIZE = 20
DRAW_LIFETIME = 7 * 24 * 60 * 60
BRASILIA = timezone(timedelta(hours=-3))


def init_library(db):
    """Inicialização aditiva. Excluir a conta remove também toda a biblioteca."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS library_history_consent (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            accepted_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS library_history (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            verse_id INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('draw','browse')),
            occurred_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS library_recent ON library_history(user_id, occurred_at DESC, id DESC);
        CREATE TABLE IF NOT EXISTS library_favorites (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            verse_id INTEGER NOT NULL,
            saved_at INTEGER NOT NULL,
            drawn_at INTEGER,
            PRIMARY KEY (user_id, verse_id)
        );
        CREATE INDEX IF NOT EXISTS library_recent_favorites ON library_favorites(user_id, saved_at DESC, verse_id DESC);
    """)


def _record(verse_id, kind, when):
    """Somente contas ativas com o histórico habilitado gravam eventos privados."""
    user = current_user()
    if user is None or user["disabled"]:
        return
    # Uma única instrução confere o aceite e registra a leitura. A cláusula
    # adicional evita aberturas seguidas da mesma passagem, inclusive entre abas.
    sql = """INSERT INTO library_history(user_id,verse_id,kind,occurred_at)
             SELECT user_id, ?, ?, ? FROM library_history_consent WHERE user_id=?"""
    args = (verse_id, kind, when, user["id"])
    if kind == "browse":
        sql += """ AND NOT coalesce((SELECT kind='browse' AND verse_id=?
                    FROM library_history WHERE user_id=?
                    ORDER BY occurred_at DESC,id DESC LIMIT 1), 0)"""
        args += (verse_id, user["id"])
    defer_write(sql, args)       # o histórico não precisa atrasar a abertura da página


def _signer():
    """Usa a chave da aplicação e uma finalidade própria para assinar o sorteio."""
    return URLSafeTimedSerializer(current_app.secret_key, salt="biblioteca.sorteio.v1")


def _session_fingerprint():
    """Vincula o recibo à sessão sem incluir nele o próprio token de formulário.

    O login Google renova a sessão e o token CSRF. Assim, o recibo perde a
    validade ao sair, inclusive se a mesma pessoa voltar a entrar em outra aba.
    """
    return hashlib.sha256(csrf_token().encode("ascii")).hexdigest()


def record_draw(verse):
    """Gera comprovante apenas se a pessoa já estava conectada ao sortear."""
    user = current_user()
    if user is None or user["disabled"]:
        return None
    when = int(time())
    _record(verse["id"], "draw", when)
    return _signer().dumps([verse["id"], when, user["id"], _session_fingerprint()])


def record_browsed(verse_id):
    """Registra a passagem selecionada no navegador, separada do sorteio."""
    _record(verse_id, "browse", int(time()))


def _decode_draw(token):
    """Recusa comprovantes modificados, vencidos ou emitidos para outra conta."""
    try:
        verse_id, when, owner, fingerprint = _signer().loads(token, max_age=DRAW_LIFETIME)
    except (BadData, TypeError, ValueError):
        abort(400, description="O link deste sorteio expirou ou é inválido. Abra novamente a leitura.")
    if owner != current_user()["id"] or not secrets.compare_digest(fingerprint, _session_fingerprint()):
        abort(404)
    return verse_id, when


def is_favorite(verse_id):
    """Consulta o marcador somente no perfil identificado pela sessão."""
    user = current_user()
    if user is None:
        return False
    return get_db().execute("SELECT 1 FROM library_favorites WHERE user_id=? AND verse_id=?",
                            (user["id"], verse_id)).fetchone() is not None


def _save(verse_id, drawn_at=None):
    """Salva uma só vez. Duplo clique e reenvio mantêm as datas do marcador."""
    db = get_db()
    # Um verso marcado pelo navegador pode receber a data quando for sorteado.
    # Se já havia uma data escolhida, preservamos a primeira.
    with db:
        db.execute("""
            INSERT INTO library_favorites(user_id,verse_id,saved_at,drawn_at) VALUES(?,?,?,?)
            ON CONFLICT(user_id,verse_id) DO UPDATE SET drawn_at=COALESCE(drawn_at,excluded.drawn_at)
        """, (current_user()["id"], verse_id, int(time()), drawn_at))
    message = "Versículo salvo nos favoritos."
    # O leitor com JavaScript fica na mesma posição. Só confirma o marcador
    # depois do commit, inclusive quando duas abas salvam o mesmo versículo.
    if request.accept_mimetypes.best == "application/json":
        return jsonify(saved=True, verse_id=verse_id, message=message)
    flash(message, "toast")
    # Sem JavaScript, voltamos à origem por GET. Na página inicial, guardamos
    # o recibo por uma única requisição para não sortear outro texto ao voltar.
    if request.endpoint == "library.favorite_draw":
        session["saved_reading"] = [current_user()["id"], verse_id, request.form["draw_token"]]
        destination = url_for("reader")
    elif request.endpoint == "library.favorite_entry":
        destination = url_for("library.index", aba="historico", pagina=max(1, request.form.get("pagina",1,type=int)))
    else:
        destination = url_for("bible.locate", verse_id=verse_id)
    return redirect(destination, code=303)


@bp.after_request
def private_response(response):
    """Páginas privadas não devem permanecer em caches compartilhados."""
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@bp.app_template_filter("library_date")
def library_date(timestamp):
    """Persistimos segundos UTC. A interface identifica explicitamente o fuso."""
    return datetime.fromtimestamp(timestamp, BRASILIA).strftime("%d/%m/%Y às %H:%M:%S")


@bp.get("")
@login_required
def index():
    """A listagem já nasce limitada ao titular. Buscamos o texto no acervo oficial."""
    tab = request.args.get("aba", "tudo")
    if tab not in {"tudo", "favoritos", "historico"}:
        abort(404)
    db = get_db()
    user_id = current_user()["id"]
    if tab == "tudo":
        filled, empty = overview(db, current_user())
        return render_template("library.html", tab=tab, sections=filled, invites=empty, entries=[], page=1,
                               has_more=False, history_enabled=False)
    # Validamos a página antes do OFFSET, inclusive para URLs editadas à mão.
    page = request.args.get("pagina", default=1, type=int)
    if page < 1 or page > 1_000_000_000:
        abort(404)
    if tab == "favoritos":
        query = """SELECT verse_id, saved_at, drawn_at FROM library_favorites
                   WHERE user_id=? ORDER BY saved_at DESC,verse_id DESC LIMIT ? OFFSET ?"""
    else:
        query = """SELECT h.id,h.verse_id,h.occurred_at,h.kind,f.verse_id IS NOT NULL AS favorite
                   FROM library_history h LEFT JOIN library_favorites f
                   ON f.verse_id=h.verse_id AND f.user_id=h.user_id
                   WHERE h.user_id=? ORDER BY h.occurred_at DESC,h.id DESC LIMIT ? OFFSET ?"""
    # Uma linha adicional informa se existe página seguinte sem contar toda a tabela.
    row_cursor, consent_cursor = query_many(db, [(query, (user_id, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)),
                                                 ("SELECT 1 FROM library_history_consent WHERE user_id=?", (user_id,))])
    rows = row_cursor.fetchall()
    entries = [dict(row, verse=verse_by_id(row["verse_id"])) for row in rows[:PAGE_SIZE]]
    consent = consent_cursor.fetchone()
    return render_template("library.html", tab=tab, entries=entries, page=page,
                           has_more=len(rows) > PAGE_SIZE, history_enabled=bool(consent))


@bp.post("/favoritos")
def favorite_draw():
    """No leitor, tanto o sorteio quanto o salvamento exigem a mesma sessão."""
    if not current_user() or current_user()["disabled"]:
        abort(403)
    token = request.form.get("draw_token", "")
    verse_id, when = _decode_draw(token)
    return _save(verse_id, when)


@bp.post("/favoritos/versiculo/<int:verse_id>")
def favorite_verse(verse_id):
    """O navegador pode marcar uma referência sem inventar a data de um sorteio."""
    if not current_user() or current_user()["disabled"]:
        abort(403)
    verse = verse_by_id(verse_id)
    if not verse or not verse["text"]:
        abort(404)
    return _save(verse_id)


@bp.post("/historico/<int:entry_id>/favoritar")
@login_required
def favorite_entry(entry_id):
    """O horário de geração pertence ao evento escolhido, mesmo em leituras repetidas."""
    row = get_db().execute("SELECT verse_id,kind,occurred_at FROM library_history WHERE id=? AND user_id=?",
                           (entry_id, current_user()["id"])).fetchone()
    if not row:
        abort(404)
    return _save(row["verse_id"], row["occurred_at"] if row["kind"] == "draw" else None)


@bp.post("/favoritos/<int:verse_id>/excluir")
@login_required
def remove_favorite(verse_id):
    """O filtro de usuário é obrigatório mesmo quando duas pessoas marcam o mesmo verso."""
    db = get_db()
    with db:
        db.execute("DELETE FROM library_favorites WHERE user_id=? AND verse_id=?", (current_user()["id"], verse_id))
    flash("Marcador removido dos seus favoritos.")
    return redirect(url_for("library.index", aba="favoritos"), code=303)


@bp.post("/historico/preferencia")
@login_required
def history_preference():
    """O histórico é opcional. Desativar também apaga o que havia sido registrado."""
    choice = request.form.get("choice")
    if choice not in {"enable", "disable"}:
        abort(400)
    user = current_user()
    db = get_db()
    with db:
        if choice == "enable":
            if user["disabled"]:
                abort(403)
            db.execute("INSERT OR IGNORE INTO library_history_consent(user_id,accepted_at) VALUES(?,?)",
                       (user["id"], int(time())))
        else:
            db.execute("DELETE FROM library_history_consent WHERE user_id=?", (user["id"],))
            db.execute("DELETE FROM library_history WHERE user_id=?", (user["id"],))
    flash("Histórico ativado para as próximas leituras." if choice == "enable" else "Histórico apagado e desativado.")
    return redirect(url_for("library.index", aba="historico"), code=303)


@bp.post("/historico/limpar")
@login_required
def clear_history():
    """Preserva a preferência de registro e os favoritos ao limpar o histórico."""
    db = get_db()
    with db:
        db.execute("DELETE FROM library_history WHERE user_id=?", (current_user()["id"],))
    flash("Seu histórico de leitura foi apagado.")
    return redirect(url_for("library.index", aba="historico"), code=303)


# ───────── visão geral: tudo o que a pessoa guardou e fez, por tipo ─────────
# Cada seção mostra a contagem real, até OVERVIEW_ITEMS itens recentes e o
# endereço da página dona daquele conteúdo. As leituras vão todas juntas em
# query_many (uma viagem no Turso) e cada uma é limitada ao titular da sessão.
OVERVIEW_ITEMS = 3


def _epoch(value):
    """Segundos UTC a partir de inteiro, 'AAAA-MM-DD' ou 'AAAA-MM-DD HH:MM:SS'."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace("T", " ")[:19]
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            moment = datetime.strptime(text, pattern)
        except ValueError:
            continue
        # As datas sem hora são dias de Brasília; as com hora vêm de CURRENT_TIMESTAMP (UTC).
        zone = BRASILIA if pattern == "%Y-%m-%d" else timezone.utc
        return int(moment.replace(tzinfo=zone).timestamp())
    return 0


def _clip(text, limit=120):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip(" ,.;:") + "…"


@bp.app_template_filter("library_when")
def library_when(timestamp):
    """Data curta para a visão geral: hoje, ontem ou dia/mês (com ano se for outro)."""
    if not timestamp:
        return ""
    moment = datetime.fromtimestamp(timestamp, BRASILIA)
    today = datetime.now(BRASILIA).date()
    if moment.date() == today:
        return "hoje"
    if moment.date() == today - timedelta(days=1):
        return "ontem"
    return moment.strftime("%d/%m" if moment.year == today.year else "%d/%m/%Y")


def _community_on():
    try:
        import community
        return community.visible()
    except Exception:       # comunidade fora do ar não derruba a biblioteca
        return False


def overview(db, user):
    """Seções da aba Tudo, da mais usada recentemente para a menos; vazias à parte."""
    import friends
    import notebook_html
    from achievements import medal
    from reading_plans import PLANS
    uid = user["id"]
    limit = OVERVIEW_ITEMS
    community_on = _community_on()
    today_brt = datetime.now(BRASILIA).date().isoformat()
    statements = {
        "fav_n": ("SELECT count(*), max(saved_at) FROM library_favorites WHERE user_id=?", (uid,)),
        "fav": ("""SELECT verse_id, saved_at, drawn_at FROM library_favorites WHERE user_id=?
                   ORDER BY saved_at DESC, verse_id DESC LIMIT ?""", (uid, limit)),
        "note_n": ("SELECT count(*), max(updated_at) FROM bible_notes WHERE user_id=?", (uid,)),
        "note": ("""SELECT id, book, chapter, start_verse, end_verse, title, body, excerpt, color, updated_at
                    FROM bible_notes WHERE user_id=? ORDER BY updated_at DESC, id DESC LIMIT ?""", (uid, limit)),
        "page_n": ("SELECT count(*), max(updated) FROM notebook_pages WHERE user_id=?", (uid,)),
        "page": ("""SELECT id, title, about, substr(content, 1, 1200) AS content, updated FROM notebook_pages
                    WHERE user_id=? ORDER BY updated DESC, id DESC LIMIT ?""", (uid, limit)),
        "trail_days": ("SELECT plan_slug, count(*) FROM reading_plan_days WHERE user_id=? GROUP BY plan_slug", (uid,)),
        "trail_last": ("""SELECT substr(ref, 1, instr(ref, ':') - 1), max(day) FROM journey_events
                          WHERE user_id=? AND kind='plan_day' GROUP BY 1""", (uid,)),
        "trail_notes": ("SELECT plan_slug, count(*) FROM trail_notes WHERE user_id=? AND body<>'' GROUP BY plan_slug", (uid,)),
        "memo_n": ("""SELECT count(*), coalesce(sum(box>=5),0), coalesce(sum(due_day<=?),0), max(added_day)
                      FROM memo_cards WHERE user_id=?""", (today_brt, uid)),
        "memo": ("""SELECT verse_id, box, due_day FROM memo_cards WHERE user_id=?
                    ORDER BY added_day DESC, verse_id DESC LIMIT ?""", (uid, limit)),
        "study_n": ("""SELECT count(*), max(updated_at) FROM study_chats c WHERE c.user_id=?
                       AND EXISTS(SELECT 1 FROM study_turns t WHERE t.chat_id=c.id)""", (uid,)),
        "study": ("""SELECT c.id, c.reference, c.updated_at,
                            (SELECT substr(t.question,1,140) FROM study_turns t WHERE t.chat_id=c.id ORDER BY t.id LIMIT 1) AS question,
                            (SELECT count(*) FROM study_turns t WHERE t.chat_id=c.id) AS turns
                     FROM study_chats c WHERE c.user_id=? AND EXISTS(SELECT 1 FROM study_turns t WHERE t.chat_id=c.id)
                     ORDER BY c.updated_at DESC, c.id DESC LIMIT ?""", (uid, limit)),
        "prayer_n": ("""SELECT count(*), coalesce(sum(kind='pedido' AND answered_at IS NULL),0),
                               coalesce(sum(answered_at IS NOT NULL),0), max(created)
                        FROM prayer_journal WHERE user_id=?""", (uid,)),
        "prayer": ("""SELECT id, kind, person, body, created, answered_at FROM prayer_journal WHERE user_id=?
                      ORDER BY created DESC, id DESC LIMIT ?""", (uid, limit)),
        "medal_n": ("SELECT count(*), max(unlocked_at) FROM user_achievements WHERE user_id=?", (uid,)),
        "medal": ("""SELECT slug, unlocked_at FROM user_achievements WHERE user_id=?
                     ORDER BY unlocked_at DESC, slug LIMIT ?""", (uid, limit + 3)),
        "consent": ("SELECT 1 FROM library_history_consent WHERE user_id=?", (uid,)),
        "hist_n": ("""SELECT count(*), max(occurred_at) FROM library_history h WHERE h.user_id=?
                      AND EXISTS(SELECT 1 FROM library_history_consent c WHERE c.user_id=h.user_id)""", (uid,)),
        "hist": ("""SELECT verse_id, kind, occurred_at FROM library_history h WHERE h.user_id=?
                    AND EXISTS(SELECT 1 FROM library_history_consent c WHERE c.user_id=h.user_id)
                    ORDER BY occurred_at DESC, id DESC LIMIT ?""", (uid, limit)),
    }
    if community_on:
        # As mesmas condições de uma publicação aberta: não oculta, grupo visível, público certo e sem bloqueio.
        visible = ("p.hidden=0 AND (p.group_id IS NULL OR EXISTS(SELECT 1 FROM groups gx WHERE gx.id=p.group_id AND gx.hidden=0)) AND "
                   + friends.VISIBLE_SQL)
        args = friends.visible_args(user)
        statements["saved_n"] = (f"""SELECT count(*), max(s.created) FROM post_saves s JOIN posts p ON p.id=s.post_id
                                     WHERE s.user_id=? AND {visible}""", (uid, *args))
        statements["saved"] = (f"""SELECT p.id, p.body, p.verse_id, s.created,
                                          COALESCE(NULLIF(pr.display_name,''), u.name) AS author
                                   FROM post_saves s JOIN posts p ON p.id=s.post_id JOIN users u ON u.id=p.user_id
                                   LEFT JOIN user_profiles pr ON pr.user_id=p.user_id
                                   WHERE s.user_id=? AND {visible} ORDER BY s.created DESC, p.id DESC LIMIT ?""",
                               (uid, *args, limit))
        course_ok = ("c.status='publicado' AND EXISTS(SELECT 1 FROM groups gc WHERE gc.id=c.group_id AND gc.hidden=0)")
        statements["course_n"] = (f"""SELECT count(*), max(e.created) FROM course_enrollments e JOIN courses c ON c.id=e.course_id
                                      WHERE e.user_id=? AND {course_ok}""", (uid,))
        statements["course"] = (f"""SELECT c.id, c.title, e.created, e.finished,
                                           (SELECT count(*) FROM course_lessons l WHERE l.course_id=c.id AND l.status='publicada') AS lessons,
                                           (SELECT count(*) FROM course_progress cp JOIN course_lessons l2 ON l2.id=cp.lesson_id AND l2.status='publicada'
                                            WHERE cp.user_id=e.user_id AND cp.course_id=c.id) AS done
                                    FROM course_enrollments e JOIN courses c ON c.id=e.course_id
                                    WHERE e.user_id=? AND {course_ok} ORDER BY e.created DESC LIMIT ?""", (uid, limit))
    keys = list(statements)
    results = dict(zip(keys, query_many(db, statements.values())))
    one = {k: results[k].fetchone() for k in keys if k.endswith("_n") or k == "consent"}
    many = {k: results[k].fetchall() for k in keys if k not in one}

    sections = []

    def add(key, title, count, items, more_url, more_label, last, summary="", invite=None):
        sections.append(dict(key=key, title=title, count=count, rows=items, more_url=more_url,
                             more_label=more_label, last=_epoch(last), summary=summary, invite=invite))

    # Caderno
    pages = []
    for row in many["page"]:
        lead = notebook_html.plain(row["content"], 140) if row["content"] is not None else _clip(row["about"], 140)
        pages.append(dict(title=row["title"] or "Página sem título", text=lead,
                          url=url_for("caderno.page", page_id=row["id"]), when=row["updated"], meta="Editada"))
    add("caderno", "Caderno", one["page_n"][0], pages, url_for("caderno.index"), "Abrir o caderno", one["page_n"][1],
        invite=("Escreva sua primeira página", url_for("caderno.index"),
                "Junte passagens, marcações e respostas das trilhas num texto seu."))

    # Marcações na Bíblia
    from notebook import chapter_url, reference
    notes = []
    for row in many["note"]:
        if row["book"] not in BOOKS:
            continue
        ref = reference(row["book"], row["chapter"], row["start_verse"], row["end_verse"])
        own = " — ".join(part for part in (row["title"].strip(), row["body"].strip()) if part)
        notes.append(dict(title=ref, color=row["color"], quote=_clip(row["excerpt"], 150), text=_clip(own, 140),
                          when=row["updated_at"], meta="Marcada" if row["color"] != "none" else "Marca-página",
                          url=chapter_url(row["book"], row["chapter"], row["start_verse"])))
    add("marcacoes", "Marcações na Bíblia", one["note_n"][0], notes, url_for("caderno.marks"), "Ver todas as marcações",
        one["note_n"][1], invite=("Marque um versículo", url_for("bible.index"),
                                  "Selecione um trecho na Bíblia para destacar com cor e nota."))

    # Favoritos
    favorites = []
    for row in many["fav"]:
        verse = verse_by_id(row["verse_id"])
        favorites.append(dict(title=verse["reference"] if verse else "Passagem indisponível nesta edição",
                              quote=_clip(verse["text"], 160) if verse else "", verse_id=row["verse_id"] if verse else None,
                              url=url_for("bible.locate", verse_id=row["verse_id"]) if verse else None,
                              when=row["saved_at"], drawn_at=row["drawn_at"], saved_at=row["saved_at"]))
    add("favoritos", "Versículos favoritos", one["fav_n"][0], favorites, url_for("library.index", aba="favoritos"),
        "Ver todos os favoritos", one["fav_n"][1],
        invite=("Salve um versículo", url_for("reader"), "Na leitura, toque em Favoritar para guardar a passagem aqui."))

    # Trilhas: progresso por trilha, da tocada mais recentemente para a mais antiga.
    days = {slug: n for slug, n in many["trail_days"] if slug in PLANS}
    touched = {slug: day for slug, day in many["trail_last"]}
    answers = {slug: n for slug, n in many["trail_notes"] if slug in PLANS}
    trails = []
    for slug in sorted(set(days) | set(answers), key=lambda s: (touched.get(s) or "", days.get(s, 0)), reverse=True):
        plan = PLANS[slug]
        done, total = days.get(slug, 0), len(plan.readings)
        state = "Concluída" if done >= total else f"{done} de {total} dias"
        extra = f" · {answers[slug]} resposta{'s' if answers[slug] != 1 else ''} no caderno" if answers.get(slug) else ""
        trails.append(dict(title=plan.title, meta=state + extra, progress=(done, total),
                           url=url_for("reading_plans.detail", slug=slug), when=_epoch(touched.get(slug))))
    finished = sum(1 for t in trails if t["progress"][0] >= t["progress"][1])
    going = sum(1 for t in trails if 0 < t["progress"][0] < t["progress"][1])
    summary = ", ".join(part for part in (
        f"{going} em andamento" if going else "", f"{finished} concluída{'s' if finished != 1 else ''}" if finished else "") if part)
    add("trilhas", "Trilhas", len(trails), trails[:limit],
        url_for("reading_plans.index", estante="andamento") if going else url_for("reading_plans.index"), "Ver trilhas",
        max(touched.values(), default=None), summary=summary,
        invite=("Comece uma trilha", url_for("reading_plans.index"), "Leituras curtas por tema, com pergunta e prática para cada dia."))

    # Memorizar
    memo_total, memo_known, memo_due, memo_last = one["memo_n"]
    cards = []
    for row in many["memo"]:
        verse = verse_by_id(row["verse_id"])
        if verse:
            cards.append(dict(title=verse["reference"], quote=_clip(verse["text"], 120),
                              meta="Já decorado" if row["box"] >= 5 else ("Revisar hoje" if row["due_day"] <= today_brt else f"Caixa {row['box'] + 1} de 5"),
                              url=url_for("bible.locate", verse_id=row["verse_id"])))
    summary = ", ".join(part for part in (
        f"{memo_due} para revisar hoje" if memo_due else "", f"{memo_known} já decorado{'s' if memo_known != 1 else ''}" if memo_known else "") if part)
    add("memorizar", "Versículos para memorizar", memo_total, cards, url_for("journey.memorize"),
        "Revisar agora" if memo_due else "Abrir memorizar", memo_last, summary=summary,
        invite=("Decore um versículo", url_for("journey.memorize"), "Revisões espaçadas, poucos minutos por dia."))

    # Estudo guiado com IA
    chats = [dict(title=_clip(row["question"], 90) or row["reference"], meta=f"{row['reference']} · {row['turns']} pergunta{'s' if row['turns'] != 1 else ''}",
                  url=url_for("study.chat", chat_id=row["id"]), when=_epoch(row["updated_at"])) for row in many["study"]]
    add("estudo", "Estudos guiados", one["study_n"][0], chats, url_for("study.history"), "Ver todas as conversas",
        one["study_n"][1], invite=("Estude uma passagem com a IA", url_for("study.index"),
                                   "Pergunte sobre contexto, significado e aplicação de um versículo."))

    # Publicações salvas na comunidade
    if community_on:
        saved = []
        for row in many["saved"]:
            verse = verse_by_id(row["verse_id"]) if row["verse_id"] else None
            text = _clip(row["body"], 140) or (verse["reference"] if verse else "Publicação")
            saved.append(dict(title=text, meta=f"de {row['author']}", url=url_for("social.post_page", post_id=row["id"]),
                              when=row["created"]))
        add("salvos", "Publicações salvas", one["saved_n"][0], saved, url_for("social.feed", aba="salvos"),
            "Ver todas as salvas", one["saved_n"][1],
            invite=("Salve publicações da comunidade", url_for("social.feed"), "Toque em Salvar numa publicação para reler depois."))
        courses = []
        for row in many["course"]:
            state = "Concluído" if row["finished"] else f"{row['done']} de {row['lessons']} aulas"
            courses.append(dict(title=row["title"], meta=state, url=url_for("social.course", course_id=row["id"]),
                                when=row["created"], progress=(row["done"], row["lessons"] or 0)))
        add("cursos", "Cursos", one["course_n"][0], courses, courses[0]["url"] if courses else None, "", one["course_n"][1])

    # Diário de oração
    prayer_total, prayer_open, prayer_answered, prayer_last = one["prayer_n"]
    kinds = {"pedido": "Pedido", "gratidao": "Gratidão", "nota": "Nota"}
    prayers = [dict(title=_clip(row["body"], 110),
                    meta=kinds.get(row["kind"], "Nota") + (f" · por {_clip(row['person'], 40)}" if row["person"] else "")
                    + (" · respondido" if row["answered_at"] else ""),
                    url=url_for("prayer.journal"), when=row["created"]) for row in many["prayer"]]
    summary = ", ".join(part for part in (
        f"{prayer_open} pedido{'s' if prayer_open != 1 else ''} em aberto" if prayer_open else "",
        f"{prayer_answered} respondido{'s' if prayer_answered != 1 else ''}" if prayer_answered else "") if part)
    add("oracao", "Diário de oração", prayer_total, prayers, url_for("prayer.journal"), "Abrir o diário", prayer_last,
        summary=summary, invite=("Anote um pedido de oração", url_for("prayer.journal"),
                                 "Pedidos, gratidões e respostas ficam guardados só para você."))

    # Conquistas
    medals = []
    for row in many["medal"]:
        info = medal(row["slug"])
        if info and len(medals) < limit:
            medals.append(dict(title=info["title"], meta=info["tier_name"], text=info["text"],
                               url=url_for("achievements.detail", slug=row["slug"]), when=_epoch(row["unlocked_at"])))
    add("conquistas", "Conquistas", one["medal_n"][0], medals, url_for("achievements.page"), "Ver todas as conquistas",
        one["medal_n"][1], invite=("Veja as conquistas", url_for("achievements.page"),
                                   "Insígnias por constância, leitura, estudo e comunidade."))

    # Histórico de leitura, somente com a autorização registrada.
    consent = one["consent"] is not None
    if consent:
        readings = []
        for row in many["hist"]:
            verse = verse_by_id(row["verse_id"])
            readings.append(dict(title=verse["reference"] if verse else "Passagem indisponível nesta edição",
                                 meta="Sorteado" if row["kind"] == "draw" else "Aberto no navegador",
                                 url=url_for("bible.locate", verse_id=row["verse_id"]) if verse else None, when=row["occurred_at"]))
        add("historico", "Histórico de leitura", one["hist_n"][0], readings, url_for("library.index", aba="historico"),
            "Ver histórico completo", one["hist_n"][1],
            invite=("Sorteie um versículo", url_for("reader"), "Suas próximas leituras aparecem aqui."))
    else:
        add("historico", "Histórico de leitura", 0, [], None, "", None,
            invite=("Ativar o histórico de leitura", url_for("library.index", aba="historico"),
                    "Opcional: só começa a registrar depois da sua autorização."))

    filled = sorted((s for s in sections if s["count"]), key=lambda s: (s["last"], s["count"]), reverse=True)
    empty = [s for s in sections if not s["count"] and s["invite"]]
    return filled, empty
