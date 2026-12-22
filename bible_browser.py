"""Índice e paginação da Bíblia Portuguesa Mundial exibida como um livro aberto."""
import json
import re
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from operator import itemgetter

from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, session, url_for

import bible_narration
import corpus
import library
from accounts import login_required

bp = Blueprint("bible", __name__, url_prefix="/biblia")


@dataclass(frozen=True)
class Leaf:
    """Uma página numerada da edição digital, com versículos sempre inteiros."""
    number: int
    book: str
    chapter: int
    first: int
    last: int
    local: int  # Posição da folha dentro deste capítulo.


@lru_cache(maxsize=1)
def _contents():
    """Calcula um índice pequeno e imutável a partir do acervo público.

    Mantemos na memória apenas os limites de cada folha. Para montar uma
    abertura, lemos do disco o texto das duas páginas que a compõem.
    """
    by_book = {code: [] for code in corpus.BOOKS}
    by_chapter = {}
    leaves = []
    with closing(corpus._connect()) as db:
        # A chave primária da edição já segue a ordem livro, capítulo e verso.
        rows = db.execute("""SELECT book_code,chapter,start_verse,end_verse,length(text) AS size
                              FROM verses ORDER BY id""")
        for (book, chapter), lines in groupby(rows, itemgetter("book_code", "chapter")):
            by_book[book].append(chapter)
            chapter_leaves = []
            first = last = None
            used = 0
            for verse in lines:
                # A abertura de capítulo reserva espaço para a capitular e
                # o título. Cada número de verso também ocupa espaço no texto.
                cost = max(24, verse["size"]) + 12
                budget = 530 if not chapter_leaves else 780
                if first is not None and used + cost > budget:
                    leaf = Leaf(len(leaves) + 1, book, chapter, first, last, len(chapter_leaves) + 1)
                    leaves.append(leaf)
                    chapter_leaves.append(leaf)
                    first, used = None, 0
                if first is None:
                    first = verse["start_verse"]
                last = verse["end_verse"]
                used += cost
            leaf = Leaf(len(leaves) + 1, book, chapter, first, last, len(chapter_leaves) + 1)
            leaves.append(leaf)
            chapter_leaves.append(leaf)
            by_chapter[(book, chapter)] = chapter_leaves
    return by_book, by_chapter, leaves


def _number(value):
    """Valida a localização sem converter cadeias arbitrariamente longas."""
    if not value or len(value) > 3 or not value.isascii() or not value.isdecimal() or int(value) < 1:
        abort(404)
    return int(value)


def _verse_url(book_code, chapter, number):
    return url_for("bible.chapter", book_code=book_code, chapter=chapter,
                   versiculo=number, _anchor=f"v{number}")


def _leaf_url(leaf):
    """A mudança de página não seleciona um versículo nem registra um sorteio."""
    return url_for("bible.chapter", book_code=leaf.book, chapter=leaf.chapter,
                   folha=leaf.local if leaf.local > 1 else None)


@bp.get("")
def index():
    """Transforma a busca de uma passagem em um endereço permanente."""
    by_book, _, leaves = _contents()
    # A aba Bíblia volta para onde a pessoa parou (último capítulo aberto nesta sessão), já aberta.
    last = session.get("bible_last")
    if not request.args and last and by_book.get(last[0]) and last[1] in by_book[last[0]]:
        return redirect(url_for("bible.chapter", book_code=last[0], chapter=last[1]))
    book = request.args.get("livro", leaves[0].book)
    chapters = by_book.get(book)
    if not chapters:
        abort(404)
    chapter = _number(request.args["capitulo"]) if "capitulo" in request.args else chapters[0]
    if chapter not in chapters:
        abort(404)
    if request.args.get("versiculo"):
        return redirect(_verse_url(book, chapter, _number(request.args["versiculo"])))
    # O menu do site também pode abrir direto na aba de anotações. O fragmento
    # identifica o mesmo painel em um telefone e em uma janela de computador.
    view = request.args.get("indice")
    if view in {"1", "notas"}:
        return redirect(url_for("bible.chapter", book_code=book, chapter=chapter,
                                indice=view, _anchor="indice-biblico"))
    # Só a entrada pela aba Bíblia exibe a encadernação fechada. Uma busca,
    # um link salvo ou uma virada de folha abre diretamente na referência.
    return redirect(url_for("bible.chapter", book_code=book, chapter=chapter,
                            abrir=1 if not request.args else None))


