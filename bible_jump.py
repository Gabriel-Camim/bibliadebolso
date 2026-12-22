"""Atalhos do índice para abrir uma referência ou uma folha da edição digital."""
import re
from contextlib import closing

from flask import Blueprint, flash, jsonify, redirect, request, url_for

import bible_browser
import corpus

bp = Blueprint("bible_jump", __name__)

# As abreviaturas são aliases de navegação. A grafia exibida vem sempre da BPM.
# Remover espaços permite escrever tanto "1 Co" quanto "1Co".
def _key(text):
    return corpus._fold(text).replace(" ", "").replace(".", "")


ALIASES = {_key(label): code for label, code in corpus.BOOK_ALIASES.items()}
ALIASES.update({_key(code): code for code in corpus.BOOKS})
ALIASES.update({
    "gn":"GEN", "ex":"EXO", "lv":"LEV", "nm":"NUM", "dt":"DEU", "js":"JOS",
    "jz":"JDG", "rt":"RUT", "1sm":"1SA", "2sm":"2SA", "1rs":"1KI", "2rs":"2KI",
    "1cr":"1CH", "2cr":"2CH", "ed":"EZR", "ne":"NEH", "et":"EST", "sl":"PSA",
    "pv":"PRO", "ec":"ECC", "ct":"SNG", "is":"ISA", "jr":"JER", "lm":"LAM",
    "ez":"EZK", "dn":"DAN", "os":"HOS", "jl":"JOL", "am":"AMO", "ob":"OBA",
    "jn":"JON", "mq":"MIC", "na":"NAM", "hc":"HAB", "sf":"ZEP", "ag":"HAG",
    "zc":"ZEC", "ml":"MAL", "mt":"MAT", "mc":"MRK", "lc":"LUK", "jo":"JHN",
    "at":"ACT", "rm":"ROM", "gl":"GAL", "ef":"EPH", "fp":"PHP", "cl":"COL",
    "1ts":"1TH", "2ts":"2TH", "1tm":"1TI", "2tm":"2TI", "tt":"TIT", "fm":"PHM",
    "hb":"HEB", "tg":"JAS", "1pe":"1PE", "2pe":"2PE", "1jo":"1JN", "2jo":"2JN",
    "3jo":"3JN", "jd":"JUD", "ap":"REV",
})


# Capítulo e versículo como as pessoas escrevem: "João 3:16", "Jo 3.16" (o jeito mais comum no Brasil),
# "Jo 3,16" ou "Jo 3 16", e também um trecho, como "Mt 5:3-12" ou "Rm 8.28 a 30". Um trecho abre no
# primeiro versículo. O livro vem antes e é o mais curto possível, por isso "1 Co 13 4" é 1 Coríntios 13:4.
REFERENCE = re.compile(r"(.+?)\s*(\d{1,3})(?:(?:\s*[:.,]\s*|\s+)(\d{1,3})(?:\s*(?:[-–—]|a)\s*\d{1,3})?)?", re.I)


def _book(label):
    # A acentuação distingue o livro de Jó da abreviatura de João.
    return "JOB" if label.strip().casefold() == "jó" else ALIASES.get(_key(label))


def destination(query):
    """Resolve a entrada no mesmo catálogo que determina as páginas do livro."""
    query = " ".join(query.split())
    if not query or len(query) > 80:
        raise ValueError("Digite uma passagem ou um número de página.")
    books, chapters, pages = bible_browser._contents()
    page = re.fullmatch(r"(?:(?:pagina|pag|p)\.?\s*)?(\d{1,6}|\d{1,3}\.\d{3})", corpus._fold(query))
    if page:
        number = int(page[1].replace(".", ""))
        if not 1 <= number <= len(pages):
            raise ValueError(f"Escolha uma página de 1 a {len(pages):,}.".replace(",", "."))
        return bible_browser._leaf_url(pages[number - 1])

    # Testar o nome completo primeiro preserva livros cujo título contém números,
    # como "Salmo 151". Para os demais, aceitamos capítulo e versículo opcionais.
    book = _book(query)
    if book:
        return url_for("bible.chapter", book_code=book, chapter=books[book][0])
    ref = REFERENCE.fullmatch(query)
    book = _book(ref[1]) if ref else None
    titled = _book(f"{ref[1]} {ref[2]}") if ref and ref[3] is not None else None
    if titled and (titled, int(ref[3])) in chapters:
        # Livro cujo título termina em número, seguido do capítulo: "Salmo 151 1" é o capítulo 1 de Salmo 151,
        # não o versículo 1 do Salmo 151 (que não existe).
        return url_for("bible.chapter", book_code=titled, chapter=int(ref[3]))
    if not book:
        raise ValueError("Use uma referência como João 3:16, o número da página ou uma palavra.")
    chapter = int(ref[2])
    if (book, chapter) not in chapters:
        raise ValueError(f"Confira o capítulo escolhido para {corpus.BOOKS[book]}.")
    if ref[3] is None:
        return url_for("bible.chapter", book_code=book, chapter=chapter)
    number = int(ref[3])
    # Algumas linhas da edição reúnem dois versos. O link deve apontar para
    # o início da linha que contém o número procurado.
    with closing(corpus._connect()) as db:
        row = db.execute("""SELECT start_verse FROM verses WHERE book_code=? AND chapter=?
                            AND ? BETWEEN start_verse AND end_verse""", (book, chapter, number)).fetchone()
    if row is None:
        raise ValueError(f"Confira o versículo em {corpus.BOOKS[book]} {chapter}.")
    return bible_browser._verse_url(book, chapter, row["start_verse"])


