"""Trilhas profundas: conteúdo em data/trilhas/<slug>.json, no formato de lição completo.

Cada lição: título, passagem principal (o texto vem da Bíblia do site, nunca do arquivo), passagens de apoio,
abertura, contexto, ensinamento em parágrafos, palavra-chave opcional, conexões bíblicas explicadas,
curiosidade marcada (consenso, tradição ou debate), pergunta, pergunta para grupo, prática, oração e frase para compartilhar.

check(data) é o conferidor automático usado pelos testes e pelo gerador: toda referência precisa existir na Bíblia
do site e todo trecho citado entre aspas precisa aparecer igual no texto das passagens que a lição usa.
"""
import json
import re
from contextlib import closing
from pathlib import Path

import corpus

DIR = Path(__file__).resolve().parent / "data" / "trilhas"
TAGS = {"consenso": "Consenso entre estudiosos", "tradicao": "Tradição", "debate": "Em debate"}
LIMITS = {"titulo": 70, "abertura": 450, "contexto": 900, "pergunta": 240, "pratica": 260, "oracao": 340, "frase": 150}

# Abreviações usadas no texto das lições, para conferir referências citadas no meio dos parágrafos.
ABBR = {"Gn": "GEN", "Êx": "EXO", "Lv": "LEV", "Nm": "NUM", "Dt": "DEU", "Js": "JOS", "Jz": "JDG", "Rt": "RUT", "1Sm": "1SA",
        "2Sm": "2SA", "1Rs": "1KI", "2Rs": "2KI", "Ne": "NEH", "Et": "EST", "Jó": "JOB", "Sl": "PSA", "Pv": "PRO", "Ec": "ECC",
        "Is": "ISA", "Jr": "JER", "Lm": "LAM", "Ez": "EZK", "Dn": "DAN", "Os": "HOS", "Jl": "JOL", "Am": "AMO", "Jn": "JON",
        "Mq": "MIC", "Sf": "ZEP", "Zc": "ZEC", "Ml": "MAL", "Mt": "MAT", "Mc": "MRK", "Lc": "LUK", "Jo": "JHN", "At": "ACT",
        "Rm": "ROM", "1Co": "1CO", "2Co": "2CO", "Gl": "GAL", "Ef": "EPH", "Fp": "PHP", "Cl": "COL", "1Ts": "1TH", "Hb": "HEB",
        "Tg": "JAS", "1Pe": "1PE", "2Pe": "2PE", "1Jo": "1JN", "Ap": "REV"}
INLINE_REF = re.compile(r"\b(" + "|".join(sorted(map(re.escape, ABBR), key=len, reverse=True)) + r") (\d+):(\d+)(?:[-–](\d+))?")
QUOTE = re.compile(r"\"([^\"]+)\"|“([^”]+)”")
BARE_REF = re.compile(r"\((\d+):(\d+)(?:[-–](\d+))?\)")
VERSE_NOTE = re.compile(r"^\s*\(vv?\. (\d+)(?:[-–](\d+))?\)")
_NAMED = []


def _named_ref():
    """Referências escritas com o nome do livro por extenso (‘Salmo 69:9’, ‘1 Samuel 3:10’)."""
    if not _NAMED and corpus.BOOKS:
        names = {name: code for code, name in corpus.BOOKS.items()}
        names.update({"Salmo": "PSA", "Cantares": "SNG", "Cântico dos Cânticos": "SNG"})
        _NAMED.append((names, re.compile(r"(?<![\wÀ-ú])(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True))
                                         + r") (\d+):(\d+)(?:[-–](\d+))?")))
    return _NAMED[0] if _NAMED else ({}, None)


def chapter_mentions(text):
    """Capítulos citados sem versículo (‘Mateus 25’, ‘Sl 77’): servem de contexto para um ‘(v. N)’ depois."""
    names, pattern = _named_ref()
    keys = list(ABBR) + list(names)
    if not keys:
        return []
    alternation = "|".join(sorted(map(re.escape, keys), key=len, reverse=True))
    found = []
    for m in re.finditer(r"(?<![\wÀ-ú])(" + alternation + r") (\d+)(?![\d:])", text):
        code = ABBR.get(m[1]) or names.get(m[1])
        found.append((code, int(m[2])))
    return found


def inline_refs(text):
    """Toda referência citada no meio de um texto: (código, capítulo, primeiro, último, início, fim)."""
    found = [(ABBR[m[1]], int(m[2]), int(m[3]), int(m[4] or m[3]), m.start(), m.end()) for m in INLINE_REF.finditer(text)]
    names, pattern = _named_ref()
    if pattern:
        found += [(names[m[1]], int(m[2]), int(m[3]), int(m[4] or m[3]), m.start(), m.end()) for m in pattern.finditer(text)]
    return sorted(found, key=lambda r: r[4])


