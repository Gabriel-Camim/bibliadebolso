"""Escolha de versículos que se sustentam sozinhos.

O acervo tem 38 mil trechos. Muitos dependem do contexto ("Ele disse a eles..."), são listas de
nomes, números de censo ou regras rituais. Para o sorteio da página inicial e para o versículo
do dia, só entram trechos que passam por estes filtros, com preferência por temas e livros que
costumam abrir uma leitura. Nada aqui usa IA: são regras simples, auditáveis e determinísticas.
"""
import re
import secrets
from contextlib import closing
from functools import lru_cache

import corpus

# Começos que apontam para algo dito antes: sem o versículo anterior, o trecho fica solto.
DEPENDENT_START = re.compile(
    r"^(e|mas|pois|porque|porém|portanto|então|assim|por isso|também|ou|nem|se|quando|enquanto|como|contudo|todavia|"
    r"ele|ela|eles|elas|isto|isso|aquele|aquela|aquilo|este|esta|esse|essa|estes|essas|esses|aqueles|naquele|naquela|"
    r"nesse|nessa|nisso|disso|nele|nela|nos dias|naqueles|depois|logo|ainda|assim também|do mesmo modo|da mesma forma|"
    r"disse|disseram|respondeu|responderam|perguntou|falou|então disse|e disse|ali|lá|aí|daí|dali)\b", re.I)
THEMES = re.compile(
    r"\b(deus|senhor|jesus|cristo|esp[ií]rito|amor|am[ao]r|amou|paz|esperan[cç]a|f[eé]|gra[cç]a|miseric[oó]rdia|vida|luz|"
    r"cora[cç][aã]o|alegria|confian[cç]a|perd[aã]o|perdoa\w*|verdade|for[cç]a|salva[cç][aã]o|salvo|reino|palavra|"
    r"bondade|fiel|fidelidade|refúgio|prote[cç][aã]o|consol\w+|aben[cç]o\w+|justi[cç]a|sabedoria|humilde|paciência|"
    r"ora[cç][aã]o|orar|clamar|ajuda|caminho|cuida\w*|descanso|coragem|forte)\b", re.I)
# Livros que costumam render versículos claros e acolhedores.
BOOK_WEIGHT = {"PSA": 2.0, "PRO": 2.4, "ISA": 2.0, "MAT": 2.0, "LUK": 1.6, "JHN": 2.6, "ROM": 2.2, "1CO": 1.8, "2CO": 1.8,
               "GAL": 1.8, "EPH": 2.2, "PHP": 2.6, "COL": 2.2, "1TH": 1.8, "2TI": 1.8, "HEB": 1.8, "JAS": 2.0, "1PE": 2.0,
               "1JN": 2.6, "JER": 1.5, "LAM": 1.6, "ECC": 1.5, "MIC": 1.6, "DEU": 1.2, "JOS": 1.2, "MRK": 1.2, "ACT": 1.0,
               "GEN": 0.8, "EXO": 0.8, "REV": 1.0, "1SA": 0.5, "2SA": 0.5, "JOB": 1.0, "ZEP": 1.2, "HAB": 1.5, "NAM": 1.0}
DEFAULT_WEIGHT = 0.15   # livros históricos, leis e deuterocanônicos entram pouco
MIN_LEN, MAX_LEN = 45, 260
# Violência, ira, castigo, rito e narração: bons textos, mas ruins como primeiro versículo da visita.
HARSH = re.compile(
    r"\b(destru\w+|mat[ae]\w*|matar\w*|ira|furor|vingan\w+|castig\w+|maldi\w+|espada|guerra|inimig\w+|ímpi\w+|perver\w+|"
    r"cad[aá]ver\w*|sangue|queim\w+|devor\w+|devast\w+|exterm\w+|morte|morr\w+|morto\w*|seol|trevas|ju[ií]zo|"
    r"juiz\w*|perec\w+|pecador\w*|ídolo\w*|ídolos|adulter\w+|prostitu\w+|virgem|mulher|fornic\w+|demônio\w*|diabo|satan\w+|"
    r"sacerdot\w+|altar\w*|assembleia|fermento|ofert\w+|holocaust\w+|perseguind\w+|escorregad\w+|rir[aá]|zomb\w+|sel[aá]|tenda|cesto|"
    r"dragão|besta|prisioneir\w+|escrav\w+|ladr\w+|pestil\w+|fome|cativeiro|exílio|tribo|reis?|rei|tropas?|exército\w*)\b", re.I)
NARRATION = re.compile(r"\b(disse|disseram|respondeu|responderam|perguntou|falou|falaram|ordenou|mandou|foi|foram|veio|vieram|"
                       r"chegou|chegaram|saiu|entrou|levantou-se|viu|ouviu)\b", re.I)
HEADING = re.compile(r"^(um salmo|cântico|salmo|oração de|para o mestre|maskil|mictão|de davi|de asafe|dos filhos)", re.I)


