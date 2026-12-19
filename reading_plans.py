"""Trilhas de estudo: caminhos curtos por necessidade, com passagem, contexto, pergunta e prática.

O conteúdo editorial está em trails_content.py. Cada trecho vem do mesmo acervo da Bíblia
aberta. Só a escolha explícita de marcar um dia escreve no banco privado. O nome interno
(reading_plans) e a tabela continuam os mesmos para preservar o progresso de quem já usava os planos.
"""
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

import corpus
from accounts import login_required
from core import get_db, write_one
import trails_deep
from trails_content import CATEGORIES, CLOSING, COVERS, FAMILIES, NEXT, TRAILS


bp = Blueprint("reading_plans", __name__, url_prefix="/trilhas")
# Os endereços antigos continuam funcionando: /planos/... leva para /trilhas/...
legacy = Blueprint("planos_legado", __name__)
CATEGORY_NAMES = dict(CATEGORIES)


@dataclass(frozen=True)
class Reading:
    """As coordenadas identificam a passagem mesmo se mudarmos a ordem dos dias."""

    title: str
    book: str
    chapter: int
    first: int
    last: int
    context: str
    question: str
    practice: str
    extra: dict = None      # lição profunda: abertura, ensinamento, conexões, curiosidade, oração… (trails_deep)

    @property
    def key(self):
        return f"{self.book}-{self.chapter}-{self.first}"

    @property
    def reference(self):
        return f"{corpus.BOOKS[self.book]} {self.chapter}:{self.first}–{self.last}"


@dataclass(frozen=True)
class Plan:
    """Uma trilha. O nome da classe é antigo; a chave curta compõe o endereço compartilhável."""

    slug: str
    title: str
    category: str
    icon: str
    colors: tuple
    minutes: int
    level: str
    need: str
    description: str
    readings: tuple
    family: str = "necessidades"
    deep: dict = None       # dados da trilha profunda (introdução, o que levar, encerramento, revisão)

    @property
    def collection(self):
        return CATEGORY_NAMES[self.category]

    @property
    def cover(self):
        return (self.deep or {}).get("cover") or COVERS.get(self.slug, "colinas")

    @property
    def family_name(self):
        return FAMILY_NAMES.get(self.family, "")


FAMILY_NAMES = {slug: name for slug, name, _ in FAMILIES}
PLANS = {
    row[0]: Plan(*row[:9], tuple(Reading(*day) for day in row[9]))
    for row in TRAILS
}


def _deep_plan(data):
    readings = []
    for lesson in data["lessons"]:
        book, chapter, first, last = lesson["passagem"]
        readings.append(Reading(lesson["titulo"], book, chapter, first, last, lesson["contexto"], lesson["pergunta"],
                                lesson["pratica"], lesson))
    plan = Plan(data["slug"], data["title"], data["category"], data["icon"], tuple(data["colors"]), data["minutes"],
                data["level"], data["need"], data["description"], tuple(readings), data["family"], data)
    if data.get("next"):
        NEXT.setdefault(data["slug"], data["next"])
    if data.get("closing"):
        CLOSING.setdefault(data["slug"], tuple(data["closing"]))
    return plan


for _data in trails_deep.load_all():
    PLANS[_data["slug"]] = _deep_plan(_data)


def init_reading_plans(db):
    """A chave composta impede duplicatas e a cascata acompanha a exclusão da conta."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS reading_plan_days (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            plan_slug TEXT NOT NULL,
            reading_key TEXT NOT NULL,
            PRIMARY KEY (user_id, plan_slug, reading_key)
        );
        CREATE TABLE IF NOT EXISTS trail_notes (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            plan_slug TEXT NOT NULL,
            reading_key TEXT NOT NULL,
            body TEXT NOT NULL DEFAULT '',
            updated TEXT NOT NULL,
            PRIMARY KEY (user_id, plan_slug, reading_key)
        );
    """)


