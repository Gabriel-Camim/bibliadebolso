"""Cursos das páginas: uma página (ministério, seminário, pregador) monta um curso em aulas, cada uma com passagem
bíblica, texto, vídeo opcional e uma pergunta para reflexão. Quem segue a página se inscreve, marca as aulas
como concluídas e, ao terminar, pode contar no feed. Aula e curso concluídos viram eventos de conquista.

Regras que protegem quem estuda e quem ensina
  - Aluno só vê aula 'publicada'. Concluir o curso conta só as publicadas, e "concluído" (course_enrollments.finished)
    nunca é desfeito: aula que chega depois aparece como "Aula nova".
  - Aula com progresso de alguém não é apagada: sai do curso (status 'oculta') e o progresso fica guardado.
  - Quem edita é quem tem a permissão 'cursos' na equipe da página (staff.can). A equipe vê o progresso, nunca as anotações.

As rotas ficam no blueprint da comunidade (social.bp), então valem a idade mínima e a chave da comunidade.
"""
import re
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import abort, flash, redirect, render_template, request, url_for

import corpus
import friends
import social
import staff
from accounts import current_user, login_required
from core import get_db

bp = social.bp

LEVELS = {"iniciante": "Para começar", "intermediario": "Intermediário", "avancado": "Aprofundado"}
LESSON_STATUS = {"rascunho": "Rascunho", "publicada": "Publicada", "oculta": "Fora do curso"}
MAX_LESSONS = 40
COURSES_PER_DAY = 5
CATALOG_PAGE = 12
STUDENTS_PAGE = 50
MILESTONES = (100, 50, 10)
NUDGE_AFTER = 7 * 86400
BRT = ZoneInfo("America/Sao_Paulo")
_MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            title TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', audience TEXT NOT NULL DEFAULT '', level TEXT NOT NULL DEFAULT 'iniciante',
            cover_media TEXT, status TEXT NOT NULL DEFAULT 'rascunho' CHECK(status IN ('rascunho','publicado','arquivado')),
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL, published INTEGER
        );
        CREATE INDEX IF NOT EXISTS courses_group ON courses(group_id, status);
        CREATE TABLE IF NOT EXISTS course_lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
            pos INTEGER NOT NULL, title TEXT NOT NULL, passage TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
            video TEXT NOT NULL DEFAULT '', question TEXT NOT NULL DEFAULT '', minutes INTEGER NOT NULL DEFAULT 10
        );
        CREATE INDEX IF NOT EXISTS course_lessons_course ON course_lessons(course_id, pos);
        CREATE TABLE IF NOT EXISTS course_enrollments (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, finished INTEGER, PRIMARY KEY(user_id, course_id)
        );
        CREATE TABLE IF NOT EXISTS course_progress (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, lesson_id INTEGER NOT NULL REFERENCES course_lessons(id) ON DELETE CASCADE,
            course_id INTEGER NOT NULL, done INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '', PRIMARY KEY(user_id, lesson_id)
        );
        CREATE INDEX IF NOT EXISTS course_progress_course ON course_progress(course_id, lesson_id);
        CREATE INDEX IF NOT EXISTS course_enrollments_course ON course_enrollments(course_id);
        -- O que só pode acontecer uma vez: marco de conclusões (user_id=0), oferta de contar que começou, aviso de aula nova do dia.
        CREATE TABLE IF NOT EXISTS course_triggers (
            course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE, user_id INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(course_id, user_id, kind)
        );
    """)
    have = {r["name"] for r in db.execute("PRAGMA table_info(posts)")}
    if "course_id" not in have:      # publicação que anuncia ou conta a conclusão de um curso
        db.execute("ALTER TABLE posts ADD COLUMN course_id INTEGER")
    have = {r["name"] for r in db.execute("PRAGMA table_info(course_lessons)")}
    if "status" not in have:         # rascunho: só a equipe vê; oculta: saiu do curso, progresso guardado
        db.execute("ALTER TABLE course_lessons ADD COLUMN status TEXT NOT NULL DEFAULT 'publicada'")
    if "section" not in have:        # nome do módulo; aulas vizinhas com o mesmo nome ficam sob um cabeçalho
        db.execute("ALTER TABLE course_lessons ADD COLUMN section TEXT NOT NULL DEFAULT ''")
    if "announced" not in have:      # os inscritos já foram avisados desta aula
        db.execute("ALTER TABLE course_lessons ADD COLUMN announced INTEGER NOT NULL DEFAULT 0")
    have = {r["name"] for r in db.execute("PRAGMA table_info(course_enrollments)")}
    if "last_at" not in have:        # última atividade no curso (inscrição ou aula concluída)
        db.execute("ALTER TABLE course_enrollments ADD COLUMN last_at INTEGER")
    if "nudged" not in have:         # o lembrete de retomar vai uma vez por inscrição
        db.execute("ALTER TABLE course_enrollments ADD COLUMN nudged INTEGER NOT NULL DEFAULT 0")


def _emit(db, user_id, event, data):
    """Conquistas vêm de outra parte do site (achievements). Se ainda não existir aqui, o curso funciona igual."""
    try:
        import achievements
    except ImportError:
        return
    try:
        achievements.emit(db, user_id, event, data)
    except Exception:          # conquista nunca derruba a aula
        pass


def _day(stamp):
    d = datetime.fromtimestamp(int(stamp), BRT)
    return f"{d.day} de {_MONTHS[d.month - 1]} de {d.year}"


# ───────── passagem bíblica
_RANGE = re.compile(r"^(.+?)\s*(\d{1,3})(?:\s*[:,]\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?)?$")


def parse_passage(text):
    """'João 3:16-21' → (código do livro, capítulo, primeiro, último) ou levanta ValueError. Só capítulo: versos todos."""
    import bible_jump
    text = " ".join((text or "").split())[:60]
    m = _RANGE.match(text)
    book = bible_jump._book(m[1]) if m else None
    if not book:
        raise ValueError("Use uma passagem como João 3:16-21 ou Salmos 23.")
    chapter = int(m[2])
    first = int(m[3]) if m[3] else 1
    last = int(m[4]) if m[4] else (first if m[3] else 200)
    if m[3] and (last < first or last - first > 60):       # capítulo inteiro (sem versículo) vale: o próprio exemplo é Salmos 23
        raise ValueError("Escolha até 60 versículos por aula.")
    with closing(corpus._connect()) as cdb:
        if not cdb.execute("SELECT 1 FROM verses WHERE book_code=? AND chapter=? LIMIT 1", (book, chapter)).fetchone():
            raise ValueError(f"Confira o capítulo de {corpus.BOOKS[book]}.")
    return book, chapter, first, last


def passage_verses(text):
    """Versos da passagem para mostrar na aula, e o link para lê-la no capítulo."""
    try:
        book, chapter, first, last = parse_passage(text)
    except ValueError:
        return [], None
    with closing(corpus._connect()) as cdb:
        rows = cdb.execute("""SELECT start_verse, end_verse, text FROM verses WHERE book_code=? AND chapter=?
                              AND end_verse>=? AND start_verse<=? ORDER BY start_verse""", (book, chapter, first, last)).fetchall()
    link = url_for("bible.chapter", book_code=book, chapter=chapter, versiculo=first, _anchor=f"v{first}")
    return [dict(r) for r in rows], link


# ───────── consultas
_PUB = "(SELECT count(*) FROM course_lessons l WHERE l.course_id=c.id AND l.status='publicada')"
_LIGHT = "id, course_id, pos, title, passage, video, question, minutes, status, section, announced"


def _page(db, slug):
    g = social._group(db, slug)
    if g["kind"] != "pagina":
        abort(404)
    return g


def _can(db, group_id, user):
    """Pode criar e editar cursos desta página e ver o progresso dos alunos (dono, 'mod' antigo ou papel com 'cursos')."""
    return bool(user) and staff.can(db, group_id, user, "cursos")


def _course(db, course_id, user=None, edit=False):
    """O curso, a inscrição de quem olha e o número de inscritos, numa consulta. Rascunho só existe para a equipe;
    arquivado continua abrindo, só para leitura, para a equipe e para quem já estava inscrito."""
    uid = user["id"] if user else 0
    row = db.execute("""SELECT c.*, g.slug AS group_slug, g.name AS group_name, g.hidden AS group_hidden, g.owner_id AS group_owner,
                        e.created AS enrolled_at, e.finished AS finished_at,
                        (SELECT count(*) FROM course_enrollments x WHERE x.course_id=c.id) AS students
                        FROM courses c JOIN groups g ON g.id=c.group_id
                        LEFT JOIN course_enrollments e ON e.course_id=c.id AND e.user_id=? WHERE c.id=?""", (uid, course_id)).fetchone()
    if row is None or row["group_hidden"]:
        abort(404)
    can = _can(db, row["group_id"], user)
    if not can and (edit or row["status"] == "rascunho" or (row["status"] == "arquivado" and not row["enrolled_at"])):
        abort(404)
    return dict(row, staff=can, enrolled=bool(row["enrolled_at"]), readonly=row["status"] != "publicado",
                preview=can and request.args.get("previa") == "1")


def _video_url(ref):
    """Referência guardada → link que a pessoa colou (para o formulário de edição e para abrir fora do site)."""
    if ref.startswith("video:yt:"):
        return "https://youtu.be/" + ref[9:]
    if ref.startswith("video:vi:"):
        return "https://vimeo.com/" + ref[9:]
    return ref[10:] if ref.startswith("video:url:") else ""


def _lessons(db, course_id, body_of=0):
    """Todas as aulas do curso em ordem, sem o texto (que pode ser longo); só a aula pedida em body_of vem com ele."""
    rows = db.execute(f"SELECT {_LIGHT}, CASE WHEN id=? THEN body ELSE '' END AS body FROM course_lessons WHERE course_id=? ORDER BY pos, id",
                      (body_of or 0, course_id))
    return [dict(r, video_url=_video_url(r["video"])) for r in rows]


def _published(lessons):
    return [x for x in lessons if x["status"] == "publicada"]


def _progress(db, user, course_id, note_of=0, notes=False):
    """{id da aula: {'done': quando, 'note': anotação}}. A anotação só vem para a aula pedida, ou para todas com notes=True."""
    if not user:
        return {}
    return {r["lesson_id"]: dict(r) for r in db.execute(
        "SELECT lesson_id, done, CASE WHEN lesson_id=? OR ?=1 THEN note ELSE '' END AS note FROM course_progress WHERE user_id=? AND course_id=?",
        (note_of or 0, 1 if notes else 0, user["id"], course_id))}


def page_courses(db, group_id, user, include_drafts=False):
    sql = f"""SELECT c.*, {_PUB} AS lessons,
             (SELECT count(*) FROM course_enrollments e WHERE e.course_id=c.id) AS students,
             (SELECT count(*) FROM course_progress p JOIN course_lessons l ON l.id=p.lesson_id AND l.status='publicada'
              WHERE p.course_id=c.id AND p.user_id=?) AS mine_done,
             (SELECT finished FROM course_enrollments e WHERE e.course_id=c.id AND e.user_id=?) AS mine_finished
             FROM courses c WHERE c.group_id=? AND c.status IN (""" + ("'publicado','rascunho','arquivado'" if include_drafts else "'publicado'") + """)
             ORDER BY c.status='rascunho' DESC, c.status='arquivado', COALESCE(c.published, c.created) DESC"""
    uid = user["id"] if user else 0
    return [dict(r) for r in db.execute(sql, (uid, uid, group_id))]


def has_courses(db, group_id):
    return db.execute("SELECT 1 FROM courses WHERE group_id=? AND status='publicado' LIMIT 1", (group_id,)).fetchone() is not None


def course_cards(db, course_ids):
    """{id: resumo} dos cursos citados em publicações (anúncio ou conclusão), numa consulta só para o feed inteiro."""
    if not course_ids:
        return {}
    marks = ",".join("?" * len(course_ids))
    return {r["id"]: dict(r) for r in db.execute(f"""SELECT c.id, c.title, c.summary, c.cover_media, c.status, g.name AS group_name, g.slug AS group_slug,
                        {_PUB} AS lessons
                        FROM courses c JOIN groups g ON g.id=c.group_id WHERE c.id IN ({marks}) AND g.hidden=0 AND c.status='publicado'""", list(course_ids))}


def course_card(db, course_id):
    return course_cards(db, [course_id]).get(course_id)


def _mine(db, user, where="", limit=60):
    """Cursos em que a pessoa está inscrita, com quantas aulas fez e qual é a próxima. Uma consulta."""
    rows = db.execute(f"""
        SELECT m.*, (SELECT l.id FROM course_lessons l WHERE l.course_id=m.id AND l.status='publicada' AND l.pos=m.next_pos LIMIT 1) AS next_id,
               (SELECT count(*) FROM course_lessons l WHERE l.course_id=m.id AND l.status='publicada' AND l.pos<m.next_pos) + 1 AS next_n
        FROM (SELECT c.id, c.title, c.cover_media, c.status, c.level, g.name AS group_name, g.slug AS group_slug,
                     e.finished, e.created AS enrolled_at, COALESCE(e.last_at, e.created) AS last_at, {_PUB} AS lessons,
                     (SELECT count(*) FROM course_progress p JOIN course_lessons l ON l.id=p.lesson_id AND l.status='publicada'
                      WHERE p.user_id=e.user_id AND p.course_id=c.id) AS done,
                     (SELECT min(l.pos) FROM course_lessons l WHERE l.course_id=c.id AND l.status='publicada'
                      AND NOT EXISTS(SELECT 1 FROM course_progress p WHERE p.lesson_id=l.id AND p.user_id=e.user_id)) AS next_pos
              FROM course_enrollments e JOIN courses c ON c.id=e.course_id JOIN groups g ON g.id=c.group_id AND g.hidden=0
              WHERE e.user_id=? AND c.status IN ('publicado','arquivado') {where}
              ORDER BY COALESCE(e.last_at, e.created) DESC LIMIT ?) m""", (user["id"], limit)).fetchall()
    return [dict(r) for r in rows]


def resume(db, user):
    """O curso em andamento mexido por último, para a faixa "Continuar" no topo do feed. Uma consulta; None se não há."""
    if not user:
        return None
    return next((r for r in _mine(db, user, "AND c.status='publicado' AND e.finished IS NULL", 3) if r["next_id"]), None)


def nudge(db, now=None):
    """Lembrete de retomar no sino: uma vez por inscrição, depois de 7 dias sem atividade. Roda na rotina agendada."""
    now = now or social._now()
    where = """finished IS NULL AND nudged=0 AND COALESCE(last_at, created)<?
               AND EXISTS(SELECT 1 FROM courses c JOIN groups g ON g.id=c.group_id WHERE c.id=course_enrollments.course_id AND c.status='publicado' AND g.hidden=0)
               AND EXISTS(SELECT 1 FROM course_lessons l WHERE l.course_id=course_enrollments.course_id AND l.status='publicada'
                          AND NOT EXISTS(SELECT 1 FROM course_progress p WHERE p.lesson_id=l.id AND p.user_id=course_enrollments.user_id))"""
    with db:
        sent = db.execute(f"""INSERT INTO notifications(user_id,kind,actor_id,ref,created)
                              SELECT user_id, 'curso_retomar', NULL, course_id, ? FROM course_enrollments WHERE {where}""", (now, now - NUDGE_AFTER)).rowcount
        if sent:
            db.execute(f"UPDATE course_enrollments SET nudged=1 WHERE {where}", (now - NUDGE_AFTER,))
    if sent:
        friends._unread_cache.clear()
    return max(sent or 0, 0)


# ───────── vitrine e lista da página
@bp.get("/comunidade/cursos")
def course_catalog():
    """Todos os cursos publicados, com o que a pessoa está fazendo no topo. Duas consultas (uma para visitante)."""
    social.gate()
    db = get_db()
    user = current_user()
    tab = "concluidos" if user and request.args.get("aba") == "concluidos" else "todos"
    mine = _mine(db, user) if user else []
    going = [r for r in mine if r["status"] == "publicado" and not r["finished"]]
    past = [r for r in mine if r["finished"] or r["status"] == "arquivado"]
    level = request.args.get("nivel") if request.args.get("nivel") in LEVELS else ""
    own = bool(user) and request.args.get("meus") == "1"
    before = request.args.get("antes", type=int)
    rows, more = [], None
    if tab == "todos":
        where, params = "", [user["id"] if user else 0]
        if level:
            where, params = where + " AND c.level=?", params + [level]
        if own:
            where, params = where + " AND c.group_id IN (SELECT group_id FROM group_members WHERE user_id=?)", params + [user["id"]]
        if before:
            where, params = where + " AND c.published<?", params + [before]
        rows = [dict(r) for r in db.execute(f"""
            SELECT c.id, c.title, c.summary, c.cover_media, c.level, c.published, g.name AS group_name, g.slug AS group_slug, {_PUB} AS lessons,
                   (SELECT count(*) FROM course_enrollments x WHERE x.course_id=c.id) AS students, e.created AS mine, e.finished AS mine_finished
            FROM courses c JOIN groups g ON g.id=c.group_id AND g.hidden=0 AND g.privacy!='secreta'
            LEFT JOIN course_enrollments e ON e.course_id=c.id AND e.user_id=?
            WHERE c.status='publicado'{where} ORDER BY c.published DESC, c.id DESC LIMIT ?""", (*params, CATALOG_PAGE + 1))]
        if len(rows) > CATALOG_PAGE:
            rows = rows[:CATALOG_PAGE]
            more = rows[-1]["published"]
    return render_template("course_catalog.html", tab=tab, going=going if not before else [], past=past, rows=rows, more=more, level=level, own=own,
                           levels=LEVELS, section="cursos")


@bp.get("/comunidade/g/<slug>/cursos")
def courses(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g = _page(db, slug)
    can = _can(db, g["id"], user)
    return render_template("course_list.html", grp=g, rows=page_courses(db, g["id"], user, include_drafts=can), staff=can,
                           levels=LEVELS, section="cursos")


# ───────── criar o curso e o painel de quem ensina
def _course_raw(form, current=None):
    """O que foi digitado, do jeito que veio, para voltar preenchido se algo estiver errado."""
    data = dict(current or {})
    data.update(title=social._text(form.get("title"), 90), summary=social._text(form.get("summary"), 800), audience=social._text(form.get("audience"), 120),
                level=form.get("level") if form.get("level") in LEVELS else (current or {}).get("level") or "iniciante")
    return data


def _course_check(data):
    if len(data["title"]) < 3:
        raise ValueError("Dê ao curso um título com pelo menos 3 letras.")


def _cover(db, user, current=None):
    upload = request.files.get("capa")
    if upload and upload.filename:
        ids = social.save_photos(db, user["id"], [upload], 2400)
        return ids[0] if ids else current
    return current


@bp.route("/comunidade/g/<slug>/cursos/novo", methods=["GET", "POST"])
@login_required
def new_course(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g = _page(db, slug)
    if not _can(db, g["id"], user):
        abort(403)
    data = {"title": "", "summary": "", "audience": "", "level": "iniciante"}
    if request.method == "POST":
        data = _course_raw(request.form, data)
        try:
            _course_check(data)
            if social._throttle("courses", user["id"], "created_by", COURSES_PER_DAY):
                raise ValueError("Você já criou cursos demais hoje. Tente amanhã.")
            with db:
                now = social._now()
                cur = db.execute("""INSERT INTO courses(group_id,title,summary,audience,level,cover_media,created_by,created,updated)
                                    VALUES(?,?,?,?,?,?,?,?,?)""", (g["id"], data["title"], data["summary"], data["audience"], data["level"],
                                                                 _cover(db, user), user["id"], now, now))
        except ValueError as problem:
            return render_template("course_form.html", grp=g, c=data, levels=LEVELS, section="cursos", cover_hint=social.COVER_HINT, error=str(problem)), 400
        flash("Curso criado como rascunho. Agora monte as aulas.")
        return redirect(url_for("social.new_lesson", course_id=cur.lastrowid), code=303)
    return render_template("course_form.html", grp=g, c=data, levels=LEVELS, section="cursos", cover_hint=social.COVER_HINT, error="")


def _renumber(db, course_id, ids):
    """Grava a ordem das aulas (1, 2, 3...) num comando só."""
    if ids:
        cases = " ".join("WHEN ? THEN ?" for _ in ids)
        args = [v for pos, lid in enumerate(ids, 1) for v in (lid, pos)]
        db.execute(f"UPDATE course_lessons SET pos=CASE id {cases} ELSE pos END WHERE course_id=?", (*args, course_id))


def _finish_who_is_done(db, course_id, now):
    """Depois de tirar uma aula do curso: quem já tinha feito todas as que ficaram passa a ter o curso concluído."""
    db.execute("""UPDATE course_enrollments SET finished=? WHERE course_id=? AND finished IS NULL
                  AND EXISTS(SELECT 1 FROM course_progress p JOIN course_lessons l ON l.id=p.lesson_id AND l.status='publicada'
                             WHERE p.course_id=course_enrollments.course_id AND p.user_id=course_enrollments.user_id)
                  AND NOT EXISTS(SELECT 1 FROM course_lessons l WHERE l.course_id=course_enrollments.course_id AND l.status='publicada'
                                 AND NOT EXISTS(SELECT 1 FROM course_progress p WHERE p.lesson_id=l.id AND p.user_id=course_enrollments.user_id))""",
               (now, course_id))


def _students(db, c, lessons, page):
    """Aba Alunos: três números, onde as pessoas param e a lista. Três consultas. Anotações nunca entram aqui."""
    cid = c["id"]
    totals = db.execute("""SELECT count(*) AS enrolled, count(finished) AS finished,
                           (SELECT count(DISTINCT p.user_id) FROM course_progress p JOIN course_enrollments x ON x.user_id=p.user_id AND x.course_id=p.course_id
                            WHERE p.course_id=?) AS started FROM course_enrollments WHERE course_id=?""", (cid, cid)).fetchone()
    per = {r["lesson_id"]: r["n"] for r in db.execute("""SELECT p.lesson_id, count(*) AS n FROM course_progress p
                           JOIN course_enrollments x ON x.user_id=p.user_id AND x.course_id=p.course_id WHERE p.course_id=? GROUP BY p.lesson_id""", (cid,))}
    steps, before, drop = [], totals["enrolled"], None
    for n, x in enumerate(_published(lessons), 1):
        done = per.get(x["id"], 0)
        steps.append({"n": n, "title": x["title"], "done": done, "lost": max(before - done, 0),
                      "pct": round(100 * done / totals["enrolled"]) if totals["enrolled"] else 0})
        if steps[-1]["lost"] > 0 and (drop is None or steps[-1]["lost"] > drop["lost"]):
            drop = steps[-1]
        before = done
    rows = db.execute("""SELECT e.user_id, e.created, e.finished, COALESCE(e.last_at, e.created) AS last_at,
                         COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av,
                         (SELECT count(*) FROM course_progress p JOIN course_lessons l ON l.id=p.lesson_id AND l.status='publicada'
                          WHERE p.user_id=e.user_id AND p.course_id=e.course_id) AS done
                         FROM course_enrollments e JOIN users u ON u.id=e.user_id LEFT JOIN user_profiles pr ON pr.user_id=e.user_id
                         WHERE e.course_id=? ORDER BY COALESCE(e.last_at, e.created) DESC, e.user_id LIMIT ? OFFSET ?""",
                      (cid, STUDENTS_PAGE + 1, (page - 1) * STUDENTS_PAGE)).fetchall()
    return {"totals": dict(totals), "steps": steps, "drop": drop, "rows": [dict(r) for r in rows[:STUDENTS_PAGE]],
            "more": len(rows) > STUDENTS_PAGE, "page": page, "lessons": len(steps)}


def _milestone(db, c, now):
    """Marco de 10, 50 e 100 conclusões: publica na página uma vez por marco, se a página deixou ligado."""
    count = db.execute("SELECT count(*) FROM course_enrollments WHERE course_id=? AND finished IS NOT NULL", (c["id"],)).fetchone()[0]
    reached = None
    for mark in MILESTONES:
        if count >= mark and db.execute("INSERT OR IGNORE INTO course_triggers(course_id,user_id,kind,created) VALUES(?,0,?,?)",
                                        (c["id"], f"marco{mark}", now)).rowcount > 0 and reached is None:
            reached = mark
    author = c["created_by"] or c["group_owner"]
    if reached and author:
        staff.autopost(db, c["group_id"], "curso_marco", author, f"{reached} pessoas já concluíram o curso {c['title']}.", course_id=c["id"])


@bp.route("/comunidade/curso/<int:course_id>/editar", methods=["GET", "POST"])
@login_required
def edit_course(course_id):
    """Painel do curso, em três abas: Aulas (ordem e o que falta para publicar), Alunos (progresso) e Ajustes (dados e arquivar)."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user, edit=True)
    lessons = _lessons(db, course_id)
    tab = request.args.get("aba") if request.args.get("aba") in ("alunos", "ajustes") else "aulas"
    values, error, status = c, "", 200
    if request.method == "POST":
        action = request.form.get("acao", "")
        try:
            with db:
                now = social._now()
                if action == "dados":
                    tab, values = "ajustes", _course_raw(request.form, c)
                    _course_check(values)
                    db.execute("UPDATE courses SET title=?, summary=?, audience=?, level=?, cover_media=?, updated=? WHERE id=?",
                               (values["title"], values["summary"], values["audience"], values["level"], _cover(db, user, c["cover_media"]), now, course_id))
                    flash("Dados do curso salvos.")
                elif action in ("subir", "descer"):
                    ids = [x["id"] for x in lessons]
                    lid = request.form.get("aula", type=int)
                    if lid not in ids:
                        abort(404)
                    i = ids.index(lid)
                    j = i - 1 if action == "subir" else i + 1
                    if 0 <= j < len(ids):
                        ids[i], ids[j] = ids[j], ids[i]
                        _renumber(db, course_id, ids)
                elif action == "publicar":
                    ready = len(_published(lessons))
                    if not ready:
                        raise ValueError("Deixe pelo menos uma aula pronta antes de publicar o curso.")
                    first = c["published"] is None
                    db.execute("UPDATE courses SET status='publicado', published=COALESCE(published, ?), updated=? WHERE id=?", (now, now, course_id))
                    announced = False
                    if first and request.form.get("anunciar"):
                        text = social._text(request.form.get("anuncio"), 600) or f"Curso novo: {c['title']}. {ready} aula{'s' if ready != 1 else ''}."
                        post_id = staff.autopost(db, c["group_id"], "curso_publicado", user["id"], text, course_id=course_id, force=True)
                        if post_id:
                            import timeline
                            timeline.notify_group(db, {"id": c["group_id"]}, user, post_id)
                            announced = True
                    staff.log(db, c["group_id"], user, "Publicou um curso", c["title"])
                    flash("Curso publicado." + (" O anúncio foi para a página e para o feed de quem a segue." if announced else ""))
                elif action == "arquivar":
                    tab = "ajustes"
                    db.execute("UPDATE courses SET status='arquivado', updated=? WHERE id=?", (now, course_id))
                    staff.log(db, c["group_id"], user, "Arquivou um curso", c["title"])
                    flash("Curso arquivado. Ele sai das listas, e quem já estava inscrito continua abrindo para ler.")
                elif action == "rascunho":
                    tab = "ajustes"
                    if c["students"]:
                        raise ValueError("Este curso já tem inscritos e não volta para rascunho. Se quiser tirar das listas, arquive.")
                    db.execute("UPDATE courses SET status='rascunho', updated=? WHERE id=?", (now, course_id))
                    flash("Curso voltou para rascunho.")
                else:
                    abort(400)
        except ValueError as problem:
            error, status = str(problem), 400
        else:
            return redirect(url_for("social.edit_course", course_id=course_id, aba=tab if tab != "aulas" else None), code=303)
    ready = len(_published(lessons))
    drafts = sum(x["status"] == "rascunho" for x in lessons)
    page = max(1, min(request.args.get("pg", 1, type=int) or 1, 400))
    return render_template("course_panel.html", c=c, v=values, lessons=lessons, tab=tab, error=error, ready=ready, drafts=drafts,
                           students=_students(db, c, lessons, page) if tab == "alunos" else None, levels=LEVELS, lesson_status=LESSON_STATUS,
                           autopost_on=tab == "aulas" and c["published"] is None and staff.autopost_on(db, c["group_id"], "curso_publicado"),
                           section="cursos", cover_hint=social.COVER_HINT, max_lessons=MAX_LESSONS), status


