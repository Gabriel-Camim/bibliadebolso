"""Caminho de Belém: 25 janelas, de 1º a 25 de dezembro, da primeira promessa até a manjedoura.

A página é pública (serve de porta de entrada e de convite por WhatsApp). O texto de cada janela vem da Bíblia do
site; aqui ficam só a referência, um título, uma reflexão curta e um gesto para o dia.

Regras de calendário (dia civil de Brasília):
- Em dezembro, a janela N abre no dia N. As anteriores continuam abertas, para quem chegou depois alcançar.
- De 26 a 31 de dezembro tudo está aberto e ainda dá para acender o que faltou.
- Nos outros meses as 25 leituras ficam abertas para ler, mas não há janela para acender.

Acender uma janela é um registro da jornada (kind "natal", ref "ANO-DIA"): conta como dia com a Palavra, entra na
sequência e na retrospectiva. Quem não tem conta acende no próprio aparelho (localStorage, em static/natal.js).
"""
from functools import lru_cache

from flask import Blueprint, abort, redirect, render_template, request, url_for

import journey
from accounts import current_user

bp = Blueprint("natal", __name__)
DAYS = 25
KIND = "natal"
CATCH_UP_XP = 2

# (título, livro, capítulo, versículo em destaque, passagem para ler inteira, reflexão, gesto do dia)
WINDOWS = (
    ("A primeira promessa", "GEN", 3, 15, "Gênesis 3:8–15",
     "No mesmo capítulo em que tudo se quebra, Deus já fala de alguém que virá. O Natal começa aqui, muito antes de Belém.",
     "Lembre uma promessa de Deus que já sustentou você e agradeça por ela."),
    ("Uma bênção para todas as famílias", "GEN", 12, 3, "Gênesis 12:1–3",
     "Abraão recebe uma promessa que não cabe nele: por meio da sua descendência, todas as famílias da terra seriam abençoadas.",
     "Diga o nome de uma família que você quer ver abençoada e ore por ela."),
    ("Uma estrela sairá de Jacó", "NUM", 24, 17, "Números 24:15–17",
     "Um profeta de fora de Israel enxerga, de longe, uma estrela e um cetro. \"Eu o vejo, mas não agora.\"",
     "Hoje à noite, olhe o céu por um minuto antes de dormir."),
    ("Um trono para sempre", "2SA", 7, 16, "2 Samuel 7:12–16",
     "Davi queria construir uma casa para Deus. Deus responde prometendo uma casa a Davi: um reino que não acaba.",
     "Entregue a Deus um plano seu e peça para ver o que ele quer construir."),
    ("O sinal: Emanuel", "ISA", 7, 14, "Isaías 7:10–14",
     "A um rei com medo, Deus oferece um sinal que ninguém teria pedido: um filho, e um nome que quer dizer Deus conosco.",
     "Repita devagar, três vezes: Deus está comigo."),
    ("Uma grande luz", "ISA", 9, 2, "Isaías 9:1–2",
     "A promessa não nega a escuridão. Ela diz que a luz brilha justamente sobre quem vivia nela.",
     "Acenda uma luz em casa e ore por alguém que atravessa um tempo escuro."),
    ("Um menino nos nasceu", "ISA", 9, 6, "Isaías 9:6–7",
     "Quatro nomes para um menino: Maravilhoso Conselheiro, Deus Forte, Pai da Eternidade, Príncipe da Paz.",
     "Escolha o nome de que você mais precisa hoje e fale com ele usando esse nome."),
    ("Um broto no tronco cortado", "ISA", 11, 1, "Isaías 11:1–5",
     "Da família de Jessé parecia ter sobrado só um toco. É dali que nasce o renovo.",
     "Pense em algo que você dava por encerrado e entregue isso a Deus."),
    ("Belém, a pequena", "MIC", 5, 2, "Miqueias 5:2–5",
     "Deus escolhe uma cidade que mal aparecia no mapa. Ser pequeno nunca foi impedimento para ele.",
     "Faça hoje um gesto pequeno e escondido de bondade."),
    ("Preparem o caminho", "ISA", 40, 3, "Isaías 40:1–5",
     "Antes da chegada, uma voz no deserto pede estrada reta. Esperar também é preparar.",
     "Tire do caminho uma coisa que anda ocupando o lugar da oração."),
    ("O mensageiro", "MAL", 3, 1, "Malaquias 3:1–4",
     "É uma das últimas vozes do Antigo Testamento. Depois dela, séculos de silêncio até um anjo aparecer no templo.",
     "Fique dois minutos em silêncio antes de pedir qualquer coisa."),
    ("A oração foi ouvida", "LUK", 1, 13, "Lucas 1:5–17",
     "Zacarias e Isabel já tinham desistido desse pedido. O anjo começa dizendo que ele foi ouvido.",
     "Volte a fazer uma oração antiga, daquelas que você deixou de fazer."),
    ("Não tenha medo, Maria", "LUK", 1, 30, "Lucas 1:26–33",
     "Uma jovem de Nazaré recebe a notícia que muda a história. A primeira palavra para ela é contra o medo.",
     "Diga a Deus, com sinceridade, do que você tem medo hoje."),
    ("O sim de Maria", "LUK", 1, 38, "Lucas 1:34–38",
     "Maria não entende tudo, e pergunta. Depois responde com a vida inteira.",
     "Faça da resposta dela a sua oração: que se cumpra em mim segundo a tua palavra."),
    ("Bem-aventurada a que creu", "LUK", 1, 45, "Lucas 1:39–45",
     "Maria corre para a casa de Isabel, e uma confirma a fé da outra. Ninguém foi feito para crer sozinho.",
     "Mande uma mensagem a quem ajudou você a crer."),
    ("A minha alma engrandece ao Senhor", "LUK", 1, 46, "Lucas 1:46–55",
     "O cântico de Maria fala de um Deus que olha para os humildes e cumpre o que prometeu a Abraão.",
     "Leia o cântico inteiro em voz alta."),
    ("O sonho de José", "MAT", 1, 20, "Mateus 1:18–21",
     "José tinha um plano discreto e justo. Deus pede a ele um passo maior, e ele obedece sem dizer palavra.",
     "Faça hoje o que é certo, mesmo que ninguém fique sabendo."),
    ("Deus conosco", "MAT", 1, 23, "Mateus 1:22–25",
     "Mateus liga o nascimento à promessa de Isaías. O nome Emanuel deixa de ser só esperança: agora tem rosto.",
     "Convide Deus para a parte mais comum do seu dia."),
    ("O amanhecer do alto", "LUK", 1, 78, "Lucas 1:67–79",
     "Zacarias recupera a voz e canta. Para ele, o que vem é um amanhecer que guia os pés no caminho da paz.",
     "Faça as pazes com alguém, ou dê o primeiro passo para isso."),
    ("A caminho de Belém", "LUK", 2, 4, "Lucas 2:1–5",
     "Um decreto do imperador põe um casal na estrada. Sem saber, o império inteiro trabalha para cumprir Miqueias.",
     "Ore por quem está viajando ou longe de casa neste Natal."),
    ("Não havia lugar", "LUK", 2, 7, "Lucas 2:6–7",
     "O Filho de Deus chega sem quarto, envolto em panos, deitado onde os animais comiam.",
     "Abra lugar: na mesa, na agenda ou em uma conversa."),
    ("Uma boa notícia de grande alegria", "LUK", 2, 10, "Lucas 2:8–12",
     "Os primeiros a saber são pastores no turno da noite. A notícia é para todo o povo, e começa pelos últimos da fila.",
     "Conte a boa notícia a alguém, do seu jeito."),
    ("Glória a Deus nas alturas", "LUK", 2, 14, "Lucas 2:13–20",
     "O céu canta, os pastores correm e voltam louvando. Maria guarda tudo no coração.",
     "Anote uma coisa deste dezembro que você quer guardar no coração."),
    ("A estrela e os magos", "MAT", 2, 10, "Mateus 2:1–12",
     "Homens de longe seguem uma estrela até uma casa simples e se ajoelham diante de uma criança.",
     "Ofereça a ele algo seu: tempo, um talento ou um recurso."),
    ("O Verbo se fez carne", "JHN", 1, 14, "João 1:1–14",
     "João conta o Natal do começo de tudo: aquele por quem o mundo foi feito veio morar entre nós.",
     "Feliz Natal. Leia este versículo em voz alta para quem estiver com você."),
)
assert len(WINDOWS) == DAYS


