"""Textos editoriais da Jornada: humores, orações guiadas, níveis e conquistas.

Os versículos de cada humor são citados por referência (livro, capítulo,
versículo) e lidos da Bíblia local. Assim o texto exibido sempre vem da edição
do site, nunca de uma cópia digitada aqui.
"""

# slug, rótulo, emoji, abertura, reflexão, pequeno passo, referências
MOODS = (
    ("ansioso", "Ansioso", "🌪️", "A cabeça corre mais que o dia.",
     "A ansiedade costuma falar do amanhã como se ele já tivesse chegado. Estas passagens trazem a atenção de volta para hoje e para quem cuida de você.",
     "Respire fundo três vezes e entregue uma preocupação em uma frase curta de oração.",
     (("PHP", 4, 6), ("MAT", 6, 34), ("1PE", 5, 7), ("PSA", 94, 19), ("ISA", 41, 10))),
    ("cansado", "Cansado", "🌙", "O corpo pede pausa e a alma também.",
     "Descansar não é fraqueza na Bíblia. Ela mostra o descanso como cuidado e como presença, não como prêmio por produtividade.",
     "Reserve cinco minutos sem tela e leia um destes versículos devagar, uma vez só.",
     (("MAT", 11, 28), ("ISA", 40, 31), ("PSA", 23, 2), ("EXO", 33, 14), ("GAL", 6, 9))),
    ("com-medo", "Com medo", "🕯️", "Algo parece maior do que você.",
     "Quase toda vez que alguém tem medo nas Escrituras, a resposta começa com uma promessa de presença, antes de qualquer instrução.",
     "Diga em voz alta o que está te assustando e depois leia o versículo que mais te acalmou.",
     (("JOS", 1, 9), ("PSA", 56, 3), ("ISA", 43, 1), ("PSA", 27, 1), ("2TI", 1, 7))),
    ("sem-rumo", "Sem rumo", "🧭", "Muitas portas e nenhuma certeza.",
     "Os textos de sabedoria não prometem um mapa completo. Eles falam de uma luz que alcança o próximo passo.",
     "Escreva a próxima decisão pequena que você consegue tomar hoje.",
     (("PRO", 3, 5), ("PRO", 3, 6), ("PSA", 119, 105), ("JER", 29, 11), ("PSA", 32, 8))),
    ("grato", "Grato", "🌾", "Hoje o coração está cheio.",
     "Gratidão também é oração. Os salmos ensinam a nomear o que é bom em voz alta para não deixar passar despercebido.",
     "Mande uma mensagem de agradecimento a alguém que ajudou você nesta semana.",
     (("PSA", 107, 1), ("1TH", 5, 18), ("PSA", 103, 2), ("COL", 3, 15), ("PSA", 136, 1))),
    ("alegre", "Alegre", "☀️", "Dá vontade de cantar.",
     "A Bíblia não esconde a alegria. Ela a coloca no meio da rotina, na mesa, na caminhada e na companhia.",
     "Compartilhe esta alegria: envie um destes versículos a alguém de que você gosta.",
     (("PSA", 118, 24), ("NEH", 8, 10), ("PHP", 4, 4), ("PSA", 16, 11), ("JHN", 15, 11))),
    ("sozinho", "Sozinho", "🌌", "Mesmo com gente por perto, falta alguém.",
     "A solidão aparece muitas vezes na Bíblia, nos salmos, nos profetas e nos discípulos. Ninguém ali precisa fingir que está bem.",
     "Procure uma pessoa e proponha um café ou uma ligação curta nesta semana.",
     (("DEU", 31, 6), ("PSA", 34, 18), ("MAT", 28, 20), ("PSA", 139, 7), ("JHN", 14, 18))),
    ("de-luto", "De luto", "🕊️", "Uma ausência pesa em tudo.",
     "O luto não tem prazo e a Bíblia não pede pressa. Estas passagens ficam ao lado de quem chora sem tentar explicar a dor.",
     "Escreva o nome de quem você ama e uma lembrança boa, mesmo que seja só uma linha.",
     (("PSA", 147, 3), ("MAT", 5, 4), ("REV", 21, 4), ("JHN", 11, 25), ("2CO", 1, 3))),
    ("com-raiva", "Com raiva", "🔥", "Algo ferveu por dentro.",
     "A raiva em si não é o problema nos textos bíblicos. O cuidado é com o que se faz com ela antes de o sol se pôr.",
     "Adie a resposta em vinte minutos e caminhe um pouco antes de escrever qualquer coisa.",
     (("PRO", 15, 1), ("EPH", 4, 26), ("JAS", 1, 19), ("PSA", 37, 8), ("ROM", 12, 18))),
    ("culpado", "Culpado", "🪨", "Um erro que não sai da cabeça.",
     "Reconhecer um erro é o começo. As passagens abaixo falam de perdão como recomeço e não como sentença.",
     "Se couber, peça desculpas hoje a quem você magoou. Se não couber, escreva o que gostaria de dizer.",
     (("1JN", 1, 9), ("PSA", 51, 10), ("ROM", 8, 1), ("PSA", 103, 12), ("ISA", 1, 18))),
    ("sem-forcas", "Sem forças", "🪫", "Falta combustível.",
     "Vários autores bíblicos escrevem do fundo do poço. A força nesses textos chega como ajuda recebida, não como esforço próprio.",
     "Escolha uma única tarefa pequena para hoje e deixe o resto para amanhã.",
     (("PHP", 4, 13), ("ISA", 40, 29), ("PSA", 46, 1), ("2CO", 12, 9), ("PSA", 121, 1))),
    ("com-duvida", "Com dúvida", "❓", "Perguntas demais, respostas de menos.",
     "Dúvida e fé convivem nas páginas da Bíblia. Há homens e mulheres que perguntam, reclamam e voltam a confiar.",
     "Anote a pergunta que mais incomoda e leve-a para o Estudo com IA ou para alguém de confiança.",
     (("HEB", 11, 1), ("MRK", 9, 24), ("LAM", 3, 22), ("ROM", 8, 28), ("ROM", 15, 13))),
)
MOOD_BY_SLUG = {mood[0]: mood for mood in MOODS}
# Como as pessoas procuram cada sentimento no Google. Vira o título e o cabeçalho da página do humor.
MOOD_SEARCH_TITLES = {
    "ansioso": "Versículos sobre ansiedade",
    "cansado": "Versículos sobre cansaço e descanso",
    "com-medo": "Versículos sobre medo",
    "sem-rumo": "Versículos sobre direção de Deus",
    "grato": "Versículos de gratidão",
    "alegre": "Versículos sobre alegria",
    "sozinho": "Versículos sobre solidão",
    "de-luto": "Versículos de consolo no luto",
    "com-raiva": "Versículos sobre raiva",
    "culpado": "Versículos sobre perdão e culpa",
    "sem-forcas": "Versículos de força",
    "com-duvida": "Versículos para momentos de dúvida",
}