# ───────── tela da aula (uma por vez)
def _lesson_raw(form):
    """O que foi digitado na aula, para voltar preenchido em caso de erro. O link do vídeo fica como a pessoa colou."""
    minutes = form.get("minutes", type=int) or 10
    return {"title": social._text(form.get("title"), 90), "passage": " ".join((form.get("passage") or "").split())[:60],
            "body": social._text(form.get("body"), 8000), "question": social._text(form.get("question"), 300),
            "section": social._text(form.get("section"), 60).replace("\n", " "), "minutes": max(1, min(minutes, 180)),
            "video_url": (form.get("video") or "").strip()[:300]}


def _lesson_check(raw):
    """Confere a aula e devolve a referência do vídeo. Levanta ValueError com a frase para a pessoa."""
    if len(raw["title"]) < 2:
        raise ValueError("Dê um título à aula.")
    if raw["passage"]:
        parse_passage(raw["passage"])
    video = ""
    if raw["video_url"]:
        from shop import video_ref
        video = video_ref(raw["video_url"])
    if not (raw["body"] or raw["passage"] or video):
        raise ValueError("Uma aula precisa de passagem, texto ou vídeo.")
    return video


def _announce(db, c, lesson_id, user, now):
    """Avisa no sino quem está inscrito e ainda não concluiu. No máximo um aviso por curso por dia. Devolve quantos, ou None se já avisou hoje."""
    last = db.execute("SELECT created FROM course_triggers WHERE course_id=? AND user_id=0 AND kind='aviso_aula'", (c["id"],)).fetchone()
    if last and last["created"] > now - 86400:
        return None
    ids = [r["user_id"] for r in db.execute("SELECT user_id FROM course_enrollments WHERE course_id=? AND finished IS NULL AND user_id!=?", (c["id"], user["id"]))]
    if ids:
        db.execute("""INSERT INTO notifications(user_id,kind,actor_id,ref,created) SELECT user_id, 'curso_aula_nova', NULL, ?, ?
                      FROM course_enrollments WHERE course_id=? AND finished IS NULL AND user_id!=?""", (c["id"], now, c["id"], user["id"]))
        db.execute("""INSERT INTO course_triggers(course_id,user_id,kind,created) VALUES(?,0,'aviso_aula',?)
                      ON CONFLICT(course_id,user_id,kind) DO UPDATE SET created=excluded.created""", (c["id"], now))
        for uid in ids:
            friends._unread_cache.pop(uid, None)
    db.execute("UPDATE course_lessons SET announced=1 WHERE id=?", (lesson_id,))
    return len(ids)