def _completed():
    """Uma consulta basta para listar todas as marcas deste perfil, inclusive no Turso."""
    completed = {slug: set() for slug in PLANS}
    if g.user:
        rows = get_db().execute(
            "SELECT plan_slug, reading_key FROM reading_plan_days WHERE user_id=?", (g.user["id"],)
        )
        for slug, key in rows:
            if slug in completed:
                completed[slug].add(key)
    return completed


def _next_day(plan, done):
    return next((i for i, reading in enumerate(plan.readings, 1) if reading.key not in done), None)


@bp.get("")
def index():
    """O catálogo abre para visitantes; somente a pessoa autenticada vê o próprio progresso."""
    completed = _completed()
    counts = {plan.slug: sum(day.key in completed[plan.slug] for day in plan.readings)
              for plan in PLANS.values()}
    theme = request.args.get("tema")
    if theme not in CATEGORY_NAMES:
        theme = None
    shelf = request.args.get("estante") if g.user and request.args.get("estante") in SHELVES else None
    family = request.args.get("familia") if request.args.get("familia") in FAMILY_NAMES else None
    total_days = {plan.slug: len(plan.readings) for plan in PLANS.values()}
    shown = [plan for plan in PLANS.values() if theme in (None, plan.category) and family in (None, plan.family)
             and _on_shelf(shelf, counts[plan.slug], total_days[plan.slug])]
    shown.sort(key=lambda p: p.deep is None)        # as trilhas profundas primeiro
    shelf_counts = {key: sum(_on_shelf(key, counts[s], total_days[s]) for s in PLANS) for key in SHELVES}
    # Retomar: a trilha começada e não terminada com mais dias lidos.
    started = [plan for plan in PLANS.values() if 0 < counts[plan.slug] < len(plan.readings)]
    resume = max(started, key=lambda plan: counts[plan.slug], default=None)
    resume_day = _next_day(resume, completed[resume.slug]) if resume else None
    finished = sum(counts[plan.slug] == len(plan.readings) for plan in PLANS.values())
    return render_template("reading_plans.html", plans=shown, counts=counts, categories=CATEGORIES, theme=theme,
                           resume=resume, resume_day=resume_day, finished=finished, total=len(PLANS),
                           shelf=shelf, shelves=SHELVES, shelf_counts=shelf_counts, completed=completed,
                           family=family, families=[f for f in FAMILIES if any(p.family == f[0] for p in PLANS.values())])


SHELVES = {"andamento": "Em andamento", "comecar": "Para começar", "concluidas": "Concluídas"}


def _on_shelf(shelf, count, total):
    if shelf is None:
        return True
    return {"andamento": 0 < count < total, "comecar": count == 0, "concluidas": count == total}[shelf]


def next_trail(slug, finished=()):
    """A sugestão editorial, se ainda não foi concluída; senão a primeira trilha em aberto de outro tema."""
    suggestion = PLANS.get(NEXT.get(slug))
    if suggestion and suggestion.slug not in finished:
        return suggestion
    here = PLANS[slug].category
    return next((p for p in PLANS.values() if p.slug not in finished and p.slug != slug and p.category != here),
                next((p for p in PLANS.values() if p.slug not in finished and p.slug != slug), None))


def _notes(slug):
    if not g.user:
        return {}
    return {r[0]: r[1] for r in get_db().execute(
        "SELECT reading_key, body FROM trail_notes WHERE user_id=? AND plan_slug=? AND body<>''", (g.user["id"], slug))}


def _by_book():
    """Livro → lições (trilha, dia, leitura) cuja passagem principal está nele, na ordem da Bíblia."""
    books = {}
    for plan in PLANS.values():
        for day, reading in enumerate(plan.readings, 1):
            books.setdefault(reading.book, []).append((plan, day, reading))
    for items in books.values():
        items.sort(key=lambda x: (x[2].chapter, x[2].first))
    return {code: books[code] for code in corpus.BOOKS if code in books}


@bp.get("/livros")
def books_index():
    books = _by_book()
    return render_template("reading_plans_books.html", books=books, book_names=corpus.BOOKS, book=None, items=None)


