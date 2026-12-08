"""Concordância pública. Pesquisa a edição instalada, sem usar IA nem gravar consultas no perfil."""
import re
from contextlib import closing

from flask import Blueprint, abort, redirect, render_template, request

import bible_jump
import corpus


bp = Blueprint("bible_search", __name__)
PAGE_SIZE = 10


def _is_reference(query):
    """Delega apenas referências ao mesmo localizador usado no índice da Bíblia."""
    if bible_jump._book(query):
        return True
    if re.fullmatch(r"(?:(?:pagina|pag|p)\.?\s*)?[\d.]+", corpus._fold(query)):
        return True
    ref = re.fullmatch(r"(.+?)\s*\d{1,3}(?:\s*[:,]\s*\d{1,3})?", query)
    return bool(ref and bible_jump._book(ref[1]))


def _passages(words, book, page):
    """Lê só do índice público. Cada resultado deve conter todas as palavras relevantes.

    O importador já guardou o peso de cada palavra em cada versículo. A soma
    ordena os resultados por relevância e o ID desempata entre as páginas.
    Os valores da pesquisa nunca são inseridos diretamente no SQL.
    """
    slots = ",".join("?" for _ in words)
    book_filter = "AND v.book_code=?" if book else ""
    parameters = [*words]
    if book:
        parameters.append(book)
    parameters.extend((len(words), PAGE_SIZE, (page - 1) * PAGE_SIZE))
    with closing(corpus._connect()) as db:
        rows = db.execute(f"""
            WITH matches AS (
                SELECT p.verse_id, SUM(p.weight) AS relevance
                FROM terms t JOIN postings p ON p.term_id=t.id
                JOIN verses v ON v.id=p.verse_id
                WHERE t.word IN ({slots}) {book_filter}
                GROUP BY p.verse_id HAVING COUNT(*)=?
            )
            SELECT v.*, COUNT(*) OVER () AS total
            FROM matches m JOIN verses v ON v.id=m.verse_id
            ORDER BY m.relevance DESC, m.verse_id LIMIT ? OFFSET ?
        """, parameters).fetchall()
    return [corpus._public(row) for row in rows], rows[0]["total"] if rows else 0


@bp.app_template_filter("search_fragments")
def _fragments(text, words):
    """O template destaca a grafia original e o Jinja escapa cada fragmento."""
    return [(part, corpus._fold(part) in words) for part in re.split(r"(\w+)", text) if part]


@bp.get("/buscar")
def index():
    query = " ".join(request.args.get("q", "").split())
    book = request.args.get("livro", "")
    page = request.args.get("pagina", default=1, type=int)
    # O limite superior já excede o total de páginas que o acervo pode produzir.
    if book and book not in corpus.BOOKS or not 1 <= page <= 10000:
        abort(404)
    rows, total, words, message = [], 0, (), ""
    if len(query) > 96:
        message = "Use até 96 caracteres para buscar um trecho."
    elif query and _is_reference(query):
        try:
            return redirect(bible_jump.destination(query))
        except ValueError as error:
            message = str(error)
    elif query:
        # Acentos e palavras de ligação não impedem a busca. Repetir a
        # mesma palavra também não exige que ela apareça duas vezes no verso.
        words = tuple(dict.fromkeys(corpus._words(query)))
        if words:
            rows, total = _passages(words, book, page)
        else:
            message = "Inclua uma palavra como fé, descanso ou oliveira."
    if page > 1 and not rows:
        abort(404)
    return render_template("bible_search.html", query=query, book=book, books=corpus.BOOKS,
                           rows=rows, total=total, words=words, page=page,
                           page_count=(total + PAGE_SIZE - 1) // PAGE_SIZE, message=message)
