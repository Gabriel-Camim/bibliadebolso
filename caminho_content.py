"""Conteúdo do Caminho (aba Praticar): a rota da Galileia, de Nazaré a Jerusalém.

Cada parada tem cena, versículo (pela referência do corpus do site, a Bíblia Portuguesa Mundial), a palavra
da lacuna com três erros escritos à mão, uma pergunta do caminho e os pedaços para montar. Os pedaços e a
lacuna precisam aparecer no texto do versículo: tests/test_praticar.py confere tudo contra o corpus.

Só a rota da Galileia está escrita. As respostas ficam aqui no servidor e nunca vão para a página.
"""

ROUTE = "galileia"
ROUTE_NAME = "O Caminho da Galileia"

# Companheiros: mascotes do site (templates/_mascots.html) que aparecem onde a Bíblia fala deles.
# "help" é o que eles fazem de verdade na caminhada (caminho.py e static/praticar.js implementam cada um).
PALS = {
    "pomba": {"name": "Pomba", "help": "Mostra a primeira letra da palavra que falta.", "ref": "Mt 3.16"},
    "pardal": {"name": "Pardal", "help": "Segura um erro por caminhada: você tenta de novo.", "ref": "Mt 10.31"},
    "aguia": {"name": "Águia", "help": "Na pergunta do caminho, mostra de que livro é o versículo.", "ref": "Is 40.31"},
    "jumentinho": {"name": "Jumentinho", "help": "Chega com você a Jerusalém, no fim do caminho.", "ref": "Mt 21.5"},
}