def _lesson_screen(course_id, lesson_id=None):
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user, edit=True)
    lessons = _lessons(db, course_id, body_of=lesson_id)
    current = next((x for x in lessons if x["id"] == lesson_id), None) if lesson_id else None
    if lesson_id and current is None:
        abort(404)
    live = c["status"] == "publicado"
    facts = db.execute("""SELECT (SELECT count(*) FROM course_progress WHERE lesson_id=?) AS used,
                          (SELECT count(*) FROM course_enrollments WHERE course_id=? AND finished IS NULL AND user_id!=?) AS waiting""",
                       (lesson_id or 0, course_id, user["id"])).fetchone()
    x = dict(current or {"id": None, "title": "", "passage": "", "body": "", "question": "", "section": lessons[-1]["section"] if lessons else "",
                         "minutes": 10, "video_url": "", "status": "rascunho" if live else "publicada", "announced": 0})
    error, status = "", 200
    if request.method == "POST":
        action = request.form.get("acao", "")
        now = social._now()
        try:
            with db:
                if action == "duplicar" and current:
                    if len(lessons) >= MAX_LESSONS:
                        raise ValueError(f"Um curso pode ter até {MAX_LESSONS} aulas.")
                    cur = db.execute("""INSERT INTO course_lessons(course_id,pos,title,passage,body,video,question,minutes,status,section)
                                        SELECT course_id, ?, substr(title, 1, 82) || ' (cópia)', passage, body, video, question, minutes, 'rascunho', section
                                        FROM course_lessons WHERE id=?""", (len(lessons) + 1, lesson_id))
                    ids = [l["id"] for l in lessons]
                    ids.insert(ids.index(lesson_id) + 1, cur.lastrowid)
                    _renumber(db, course_id, ids)
                    flash("Aula duplicada como rascunho. Você está na cópia.")
                    return redirect(url_for("social.edit_lesson", course_id=course_id, lesson_id=cur.lastrowid), code=303)
                if action == "tirar" and current:
                    db.execute("UPDATE course_lessons SET status='oculta' WHERE id=?", (lesson_id,))
                    _finish_who_is_done(db, course_id, now)
                    flash("Aula tirada do curso. O progresso de quem já fez continua guardado.")
                elif action == "devolver" and current:
                    db.execute("UPDATE course_lessons SET status='publicada' WHERE id=?", (lesson_id,))
                    flash("A aula voltou para o curso.")
                elif action == "apagar" and current:
                    if facts["used"]:
                        raise ValueError("Alguém já fez esta aula, então ela não pode ser apagada. Use Tirar do curso: o progresso fica guardado.")
                    if not request.form.get("certeza"):
                        raise ValueError("Marque Tenho certeza para apagar a aula.")
                    db.execute("DELETE FROM course_lessons WHERE id=?", (lesson_id,))
                    _renumber(db, course_id, [l["id"] for l in lessons if l["id"] != lesson_id])
                    flash("Aula apagada.")
                elif action in ("rascunho", "publicar", "salvar"):
                    x.update(_lesson_raw(request.form))
                    video = _lesson_check(x)
                    if current is None and len(lessons) >= MAX_LESSONS:
                        raise ValueError(f"Um curso pode ter até {MAX_LESSONS} aulas.")
                    state = current["status"] if current and action == "salvar" else "publicada" if action == "publicar" else "rascunho"
                    if current and current["status"] == "publicada" and state == "rascunho" and facts["used"]:
                        state = "publicada"            # aula que alguém já fez não volta a rascunho por engano: o caminho é Tirar do curso
                    if current:
                        db.execute("UPDATE course_lessons SET title=?, passage=?, body=?, video=?, question=?, minutes=?, section=?, status=? WHERE id=?",
                                   (x["title"], x["passage"], x["body"], video, x["question"], x["minutes"], x["section"], state, lesson_id))
                        lid = lesson_id
                    else:
                        lid = db.execute("""INSERT INTO course_lessons(course_id,pos,title,passage,body,video,question,minutes,section,status)
                                            VALUES(?,?,?,?,?,?,?,?,?,?)""", (course_id, len(lessons) + 1, x["title"], x["passage"], x["body"], video,
                                                                           x["question"], x["minutes"], x["section"], state)).lastrowid
                    db.execute("UPDATE courses SET updated=? WHERE id=?", (now, course_id))
                    went_live = live and state == "publicada" and (current is None or current["status"] != "publicada")
                    message = "Aula salva como rascunho." if state == "rascunho" else "Aula publicada." if went_live else "Aula salva."
                    if went_live and request.form.get("avisar") and not x["announced"]:
                        told = _announce(db, c, lid, user, now)
                        if told is None:
                            message += " Os inscritos já receberam um aviso deste curso hoje, então este não foi enviado."
                        elif told:
                            message += f" {told} inscrito{' foi avisado' if told == 1 else 's foram avisados'}."
                    flash(message)
                else:
                    abort(400)
        except ValueError as problem:
            error, status = str(problem), 400
        else:
            return redirect(url_for("social.edit_course", course_id=course_id), code=303)
    sections = list(dict.fromkeys(l["section"] for l in lessons if l["section"]))
    number = next((i for i, l in enumerate(lessons, 1) if l["id"] == lesson_id), len(lessons) + 1)
    return render_template("course_lesson_form.html", c=c, x=x, current=current, live=live, facts=facts, sections=sections, number=number,
                           full=current is None and len(lessons) >= MAX_LESSONS, error=error, lesson_status=LESSON_STATUS,
                           max_lessons=MAX_LESSONS, section="cursos"), status


