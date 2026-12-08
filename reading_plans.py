"""Planos de leitura editoriais e o progresso particular de cada leitor.

Os roteiros são conteúdo do site. Cada trecho vem diretamente do mesmo acervo
da Bíblia aberta. Só a escolha explícita de marcar um dia escreve no banco privado.
"""
from contextlib import closing
from dataclasses import dataclass

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

import corpus
from accounts import login_required
from core import get_db, write_one


bp = Blueprint("reading_plans", __name__, url_prefix="/planos")


@dataclass(frozen=True)
class Reading:
    """As coordenadas identificam a passagem mesmo se mudarmos a ordem dos dias."""

    title: str
    book: str
    chapter: int
    first: int
    last: int
    question: str

    @property
    def key(self):
        return f"{self.book}-{self.chapter}-{self.first}"

    @property
    def reference(self):
        return f"{corpus.BOOKS[self.book]} {self.chapter}:{self.first}–{self.last}"


@dataclass(frozen=True)
class Plan:
    """A chave curta e estável também compõe o endereço compartilhável do plano."""

    slug: str
    title: str
    description: str
    collection: str
    icon: str
    readings: tuple[Reading, ...]


# Cada dia tem uma pergunta original para ajudar a voltar ao próprio texto.
# Acrescentar um dia aqui o disponibiliza a todos, preservando as marcas anteriores.
PLANS = {
    plan.slug: plan for plan in (
        Plan("a-mesa-com-jesus", "À mesa com Jesus",
             "Três refeições no evangelho de Lucas. Observe quem recebe o convite, quem serve e quem ganha lugar à mesa.",
             "Evangelhos", "emblem", (
                 Reading("Um convite inesperado", "LUK", 5, 27, 32,
                         "Levi deixa tudo e, logo depois, oferece um banquete. Quem se aproxima de Jesus nessa mesa? Quem prefere ficar à distância?"),
                 Reading("Os lugares do banquete", "LUK", 14, 7, 14,
                         "Jesus começa falando a quem foi convidado e termina falando a quem convida. O que muda quando você lê o conselho de cada lado da mesa?"),
                 Reading("O pão em Emaús", "LUK", 24, 28, 35,
                         "Os viajantes convidam Jesus a ficar. Quem toma a iniciativa quando o pão chega à mesa? Releia o gesto que abre os olhos dos dois."),
             )),
        Plan("quando-faltam-palavras", "Quando faltam palavras",
             "Quatro salmos emprestam palavras para a alegria, a inquietação, a espera e a gratidão.",
             "Salmos", "feather", (
                 Reading("Olhar para o céu", "PSA", 8, 3, 9,
                         "O olhar do salmista passa da lua e das estrelas para os seres humanos. Que responsabilidade acompanha essa mudança de escala?"),
                 Reading("Repetir uma pergunta", "PSA", 13, 1, 6,
                         "Leia o salmo em voz baixa. Em que ponto as perguntas dão lugar a um pedido? Que palavras aparecem só no final?"),
                 Reading("Aprender a esperar", "PSA", 130, 1, 8,
                         "Compare a espera de quem ora com a das sentinelas. Quando o salmista passa de uma experiência pessoal para um convite a Israel?"),
                 Reading("Dar nome ao que é bom", "PSA", 103, 1, 5,
                         "A quem o salmista se dirige logo no início? Observe os verbos usados para lembrar os benefícios que recebeu."),
             )),
        Plan("sabedoria-no-cotidiano", "Sabedoria no cotidiano",
             "Cinco leituras aproximam a sabedoria bíblica de decisões que cabem em um dia comum.",
             "Vida cotidiana", "leaf", (
                 Reading("Antes de responder", "JAS", 1, 19, 25,
                         "O trecho começa falando de ouvir e termina falando de fazer. O que a imagem do espelho acrescenta a esse percurso?"),
                 Reading("Escolher as palavras", "PRO", 15, 1, 4,
                         "Quais consequências aparecem ao lado de cada modo de falar? Pense em uma conversa em que a primeira resposta fez diferença."),
                 Reading("Pedir companhia", "ECC", 4, 9, 12,
                         "Observe as situações concretas em que duas pessoas se ajudam. Qual delas lembra uma ajuda que você já deu ou recebeu?"),
                 Reading("Reparar em quem passa", "LUK", 10, 30, 37,
                         "Que verbos descrevem o cuidado do samaritano? Leia devagar para perceber o que ele faz depois do primeiro socorro."),
                 Reading("Deixar o amanhã chegar", "MAT", 6, 25, 34,
                         "Por que Jesus convida quem escuta a observar aves e flores? Como a última frase conversa com as imagens anteriores?"),
             )),
    )
}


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


@bp.get("")
def index():
    """O catálogo abre para visitantes; somente a pessoa autenticada vê o próprio progresso."""
    completed = _completed()
    counts = {plan.slug: sum(day.key in completed[plan.slug] for day in plan.readings)
              for plan in PLANS.values()}
    return render_template("reading_plans.html", plans=PLANS.values(), counts=counts)


@bp.get("/<slug>")
@bp.get("/<slug>/dia/<int:day>")
def detail(slug, day=None):
    """A URL sem dia retoma a primeira leitura em aberto. Um link com dia é permanente."""
    plan = PLANS.get(slug)
    if plan is None:
        abort(404)
    completed = _completed()[slug]
    if day is None:
        day = next((i for i, reading in enumerate(plan.readings, 1) if reading.key not in completed), 1)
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
    return render_template("reading_plans_detail.html", plan=plan, day=day, reading=reading,
                           verses=verses, completed=completed, count=count)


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
        flash(f"Dia {day} marcado como lido.", "toast")
    elif state == "unread":
        write_one("DELETE FROM reading_plan_days WHERE user_id=? AND plan_slug=? AND reading_key=?", key)
        flash(f"Marca de leitura do dia {day} removida.", "toast")
    else:
        abort(400)
    # Permanecer no dia lido permite revisitar a pergunta e desfazer o toque.
    return redirect(url_for("reading_plans.detail", slug=slug, day=day, _anchor="progresso"), code=303)
