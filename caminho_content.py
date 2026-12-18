"""Conteúdo do Caminho (aba Praticar): as rotas em sequência, os companheiros e o trecho rápido.

As rotas ficam em caminho_routes/ (uma por arquivo, na ordem de caminho_routes.ORDER). Aqui elas viram uma
lista única de paradas: STOPS[i] é a parada de índice global i, e o progresso (path_progress.stop_index, o
aparelho do visitante e /caminho/importar) guarda esse índice. A Galileia é a primeira rota, então quem já
andava nela (0..12) continua exatamente onde estava.

Cada parada tem cena, versículo (pela referência do corpus do site, a Bíblia Portuguesa Mundial), a palavra
da lacuna com três erros escritos à mão, uma pergunta do caminho e os pedaços para montar. As respostas ficam
aqui no servidor e nunca vão para a página. tests/test_praticar.py confere tudo contra o corpus.
"""
from caminho_routes import ROUTES as _ROUTES

# A linha de path_progress do caminho inteiro. O nome ficou da primeira rota; o índice guardado é global.
ROUTE = "galileia"

# Companheiros: mascotes do site (templates/_mascots.html) que aparecem onde a Bíblia fala deles e seguem junto.
# "help" é o que eles fazem de verdade na caminhada (caminho.py e static/praticar.js implementam cada um).
# "help" vazio = só companhia, e a página diz isso. "line" é a frase de quando ele entra (a rota pode trocar).
PALS = {
    "pomba": {"name": "Pomba", "help": "Mostra a primeira letra da palavra que falta.", "ref": "Mt 3.16",
              "line": "No Jordão, o Espírito desceu como uma pomba (Mt 3.16). Ela segue com você."},
    "pardal": {"name": "Pardal", "help": "Segura um erro por caminhada: você tenta de novo.", "ref": "Mt 10.31",
               "line": "Vocês valem mais do que muitos pardais (Mt 10.31). Ele segue com você."},
    "aguia": {"name": "Águia", "help": "Na pergunta do caminho, mostra de que livro é o versículo.", "ref": "Is 40.31",
              "line": "Quem espera no Senhor sobe com asas como águias (Is 40.31). Ela vê o caminho de cima."},
    "jumentinho": {"name": "Jumentinho", "help": "", "ref": "Mt 21.5",
                   "line": "O rei entrou em Jerusalém montado num jumentinho (Mt 21.5). Agora ele anda com você."},
    "cordeiro": {"name": "Cordeiro", "help": "Ao montar o versículo, o primeiro pedaço já vem no lugar.", "ref": "Jo 1.29"},
    "corca": {"name": "Corça", "help": "Ao completar a palavra, afasta uma das opções erradas.", "ref": "Sl 42.1"},
    "camelo": {"name": "Camelo", "help": "Dez segundos a mais no trecho rápido.", "ref": "Gn 24.10"},
    "leao": {"name": "Leão", "help": "Na hora de dizer de cor, as duas primeiras palavras já aparecem.", "ref": "Pv 28.1"},
    "boi": {"name": "Boi", "help": "Ao montar o versículo, aguenta dois tropeços em vez de um.", "ref": "Pv 14.4"},
    "formiga": {"name": "Formiga", "help": "No trecho rápido, dois acertos já bastam em vez de três.", "ref": "Pv 6.6"},
}
FLASH_BONUS = {"camelo": 10}       # segundos a mais no trecho rápido
COMPANY_ONLY = {slug for slug, p in PALS.items() if not p["help"]}


def _build():
    routes, stops = [], []
    for number, raw in enumerate(_ROUTES):
        start = len(stops)
        pal, pal_stop = raw.get("pal"), raw.get("pal_stop")
        for local, stop in enumerate(raw["stops"]):
            stop = dict(stop, route=raw["id"], local=local, index=start + local)
            if pal and stop["id"] == pal_stop:
                stop["pal"] = pal
            if stop.get("pal"):
                stop["pal_line"] = raw.get("pal_line") if stop["pal"] == pal and raw.get("pal_line") else PALS.get(stop["pal"], {}).get("line", "")
            stops.append(stop)
        routes.append({"id": raw["id"], "name": raw["name"], "from": raw["from"], "to": raw["to"],
                       "tagline": raw.get("tagline", ""), "intro": raw.get("intro", ""), "finale": raw.get("finale", ""),
                       "mood": raw.get("mood", "day"), "pal": pal, "icons": dict(raw.get("icons") or {}),
                       "number": number + 1, "start": start, "end": len(stops) - 1})
    return tuple(routes), tuple(stops)