@bp.get("/livro/<book>")
def book_page(book):
    books = _by_book()
    if book not in books:
        abort(404)
    return render_template("reading_plans_books.html", books=books, book_names=corpus.BOOKS, book=book, items=books[book])


@bp.get("/<slug>")
@bp.get("/<slug>/dia/<int:day>")
def detail(slug, day=None):
    """A URL sem dia retoma a primeira leitura em aberto. Um link com dia é permanente."""
    plan = PLANS.get(slug)
    if plan is None:
        abort(404)
    completed = _completed()[slug]
    if day is None:
        day = _next_day(plan, completed) or 1
    if not 1 <= day <= len(plan.readings):
        abort(404)
    reading = plan.readings[day - 1]
    # O acervo tem linhas que agrupam versículos. A interseção dos dois
    # intervalos também inclui essas linhas, uma única vez e na ordem da edição.
    with closing(corpus._connect()) as db:
        verses = db.execute("""
            SELECT id, verse, text FROM verses WHERE book_code=? AND chapter=?
            AND start_verse<=? AND end_verse>=? AND text<>'' ORDER BY start_verse
        """, (reading.book, reading.chapter, reading.last, reading.first)).fetchall()
    count = sum(item.key in completed for item in plan.readings)
    related = [other for other in PLANS.values() if other.category == plan.category and other.slug != slug][:2]
    notes = _notes(slug)
    support, links = [], []
    if reading.extra:
        for book, chapter, first, last in reading.extra.get("apoio", []):
            support.append({"label": trails_deep.ref_label(book, chapter, first, last), "book": book, "chapter": chapter, "first": first})
        for item in reading.extra.get("conexoes", []):
            book, chapter, first, last = item["ref"]
            rows = trails_deep.passage(book, chapter, first, last)
            links.append({"label": trails_deep.ref_label(book, chapter, first, last), "text": item["texto"],
                          "verses": rows, "book": book, "chapter": chapter, "first": first})
    finished = set()
    mascot = None
    if g.user:
        finished = {r[0] for r in get_db().execute(
            "SELECT ref FROM journey_events WHERE user_id=? AND kind='trail_done'", (g.user["id"],))}
        import achievements
        st = achievements.state()
        mascot = st["equipped"]["mascot"]
    following = plan.readings[day] if day < len(plan.readings) else None
    key_verse = _key_verse(reading)
    return render_template("reading_plans_detail.html", key_verse=key_verse, plan=plan, day=day, reading=reading,
                           verses=verses, completed=completed, count=count, related=related, notes=notes,
                           note=notes.get(reading.key, ""), following=following, mascot=mascot,
                           support=support, links=links, tags=trails_deep.TAGS,
                           just_marked=request.args.get("feito") == "1",
                           upcoming=next_trail(slug, finished) if count == len(plan.readings) else None)


@bp.post("/<slug>/dia/<int:day>/caderno")
@login_required
def save_note(slug, day):
    """Caderno da trilha: só a pessoa vê. Texto vazio apaga a anotação."""
    plan = PLANS.get(slug)
    if plan is None or not 1 <= day <= len(plan.readings):
        abort(404)
    if g.user["disabled"]:
        abort(403)
    body = (request.form.get("body") or "").strip()[:1000]
    key = plan.readings[day - 1].key
    import journey
    if body:
        write_one("""INSERT INTO trail_notes(user_id, plan_slug, reading_key, body, updated) VALUES(?,?,?,?,?)
                     ON CONFLICT(user_id, plan_slug, reading_key) DO UPDATE SET body=excluded.body, updated=excluded.updated""",
                  (g.user["id"], slug, key, body, journey.today().isoformat()))
        import achievements
        achievements.sync()
        flash("Anotação guardada no seu caderno.", "toast")
    elif get_db().execute("SELECT 1 FROM trail_notes WHERE user_id=? AND plan_slug=? AND reading_key=?", (g.user["id"], slug, key)).fetchone():
        write_one("DELETE FROM trail_notes WHERE user_id=? AND plan_slug=? AND reading_key=?", (g.user["id"], slug, key))
        flash("Anotação apagada.", "toast")
    else:                       # nada escrito e nada guardado: não há o que apagar
        flash("Escreva algo antes de guardar no caderno.", "toast")
    return redirect(url_for("reading_plans.detail", slug=slug, day=day, _anchor="caderno"), code=303)