# Páginas por tema em /versiculos-sobre/<slug>: (slug, título, frase curta, introdução, referências).
# Cada tema novo entra aqui e já vai para o mapa do site. Os temas de datas cristãs (os slugs de
# datas_cristas.SEASONS) só abrem 30 dias antes da primeira vez que a data acontece e ficam no ar depois.
# Ordem do calendário: é a ordem das listas, com a data mais próxima destacada na frente.
THEMES = (
    ("ano-novo", "Versículos para o Ano Novo", "Um ano começa com misericórdias novas.",
     "Estas passagens falam de recomeço, de planos entregues a Deus e da bênção para o tempo que vem. "
     "Servem para ler na virada, mandar a quem você ama ou guardar para a primeira manhã do ano.",
     (("LAM", 3, 22), ("LAM", 3, 23), ("ISA", 43, 18), ("ISA", 43, 19), ("2CO", 5, 17), ("PHP", 3, 13),
      ("PHP", 3, 14), ("PSA", 65, 11), ("PSA", 90, 12), ("PRO", 16, 3), ("JER", 29, 11), ("ISA", 40, 31),
      ("NUM", 6, 24), ("NUM", 6, 25), ("NUM", 6, 26))),
    ("quaresma", "Versículos para a Quaresma", "Voltem-se para mim de todo o coração.",
     "A Quaresma são os quarenta dias de preparação para a Páscoa e começa na Quarta-feira de Cinzas. "
     "Estas passagens falam de oração, jejum, partilha e volta para Deus, para acompanhar esse tempo dia a dia.",
     (("JOL", 2, 12), ("JOL", 2, 13), ("GEN", 3, 19), ("PSA", 51, 10), ("PSA", 51, 17), ("ISA", 55, 6),
      ("ISA", 55, 7), ("ISA", 58, 6), ("ISA", 58, 7), ("MAT", 4, 4), ("MAT", 6, 6), ("MAT", 6, 17),
      ("MAT", 6, 18), ("2CO", 6, 2), ("LUK", 9, 23))),
    ("sexta-feira-santa", "Versículos para a Sexta-feira Santa", "O amor que foi até a cruz.",
     "Na Sexta-feira Santa os cristãos lembram a morte de Jesus na cruz. "
     "Estas passagens trazem as palavras dele no Calvário e o sentido daquele dia, para ler com calma e em silêncio.",
     (("ISA", 53, 4), ("ISA", 53, 5), ("ISA", 53, 6), ("LUK", 23, 34), ("LUK", 23, 42), ("LUK", 23, 43),
      ("LUK", 23, 46), ("JHN", 19, 30), ("MRK", 15, 39), ("JHN", 15, 13), ("ROM", 5, 8), ("2CO", 5, 21),
      ("GAL", 2, 20), ("PHP", 2, 8), ("1PE", 2, 24))),
    ("pascoa", "Versículos para a Páscoa", "Ele não está aqui: ressuscitou.",
     "Na Páscoa os cristãos celebram a ressurreição de Jesus. "
     "Estas passagens trazem o anúncio do túmulo vazio e a esperança de vida nova, para ler no domingo ou mandar a quem você ama.",
     (("MAT", 28, 5), ("MAT", 28, 6), ("MRK", 16, 6), ("LUK", 24, 5), ("JHN", 11, 25), ("JHN", 11, 26),
      ("JHN", 14, 19), ("JHN", 20, 29), ("ROM", 6, 4), ("1CO", 15, 20), ("1CO", 15, 55), ("1CO", 15, 57),
      ("COL", 3, 1), ("1TH", 4, 14))),
    ("dia-das-maes", "Versículos para o Dia das Mães", "Como alguém a quem sua mãe consola.",
     "Estas passagens falam do cuidado de mãe, da sabedoria que ela passa adiante e do amor de Deus, que não se esquece de nenhum filho. "
     "Servem para escrever no cartão, ler no almoço de domingo ou mandar à sua mãe.",
     (("PRO", 31, 10), ("PRO", 31, 25), ("PRO", 31, 26), ("PRO", 31, 30), ("ISA", 49, 15), ("ISA", 66, 13),
      ("EXO", 20, 12), ("PRO", 1, 8), ("PRO", 1, 9), ("PSA", 127, 3), ("PSA", 139, 13), ("1SA", 1, 27),
      ("LUK", 2, 51), ("JHN", 19, 26), ("JHN", 19, 27))),
    ("pentecostes", "Versículos para Pentecostes", "O Espírito Santo foi derramado.",
     "Em Pentecostes os cristãos lembram a vinda do Espírito Santo sobre os discípulos, cinquenta dias depois da Páscoa. "
     "Estas passagens contam aquele dia e falam do Espírito que consola, ensina e une a igreja.",
     (("ACT", 2, 1), ("ACT", 2, 2), ("ACT", 2, 3), ("ACT", 2, 4), ("ACT", 1, 8), ("ACT", 2, 17),
      ("JHN", 14, 16), ("JHN", 14, 17), ("JHN", 14, 26), ("ROM", 8, 26), ("GAL", 5, 22), ("GAL", 5, 23),
      ("1CO", 12, 4), ("1CO", 12, 7), ("EZK", 36, 26))),
    ("corpus-christi", "Versículos para Corpus Christi", "Eu sou o pão da vida.",
     "Em Corpus Christi a Igreja Católica celebra a Eucaristia, o Corpo e o Sangue de Cristo. "
     "Estas passagens falam do pão da vida e da última ceia, para meditar antes da missa e ao longo do dia.",
     (("JHN", 6, 35), ("JHN", 6, 51), ("JHN", 6, 54), ("JHN", 6, 56), ("MAT", 26, 26), ("LUK", 22, 19),
      ("LUK", 22, 20), ("1CO", 11, 23), ("1CO", 11, 24), ("1CO", 11, 25), ("1CO", 11, 26), ("1CO", 10, 16),
      ("1CO", 10, 17), ("LUK", 24, 30), ("LUK", 24, 31))),
    ("dia-do-pastor", "Versículos para o Dia do Pastor", "Pastores segundo o meu coração.",
     "No segundo domingo de junho o Brasil celebra o Dia Nacional da Pastora e do Pastor Evangélico. "
     "Estas passagens falam do chamado de cuidar do rebanho e da gratidão por quem anuncia a Palavra, para escrever num cartão ou ler no culto.",
     (("JER", 3, 15), ("ISA", 52, 7), ("JHN", 10, 11), ("JHN", 21, 17), ("ACT", 20, 28), ("ROM", 10, 15),
      ("1CO", 15, 58), ("1TH", 5, 12), ("1TH", 5, 13), ("1TI", 5, 17), ("HEB", 13, 7), ("1PE", 5, 1),
      ("1PE", 5, 2), ("1PE", 5, 3), ("1PE", 5, 4))),
    ("dia-dos-pais", "Versículos para o Dia dos Pais", "Como um pai tem compaixão de seus filhos.",
     "Estas passagens falam do pai que ensina, corrige com amor e corre ao encontro do filho, e do Pai do céu, que cuida de todos nós. "
     "Servem para escrever no cartão, ler em família ou mandar ao seu pai.",
     (("PSA", 103, 13), ("PRO", 20, 7), ("PRO", 23, 24), ("PRO", 17, 6), ("PRO", 3, 11), ("PRO", 3, 12),
      ("PRO", 14, 26), ("DEU", 6, 6), ("DEU", 6, 7), ("JOS", 24, 15), ("EPH", 6, 4), ("MAL", 4, 6),
      ("LUK", 15, 20), ("MAT", 7, 11), ("1JN", 3, 1))),
    ("natal", "Versículos para o Natal", "Deus veio morar entre nós.",
     "No Natal os cristãos celebram o nascimento de Jesus em Belém. "
     "Estas passagens contam a promessa, o anúncio dos anjos e a alegria daquela noite, para ler em família ou mandar a quem você ama.",
     (("ISA", 7, 14), ("ISA", 9, 6), ("MIC", 5, 2), ("LUK", 1, 30), ("LUK", 1, 31), ("MAT", 1, 21),
      ("MAT", 1, 23), ("LUK", 2, 7), ("LUK", 2, 10), ("LUK", 2, 11), ("LUK", 2, 14), ("MAT", 2, 10),
      ("JHN", 1, 9), ("JHN", 1, 14), ("1JN", 4, 9))),
)
THEME_BY_SLUG = {theme[0]: theme for theme in THEMES}

