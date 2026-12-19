"""Cursos das páginas: uma página (ministério, seminário, pregador) monta um curso em aulas, cada uma com passagem
bíblica, texto, vídeo opcional e uma pergunta para reflexão. Quem segue a página se inscreve, marca as aulas
como concluídas e, ao terminar, pode contar no feed. Aula e curso concluídos viram eventos de conquista.

As rotas ficam no blueprint da comunidade (social.bp), então valem a idade mínima e a chave da comunidade.
"""
import re
from contextlib import closing

from flask import abort, flash, redirect, render_template, request, url_for

import corpus
import friends
import social
from accounts import current_user, login_required
from core import get_db

bp = social.bp

LEVELS = {"iniciante": "Para começar", "intermediario": "Intermediário", "avancado": "Aprofundado"}
MAX_LESSONS = 40
COURSES_PER_DAY = 5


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
    """)
    have = {r["name"] for r in db.execute("PRAGMA table_info(posts)")}
    if "course_id" not in have:      # publicação que anuncia ou conta a conclusão de um curso
        db.execute("ALTER TABLE posts ADD COLUMN course_id INTEGER")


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
    if last < first or last - first > 60:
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
def _page(db, slug):
    g = social._group(db, slug)
    if g["kind"] != "pagina":
        abort(404)
    return g


def _staff(db, g, user):
    return social._staff(social._member(db, g["id"], user))


def _course(db, course_id, user=None, edit=False):
    row = db.execute("""SELECT c.*, g.slug AS group_slug, g.name AS group_name, g.hidden AS group_hidden FROM courses c
                        JOIN groups g ON g.id=c.group_id WHERE c.id=?""", (course_id,)).fetchone()
    if row is None or row["group_hidden"]:
        abort(404)
    staff = bool(user and social._staff(social._member(db, row["group_id"], user)))
    if (edit or row["status"] != "publicado") and not staff:
        abort(404)
    return dict(row, staff=staff)


def _video_url(ref):
    """Referência guardada → link que a pessoa colou (para o formulário de edição)."""
    if ref.startswith("video:yt:"):
        return "https://youtu.be/" + ref[9:]
    if ref.startswith("video:vi:"):
        return "https://vimeo.com/" + ref[9:]
    return ref[10:] if ref.startswith("video:url:") else ""


def _lessons(db, course_id):
    return [dict(r, video_url=_video_url(r["video"])) for r in db.execute("SELECT * FROM course_lessons WHERE course_id=? ORDER BY pos, id", (course_id,))]


def _done_ids(db, user, course_id):
    if not user:
        return set()
    return {r["lesson_id"] for r in db.execute("SELECT lesson_id FROM course_progress WHERE user_id=? AND course_id=?", (user["id"], course_id))}


def page_courses(db, group_id, user, include_drafts=False):
    sql = """SELECT c.*, (SELECT count(*) FROM course_lessons l WHERE l.course_id=c.id) AS lessons,
             (SELECT count(*) FROM course_enrollments e WHERE e.course_id=c.id) AS students,
             (SELECT count(*) FROM course_progress p WHERE p.course_id=c.id AND p.user_id=?) AS mine_done,
             (SELECT finished FROM course_enrollments e WHERE e.course_id=c.id AND e.user_id=?) AS mine_finished
             FROM courses c WHERE c.group_id=? AND c.status IN (""" + ("'publicado','rascunho'" if include_drafts else "'publicado'") + """)
             ORDER BY c.status='rascunho' DESC, COALESCE(c.published, c.created) DESC"""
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
                        (SELECT count(*) FROM course_lessons l WHERE l.course_id=c.id) AS lessons
                        FROM courses c JOIN groups g ON g.id=c.group_id WHERE c.id IN ({marks}) AND g.hidden=0 AND c.status='publicado'""", list(course_ids))}


def course_card(db, course_id):
    return course_cards(db, [course_id]).get(course_id)