@bp.get("/<slug>/concluida")
@login_required
def finished_page(slug):
    """A chegada: datas reais, o caderno relido, o versículo de fechamento e a próxima trilha."""
    plan = PLANS.get(slug)
    if plan is None:
        abort(404)
    done = _completed()[slug]
    if not all(r.key in done for r in plan.readings):
        return redirect(url_for("reading_plans.detail", slug=slug))
    db = get_db()
    days = [r[0] for r in db.execute(
        "SELECT day FROM journey_events WHERE user_id=? AND kind='plan_day' AND ref LIKE ? ORDER BY day",
        (g.user["id"], slug + ":%"))]
    finished_rows = {r[0] for r in db.execute("SELECT ref FROM journey_events WHERE user_id=? AND kind='trail_done'", (g.user["id"],))}
    import achievements
    import journey
    book, chapter, verse_n, line = CLOSING.get(slug, (None, None, None, ""))
    closing_verse = journey.verse_by_reference(book, chapter, verse_n) if book else None
    shared = ("t:" + slug) in achievements.shared_refs(db, g.user["id"])
    import achievements as ach
    return render_template("reading_plans_done.html", plan=plan, notes=_notes(slug), start=days[0] if days else None,
                           end=days[-1] if days else None, closing=closing_verse, closing_line=line, shared=shared,
                           upcoming=next_trail(slug, finished_rows), sharing_on=ach._community_ready(),
                           gentle=plan.category == "dor")


@bp.post("/<slug>/dia/<int:day>/progresso")
@login_required
def progress(slug, day):
    """Recebe o estado desejado, para que repetir um envio preserve o resultado."""
    plan = PLANS.get(slug)
    if plan is None or not 1 <= day <= len(plan.readings):
        abort(404)
    key = (g.user["id"], slug, plan.readings[day - 1].key)
    state = request.form.get("state")
    if state == "read":
        if g.user["disabled"]:
            abort(403, description="Sua conta está suspensa para novas marcas de leitura.")
        write_one("""INSERT INTO reading_plan_days(user_id, plan_slug, reading_key) VALUES(?,?,?)
                     ON CONFLICT(user_id, plan_slug, reading_key) DO NOTHING""", key)
        import journey
        ref = f"{slug}:{plan.readings[day - 1].key}"
        if not get_db().execute("SELECT 1 FROM journey_events WHERE user_id=? AND kind='plan_day' AND ref=?",
                                (g.user["id"], ref)).fetchone():       # desmarcar e marcar de novo em outro dia não paga de novo
            journey.award("plan_day", ref)
        done = {r[0] for r in get_db().execute(
            "SELECT reading_key FROM reading_plan_days WHERE user_id=? AND plan_slug=?", (g.user["id"], slug))}
        already = get_db().execute("SELECT 1 FROM journey_events WHERE user_id=? AND kind='trail_done' AND ref=?",
                                   (g.user["id"], slug)).fetchone()
        if all(reading.key in done for reading in plan.readings):
            if not already:
                journey.award("trail_done", slug)
                return redirect(url_for("reading_plans.finished_page", slug=slug), code=303)
            flash(f"Trilha concluída: {plan.title}.", "toast")
        else:
            return redirect(url_for("reading_plans.detail", slug=slug, day=day, feito=1, _anchor="progresso"), code=303)
    elif state == "unread":
        write_one("DELETE FROM reading_plan_days WHERE user_id=? AND plan_slug=? AND reading_key=?", key)
        flash(f"Marca de leitura do dia {day} removida.", "toast")
    else:
        abort(400)
    # Permanecer no dia lido permite revisitar a pergunta e desfazer o toque.
    return redirect(url_for("reading_plans.detail", slug=slug, day=day, _anchor="progresso"), code=303)