# Uma oração guiada por dia da semana (segunda = 0). Textos curtos para ler em voz alta.
PRAYERS = (
    ("Segunda", "Começar a semana",
     "Senhor, abro esta semana diante de ti. Mostra o que precisa de atenção e dá-me calma para fazer uma coisa de cada vez."),
    ("Terça", "Pelas pessoas",
     "Senhor, lembro agora de quem está no meu caminho hoje. Dá-me paciência com quem me cansa e olhos para quem precisa de ajuda."),
    ("Quarta", "No meio do caminho",
     "Senhor, estou no meio da semana e o cansaço aparece. Renova minha força e lembra-me por que comecei."),
    ("Quinta", "Gratidão",
     "Senhor, obrigado pelo que recebi e pelo que não percebi. Ensina-me a notar o que é bom antes que passe."),
    ("Sexta", "Recomeçar",
     "Senhor, entrego o que não saiu como eu queria. Perdoa meus erros e ajuda-me a perdoar quem errou comigo."),
    ("Sábado", "Descanso",
     "Senhor, que eu descanse sem culpa. Guarda meu corpo, minha mente e os meus, e devolve-me a alegria de coisas simples."),
    ("Domingo", "Esperança",
     "Senhor, olho para a semana que vem sem pressa. Dá-me esperança concreta e coragem para o próximo passo."),
)