ROUTES, STOPS = _build()
ROUTE_BY_ID = {r["id"]: r for r in ROUTES}
STOP_INDEX = {s["id"]: i for i, s in enumerate(STOPS)}
ICONS = {name: path for r in ROUTES for name, path in r["icons"].items()}


# Nomes de lugar que pedem artigo ("do Egito ao Jordão"). Quem escreve a rota pode pôr o artigo no nome ("a Nova Jerusalém").
_MASCULINE = ("Monte ", "Rio ", "Mar ", "Egito", "Jordão", "Éden", "Sinai", "Nilo", "Calvário", "Cenáculo", "Templo",
              "Deserto", "Vale ", "Getsêmani", "Carmelo")
_FORMS = {"de": {"": "de", "o": "do", "a": "da", "os": "dos", "as": "das"},
          "a": {"": "a", "o": "ao", "a": "à", "os": "aos", "as": "às"},
          "até": {"": "até", "o": "até o", "a": "até a", "os": "até os", "as": "até as"}}


def place(prep, name):
    """Preposição + lugar, com o artigo certo: place("a", "a Nova Jerusalém") == "à Nova Jerusalém"."""
    art, bare = "", name
    first, _, rest = name.partition(" ")
    if first in ("o", "a", "os", "as") and rest:
        art, bare = first, rest
    elif name.startswith(_MASCULINE):
        art = "o"
    return f"{_FORMS[prep][art]} {bare}"


def span(route):
    """"de Nazaré a Jerusalém", "do Egito ao Jordão"."""
    return f"{place('de', route['from'])} {place('a', route['to'])}"


def route_of(index):
    """A rota da parada de índice global `index` (de -1 em diante: antes da primeira parada é a primeira rota)."""
    return ROUTE_BY_ID[STOPS[max(0, min(index, len(STOPS) - 1))]["route"]]


# Trecho rápido: versículos conhecidos do mesmo corpus. "excerpt" é um pedaço literal do texto do versículo.
FLASH = (
    {"ref": ("PSA", 23, 1), "excerpt": "O SENHOR é o meu pastor; nada me faltará.", "answer": "pastor", "wrong": "rei"},
    {"ref": ("PSA", 119, 105), "excerpt": "A tua palavra é lâmpada para os meus pés, e luz para o meu caminho.", "answer": "lâmpada", "wrong": "espada"},
    {"ref": ("JOS", 1, 9), "excerpt": "Seja forte e corajoso. Não tenha medo.", "answer": "corajoso", "wrong": "paciente"},
    {"ref": ("MAT", 11, 28), "excerpt": "Venham a mim, todos vocês que estão cansados e sobrecarregados, e eu lhes darei descanso.", "answer": "descanso", "wrong": "riqueza"},
    {"ref": ("JHN", 8, 12), "excerpt": "Eu sou a luz do mundo. Aquele que me segue não andará nas trevas", "answer": "trevas", "wrong": "pressas"},
    {"ref": ("MAT", 6, 33), "excerpt": "Mas busquem primeiro o Reino de Deus e a sua justiça", "answer": "Reino", "wrong": "templo"},
    {"ref": ("MAT", 10, 31), "excerpt": "Portanto, não tenham medo. Vocês valem mais do que muitos pardais.", "answer": "pardais", "wrong": "tesouros"},
    {"ref": ("PHP", 4, 13), "excerpt": "Posso todas as coisas por meio de Cristo que me fortalece.", "answer": "fortalece", "wrong": "conhece"},
    {"ref": ("JHN", 14, 6), "excerpt": "Eu sou o caminho, a verdade e a vida.", "answer": "caminho", "wrong": "começo"},
    {"ref": ("MAT", 7, 7), "excerpt": "Peçam, e lhes será dado. Busquem, e encontrarão.", "answer": "encontrarão", "wrong": "esperarão"},
)
FLASH_SECONDS = 20