def passage(book, chapter, first, last):
    with closing(corpus._connect()) as db:
        return db.execute("""SELECT id, verse, text FROM verses WHERE book_code=? AND chapter=? AND start_verse<=? AND end_verse>=?
                             AND text<>'' ORDER BY start_verse""", (book, chapter, last, first)).fetchall()


def ref_label(book, chapter, first, last):
    name = corpus.BOOKS.get(book, book)
    return f"{name} {chapter}:{first}" + (f"–{last}" if last != first else "")


def load_all():
    trails = []
    for path in sorted(DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        trails.append(data)
    return trails


def _normalize(text):
    return re.sub(r"[\s“”\"'‘’.,;:!?()—–-]+", " ", text).strip().lower()


def _texts(*refs):
    out = []
    for ref in refs:
        out += [r[2] for r in passage(*ref)]
    return _normalize(" ".join(out))


def _attributed(field, quote_end, contexts):
    """Versículos possíveis para a referência logo depois de uma citação: ‘"..." (Sl 69:9)’ dá um só;
    ‘(v. 20)’ e ‘(44:12)’ não dizem o livro, então valem o capítulo da passagem do dia, o da conexão e os
    citados no mesmo texto. Sem referência logo depois, None."""
    tail = field[quote_end:quote_end + 40]
    note = VERSE_NOTE.match(tail)
    if note:
        first = int(note[1])
        return [(book, chapter, first, int(note[2] or first)) for book, chapter in contexts]
    bare = BARE_REF.match(tail.lstrip())
    if bare:
        first = int(bare[2])
        return [(book, int(bare[1]), first, int(bare[3] or first)) for book in dict.fromkeys(b for b, _ in contexts)]
    if tail.lstrip().startswith("("):
        refs = inline_refs(tail[:tail.find(")") + 1] if ")" in tail else tail)
        if refs:
            return [refs[0][:4]]
    return None


def check_lesson(lesson, data=None, n=1):
    """Problemas de uma lição. O gerador usa isto lição a lição; check() junta tudo para a trilha."""
    where = f"lição {n}"
    problems = []
    # O modelo às vezes devolve null num campo: vale como vazio (e o conferidor reclama do que faltar).
    lesson = {k: v for k, v in lesson.items() if v is not None}
    main = tuple(lesson.get("passagem") or ())
    refs = [main] + [tuple(r) for r in (lesson.get("apoio") or [])] + [tuple(c.get("ref") or ()) for c in (lesson.get("conexoes") or [])]
    for ref in refs:
        if len(ref) != 4 or not passage(*ref):
            problems.append(f"{where}: referência inexistente {' '.join(map(str, ref))}")
            return problems
    connections = [c.get("texto") or "" for c in (lesson.get("conexoes") or [])]
    fields = [lesson.get("abertura", ""), lesson.get("contexto", ""), *(lesson.get("ensinamento") or []),
              (lesson.get("palavra_chave") or {}).get("texto", ""), (lesson.get("curiosidade") or {}).get("texto", ""), *connections]
    fields = [f if isinstance(f, str) else "" for f in fields]
    texts = list(refs)
    for field in fields:
        # ‘(44:12)’ sem o livro = capítulo e versículo do mesmo livro da passagem do dia.
        for m in BARE_REF.finditer(field):
            ref = (main[0], int(m[1]), int(m[2]), int(m[3] or m[2]))
            if not passage(*ref):
                problems.append(f"{where}: referência citada no texto não existe: {main[0]} {m[1]}:{m[2]}")
            else:
                texts.append(ref)
        for book, chapter, first, last, _, _ in inline_refs(field):
            if not passage(book, chapter, first, last):
                problems.append(f"{where}: referência citada no texto não existe: {book} {chapter}:{first}")
            else:
                texts.append((book, chapter, first, last))
    haystack = _texts(*texts)
    own = {c.get("texto") or "": tuple(c.get("ref") or ()) for c in (lesson.get("conexoes") or [])}
    # Aspas duplas = texto bíblico, e precisa estar no versículo a que a frase o atribui.
    for field in fields:
        contexts = ([main[:2]] + ([own[field][:2]] if own.get(field) else []) + [r[:2] for r in inline_refs(field)]
                    + chapter_mentions(field))
        contexts = list(dict.fromkeys(contexts))
        for match in QUOTE.finditer(field):
            text = match[1] or match[2]
            targets = _attributed(field, match.end(), contexts)
            if targets is None and own.get(field):
                # Numa conexão, a citação sem referência é do próprio versículo ligado (ou da passagem do dia).
                targets = [own[field]] + [r[:4] for r in inline_refs(field)]
            targets = [t for t in (targets or []) if passage(*t)] or (None if targets is None else targets)
            for piece in re.split(r"\.\.\.|…", text):
                quoted = _normalize(piece)
                if len(quoted) < 12:
                    continue
                if targets:
                    ok = any(quoted in _texts(t) for t in targets if passage(*t))
                    if not ok and not (own.get(field) and quoted in _texts(main)):
                        problems.append(f"{where}: citação atribuída a {ref_label(*targets[0])} não está nesse texto: \"{piece.strip()}\"")
                elif quoted not in haystack and not _cites_this_verse_only(quoted, data or {"lessons": [lesson]}):
                    problems.append(f"{where}: citação não encontrada nas passagens usadas: \"{piece.strip()}\"")
    problems += _check_phrase(lesson, main, where)
    for field, limit in LIMITS.items():
        if len(lesson.get(field) or "") > limit:
            problems.append(f"{where}: {field} passa de {limit} caracteres")
    if not 3 <= len((lesson.get("conexoes") or [])) <= 5:
        problems.append(f"{where}: são esperadas de 3 a 5 conexões")
    if (lesson.get("curiosidade") or {}).get("tag") not in TAGS:
        problems.append(f"{where}: curiosidade sem marca válida (consenso, tradicao ou debate)")
    if lesson.get("chave") and not passage(lesson["chave"][0], lesson["chave"][1], lesson["chave"][2], lesson["chave"][2]):
        problems.append(f"{where}: versículo-chave inexistente {lesson['chave']}")
    if len((lesson.get("ensinamento") or [])) < 2:
        problems.append(f"{where}: ensinamento precisa de pelo menos 2 parágrafos")
    if "—" in json.dumps(lesson, ensure_ascii=False):
        problems.append(f"{where}: usa travessão (—); troque por vírgula, dois-pontos ou ponto")
    return problems


def _words(text):
    return {w for w in _normalize(text).split() if len(w) > 3}


def _check_phrase(lesson, main, where):
    """A frase de compartilhar termina com a referência de onde vem. Se ela reproduz outro versículo (ex.: texto
    de Gn 45:7 sob Gn 45:5), é referência trocada. Citações entre aspas nela seguem a regra das outras."""
    phrase = lesson.get("frase") or ""
    refs = inline_refs(phrase)
    if not refs:
        return []
    cited = refs[-1][:4]
    words = _words(phrase[:refs[-1][4]])
    if len(words) < 4 or not passage(*cited):
        return []
    rows = list(passage(*main)) + list(passage(cited[0], cited[1], max(1, cited[2] - 5), cited[3] + 5))
    cited_ids = {r[0] for r in passage(*cited)}
    best = max(rows, key=lambda r: len(words & _words(r[2])))
    overlap = len(words & _words(best[2])) / len(words)
    own = max(len(words & _words(r[2])) for r in passage(*cited)) / len(words)
    if best[0] not in cited_ids and overlap >= 0.5 and overlap > own + 0.2:
        return [f"{where}: a frase reproduz {ref_label(cited[0], cited[1], best[1], best[1])}, não {ref_label(*cited)}"]
    problems = []
    for match in QUOTE.finditer(phrase):
        quoted = _normalize(match[1] or match[2])
        if len(quoted) >= 12 and quoted not in _texts(cited):
            problems.append(f"{where}: citação da frase não está em {ref_label(*cited)}")
    return problems


def check(data):
    """Lista de problemas encontrados. Vazia = a trilha pode ir ao ar (depois da revisão humana por amostragem)."""
    problems = []
    if not corpus.BOOKS:
        return problems
    for key in ("slug", "title", "family", "category", "lessons"):
        if not data.get(key):
            problems.append(f"campo obrigatório ausente: {key}")
    for n, lesson in enumerate(data.get("lessons", []), 1):
        problems += check_lesson(lesson, data, n)
    return problems


def _cites_this_verse_only(quoted, data):
    """Frases da própria trilha (ex.: a reclamação dos fariseus) contam como citação válida se estiverem em alguma lição."""
    for lesson in data.get("lessons", []):
        rows = passage(*lesson["passagem"])
        if quoted in _normalize(" ".join(r[2] for r in rows)):
            return True
    return False