@bp.get("/paginas.json")
def page_map():
    """Quantas folhas cada capítulo tem, na ordem do livro. Com isso o folheador calcula, no próprio aparelho,
    em que livro e capítulo cai qualquer página enquanto a pessoa arrasta a barra (são 8.558 folhas)."""
    _, _, leaves = _contents()
    books, last = [], None
    for leaf in leaves:
        if last is None or last[0] != leaf.book:
            books.append([leaf.book, corpus.BOOKS[leaf.book], []])
        if last is None or last[:2] != (leaf.book, leaf.chapter):
            books[-1][2].append([leaf.chapter, 0])
        books[-1][2][-1][1] += 1
        last = (leaf.book, leaf.chapter)
    response = jsonify(total=len(leaves), books=books)
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@bp.get("/narracao/versiculo/<int:verse_id>")
def narration_clip(verse_id):
    """Onde está a voz gravada de um versículo: o mp3 do capítulo e os tempos para tocar só o trecho dele.

    404 quando o capítulo ainda não foi narrado; aí o botão Ouvir usa a voz gerada como antes."""
    verse = corpus.verse_by_id(verse_id)
    base = bible_narration.base_url()
    if verse is None or not base:
        abort(404)
    stem = f"{verse['book_code']}/{verse['chapter']:03d}"
    if base == "/biblia/audio":
        folder = bible_narration.audio_dir()
        if not ((folder / f"{stem}.mp3").is_file() and (folder / f"{stem}.json").is_file()):
            abort(404)
    resp = jsonify(audio=f"{base}/{stem}.mp3", timings=f"{base}/{stem}.json", verse=verse["start_verse"])
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@bp.get("/audio/index.json")
def narration_index():
    """Quais capítulos já têm narração (lido do disco quando o áudio é servido por aqui)."""
    import bible_narration
    from flask import send_from_directory
    folder = bible_narration.audio_dir()
    if not (folder / "index.json").exists():
        abort(404)
    resp = send_from_directory(folder, "index.json", mimetype="application/json", conditional=True)
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@bp.get("/audio/<book_code>/<name>")
def narration_file(book_code, name):
    """Um capítulo narrado (mp3) ou os tempos dos versículos (json). send_from_directory aceita Range, então dá para pular."""
    import bible_narration
    from flask import send_from_directory
    if book_code not in corpus.BOOKS or not re.fullmatch(r"\d{3}\.(mp3|json)", name):
        abort(404)
    folder = bible_narration.audio_dir() / book_code
    if not (folder / name).is_file():
        abort(404)
    resp = send_from_directory(folder, name, conditional=True,
                               mimetype="audio/mpeg" if name.endswith(".mp3") else "application/json")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@bp.get("/versiculo/<int:verse_id>")
def locate(verse_id):
    """Tanto o NFC quanto a biblioteca usam o ID permanente do versículo."""
    verse = corpus.verse_by_id(verse_id)
    if not verse:
        abort(404)
    return redirect(_verse_url(verse["book_code"], verse["chapter"], int(verse["verse"].split("-")[0])))


@bp.get("/versiculo/<int:verse_id>/anotar")
@login_required
def annotate(verse_id):
    """Após o login, abre o editor no verso escolhido, inclusive se veio de um sorteio."""
    verse = corpus.verse_by_id(verse_id)
    if not verse or not verse["text"]:
        abort(404)
    # O fragmento só instrui o navegador a abrir o editor. Guardar a nota
    # exige o envio explícito do formulário protegido pela sessão.
    return redirect(url_for("bible.chapter", book_code=verse["book_code"], chapter=verse["chapter"],
                            versiculo=verse["start_verse"], _anchor="anotar"))


def _verse_numbers(db, book, chapter):
    """Lê os números impressos. Há grupos como 28–29 e lacunas na fonte."""
    return [dict(row) for row in db.execute("""SELECT start_verse AS number,verse AS label
                            FROM verses WHERE book_code=? AND chapter=? ORDER BY start_verse""", (book, chapter))]


@bp.get("/indice/<book_code>/<int:chapter>")
def passage_numbers(book_code, chapter):
    """O índice carrega somente os números do capítulo escolhido no seletor."""
    if (book_code, chapter) not in _contents()[1]:
        abort(404)
    with closing(corpus._connect()) as db:
        return jsonify(_verse_numbers(db, book_code, chapter))


