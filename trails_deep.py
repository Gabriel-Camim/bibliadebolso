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
INLINE_REF = re.compile(r"\b(" + "|".join(sorted(map(re.escape, ABBR), key=len, reverse=True)) + r") (\d+):(\d+)(?:-(\d+))?")
QUOTE = re.compile(r"\"([^\"]+)\"|“([^”]+)”")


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


def check(data):
    """Lista de problemas encontrados. Vazia = a trilha pode ir ao ar (depois da revisão humana por amostragem)."""
    problems = []
    if not corpus.BOOKS:
        return problems
    for key in ("slug", "title", "family", "category", "lessons"):
        if not data.get(key):
            problems.append(f"campo obrigatório ausente: {key}")
    for n, lesson in enumerate(data.get("lessons", []), 1):
        where = f"lição {n}"
        refs = [tuple(lesson["passagem"])] + [tuple(r) for r in lesson.get("apoio", [])] + [tuple(c["ref"]) for c in lesson.get("conexoes", [])]
        texts = []
        for book, chapter, first, last in refs:
            rows = passage(book, chapter, first, last)
            if not rows:
                problems.append(f"{where}: referência inexistente {book} {chapter}:{first}-{last}")
            texts += [r[2] for r in rows]
        fields = [lesson.get("abertura", ""), lesson.get("contexto", ""), *lesson.get("ensinamento", []),
                  (lesson.get("palavra_chave") or {}).get("texto", ""), lesson.get("curiosidade", {}).get("texto", ""),
                  *[c["texto"] for c in lesson.get("conexoes", [])]]
        body = " ".join(fields)
        for abbr, chapter, first, last in INLINE_REF.findall(body):
            rows = passage(ABBR[abbr], int(chapter), int(first), int(last or first))
            if not rows:
                problems.append(f"{where}: referência citada no texto não existe: {abbr} {chapter}:{first}")
            texts += [r[2] for r in rows]
        haystack = _normalize(" ".join(texts))
        # Aspas duplas = texto bíblico. Para termos e nomes que não são citação, o conteúdo usa aspas simples ‘ ’.
        for field in fields:
            for a, b in QUOTE.findall(field):
                for piece in re.split(r"\.\.\.|…", a or b):
                    quoted = _normalize(piece)
                    if len(quoted) >= 12 and quoted not in haystack and not _cites_this_verse_only(quoted, data):
                        problems.append(f"{where}: citação não encontrada nas passagens usadas: \"{piece.strip()}\"")
        for field, limit in LIMITS.items():
            if len(lesson.get(field, "")) > limit:
                problems.append(f"{where}: {field} passa de {limit} caracteres")
        if not 3 <= len(lesson.get("conexoes", [])) <= 5:
            problems.append(f"{where}: são esperadas de 3 a 5 conexões")
        if lesson.get("curiosidade", {}).get("tag") not in TAGS:
            problems.append(f"{where}: curiosidade sem marca válida (consenso, tradicao ou debate)")
        if lesson.get("chave") and not passage(lesson["chave"][0], lesson["chave"][1], lesson["chave"][2], lesson["chave"][2]):
            problems.append(f"{where}: versículo-chave inexistente {lesson['chave']}")
        if len(lesson.get("ensinamento", [])) < 2:
            problems.append(f"{where}: ensinamento precisa de pelo menos 2 parágrafos")
    return problems


def _cites_this_verse_only(quoted, data):
    """Frases da própria trilha (ex.: a reclamação dos fariseus) contam como citação válida se estiverem em alguma lição."""
    for lesson in data.get("lessons", []):
        rows = passage(*lesson["passagem"])
        if quoted in _normalize(" ".join(r[2] for r in rows)):
            return True
    return False