# (pontos mínimos, nome) em ordem crescente.
LEVELS = (
    (0, "Cordeirinho"), (100, "Ovelha atenta"), (300, "Peregrino"),
    (700, "Pastor"), (1500, "Guardião da Palavra"), (3000, "Sábio"),
)

# slug, título, descrição, emoji, chave de estatística, mínimo
BADGES = (
    ("primeiro-passo", "Primeiro passo", "Concluiu a primeira atividade.", "🌱", "days", 1),
    ("tres-dias", "Três dias seguidos", "Manteve a sequência por 3 dias.", "🔥", "best_streak", 3),
    ("uma-semana", "Uma semana de Palavra", "Manteve a sequência por 7 dias.", "🏕️", "best_streak", 7),
    ("um-mes", "Um mês de constância", "Manteve a sequência por 30 dias.", "🏔️", "best_streak", 30),
    ("leitor-fiel", "Leitor fiel", "Leu o versículo do dia 10 vezes.", "📖", "verses_read", 10),
    ("memoria-5", "Memória em formação", "Guardou 5 versículos para memorizar.", "🧠", "cards", 5),
    ("memoria-20", "Cofre da memória", "Guardou 20 versículos para memorizar.", "🗝️", "cards", 20),
    ("firme", "Firme na memória", "Dominou 3 versículos na memorização.", "🪨", "mastered", 3),
    ("quiz-perfeito", "Quiz perfeito", "Acertou as 5 perguntas do quiz do dia.", "🎯", "perfect_quizzes", 1),
    ("quiz-10", "Dez quizzes", "Completou o quiz do dia 10 vezes.", "🏅", "quizzes", 10),
    ("coracao-aberto", "Coração aberto", "Explorou 5 humores diferentes.", "💛", "moods", 5),
    ("no-plano", "Na trilha", "Marcou 5 dias de trilhas de estudo.", "🗺️", "plan_days", 5),
    ("trilheiro", "Trilha concluída", "Chegou ao fim de uma trilha de estudo.", "⛰️", "trails_done", 1),
)