@lru_cache(maxsize=None)
def window(day):
    """Dados de uma janela, com o texto do versículo vindo da Bíblia do site."""
    title, book, chapter, number, passage, reflection, gesture = WINDOWS[day - 1]
    verse = journey.verse_by_reference(book, chapter, number)
    return {"day": day, "title": title, "passage": passage, "reflection": reflection, "gesture": gesture,
            "verse_id": verse["id"], "text": verse["text"].strip(), "reference": verse["reference"],
            "book": book, "chapter": chapter, "number": number}


def calendar(today=None):
    """Estado do calendário hoje: até que janela está aberta, se dá para acender e o ano do caminho."""
    today = today or journey.today()
    december = today.month == 12
    return {"year": today.year, "season": december, "today": today.day if december and today.day <= DAYS else None,
            "open_until": min(today.day, DAYS) if december else DAYS,
            "after": december and today.day > DAYS,
            "days_left": DAYS - today.day if december and today.day < DAYS else 0}


def lit_days(events, year):
    """Janelas que a pessoa acendeu no ano, a partir dos eventos da jornada."""
    prefix = f"{year}-"
    return sorted({int(row[2][len(prefix):]) for row in events if row[1] == KIND and row[2].startswith(prefix)})


def _lit(cal):
    return lit_days(journey.summary()["events"], cal["year"]) if current_user() and cal["season"] else []