RESULTS_IN_INDEX = 5


def _word_results(query):
    """Palavras soltas são buscadas no mesmo índice da concordância.

    O índice mostra só os primeiros versículos. A lista completa continua em
    /buscar, com filtro por livro e páginas de resultados.
    """
    import bible_search  # bible_search importa este módulo; a importação tardia evita o ciclo.
    if len(query) > 80 or bible_search._is_reference(query):
        return None
    words = tuple(dict.fromkeys(corpus._words(query)))
    if not words:
        return None
    rows, total = bible_search._passages(words, "", 1)
    return dict(words=words, total=total, more=url_for("bible_search.index", q=query),
                results=[dict(reference=row["reference"], text=row["text"],
                              url=url_for("bible.locate", verse_id=row["id"]))
                         for row in rows[:RESULTS_IN_INDEX]])


@bp.get("/biblia/localizar")
def locate():
    """A busca funciona por formulário comum e também mostra resultados e erros no índice via JS."""
    wants_json = request.accept_mimetypes.best == "application/json"
    query = " ".join(request.args.get("q", "").split())
    found = _word_results(query)
    if found is not None:
        return jsonify(found) if wants_json else redirect(found["more"])
    try:
        target = destination(query)
    except ValueError as error:
        if wants_json:
            return jsonify(message=str(error)), 422
        flash(str(error))
        return redirect(url_for("bible.index", indice=1, _anchor="indice-biblico"))
    return jsonify(url=target) if wants_json else redirect(target)


SHORTCUTS = (
    # (nome, endpoint, palavras que também levam até ele)
    ("Início: um versículo novo", "reader", "inicio sortear versiculo home"),
    ("Hoje: versículo, missões e quiz", "journey.hoje", "hoje diario missao sequencia"),
    ("Bíblia", "bible.index", "ler livro capitulo"),
    ("Trilhas de estudo", "reading_plans.index", "trilhas planos estudos licoes"),
    ("Trilhas por livro da Bíblia", "reading_plans.books_index", "livros estudos"),
    ("Praticar: O Caminho", "journey.practice", "praticar caminhada jogo"),
    ("Quiz do dia", "journey.quiz", "quiz perguntas"),
    ("Memorizar versículos", "journey.memorize", "memorizar cartoes decorar"),
    ("Como você está hoje?", "journey.moods", "humor ansioso triste alegre sentimento"),
    ("Estudo com IA", "study.index", "ia guia perguntar chat estudar"),
    ("Ambiente de oração", "prayer.room", "orar oracao vela silencio"),
    ("Minha agenda de eventos", "events.agenda", "agenda eventos presenca calendario convites"),
    ("Diário de oração", "prayer.journal", "pedidos gratidao oracao diario"),
    ("Minha jornada", "journey.journey_page", "sequencia nivel pontos jornada"),
    ("Conquistas", "achievements.page", "medalhas conquistas trofeus"),
    ("Retrospectiva do ano", "retro.latest", "retrospectiva ano resumo 2026 2027"),
    ("Meu caderno", "caderno.index", "caderno anotacoes paginas"),
    ("Biblioteca: favoritos e histórico", "library.index", "favoritos salvos historico biblioteca"),
    ("Presentear um versículo", "gifts.create", "presente cartao enviar"),
    ("Comunidade", "social.feed", "comunidade amigos feed publicacoes"),
    ("Eventos", "events.index", "eventos cultos mapa agenda"),
    ("Loja: Bíblia NFC", "shop.home", "loja chaveiro nfc comprar"),
    ("Acompanhar pedido", "shop.track", "pedido rastreio entrega"),
    ("Minha conta", "/conta", "conta perfil senha dados plano"),
    ("Assinatura do Estudo com IA", "billing.offer", "assinar plano preco creditos"),
    ("Ajude-nos", "donations.donate", "doar doacao contribuir pix"),
    ("Sobre nós", "donations.about", "sobre quem somos"),
    ("Privacidade", "/privacidade", "privacidade lgpd dados cookies"),
)


@bp.get("/atalhos.json")
def shortcuts():
    """Destinos do site e trilhas para a busca rápida (Ctrl+K). Igual para todos: pode ficar no cache do navegador."""
    from flask import current_app
    from werkzeug.routing import BuildError
    import reading_plans
    import community
    pages = []
    social_on = community.enabled()          # igual para todos (a resposta fica em cache público)
    for name, endpoint, words in SHORTCUTS:
        if not social_on and endpoint.split(".")[0] in ("social", "events"):
            continue
        if endpoint.startswith("/"):
            target = endpoint
        elif endpoint not in current_app.view_functions:
            continue
        else:
            try:
                target = url_for(endpoint)
            except BuildError:
                continue
        pages.append({"t": name, "u": target, "k": words})
    trails = [{"t": plan.title, "u": url_for("reading_plans.detail", slug=slug), "k": corpus._fold(f"{plan.need} {plan.collection}")}
              for slug, plan in reading_plans.PLANS.items()]
    response = jsonify(pages=pages, trails=trails)
    response.headers["Cache-Control"] = "public, max-age=600"
    return response