# ───────── páginas
@bp.get("/comunidade/g/<slug>/cursos")
def courses(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g = _page(db, slug)
    staff = _staff(db, g, user)
    return render_template("course_list.html", grp=g, rows=page_courses(db, g["id"], user, include_drafts=staff), staff=staff,
                           levels=LEVELS, section="grupos")


def _from_form(form, current=None):
    data = dict(current or {})
    data["title"] = social._text(form.get("title"), 90)
    data["summary"] = social._text(form.get("summary"), 800)
    data["audience"] = social._text(form.get("audience"), 120)
    data["level"] = form.get("level") if form.get("level") in LEVELS else "iniciante"
    if len(data["title"]) < 3:
        raise ValueError("Dê ao curso um título com pelo menos 3 letras.")
    return data


@bp.route("/comunidade/g/<slug>/cursos/novo", methods=["GET", "POST"])
@login_required
def new_course(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g = _page(db, slug)
    if not _staff(db, g, user):
        abort(403)
    data = {"title": "", "summary": "", "audience": "", "level": "iniciante"}
    if request.method == "POST":
        try:
            data = _from_form(request.form, data)
            if social._throttle("courses", user["id"], "created_by", COURSES_PER_DAY):
                raise ValueError("Você já criou cursos demais hoje. Tente amanhã.")
            with db:
                cover = None
                if request.files.get("capa") and request.files["capa"].filename:
                    ids = social.save_photos(db, user["id"], [request.files["capa"]], 2400)
                    cover = ids[0] if ids else None
                now = social._now()
                cur = db.execute("""INSERT INTO courses(group_id,title,summary,audience,level,cover_media,created_by,created,updated)
                                    VALUES(?,?,?,?,?,?,?,?,?)""", (g["id"], data["title"], data["summary"], data["audience"], data["level"], cover, user["id"], now, now))
        except ValueError as problem:
            flash(str(problem))
            return render_template("course_form.html", grp=g, c=data, levels=LEVELS, section="grupos", cover_hint=social.COVER_HINT), 400
        flash("Curso criado como rascunho. Agora monte as aulas.")
        return redirect(url_for("social.edit_course", course_id=cur.lastrowid), code=303)
    return render_template("course_form.html", grp=g, c=data, levels=LEVELS, section="grupos", cover_hint=social.COVER_HINT)


def _lesson_from_form(form):
    lesson = {"title": social._text(form.get("title"), 90), "passage": " ".join((form.get("passage") or "").split())[:60],
              "body": social._text(form.get("body"), 8000), "question": social._text(form.get("question"), 300)}
    minutes = form.get("minutes", type=int) or 10
    lesson["minutes"] = max(1, min(minutes, 180))
    if len(lesson["title"]) < 2:
        raise ValueError("Dê um título à aula.")
    if lesson["passage"]:
        parse_passage(lesson["passage"])
    video = (form.get("video") or "").strip()
    lesson["video"] = ""
    if video:
        from shop import video_ref
        lesson["video"] = video_ref(video)
    if not (lesson["body"] or lesson["passage"] or lesson["video"]):
        raise ValueError("Uma aula precisa de passagem, texto ou vídeo.")
    return lesson


@bp.route("/comunidade/curso/<int:course_id>/editar", methods=["GET", "POST"])
@login_required
def edit_course(course_id):
    """Dados do curso, aulas (acrescentar, editar, mover, apagar) e publicar/arquivar, numa página só."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user, edit=True)
    lessons = _lessons(db, course_id)
    if request.method == "POST":
        action = request.form.get("acao", "")
        try:
            with db:
                now = social._now()
                if action == "dados":
                    data = _from_form(request.form, c)
                    cover = c["cover_media"]
                    if request.files.get("capa") and request.files["capa"].filename:
                        ids = social.save_photos(db, user["id"], [request.files["capa"]], 2400)
                        cover = ids[0] if ids else cover
                    db.execute("UPDATE courses SET title=?, summary=?, audience=?, level=?, cover_media=?, updated=? WHERE id=?",
                               (data["title"], data["summary"], data["audience"], data["level"], cover, now, course_id))
                    flash("Dados do curso salvos.")
                elif action == "nova_aula":
                    if len(lessons) >= MAX_LESSONS:
                        raise ValueError(f"Um curso pode ter até {MAX_LESSONS} aulas.")
                    lesson = _lesson_from_form(request.form)
                    db.execute("""INSERT INTO course_lessons(course_id,pos,title,passage,body,video,question,minutes) VALUES(?,?,?,?,?,?,?,?)""",
                               (course_id, len(lessons) + 1, lesson["title"], lesson["passage"], lesson["body"], lesson["video"], lesson["question"], lesson["minutes"]))
                    flash("Aula acrescentada.")
                elif action in ("salvar_aula", "apagar_aula", "subir", "descer"):
                    lid = request.form.get("aula", type=int)
                    ids = [x["id"] for x in lessons]
                    if lid not in ids:
                        abort(404)
                    if action == "salvar_aula":
                        lesson = _lesson_from_form(request.form)
                        db.execute("UPDATE course_lessons SET title=?, passage=?, body=?, video=?, question=?, minutes=? WHERE id=?",
                                   (lesson["title"], lesson["passage"], lesson["body"], lesson["video"], lesson["question"], lesson["minutes"], lid))
                        flash("Aula salva.")
                    elif action == "apagar_aula":
                        db.execute("DELETE FROM course_lessons WHERE id=?", (lid,))
                        ids.remove(lid)
                    else:
                        i = ids.index(lid)
                        j = i - 1 if action == "subir" else i + 1
                        if 0 <= j < len(ids):
                            ids[i], ids[j] = ids[j], ids[i]
                    for pos, x in enumerate(ids, 1):
                        db.execute("UPDATE course_lessons SET pos=? WHERE id=?", (pos, x))
                elif action == "publicar":
                    if not lessons:
                        raise ValueError("Acrescente pelo menos uma aula antes de publicar.")
                    first = c["published"] is None
                    db.execute("UPDATE courses SET status='publicado', published=COALESCE(published, ?), updated=? WHERE id=?", (now, now, course_id))
                    if first and request.form.get("anunciar"):
                        db.execute("""INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,course_id) VALUES(?,?,1,'post',?,?, 'publico', ?)""",
                                   (user["id"], c["group_id"], social._text(request.form.get("anuncio"), 600) or f"Curso novo: {c['title']}.", now, course_id))
                    flash("Curso publicado." + (" O anúncio foi para a página e para o feed de quem a segue." if first and request.form.get("anunciar") else ""))
                elif action in ("arquivar", "rascunho"):
                    db.execute("UPDATE courses SET status=?, updated=? WHERE id=?", ("arquivado" if action == "arquivar" else "rascunho", now, course_id))
                    flash("Curso arquivado: some da página, mas quem já fez continua vendo no próprio histórico." if action == "arquivar" else "Curso voltou para rascunho.")
                else:
                    abort(400)
        except ValueError as problem:
            flash(str(problem))
            return render_template("course_edit.html", c=c, lessons=lessons, levels=LEVELS, section="grupos", form=request.form, action=action,
                                   cover_hint=social.COVER_HINT, max_lessons=MAX_LESSONS), 400
        return redirect(url_for("social.edit_course", course_id=course_id, _anchor=request.form.get("ancora") or None), code=303)
    return render_template("course_edit.html", c=c, lessons=lessons, levels=LEVELS, section="grupos", form={}, action="",
                           cover_hint=social.COVER_HINT, max_lessons=MAX_LESSONS)


@bp.get("/comunidade/curso/<int:course_id>")
def course(course_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    lessons = _lessons(db, course_id)
    done = _done_ids(db, user, course_id)
    enrolled = bool(user and db.execute("SELECT 1 FROM course_enrollments WHERE user_id=? AND course_id=?", (user["id"], course_id)).fetchone())
    students = db.execute("SELECT count(*) FROM course_enrollments WHERE course_id=?", (course_id,)).fetchone()[0]
    upcoming = next((x for x in lessons if x["id"] not in done), None)
    finished = bool(lessons) and len(done & {x["id"] for x in lessons}) == len(lessons)
    return render_template("course.html", c=c, lessons=lessons, done=done, enrolled=enrolled, students=students, upcoming=upcoming,
                           finished=finished, levels=LEVELS, section="grupos", minutes=sum(x["minutes"] for x in lessons))


@bp.post("/comunidade/curso/<int:course_id>/inscrever")
@login_required
def enroll(course_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    with db:
        db.execute("INSERT OR IGNORE INTO course_enrollments(user_id,course_id,created) VALUES(?,?,?)", (user["id"], course_id, social._now()))
        db.execute("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created) VALUES(?,?,?,?)", (c["group_id"], user["id"], "membro", social._now()))
    first = db.execute("SELECT id FROM course_lessons WHERE course_id=? ORDER BY pos, id LIMIT 1", (course_id,)).fetchone()
    flash("Inscrição feita. Você passou a seguir a página do curso.")
    return redirect(url_for("social.lesson", course_id=course_id, lesson_id=first["id"]) if first else url_for("social.course", course_id=course_id), code=303)


@bp.get("/comunidade/curso/<int:course_id>/aula/<int:lesson_id>")
def lesson(course_id, lesson_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    lessons = _lessons(db, course_id)
    at = next((i for i, x in enumerate(lessons) if x["id"] == lesson_id), None)
    if at is None:
        abort(404)
    item = lessons[at]
    verses, link = passage_verses(item["passage"]) if item["passage"] else ([], None)
    done = _done_ids(db, user, course_id)
    note = ""
    if user:
        row = db.execute("SELECT note FROM course_progress WHERE user_id=? AND lesson_id=?", (user["id"], lesson_id)).fetchone()
        note = row["note"] if row else ""
    return render_template("course_lesson.html", c=c, lessons=lessons, item=item, at=at, verses=verses, passage_link=link, done=done, note=note,
                           prev=lessons[at - 1] if at else None, next=lessons[at + 1] if at + 1 < len(lessons) else None,
                           embed=social.video_embed(item["video"]) if item["video"] else None, section="grupos")


@bp.post("/comunidade/curso/<int:course_id>/aula/<int:lesson_id>/concluir")
@login_required
def finish_lesson(course_id, lesson_id):
    """Marca a aula (e guarda a resposta pessoal à pergunta, que só a própria pessoa vê). Na última, conclui o curso."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    lessons = _lessons(db, course_id)
    ids = [x["id"] for x in lessons]
    if lesson_id not in ids:
        abort(404)
    now = social._now()
    note = social._text(request.form.get("nota"), 2000)
    with db:
        db.execute("INSERT OR IGNORE INTO course_enrollments(user_id,course_id,created) VALUES(?,?,?)", (user["id"], course_id, now))
        new = db.execute("SELECT 1 FROM course_progress WHERE user_id=? AND lesson_id=?", (user["id"], lesson_id)).fetchone() is None
        db.execute("""INSERT INTO course_progress(user_id,lesson_id,course_id,done,note) VALUES(?,?,?,?,?)
                      ON CONFLICT(user_id,lesson_id) DO UPDATE SET note=excluded.note""", (user["id"], lesson_id, course_id, now, note))
        done = _done_ids(db, user, course_id)
        complete = set(ids) <= done
        newly_finished = False
        if complete:
            newly_finished = db.execute("UPDATE course_enrollments SET finished=? WHERE user_id=? AND course_id=? AND finished IS NULL",
                                        (now, user["id"], course_id)).rowcount > 0
    if new:
        _emit(db, user["id"], "aula_concluida", {"course_id": course_id, "lesson_id": lesson_id})
    if newly_finished:
        _emit(db, user["id"], "curso_concluido", {"course_id": course_id, "group_id": c["group_id"], "lessons": len(ids)})
        owner = db.execute("SELECT created_by FROM courses WHERE id=?", (course_id,)).fetchone()["created_by"]
        if owner and owner != user["id"]:
            with db:
                friends.notify(db, owner, "curso_concluido", user["id"], course_id)
        flash("Curso concluído. Parabéns!")
        return redirect(url_for("social.course", course_id=course_id, concluido=1), code=303)
    at = ids.index(lesson_id)
    if at + 1 < len(ids):
        return redirect(url_for("social.lesson", course_id=course_id, lesson_id=ids[at + 1]), code=303)
    return redirect(url_for("social.course", course_id=course_id), code=303)


@bp.post("/comunidade/curso/<int:course_id>/compartilhar")
@login_required
def share_course(course_id):
    """Quem concluiu conta no feed (amigos, por padrão). Uma vez por curso."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _course(db, course_id, user)
    row = db.execute("SELECT finished FROM course_enrollments WHERE user_id=? AND course_id=?", (user["id"], course_id)).fetchone()
    if not row or not row["finished"]:
        abort(403)
    if db.execute("SELECT 1 FROM posts WHERE user_id=? AND course_id=? AND group_id IS NULL AND hidden=0", (user["id"], course_id)).fetchone():
        flash("Você já contou sobre este curso no feed.")
        return redirect(url_for("social.course", course_id=course_id), code=303)
    audience = request.form.get("audience") if request.form.get("audience") in friends.AUDIENCES else "amigos"
    body = social._text(request.form.get("body"), 600) or f"Concluí o curso {c['title']}, de {c['group_name']}."
    with db:
        cur = db.execute("INSERT INTO posts(user_id,kind,body,created,audience,course_id) VALUES(?,?,?,?,?,?)",
                         (user["id"], "post", body, social._now(), audience, course_id))
    flash("Publicado no seu perfil e no feed.")
    return redirect(url_for("social.post_page", post_id=cur.lastrowid), code=303)