def good(text):
    """True se o texto parece completo, legível e independente."""
    text = text.strip()
    if not MIN_LEN <= len(text) <= MAX_LEN:
        return False
    if not text[0].isupper() and text[0] not in "“\"‘'—":
        return False
    first = text.lstrip("“\"‘'— ")
    if DEPENDENT_START.match(first):
        return False
    if text[-1] not in ".?!”\"'»" or text.count("“") != text.count("”"):
        return False
    if re.search(r"\d", text) or HEADING.match(text) or HARSH.search(text) or NARRATION.search(text):
        return False
    if ("“" in text or "”" in text) and not (text[0] == "“" and text[-1] == "”" and text.count("“") == 1):
        return False
    words = text.split()
    inner = [w for w in words[1:] if w[:1].isupper()]
    if len(words) < 7 or len(inner) / len(words) > 0.22:   # listas de nomes e genealogias
        return False
    if len(re.findall(r"\b(sacerdote|holocausto|oferta de cereal|sacrifício|abominação|impur\w+|imund\w+|concubina\w*)\b", text, re.I)) >= 2:
        return False
    return True


def score(book_code, text):
    base = BOOK_WEIGHT.get(book_code, DEFAULT_WEIGHT)
    themes = len(set(m.group(0).lower() for m in THEMES.finditer(text)))
    if themes == 0:
        return 0.0
    return base * (0.5 + min(themes, 4) * 0.4)


@lru_cache(maxsize=1)
def pool():
    """Lista (id, peso acumulado) dos versículos aprovados. Calculada uma vez por processo."""
    rows = []
    with closing(corpus._connect()) as db:
        for verse_id, book, text in db.execute(
                "SELECT id, book_code, text FROM verses WHERE id IN (SELECT verse_id FROM readings)"):
            if good(text) and (weight := score(book, text)) >= 1.2:
                rows.append((verse_id, weight))
    total, cumulative = 0.0, []
    for verse_id, weight in rows:
        total += weight
        cumulative.append((verse_id, total))
    return tuple(cumulative)


def pick(exclude=None):
    """Sorteio ponderado. Devolve o id de um versículo aprovado, diferente de exclude."""
    items = pool()
    if not items:
        return None
    for _ in range(6):
        target = secrets.randbelow(10**9) / 10**9 * items[-1][1]
        low, high = 0, len(items) - 1
        while low < high:
            mid = (low + high) // 2
            if items[mid][1] < target:
                low = mid + 1
            else:
                high = mid
        if items[low][0] != exclude:
            return items[low][0]
    return items[0][0]


# ───────── Apresentação ─────────
HEADING_SENTENCES = re.compile(
    r"^(para o (mestre|diretor|músico) de m[úu]sica|para o mestre de canto|uma contempla[cç][aã]o[^.]*|um salmo[^.]*|salmo de [^.]*|"
    r"um c[âa]ntico[^.]*|c[âa]ntico[^.]*|uma oração[^.]*|oração de [^.]*|de davi|de asafe|de salomão|de moisés|para jedutum|"
    r"um mictão[^.]*|mictão[^.]*|maskil[^.]*|uma canção[^.]*|uma súplica[^.]*|um salmo de louvor|para [^.]{0,60}(cordas|flautas|alamote|sem[ií]nite|gitite))\.\s*",
    re.I)


def clean(text):
    """Tira o título de salmo no começo e aspas soltas, para o trecho ler bem sozinho."""
    text = re.sub(r"\s+([,.;:!?])", r"\1", text.strip())
    for _ in range(4):
        match = HEADING_SENTENCES.match(text)
        if not match or len(text) - match.end() < 25:
            break
        text = text[match.end():].lstrip()
    if text.count("”") > text.count("“") and text.endswith("”"):
        text = text[:-1].rstrip()
    if text.count("“") > text.count("”") and text.startswith("“"):
        text = text[1:].lstrip()
    if text.startswith("‘") and "’" not in text:
        text = text[1:]
    if text.startswith("‘") and text.endswith("’") and text.count("‘") == 1:
        text = text[1:-1]
    return text


def presentable(text):
    """Teste leve para a lista escolhida à mão: texto inteiro, que começa e termina como frase."""
    text = clean(text)
    if re.match(r"^[^“]{0,45}\b(disse|respondeu|falou|perguntou)\b[^“]{0,25}:\s*“", text):
        return False   # abre com narração ("Ele lhe disse: ...") e perde o sentido sozinho
    return 30 <= len(text) <= 270 and (text[0].isupper() or text[0] in "“\"") and text[-1] in ".?!”\"'" and \
        not re.match(r"^(ensinando|alegrando|suportando|perseverando|sendo|tendo)", text, re.I)


def present(verse):
    """Cópia do versículo com o texto limpo para os cartões de leitura."""
    if verse is None:
        return None
    verse = dict(verse)
    verse["text"] = clean(verse["text"])
    return verse


def random_presentable(previous_id=None):
    """Sorteio para a página inicial: metade da lista escolhida à mão, metade do conjunto filtrado."""
    import daily_verses
    import journey
    if secrets.randbelow(2):
        refs = daily_verses.daily_refs()
        for _ in range(5):
            book, chapter, verse = refs[secrets.randbelow(len(refs))]
            found = journey.verse_by_reference(book, chapter, verse)
            if found and found["id"] != previous_id:
                return present(found)
    verse_id = pick(previous_id)
    return present(corpus.verse_by_id(verse_id)) if verse_id else corpus.random_verse(previous_id)
