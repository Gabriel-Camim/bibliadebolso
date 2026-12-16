"""Trilhas de estudo: caminhos curtos por necessidade, com passagem, contexto, pergunta e prática.

O conteúdo editorial está em trails_content.py. Cada trecho vem do mesmo acervo da Bíblia
aberta. Só a escolha explícita de marcar um dia escreve no banco privado. O nome interno
(reading_plans) e a tabela continuam os mesmos para preservar o progresso de quem já usava os planos.
"""
from contextlib import closing
from dataclasses import dataclass

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

import corpus
from accounts import login_required
from core import get_db, write_one
from trails_content import CATEGORIES, TRAILS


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

    @property
    def collection(self):
        return CATEGORY_NAMES[self.category]

    @property
    def cover(self):
        return "arte/" + COVERS.get(self.slug, "colinas") + ".webp"


# Ilustração de capa de cada trilha (static/arte/<nome>.webp).
COVERS = {
    "paz-para-a-mente": "mar", "quando-a-dor-chega": "deserto",
    "aprender-a-perdoar": "bosque", "amar-de-verdade": "colinas",
    "coragem-para-seguir": "montanha", "proposito-e-chamado": "trigo",
    "jesus-em-marcos": "galileia", "a-mesa-com-jesus": "mesa",
    "aprender-a-orar": "capela", "quando-faltam-palavras": "noite",
    "sabedoria-no-cotidiano": "pergaminho",
}


PLANS = {
    row[0]: Plan(*row[:9], tuple(Reading(*day) for day in row[9]))
    for row in TRAILS
}


PROGRESS_SQL = "SELECT plan_slug, reading_key FROM reading_plan_days WHERE user_id=? ORDER BY rowid"


def continue_from(rows):
    """Mesma regra de continue_trail, a partir das linhas de PROGRESS_SQL (permite ler tudo numa só viagem)."""
    rows = [(r[0], r[1]) for r in rows]
    plan = PLANS.get(rows[-1][0]) if rows else None
    if plan is None:
        return None
    done = {key for slug, key in rows if slug == plan.slug}
    for number, reading in enumerate(plan.readings, 1):
        if reading.key not in done:
            return plan, number
    return None


def continue_trail(user_id):
    """(trilha, próximo dia) da trilha em que a pessoa marcou leitura por último e ainda não terminou; None se não houver."""
    db = get_db()
    last = db.execute("SELECT plan_slug FROM reading_plan_days WHERE user_id=? ORDER BY rowid DESC LIMIT 1", (user_id,)).fetchone()
    plan = PLANS.get(last["plan_slug"]) if last else None
    if plan is None:
        return None
    done = {r[0] for r in db.execute("SELECT reading_key FROM reading_plan_days WHERE user_id=? AND plan_slug=?", (user_id, plan.slug))}
    for number, reading in enumerate(plan.readings, 1):
        if reading.key not in done:
            return plan, number
    return None


def init_reading_plans(db):
    """A chave composta impede duplicatas e a cascata acompanha a exclusão da conta."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS reading_plan_days (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            plan_slug TEXT NOT NULL,
            reading_key TEXT NOT NULL,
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
    shown = [plan for plan in PLANS.values() if theme in (None, plan.category)]
    # Retomar: a trilha começada e não terminada com mais dias lidos.
    started = [plan for plan in PLANS.values() if 0 < counts[plan.slug] < len(plan.readings)]
    resume = max(started, key=lambda plan: counts[plan.slug], default=None)
    resume_day = _next_day(resume, completed[resume.slug]) if resume else None
    finished = sum(counts[plan.slug] == len(plan.readings) for plan in PLANS.values())
    return render_template("reading_plans.html", plans=shown, counts=counts, categories=CATEGORIES, theme=theme,
                           resume=resume, resume_day=resume_day, finished=finished, total=len(PLANS))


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
    groups, lines = [], []
    if g.user:
        db = get_db()
        groups = db.execute("""SELECT g.code, g.name, g.owner_id, t.plan_slug AS trail FROM prayer_groups g
                               JOIN prayer_members m ON m.group_id=g.id LEFT JOIN prayer_group_trails t ON t.group_id=g.id
                               WHERE m.user_id=? ORDER BY m.joined_at DESC""", (g.user["id"],)).fetchall()
        lines = db.execute("SELECT id, body, created_at FROM diary_entries WHERE user_id=? AND prompt=? ORDER BY created_at DESC LIMIT 5",
                           (g.user["id"], reading.question)).fetchall()
    return render_template("reading_plans_detail.html", plan=plan, day=day, reading=reading, groups=groups, lines=lines,
                           verses=verses, completed=completed, count=count, related=related)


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
            flash(f"Trilha concluída: {plan.title}. Parabéns!", "toast")
        else:
            flash(f"Dia {day} marcado como lido.", "toast")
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