@legacy.route("/planos", defaults={"rest": ""}, methods=["GET", "POST"])
@legacy.route("/planos/<path:rest>", methods=["GET", "POST"])
def old_address(rest):
    """308 preserva o método, então um formulário antigo ainda chega ao destino."""
    target = "/trilhas" + (("/" + rest) if rest else "")
    return redirect(target, code=308)


# ───────────────────── Ligações com o resto do site ─────────────────────

def _key_verse(reading):
    """Versículo-chave da lição (para o baralho de memorização): o marcado no conteúdo ou o primeiro da passagem."""
    import journey
    import verse_quality
    if (reading.extra or {}).get("chave"):
        return journey.verse_by_reference(*reading.extra["chave"])
    # Sem marcação: o primeiro versículo da passagem que faz sentido sozinho (não "Ele lhes disse:").
    for number in range(reading.first, reading.last + 1):
        verse = journey.verse_by_reference(reading.book, reading.chapter, number)
        if verse and verse_quality.presentable(verse["text"]):
            return verse_quality.present(verse)
    return None


_VERSE_INDEX = {}


def trail_for_verse(book, chapter, verse):
    """(trilha, dia) em que um versículo é a leitura do dia. Trilhas profundas têm preferência."""
    if not _VERSE_INDEX:
        for plan in sorted(PLANS.values(), key=lambda p: p.deep is None, reverse=True):
            for day, reading in enumerate(plan.readings, 1):
                for v in range(reading.first, reading.last + 1):
                    _VERSE_INDEX[(reading.book, reading.chapter, v)] = (plan, day)
        # Depois, passagens de apoio e conexões das trilhas profundas (sem tomar o lugar de uma leitura principal).
        for plan in PLANS.values():
            for day, reading in enumerate(plan.readings, 1):
                extra = reading.extra or {}
                for b, c, first, last in [*extra.get("apoio", []), *[x["ref"] for x in extra.get("conexoes", [])]]:
                    for v in range(first, last + 1):
                        _VERSE_INDEX.setdefault((b, c, v), (plan, day))
    return _VERSE_INDEX.get((book, chapter, verse))


# Humor do dia → trilhas que conversam com ele (a primeira é a sugestão principal).
MOOD_TRAILS = {
    "ansioso": ("paz-para-a-mente", "aprender-a-orar"), "cansado": ("paz-para-a-mente", "quando-faltam-palavras"),
    "com-medo": ("coragem-para-seguir", "paz-para-a-mente"), "sem-rumo": ("proposito-e-chamado", "sabedoria-no-cotidiano"),
    "grato": ("quando-faltam-palavras", "a-mesa-com-jesus"), "alegre": ("amar-de-verdade", "jesus-em-marcos"),
    "sozinho": ("perdidos-e-achados", "a-mesa-com-jesus"), "de-luto": ("quando-a-dor-chega", "quando-faltam-palavras"),
    "com-raiva": ("aprender-a-perdoar", "amar-de-verdade"), "culpado": ("perdidos-e-achados", "aprender-a-perdoar"),
    "sem-forcas": ("coragem-para-seguir", "quando-a-dor-chega"), "com-duvida": ("jesus-em-marcos", "sabedoria-no-cotidiano"),
}


def trails_for_mood(slug):
    return [PLANS[s] for s in MOOD_TRAILS.get(slug, ()) if s in PLANS]


# Capas ilustradas, uma por trilha (static/capas/<slug>.webp). Trilha sem arquivo usa a gravura de _covers.html.
ILLUSTRATED_COVERS = frozenset(p.stem for p in (Path(__file__).resolve().parent / "static" / "capas").glob("*.webp"))


@bp.record_once
def _globals(state):
    state.app.jinja_env.globals.update(trail_for_verse=trail_for_verse, trails_for_mood=trails_for_mood,
                                       illustrated_covers=ILLUSTRATED_COVERS)