# Versículo do dia: passagens conhecidas e acolhedoras, para uma pessoa abrir a
# Bíblia pela manhã. A data escolhe a posição, sem guardar nada.
FAMOUS = (
    ("GEN", 1, 1), ("GEN", 1, 27), ("GEN", 28, 15), ("EXO", 14, 14), ("EXO", 20, 12), ("NUM", 6, 24), ("DEU", 6, 5),
    ("DEU", 31, 8), ("JOS", 1, 9), ("RUT", 1, 16), ("1SA", 16, 7), ("2CH", 7, 14), ("JOB", 19, 25), ("PSA", 1, 1),
    ("PSA", 8, 4), ("PSA", 16, 8), ("PSA", 19, 1), ("PSA", 23, 1), ("PSA", 23, 4), ("PSA", 27, 1), ("PSA", 27, 14),
    ("PSA", 30, 5), ("PSA", 32, 8), ("PSA", 34, 8), ("PSA", 37, 4), ("PSA", 37, 5), ("PSA", 42, 1), ("PSA", 46, 10),
    ("PSA", 51, 10), ("PSA", 55, 22), ("PSA", 62, 1), ("PSA", 73, 26), ("PSA", 84, 11), ("PSA", 90, 12), ("PSA", 91, 1),
    ("PSA", 100, 4), ("PSA", 103, 8), ("PSA", 118, 24), ("PSA", 119, 11), ("PSA", 119, 105), ("PSA", 121, 1),
    ("PSA", 121, 2), ("PSA", 127, 1), ("PSA", 133, 1), ("PSA", 139, 14), ("PSA", 145, 18), ("PSA", 150, 6),
    ("PRO", 3, 5), ("PRO", 4, 23), ("PRO", 11, 25), ("PRO", 15, 1), ("PRO", 16, 3), ("PRO", 17, 17), ("PRO", 18, 10),
    ("PRO", 22, 6), ("PRO", 27, 17), ("ECC", 3, 1), ("ECC", 4, 9), ("ISA", 9, 6), ("ISA", 26, 3), ("ISA", 40, 8),
    ("ISA", 40, 31), ("ISA", 41, 10), ("ISA", 43, 2), ("ISA", 53, 5), ("ISA", 55, 8), ("JER", 29, 11), ("JER", 31, 3),
    ("LAM", 3, 22), ("EZK", 36, 26), ("MIC", 6, 8), ("HAB", 3, 19), ("ZEP", 3, 17), ("MAT", 5, 3), ("MAT", 5, 9),
    ("MAT", 5, 14), ("MAT", 6, 33), ("MAT", 7, 7), ("MAT", 11, 28), ("MAT", 18, 20), ("MAT", 22, 37), ("MAT", 28, 19),
    ("MAT", 28, 20), ("MRK", 10, 27), ("MRK", 12, 31), ("LUK", 1, 37), ("LUK", 6, 31), ("LUK", 11, 9), ("LUK", 12, 15),
    ("JHN", 1, 1), ("JHN", 3, 16), ("JHN", 8, 12), ("JHN", 10, 11), ("JHN", 13, 34), ("JHN", 14, 6), ("JHN", 14, 27),
    ("JHN", 15, 5), ("JHN", 15, 13), ("JHN", 16, 33), ("ACT", 1, 8), ("ROM", 5, 8), ("ROM", 8, 1), ("ROM", 8, 28),
    ("ROM", 8, 38), ("ROM", 12, 2), ("ROM", 12, 12), ("ROM", 15, 13), ("1CO", 10, 13), ("1CO", 13, 4), ("1CO", 13, 13),
    ("1CO", 16, 14), ("2CO", 5, 17), ("2CO", 12, 9), ("GAL", 2, 20), ("GAL", 5, 22), ("GAL", 6, 9), ("EPH", 2, 8),
    ("EPH", 3, 20), ("EPH", 4, 32), ("PHP", 1, 6), ("PHP", 4, 6), ("PHP", 4, 7), ("PHP", 4, 8), ("PHP", 4, 13),
    ("COL", 3, 12), ("COL", 3, 23), ("1TH", 5, 16), ("1TH", 5, 18), ("2TI", 1, 7), ("2TI", 3, 16), ("HEB", 4, 16),
    ("HEB", 11, 1), ("HEB", 12, 1), ("HEB", 13, 5), ("JAS", 1, 5), ("JAS", 1, 19), ("JAS", 4, 8), ("1PE", 5, 7),
    ("1JN", 1, 9), ("1JN", 4, 8), ("1JN", 4, 19), ("REV", 3, 20), ("REV", 21, 4),
)
# Livros usados no quiz: textos mais conhecidos, para que a pergunta seja justa.
QUIZ_BOOKS = ("PSA", "PRO", "ISA", "MAT", "MRK", "LUK", "JHN", "ACT", "ROM", "1CO", "2CO", "GAL", "EPH", "PHP",
              "COL", "1TH", "HEB", "JAS", "1PE", "1JN", "GEN", "EXO", "JOS", "1SA", "ECC")