def _spread_anchor(leaves, leaf):
    """A primeira folha deste capítulo na abertura que contém `leaf`.

    As duas folhas de uma abertura trazem o mesmo texto na página, então as duas apontam para um só endereço
    canônico. Sem isso, todas as folhas apontavam para o começo do capítulo e o Google só via os primeiros
    versículos: João 3:16, por exemplo, não estava em nenhuma página que ele guarda.
    """
    left = ((leaf.number - 1) // 2) * 2
    return next(item for item in leaves[left:left + 2] if (item.book, item.chapter) == (leaf.book, leaf.chapter))


def _description(reference, text):
    """Resumo próprio de cada capítulo para a busca: a referência e o começo do texto, sem cortar palavra."""
    text = " ".join((text or "").split())
    if len(text) > 120:
        text = text[:120].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    lead = f"Leia {reference} na Bíblia de Bolso."
    return f"{lead} “{text}”" if text else lead


@bp.get("/<book_code>/<int:chapter>")
def chapter(book_code, chapter):
    """Abre a dupla de folhas que contém a página ou referência solicitada."""
    by_book, by_chapter, leaves = _contents()
    chapters = by_chapter.get((book_code, chapter))
    if not chapters:
        abort(404)
    if session.get("bible_last") != [book_code, chapter]:
        session["bible_last"] = [book_code, chapter]

    selected = None
    saved = False
    with closing(corpus._connect()) as db:
        numbers = _verse_numbers(db, book_code, chapter)
        if "versiculo" in request.args:
            number = _number(request.args["versiculo"])
            selected = db.execute("""SELECT id,verse,start_verse,text FROM verses
                                WHERE book_code=? AND chapter=? AND start_verse<=? AND end_verse>=?""",
                                  (book_code, chapter, number, number)).fetchone()
            if selected is None:
                abort(404)
            if selected["start_verse"] != number:
                return redirect(_verse_url(book_code, chapter, selected["start_verse"]))
            current = next(leaf for leaf in chapters if leaf.first <= number <= leaf.last)
            if g.user and selected["text"]:
                # Virar uma folha é uma navegação. Apenas selecionar um verso
                # gera uma abertura no histórico privado de quem a autorizou.
                if request.method == "GET":
                    library.record_browsed(selected["id"])
                saved = library.is_favorite(selected["id"])
        else:
            local = _number(request.args.get("folha", "1"))
            if local > len(chapters):
                abort(404)
            current = chapters[local - 1]
        if g.user and request.method == "GET":
            # Lembrete de leitura (só grava algo para quem o ligou em Privacidade).
            import reading_reminder
            from core import get_db
            reading_reminder.touch(get_db(), g.user["id"])

        # Na sequência 1-2, 3-4, ... o celular sempre mostra a folha pedida,
        # inclusive quando a referência ficou do lado direito no desktop.
        left = ((current.number - 1) // 2) * 2
        spread = []
        for leaf in leaves[left:left + 2]:
            verses = db.execute("""SELECT id,verse,start_verse,text FROM verses WHERE book_code=? AND chapter=?
                                   AND start_verse BETWEEN ? AND ? ORDER BY start_verse""",
                                (leaf.book, leaf.chapter, leaf.first, leaf.last)).fetchall()
            spread.append((leaf, verses))

    # Em uma abertura que atravessa capítulos, a marca rápida acompanha a
    # folha solicitada (no celular é a única visível). Um verso selecionado
    # tem precedência. Lacunas editoriais não viram marca-páginas vazios.
    current_verses = next(verses for leaf, verses in spread if leaf.number == current.number)
    quick_target = selected if selected and selected["text"] else next(
        (verse for verse in current_verses if verse["text"]), None)
    open_cover = (request.args.get("abrir") == "1" and not request.headers.get("X-Bible-Chapter")
                  and current.number == 1 and not selected and "indice" not in request.args)

    def page_link(index):
        return _leaf_url(leaves[index]) if 0 <= index < len(leaves) else None

    # Dentro de um mesmo capítulo já estão na tela os 81 livros, o menu e
    # o editor. Cada virada devolve apenas as folhas. Um link comum e a
    # mudança de capítulo ainda recebem a página completa com o novo índice.
    fragment = request.headers.get("X-Bible-Chapter") == f"{book_code}/{chapter}"
    template = "bible_spread.html" if fragment else "bible_browser.html"
    anchor = _spread_anchor(leaves, current)
    anchor_verses = next(verses for leaf, verses in spread if leaf.number == anchor.number)
    # As pessoas procuram "salmo 91", no singular: o título usa a forma da busca.
    name = "Salmo" if book_code == "PSA" else corpus.BOOKS[book_code]
    page_title = f"{name} {chapter}"
    whole_chapter = False
    if selected:
        page_title += f":{selected['verse']}"
    elif anchor.local > 1:
        # Folha do meio do capítulo: o título diz quais versículos ela traz (João 3:11-22), não só o capítulo.
        last = max(leaf.last for leaf, _ in spread if (leaf.book, leaf.chapter) == (book_code, chapter))
        page_title += f":{anchor.first}" + (f"-{last}" if last != anchor.first else "")
    else:
        whole_chapter = True
    lead_verse = next((verse for verse in anchor_verses if verse["text"]), None)
    page_description = _description(page_title + (" completo" if whole_chapter else ""),
                                    selected["text"] if selected and selected["text"] else
                                    (lead_verse["text"] if lead_verse else ""))
    if whole_chapter:
        page_title += " completo: leia o capítulo inteiro"
    return render_template(template, books=corpus.BOOKS, by_book=by_book, book_code=book_code,
                           page_title=page_title + " · bibliadebolso.com", page_description=page_description,
                           canonical_path=_leaf_url(anchor),
                           chapter=chapter, numbers=numbers, current=current, spread=spread,
                           open_cover=open_cover, quick_target=quick_target,
                           selected=selected, saved=saved, verse_url=_verse_url, total_pages=len(leaves),
                           previous_spread=page_link(left - 2), next_spread=page_link(left + 2),
                           previous_leaf=page_link(current.number - 2), next_leaf=page_link(current.number),
                           number_url=url_for("bible.passage_numbers", book_code="BOOK", chapter=999),
                           leaf_ranges=json.dumps([[l.local, l.first, l.last, l.number] for l in chapters]),
                           narration=bible_narration.base_url())