STOPS = (
    {"id": "nazare", "name": "Nazaré", "icon": "casa", "scene": "A vila onde Jesus cresceu, entre carpinteiros e oliveiras.",
     "ref": ("LUK", 2, 52), "short": "Lc 2.52",
     "gap": "sabedoria", "wrong": ("paciência", "verdade", "alegria"),
     "question": {"prompt": "Em que livro está este versículo?", "answer": "Lucas", "wrong": ("Mateus", "João", "Marcos")},
     "build": ("E Jesus crescia", "em sabedoria,", "em estatura", "e em favor", "diante de Deus", "e dos homens.")},
    {"id": "jordao", "name": "Rio Jordão", "art": "o", "icon": "rio", "pal": "pomba", "scene": "João batiza no rio, e Jesus entra na água com o povo.",
     "ref": ("MAT", 3, 16), "short": "Mt 3.16",
     "gap": "pomba", "wrong": ("águia", "chama", "nuvem"),
     "question": {"prompt": "Onde isso aconteceu?", "answer": "No rio Jordão", "wrong": ("No mar da Galileia", "No poço de Jacó", "No tanque de Betesda")},
     "build": ("Ele viu", "o Espírito de Deus", "descendo", "como uma pomba", "e vindo", "sobre ele.")},
    {"id": "cana", "name": "Caná", "icon": "jarro", "scene": "Numa festa de casamento, o vinho acaba antes da hora.",
     "ref": ("JHN", 2, 5), "short": "Jo 2.5",
     "gap": "façam", "wrong": ("orem", "esperem", "guardem"),
     "question": {"prompt": "Quem disse isso aos servos?", "answer": "A mãe de Jesus", "wrong": ("Pedro", "Marta", "João Batista")},
     "build": ("Tudo", "o que", "ele", "lhes disser,", "façam.")},
    {"id": "lago", "name": "Mar da Galileia", "art": "o", "icon": "barco", "scene": "Na beira do lago, dois irmãos consertam as redes.",
     "ref": ("MAT", 4, 19), "short": "Mt 4.19",
     "gap": "pescadores", "wrong": ("pastores", "semeadores", "construtores"),
     "question": {"prompt": "Para quem Jesus disse isso?", "answer": "Pedro e André", "wrong": ("Zaqueu", "Nicodemos", "Marta e Maria")},
     "build": ("Sigam-me,", "e eu", "farei", "de vocês", "pescadores", "de homens.")},
    {"id": "cafarnaum", "name": "Cafarnaum", "icon": "cidade", "scene": "Na casa de Levi, Jesus come com quem ninguém queria por perto.",
     "ref": ("MRK", 2, 17), "short": "Mc 2.17",
     "gap": "médico", "wrong": ("mestre", "juiz", "profeta"),
     "question": {"prompt": "Em que livro está este versículo?", "answer": "Marcos", "wrong": ("Lucas", "Atos", "Romanos")},
     "build": ("Os sãos", "não precisam", "de médico,", "mas sim", "os doentes.")},
    {"id": "monte", "name": "Monte das Bem-aventuranças", "art": "o", "icon": "monte", "pal": "pardal",
     "scene": "Sentado no morro, Jesus ensina a multidão. Os pardais passam por cima.",
     "ref": ("MAT", 5, 9), "short": "Mt 5.9",
     "gap": "pacificadores", "wrong": ("generosos", "vigilantes", "pequeninos"),
     "question": {"prompt": "No mesmo sermão, Jesus manda observar…", "answer": "as aves do céu", "wrong": ("as estrelas", "as formigas", "os peixes do mar")},
     "build": ("Bem-aventurados", "os pacificadores,", "pois eles", "serão chamados", "filhos de Deus.")},
    {"id": "barco", "name": "Noite no lago", "art": "a", "icon": "onda", "scene": "Vento contra, barco longe da margem, e alguém andando sobre a água.",
     "ref": ("MAT", 14, 27), "short": "Mt 14.27",
     "gap": "Coragem", "wrong": ("Silêncio", "Cuidado", "Depressa"),
     "question": {"prompt": "O que Jesus fazia nessa hora?", "answer": "Andava sobre o mar", "wrong": ("Dormia no barco", "Pregava na praia", "Partia o pão")},
     "build": ("Coragem!", "Sou eu!", "Não", "tenham", "medo.")},
    {"id": "betsaida", "name": "Betsaida", "icon": "pao", "scene": "Depois de alimentar a multidão, Jesus fala do pão que não acaba.",
     "ref": ("JHN", 6, 35), "short": "Jo 6.35",
     "gap": "pão", "wrong": ("sal", "vinho", "poço"),
     "question": {"prompt": "Com o que Jesus tinha alimentado a multidão?", "answer": "Cinco pães e dois peixes", "wrong": ("Sete cestos de figos", "Mel e gafanhotos", "Doze pães de trigo")},
     "build": ("Eu sou", "o pão", "da vida.", "Aquele que vem a mim", "não terá fome,")},
    {"id": "cesareia", "name": "Cesareia de Filipe", "icon": "rocha", "scene": "Longe da multidão, Jesus pergunta: e vocês, quem dizem que eu sou?",
     "ref": ("MAT", 16, 16), "short": "Mt 16.16",
     "gap": "vivo", "wrong": ("santo", "eterno", "forte"),
     "question": {"prompt": "Quem respondeu assim?", "answer": "Simão Pedro", "wrong": ("Tomé", "Natanael", "João Batista")},
     "build": ("Tu és", "o Cristo,", "o Filho", "do Deus", "vivo.")},
    {"id": "tabor", "name": "Monte alto", "art": "o", "icon": "luz", "pal": "aguia", "scene": "No alto do monte, o rosto de Jesus brilha como o sol.",
     "ref": ("MAT", 17, 5), "short": "Mt 17.5",
     "gap": "luminosa", "wrong": ("escura", "pesada", "imensa"),
     "question": {"prompt": "De onde veio a voz?", "answer": "De uma nuvem", "wrong": ("Do templo", "De um anjo", "De Elias")},
     "build": ("Este é", "o meu Filho amado,", "em quem", "me agrado.", "Ouçam-no.")},
    {"id": "jerico", "name": "Jericó", "icon": "arvore", "scene": "Um cobrador de impostos sobe numa árvore para ver Jesus passar.",
     "ref": ("LUK", 19, 10), "short": "Lc 19.10",
     "gap": "perdido", "wrong": ("escondido", "esquecido", "cansado"),
     "question": {"prompt": "Na casa de quem Jesus estava?", "answer": "Zaqueu", "wrong": ("Lázaro", "Jairo", "Simão, o fariseu")},
     "build": ("Pois", "o Filho do Homem", "veio buscar", "e salvar", "o que estava perdido.")},
    {"id": "betania", "name": "Betânia", "icon": "tumulo", "scene": "Lázaro morreu há quatro dias. Marta sai ao encontro de Jesus.",
     "ref": ("JHN", 11, 25), "short": "Jo 11.25",
     "gap": "ressurreição", "wrong": ("salvação", "esperança", "promessa"),
     "question": {"prompt": "Para quem Jesus disse isso?", "answer": "Marta", "wrong": ("Maria Madalena", "Pedro", "Nicodemos")},
     "build": ("Eu sou", "a ressurreição", "e a vida.", "Aquele que crê em mim,", "ainda que morra,", "viverá.")},
    {"id": "jerusalem", "name": "Jerusalém", "icon": "portao", "pal": "jumentinho", "scene": "A cidade inteira sai às ruas com ramos nas mãos.",
     "ref": ("MAT", 21, 9), "short": "Mt 21.9",
     "gap": "Hosana", "wrong": ("Aleluia", "Glória", "Amém"),
     "question": {"prompt": "Como Jesus entrou na cidade?", "answer": "Montado num jumentinho", "wrong": ("A cavalo", "Num camelo", "Num carro")},
     "build": ("Hosana", "ao Filho de Davi!", "Bendito é", "o que vem", "em nome do Senhor!")},
)
STOP_INDEX = {s["id"]: i for i, s in enumerate(STOPS)}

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