@bp.route("/comunidade/curso/<int:course_id>/aulas/nova", methods=["GET", "POST"])
@login_required
def new_lesson(course_id):
    return _lesson_screen(course_id)


@bp.route("/comunidade/curso/<int:course_id>/aulas/<int:lesson_id>", methods=["GET", "POST"])
@login_required
def edit_lesson(course_id, lesson_id):
    return _lesson_screen(course_id, lesson_id)


# ───────── quem estuda
def _share_state(db, user, course_id, now):
    """(já contou sobre este curso, já publicou sobre algum curso hoje). Uma consulta."""
    rows = db.execute("""SELECT course_id, created FROM posts WHERE user_id=? AND group_id IS NULL AND course_id IS NOT NULL
                         AND ((course_id=? AND hidden=0) OR created>?)""", (user["id"], course_id, now - 86400)).fetchall()
    return any(r["course_id"] == course_id for r in rows), any(r["created"] > now - 86400 for r in rows)


@bp.get("/comunidade/curso/<int:course_id>")
def course(course_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    lessons = _published(_lessons(db, course_id))
    learner = user if c["enrolled"] and not c["preview"] else None
    celebrate = bool(learner and c["finished_at"] and request.args.get("concluido"))
    prog = _progress(db, learner, course_id, notes=celebrate)
    done = set(prog) & {x["id"] for x in lessons}
    upcoming = next((x for x in lessons if x["id"] not in prog), None)
    finished = bool(learner and c["finished_at"])
    shared = capped = False
    nxt = None
    if finished:
        shared, capped = _share_state(db, user, course_id, social._now())
    if celebrate:
        nxt = db.execute("""SELECT c.id, c.title FROM courses c WHERE c.group_id=? AND c.status='publicado' AND c.id!=?
                            AND NOT EXISTS(SELECT 1 FROM course_enrollments e WHERE e.course_id=c.id AND e.user_id=?)
                            ORDER BY c.published DESC LIMIT 1""", (c["group_id"], course_id, user["id"])).fetchone()
    return render_template("course.html", c=c, lessons=lessons, prog=prog, done=done, learner=learner, upcoming=upcoming, finished=finished,
                           celebrate=celebrate, shared=shared, capped=capped, next_course=nxt, levels=LEVELS, section="cursos",
                           minutes=sum(x["minutes"] for x in lessons), began=_day(c["enrolled_at"]) if celebrate else "",
                           ended=_day(c["finished_at"]) if celebrate else "", notes=[(x, prog[x["id"]]["note"]) for x in lessons if celebrate and prog.get(x["id"], {}).get("note")])


@bp.post("/comunidade/curso/<int:course_id>/inscrever")
@login_required
def enroll(course_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    if c["status"] != "publicado":
        flash("Este curso não está aberto para novas inscrições.")
        return redirect(url_for("social.course", course_id=course_id), code=303)
    now = social._now()
    with db:
        db.execute("INSERT OR IGNORE INTO course_enrollments(user_id,course_id,created,last_at) VALUES(?,?,?,?)", (user["id"], course_id, now, now))
        db.execute("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created) VALUES(?,?,?,?)", (c["group_id"], user["id"], "membro", now))
    lessons = _published(_lessons(db, course_id))
    prog = _progress(db, user, course_id)
    asked = request.form.get("aula", type=int)
    target = next((x for x in lessons if x["id"] == asked), None) or next((x for x in lessons if x["id"] not in prog), None) or (lessons[0] if lessons else None)
    if not c["enrolled"]:
        flash(f"Inscrição feita. Você passou a seguir {c['group_name']}.")
    return redirect(url_for("social.lesson", course_id=course_id, lesson_id=target["id"]) if target else url_for("social.course", course_id=course_id), code=303)


@bp.post("/comunidade/curso/<int:course_id>/sair")
@login_required
def unenroll(course_id):
    """Sair do curso: a inscrição sai, as aulas feitas e as anotações ficam guardadas para o caso de voltar. Curso concluído não se desfaz."""
    social.gate()
    db = get_db()
    user = current_user()
    _course(db, course_id, user)
    with db:
        left = db.execute("DELETE FROM course_enrollments WHERE user_id=? AND course_id=? AND finished IS NULL", (user["id"], course_id)).rowcount > 0
    flash("Você saiu do curso. O que você já fez fica guardado se quiser voltar." if left else "Você já concluiu este curso, ele fica no seu histórico.")
    return redirect(url_for("social.course_catalog"), code=303)


@bp.get("/comunidade/curso/<int:course_id>/aula/<int:lesson_id>")
def lesson(course_id, lesson_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    lessons = [x for x in _lessons(db, course_id, body_of=lesson_id) if x["status"] == "publicada" or (c["preview"] and x["id"] == lesson_id)]
    at = next((i for i, x in enumerate(lessons) if x["id"] == lesson_id), None)
    if at is None:
        abort(404)
    item = lessons[at]
    verses, link = passage_verses(item["passage"]) if item["passage"] else ([], None)
    learner = user if c["enrolled"] and not c["preview"] else None
    prog = _progress(db, learner, course_id, note_of=lesson_id)
    pending = [x for x in lessons if x["id"] not in prog]
    nxt = lessons[at + 1] if at + 1 < len(lessons) else None
    if lesson_id in prog:
        label = "Salvar anotação"
    elif pending == [item] and not c["finished_at"]:
        label = "Concluir o curso"
    else:
        label = "Concluir e seguir" if nxt else "Concluir aula"
    return render_template("course_lesson.html", c=c, lessons=lessons, item=item, at=at, verses=verses, passage_link=link, prog=prog, learner=learner,
                           note=prog.get(lesson_id, {}).get("note", ""), prev=lessons[at - 1] if at else None, next=nxt, label=label,
                           offer=bool(learner and request.args.get("comecou") and c["status"] == "publicado"),
                           embed=social.video_embed(item["video"]) if item["video"] else None, section="cursos")


@bp.post("/comunidade/curso/<int:course_id>/aula/<int:lesson_id>/concluir")
@login_required
def finish_lesson(course_id, lesson_id):
    """Marca a aula e guarda a anotação, que só a própria pessoa vê. Concluir a última aula pendente conclui o curso."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    here = url_for("social.lesson", course_id=course_id, lesson_id=lesson_id)
    if c["status"] != "publicado":
        flash("Este curso foi arquivado. Dá para ler as aulas, mas não para marcar progresso.")
        return redirect(here, code=303)
    if not c["enrolled"]:
        flash("Inscreva-se no curso para marcar seu progresso.")
        return redirect(url_for("social.course", course_id=course_id), code=303)
    lessons = _published(_lessons(db, course_id))
    ids = [x["id"] for x in lessons]
    if lesson_id not in ids:
        abort(404)
    now = social._now()
    note = social._text(request.form.get("nota"), 2000)
    prog = _progress(db, user, course_id)
    was_done = lesson_id in prog
    pending = [x for x in lessons if x["id"] not in prog and x["id"] != lesson_id]
    newly_finished = offer = False
    with db:
        db.execute("""INSERT INTO course_progress(user_id,lesson_id,course_id,done,note) VALUES(?,?,?,?,?)
                      ON CONFLICT(user_id,lesson_id) DO UPDATE SET note=excluded.note""", (user["id"], lesson_id, course_id, now, note))
        db.execute("UPDATE course_enrollments SET last_at=? WHERE user_id=? AND course_id=?", (now, user["id"], course_id))
        if not pending and not c["finished_at"]:
            newly_finished = db.execute("UPDATE course_enrollments SET finished=? WHERE user_id=? AND course_id=? AND finished IS NULL",
                                        (now, user["id"], course_id)).rowcount > 0
        if not prog and pending:              # primeira aula do curso: oferece, uma vez só, contar aos amigos que começou
            offer = db.execute("INSERT OR IGNORE INTO course_triggers(course_id,user_id,kind,created) VALUES(?,?,'comecei',?)",
                               (course_id, user["id"], now)).rowcount > 0
    if not was_done:
        _emit(db, user["id"], "aula_concluida", {"course_id": course_id, "lesson_id": lesson_id})
    if newly_finished:
        _emit(db, user["id"], "curso_concluido", {"course_id": course_id, "group_id": c["group_id"], "lessons": len(ids)})
        with db:
            team = staff.holders(db, c["group_id"], "cursos") - {user["id"]}
            if team:
                marks = ",".join("?" * len(team))
                told = {r["user_id"] for r in db.execute(f"""SELECT user_id FROM notifications WHERE kind='curso_concluido' AND ref=? AND read_at IS NULL
                                                           AND user_id IN ({marks})""", (course_id, *team))}
                for uid in team - told:       # quem ainda tem um aviso não lido deste curso não recebe outro
                    friends.notify(db, uid, "curso_concluido", user["id"], course_id)
                    friends._unread_cache.pop(uid, None)
            _milestone(db, c, now)
        return redirect(url_for("social.course", course_id=course_id, concluido=1), code=303)
    if was_done:
        flash("Anotação salva.")
        return redirect(here, code=303)
    at = ids.index(lesson_id)
    if at + 1 < len(ids) and not c["finished_at"]:
        return redirect(url_for("social.lesson", course_id=course_id, lesson_id=ids[at + 1], comecou=1 if offer else None), code=303)
    if pending:
        if not c["finished_at"]:          # chegou ao fim da lista com aula para trás: leva à primeira que falta
            flash(f"Falta 1 aula para concluir: {pending[0]['title']}." if len(pending) == 1 else
                  f"Faltam {len(pending)} aulas para concluir. A primeira é: {pending[0]['title']}.")
        return redirect(url_for("social.lesson", course_id=course_id, lesson_id=pending[0]["id"], comecou=1 if offer else None), code=303)
    flash("Aula concluída.")
    return redirect(url_for("social.course", course_id=course_id), code=303)


def _personal_post(db, user, c, body, audience, now):
    """Publicação da própria pessoa sobre o curso (começou ou concluiu). Uma por curso e, no máximo, uma de curso por dia."""
    shared, capped = _share_state(db, user, c["id"], now)
    if shared:
        raise ValueError("Você já contou sobre este curso no feed.")
    if capped:
        raise ValueError("Você já publicou sobre um curso hoje. Amanhã dá para contar sobre este.")
    with db:
        return db.execute("INSERT INTO posts(user_id,kind,body,created,audience,course_id) VALUES(?,?,?,?,?,?)",
                          (user["id"], "post", body, now, audience, c["id"])).lastrowid


@bp.post("/comunidade/curso/<int:course_id>/compartilhar")
@login_required
def share_course(course_id):
    """Quem concluiu conta no feed (amigos, por padrão). Sempre por escolha da pessoa, com o texto que ela quiser."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    if not c["finished_at"]:
        abort(403)
    audience = request.form.get("audience") if request.form.get("audience") in friends.AUDIENCES else "amigos"
    body = social._text(request.form.get("body"), 600) or f"Concluí o curso {c['title']}, de {c['group_name']}."
    try:
        post_id = _personal_post(db, user, c, body, audience, social._now())
    except ValueError as problem:
        flash(str(problem))
        return redirect(url_for("social.course", course_id=course_id), code=303)
    flash("Publicado no seu perfil e no feed.")
    return redirect(url_for("social.post_page", post_id=post_id), code=303)


@bp.post("/comunidade/curso/<int:course_id>/comecei")
@login_required
def share_start(course_id):
    """Depois da primeira aula, a pessoa pode contar aos amigos que começou. Um toque, nunca sozinho."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    back = social._local_back(url_for("social.course", course_id=course_id))
    if not c["enrolled"] or c["status"] != "publicado" or not _progress(db, user, course_id):
        abort(403)
    try:
        _personal_post(db, user, c, f"Comecei o curso {c['title']}, de {c['group_name']}. Quem faz comigo?", "amigos", social._now())
    except ValueError as problem:
        flash(str(problem))
    else:
        flash("Publicado para os seus amigos.")
    return redirect(back, code=303)