def share_text(item):
    return f"Janela {item['day']} do Caminho de Belém: “{item['text']}” ({item['reference']})"


@bp.get("/natal")
def page():
    cal = calendar()
    lit = _lit(cal)
    windows = [window(day) for day in range(1, DAYS + 1)]
    waiting = [d for d in range(1, cal["open_until"] + 1) if d not in lit] if cal["season"] else []
    # A próxima a abrir: a de hoje se ainda está apagada; senão a mais antiga que ficou para trás.
    target = cal["today"] if cal["today"] in waiting else (waiting[0] if waiting else None)
    return render_template("natal.html", cal=cal, windows=windows, lit=lit, target=target, done=len(lit) == DAYS)


@bp.route("/natal/<int:day>", methods=["GET", "POST"])
def door(day):
    if not 1 <= day <= DAYS:
        abort(404)
    cal = calendar()
    is_open = day <= cal["open_until"]
    if request.method == "POST":
        if current_user() is None:
            return redirect(url_for("accounts.login", next=url_for("natal.door", day=day)))
        if not (cal["season"] and is_open):
            abort(403)
        # A janela do dia vale os pontos cheios; as que ficaram para trás valem pouco, para a sequência
        # continuar sendo de quem volta todo dia e não de quem acende tudo de uma vez.
        journey.award(KIND, f"{cal['year']}-{day}", xp=journey.XP[KIND] if day == cal["today"] else CATCH_UP_XP)
        return redirect(url_for("natal.page", acesa=day) + f"#j{day}", code=303)
    lit = _lit(cal)
    item = window(day) if is_open else None
    return render_template("natal_janela.html", cal=cal, day=day, item=item, is_open=is_open, lit=lit,
                           is_lit=day in lit, share=share_text(item) if item else "",
                           read_url=url_for("bible.chapter", book_code=item["book"], chapter=item["chapter"],
                                            versiculo=item["number"]) + f"#v{item['number']}" if item else "")


def invitation(today=None):
    """Convite de dezembro para Hoje e para a página inicial, ou None fora da época."""
    cal = calendar(today)
    if not cal["season"]:
        return None
    lit = _lit(cal)
    if len(lit) == DAYS:
        return None
    day = cal["today"] or DAYS
    pending = day not in lit
    target = day if pending else next((d for d in range(1, cal["open_until"] + 1) if d not in lit), None)
    return {"day": day, "pending": pending, "lit": len(lit), "total": DAYS, "after": cal["after"],
            "url": url_for("natal.door", day=target) if target else url_for("natal.page")}


@bp.app_context_processor
def _context():
    return {"natal_invite": invitation}
