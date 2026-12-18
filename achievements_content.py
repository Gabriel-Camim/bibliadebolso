"""Catálogo editorial das conquistas, níveis, títulos, mascotes e estágios do foguinho.

Regras do catálogo:
- Os 13 slugs das insígnias antigas (journey_content.BADGES) continuam aqui com o mesmo nome, para ninguém perder nada.
- Cada condição é calculada a partir de dados reais do banco (eventos da jornada, trilhas, cartões, caderno e comunidade).
- Comunidade conta só o que a pessoa oferece (publicar, fazer amigos, dizer Amém, orar), nunca o que recebe.
- Nenhuma conquista depende de compra ou de plano pago (o toque do chaveiro NFC não entra em nada daqui).
"""

# Pontos de conquista por raridade. O nível vem da soma desses pontos.
TIERS = {
    "comum": ("Comum", 10),
    "rara": ("Rara", 25),
    "epica": ("Épica", 60),
    "lendaria": ("Lendária", 150),
}

# slug, nome, ícone (icons.html), forma da medalha, frase da categoria
CATEGORIES = (
    ("constancia", "Constância", "flame", "circle", "Voltar todo dia, mesmo que por pouco."),
    ("palavra", "Palavra", "book", "square", "Ler, guardar e explorar a Bíblia."),
    ("trilhas", "Trilhas e cursos", "route", "shield", "Estudos com começo, meio e fim."),
    ("memoria", "O Caminho e as pedras", "compass", "hex", "A caminhada da Galileia e os versículos de cor."),
    ("quiz", "Jogos", "target", "diamond", "Quiz do dia e jogos de memória."),
    ("coracao", "Oração e coração", "heart", "drop", "Orar, agradecer e cumprir o dia."),
    ("caderno", "Caderno e citações", "feather", "square", "Anotar, marcar e montar páginas."),
    ("comunidade", "Rede", "users", "circle", "O que você oferece aos outros na comunidade."),
    ("compartilhar", "Compartilhamentos", "share", "drop", "Levar a Palavra para dentro e para fora do site."),
    ("grupos", "Comunidades e grupos", "layers", "hex", "Participar, criar e cuidar de grupos."),
    ("eventos", "Eventos", "calendar", "shield", "Ir, organizar e estar junto."),
    ("igrejas", "Igrejas", "home", "circle", "Fazer parte de uma igreja local."),
    ("calendario", "Estações e anos", "star", "diamond", "Datas do ano cristão e caminhadas longas."),
)
CATEGORY_BY_SLUG = {c[0]: c for c in CATEGORIES}

_rows = []


def _ladder(category, stat, *rungs):
    """Uma escada: a mesma estatística com metas crescentes. Cada degrau é uma conquista."""
    for slug, title, text, tier, need in rungs:
        _rows.append((slug, title, text, category, tier, stat, need))


# ── Constância
_ladder("constancia", "days",
        ("primeiro-passo", "Primeiro passo", "Conclua a primeira atividade.", "comum", 1),
        ("caminhante-1", "Caminhante · bronze", "Some 30 dias com alguma atividade.", "comum", 30),
        ("caminhante-2", "Caminhante · prata", "Some 100 dias com alguma atividade.", "rara", 100),
        ("caminhante-3", "Caminhante · ouro", "Some 250 dias com alguma atividade.", "epica", 250),
        ("caminhante-4", "Caminhante · 500 dias", "Some 500 dias com alguma atividade.", "epica", 500),
        ("caminhante-5", "Mil dias de caminho", "Some 1.000 dias com alguma atividade.", "lendaria", 1000),
        ("caminhante-6", "Dois mil dias", "Some 2.000 dias com alguma atividade.", "lendaria", 2000))
_ladder("constancia", "best_streak",
        ("tres-dias", "Três dias seguidos", "Mantenha a sequência por 3 dias.", "comum", 3),
        ("uma-semana", "Uma semana de Palavra", "Mantenha a sequência por 7 dias.", "rara", 7),
        ("duas-semanas", "Duas semanas acesas", "Mantenha a sequência por 14 dias.", "rara", 14),
        ("um-mes", "Um mês de constância", "Mantenha a sequência por 30 dias.", "epica", 30),
        ("cinquenta-dias", "Cinquenta dias", "Mantenha a sequência por 50 dias.", "epica", 50),
        ("cem-dias", "Sarça que não se apaga", "Mantenha a sequência por 100 dias.", "lendaria", 100),
        ("duzentos-dias", "Duzentos dias acesos", "Mantenha a sequência por 200 dias.", "lendaria", 200),
        ("um-ano", "Um ano de caminhada", "Mantenha a sequência por 365 dias.", "lendaria", 365),
        ("dois-anos", "Dois anos sem apagar", "Mantenha a sequência por 730 dias.", "lendaria", 730))
_ladder("constancia", "full_weeks",
        ("semana-cheia", "Semana cheia", "Tenha atividade nos 7 dias de uma mesma semana.", "comum", 1),
        ("semana-cheia-10", "Dez semanas cheias", "Complete 10 semanas com atividade em todos os dias.", "rara", 10),
        ("semana-cheia-52", "Um ano de semanas cheias", "Complete 52 semanas com atividade em todos os dias.", "lendaria", 52))
_ladder("constancia", "sundays",
        ("domingo-10", "Dia do Senhor", "Tenha atividade em 10 domingos.", "comum", 10),
        ("domingo-52", "Domingos de um ano", "Tenha atividade em 52 domingos.", "epica", 52),
        ("domingo-260", "Cinco anos de domingos", "Tenha atividade em 260 domingos.", "lendaria", 260))
_ladder("constancia", "comebacks",
        ("recomeco", "Recomeço", "Volte depois de uma pausa de 7 dias ou mais.", "comum", 1),
        ("recomeco-5", "Sempre volto", "Volte depois de uma pausa longa 5 vezes.", "rara", 5))

# ── Palavra
_ladder("palavra", "verses_read",
        ("leitor-fiel", "Leitor fiel", "Leia o versículo do dia 10 vezes.", "comum", 10),
        ("leitor-fiel-50", "Leitor fiel · prata", "Leia o versículo do dia 50 vezes.", "rara", 50),
        ("leitor-fiel-200", "Leitor fiel · ouro", "Leia o versículo do dia 200 vezes.", "epica", 200),
        ("leitor-fiel-365", "Um ano de versículos", "Leia o versículo do dia 365 vezes.", "epica", 365),
        ("leitor-fiel-1000", "Mil manhãs com a Palavra", "Leia o versículo do dia 1.000 vezes.", "lendaria", 1000))
_ladder("palavra", "moments",
        ("momento-1", "Um momento com Deus", "Conclua o momento do dia pela primeira vez.", "comum", 1),
        ("momento-30", "Trinta momentos", "Conclua o momento do dia 30 vezes.", "rara", 30),
        ("momento-200", "Hábito de quietude", "Conclua o momento do dia 200 vezes.", "epica", 200))
_ladder("palavra", "plans_done",
        ("plano-1", "Plano concluído", "Chegue ao fim de um plano de O que estou passando (pronto ou sob medida).", "rara", 1),
        ("plano-5", "Cinco planos até o fim", "Conclua 5 planos de O que estou passando.", "epica", 5),
        ("plano-20", "Companhia em cada fase", "Conclua 20 planos de O que estou passando.", "lendaria", 20))
_ladder("palavra", "favorites",
        ("favorito-1", "Versículo guardado", "Guarde o primeiro versículo na Biblioteca.", "comum", 1),
        ("favorito-25", "Estante de versículos", "Guarde 25 versículos na Biblioteca.", "rara", 25),
        ("favorito-100", "Tesouro guardado", "Guarde 100 versículos na Biblioteca.", "epica", 100),
        ("favorito-365", "Um versículo para cada dia", "Guarde 365 versículos na Biblioteca.", "lendaria", 365))
_ladder("palavra", "draws",
        ("sorteio-1", "Abrir ao acaso", "Sorteie um versículo pela primeira vez.", "comum", 1),
        ("sorteio-50", "Cinquenta surpresas", "Sorteie 50 versículos.", "rara", 50),
        ("sorteio-300", "Mão no baú", "Sorteie 300 versículos.", "epica", 300))
_ladder("palavra", "explored",
        ("explorador-25", "Explorador", "Abra 25 versículos diferentes na Bíblia.", "comum", 25),
        ("explorador-250", "Explorador · prata", "Abra 250 versículos diferentes na Bíblia.", "rara", 250),
        ("explorador-1000", "Explorador · ouro", "Abra 1.000 versículos diferentes na Bíblia.", "epica", 1000),
        ("explorador-5000", "Andarilho das Escrituras", "Abra 5.000 versículos diferentes na Bíblia.", "lendaria", 5000))

# ── Trilhas e cursos
_ladder("trilhas", "plan_days",
        ("no-plano", "Na trilha", "Conclua 5 dias de trilhas de estudo.", "comum", 5),
        ("trilha-dias-30", "Trinta dias de estudo", "Conclua 30 dias de trilhas.", "rara", 30),
        ("trilha-dias-100", "Cem dias de estudo", "Conclua 100 dias de trilhas.", "epica", 100),
        ("trilha-dias-300", "Estudante de longa estrada", "Conclua 300 dias de trilhas.", "lendaria", 300),
        ("trilha-dias-600", "Todos os dias de todas", "Conclua 600 dias de trilhas.", "lendaria", 600))
_ladder("trilhas", "plan_run",
        ("passo-a-passo", "Passo a passo", "Conclua um dia de trilha em 7 dias seguidos.", "rara", 7),
        ("passo-a-passo-21", "Vinte e um dias de trilha", "Conclua um dia de trilha em 21 dias seguidos.", "epica", 21),
        ("passo-a-passo-60", "Dois meses de trilha", "Conclua um dia de trilha em 60 dias seguidos.", "lendaria", 60))
_ladder("trilhas", "trails_done",
        ("trilheiro", "Trilha concluída", "Chegue ao fim de uma trilha de estudo.", "rara", 1),
        ("tres-trilhas", "Três caminhos", "Conclua 3 trilhas.", "rara", 3),
        ("trilhas-5", "Cinco trilhas", "Conclua 5 trilhas.", "rara", 5),
        ("trilhas-10", "Dez trilhas", "Conclua 10 trilhas.", "epica", 10),
        ("trilhas-20", "Vinte trilhas", "Conclua 20 trilhas.", "epica", 20),
        ("trilhas-30", "Metade do mapa", "Conclua 30 trilhas.", "lendaria", 30))
_ladder("trilhas", "trail_themes",
        ("sete-temas", "Todos os temas", "Conclua uma trilha de cada um dos 7 temas.", "epica", 7))
_ladder("trilhas", "trail_families",
        ("familias-3", "Três jeitos de estudar", "Conclua trilhas de 3 tipos (livros, temas, histórias, parábolas, imagens, necessidades).", "rara", 3),
        ("familias-6", "Todos os jeitos de estudar", "Conclua ao menos uma trilha de cada um dos 6 tipos.", "epica", 6))
for _fam, _name, _tier in (("livros", "Livro por livro", "lendaria"), ("temas", "De Gênesis a Apocalipse", "epica"),
                           ("historias", "Galeria de personagens", "epica"), ("parabolas", "Ouvido de parábola", "rara"),
                           ("imagens", "Olhar de metáfora", "epica"), ("necessidades", "Para cada momento", "epica")):
    _ladder("trilhas", f"fam_all_{_fam}",
            (f"familia-{_fam}", _name, f"Conclua todas as trilhas do tipo {_fam}.", _tier, 1))
_ladder("trilhas", "trails_all",
        ("mapa-completo", "Mapa completo", "Conclua todas as trilhas.", "lendaria", 1))
_ladder("trilhas", "course_lessons",
        ("primeira-aula", "Primeira aula", "Conclua uma aula de um curso de uma página.", "comum", 1),
        ("aulas-25", "Vinte e cinco aulas", "Conclua 25 aulas de cursos.", "rara", 25),
        ("aulas-100", "Cem aulas", "Conclua 100 aulas de cursos.", "epica", 100),
        ("aulas-300", "Sala de aula cheia", "Conclua 300 aulas de cursos.", "lendaria", 300))
_ladder("trilhas", "courses_done",
        ("curso-concluido", "Curso concluído", "Chegue ao fim de um curso de uma página.", "rara", 1),
        ("tres-cursos", "Aluno dedicado", "Conclua 3 cursos.", "epica", 3),
        ("dez-cursos", "Discípulo de longa estrada", "Conclua 10 cursos.", "lendaria", 10),
        ("vinte-cinco-cursos", "Biblioteca viva", "Conclua 25 cursos.", "lendaria", 25))

# ── O Caminho e as pedras (memorização)
_ladder("memoria", "walks",
        ("caminhada-1", "Pé na estrada", "Faça a primeira caminhada do Caminho.", "comum", 1),
        ("caminhada-7", "Uma semana de estrada", "Faça 7 caminhadas.", "comum", 7))
# O Caminho da Galileia tem 13 paradas; depois de Jerusalém a prática continua nas pedras (revisar, polir, jogar).
# Por isso as metas longas contam dias de prática com as pedras, não caminhadas.
_ladder("memoria", "stone_days",
        ("caminhada-30", "Sandálias gastas", "Pratique com as pedras (caminhada, revisão ou jogo) em 30 dias.", "rara", 30),
        ("caminhada-100", "Cem dias com as pedras", "Pratique com as pedras em 100 dias.", "epica", 100),
        ("caminhada-365", "Um ano de estrada", "Pratique com as pedras em 365 dias.", "lendaria", 365),
        ("caminhada-1000", "Peregrino de mil dias", "Pratique com as pedras em 1.000 dias.", "lendaria", 1000))
_ladder("memoria", "stops",
        ("parada-cana", "Chegou a Caná", "Alcance a terceira parada do Caminho da Galileia.", "comum", 3),
        ("parada-monte", "No monte das bem-aventuranças", "Alcance a sexta parada do Caminho.", "rara", 6),
        ("parada-cesareia", "Em Cesareia de Filipe", "Alcance a nona parada do Caminho.", "rara", 9),
        ("parada-jerusalem", "Chegada a Jerusalém", "Complete as 13 paradas do Caminho da Galileia.", "epica", 13))
_ladder("memoria", "cards",
        ("memoria-5", "Memória em formação", "Guarde 5 versículos para memorizar.", "comum", 5),
        ("memoria-20", "Cofre da memória", "Guarde 20 versículos para memorizar.", "rara", 20),
        ("pedras-50", "Monte de pedras", "Junte 50 pedras (versículos para memorizar).", "epica", 50),
        ("pedras-120", "Muro de pedras vivas", "Junte 120 pedras.", "epica", 120),
        ("pedras-300", "Templo de pedras vivas", "Junte 300 pedras.", "lendaria", 300))
_ladder("memoria", "mastered",
        ("firme", "Firme na memória", "Domine 3 versículos na memorização.", "rara", 3),
        ("firme-10", "Raízes firmes", "Domine 10 versículos na memorização.", "epica", 10),
        ("firme-25", "Pedras polidas", "Domine 25 versículos.", "epica", 25),
        ("firme-60", "Palavra escondida no coração", "Domine 60 versículos.", "lendaria", 60),
        ("firme-150", "Biblioteca de cor", "Domine 150 versículos.", "lendaria", 150))
_ladder("memoria", "memo_reviews",
        ("revisor-10", "Tirar a poeira", "Revise pedras em 10 dias diferentes.", "comum", 10),
        ("revisor", "Revisor dedicado", "Revise versículos em 50 dias diferentes.", "rara", 50),
        ("revisor-150", "Revisor incansável", "Revise pedras em 150 dias diferentes.", "epica", 150),
        ("revisor-365", "Um ano de revisões", "Revise pedras em 365 dias diferentes.", "lendaria", 365))

# ── Jogos
_ladder("quiz", "quizzes",
        ("quiz-1", "Primeiro quiz", "Complete o quiz do dia pela primeira vez.", "comum", 1),
        ("quiz-10", "Dez quizzes", "Complete o quiz do dia 10 vezes.", "comum", 10),
        ("quiz-50", "Cinquenta quizzes", "Complete o quiz do dia 50 vezes.", "epica", 50),
        ("quiz-150", "Cento e cinquenta quizzes", "Complete o quiz do dia 150 vezes.", "epica", 150),
        ("quiz-365", "Um ano de perguntas", "Complete o quiz do dia 365 vezes.", "lendaria", 365))
_ladder("quiz", "perfect_quizzes",
        ("quiz-perfeito", "Quiz perfeito", "Acerte as 5 perguntas do quiz do dia.", "comum", 1),
        ("quiz-perfeito-10", "Dez vezes cinco", "Acerte tudo no quiz do dia 10 vezes.", "rara", 10),
        ("quiz-perfeito-50", "Mestre do quiz", "Acerte tudo no quiz do dia 50 vezes.", "epica", 50),
        ("quiz-perfeito-150", "Escriba sábio", "Acerte tudo no quiz do dia 150 vezes.", "lendaria", 150))
_ladder("quiz", "games",
        ("jogo-1", "Hora de jogar", "Vença um jogo de memória pela primeira vez.", "comum", 1),
        ("jogo-25", "Vinte e cinco vitórias", "Vença 25 jogos de memória.", "rara", 25),
        ("jogo-100", "Cem vitórias", "Vença 100 jogos de memória.", "epica", 100),
        ("jogo-500", "Campeão das pedras", "Vença 500 jogos de memória.", "lendaria", 500))
_ladder("quiz", "game_modes",
        ("jogos-todos", "Todos os jogos", "Vença cada um dos 3 jogos de memória.", "rara", 3))

# ── Oração e coração
_ladder("coracao", "moods",
        ("coracao-aberto", "Coração aberto", "Explore 5 humores diferentes.", "comum", 5),
        ("todos-os-humores", "Todas as estações", "Explore os 12 humores.", "rara", 12))
_ladder("coracao", "quests",
        ("dia-completo", "Dia completo", "Cumpra as três missões de um dia.", "comum", 1),
        ("dia-completo-30", "Trinta dias completos", "Cumpra as três missões em 30 dias.", "epica", 30),
        ("dia-completo-100", "Cem dias completos", "Cumpra as três missões em 100 dias.", "epica", 100),
        ("dia-completo-365", "Um ano de dias completos", "Cumpra as três missões em 365 dias.", "lendaria", 365))
_ladder("coracao", "group_prayers",
        ("intercessor", "Intercessor", "Ore com um grupo de oração 10 vezes.", "comum", 10),
        ("intercessor-100", "Intercessor fiel", "Ore com um grupo de oração 100 vezes.", "epica", 100),
        ("intercessor-500", "Muro de oração", "Ore com um grupo de oração 500 vezes.", "lendaria", 500))
_ladder("coracao", "prayer_entries",
        ("diario-1", "Diário de oração", "Escreva o primeiro registro no diário de oração.", "comum", 1),
        ("diario-30", "Trinta conversas com Deus", "Escreva 30 registros no diário de oração.", "rara", 30),
        ("diario-150", "Diário cheio", "Escreva 150 registros no diário de oração.", "epica", 150),
        ("diario-500", "Uma vida de oração", "Escreva 500 registros no diário de oração.", "lendaria", 500))
_ladder("coracao", "gratitude",
        ("gratidao-1", "Obrigado", "Registre uma gratidão no diário de oração.", "comum", 1),
        ("gratidao-30", "Coração grato", "Registre 30 gratidões.", "rara", 30),
        ("gratidao-100", "Em tudo dai graças", "Registre 100 gratidões.", "epica", 100))
_ladder("coracao", "answered",
        ("respondida-1", "Oração respondida", "Marque um pedido do diário como respondido.", "comum", 1),
        ("respondida-10", "Memorial de respostas", "Marque 10 pedidos como respondidos.", "rara", 10),
        ("respondida-50", "Ebenézer", "Marque 50 pedidos como respondidos.", "epica", 50))
_ladder("coracao", "prayer_minutes",
        ("minutos-30", "Meia hora em oração", "Some 30 minutos no tempo de oração.", "comum", 30),
        ("minutos-300", "Cinco horas de joelhos", "Some 300 minutos no tempo de oração.", "rara", 300),
        ("minutos-1200", "Vinte horas de oração", "Some 1.200 minutos no tempo de oração.", "epica", 1200),
        ("minutos-6000", "Cem horas de oração", "Some 6.000 minutos no tempo de oração.", "lendaria", 6000))

# ── Caderno e citações
_ladder("caderno", "notes",
        ("caderno-aberto", "Caderno aberto", "Escreva a primeira anotação no caderno de uma trilha.", "comum", 1),
        ("caderno-cheio", "Caderno cheio", "Escreva 20 anotações no caderno das trilhas.", "rara", 20),
        ("caderno-100", "Cem respostas", "Escreva 100 anotações no caderno das trilhas.", "epica", 100),
        ("caderno-300", "Memórias de estudo", "Escreva 300 anotações no caderno das trilhas.", "lendaria", 300))
_ladder("caderno", "verse_notes",
        ("marca-texto-1", "Marca-texto", "Faça a primeira marcação ou nota num versículo da Bíblia.", "comum", 1),
        ("marca-texto-50", "Bíblia rabiscada", "Faça 50 marcações ou notas na Bíblia.", "rara", 50),
        ("marca-texto-250", "Margens cheias", "Faça 250 marcações ou notas na Bíblia.", "epica", 250),
        ("marca-texto-1000", "Bíblia de estudo própria", "Faça 1.000 marcações ou notas na Bíblia.", "lendaria", 1000))
_ladder("caderno", "noted_books",
        ("livros-anotados-5", "Cinco livros marcados", "Faça notas em 5 livros diferentes da Bíblia.", "rara", 5),
        ("livros-anotados-27", "Novo Testamento inteiro", "Faça notas em 27 livros diferentes.", "epica", 27),
        ("livros-anotados-66", "Os 66 livros", "Faça notas em 66 livros diferentes.", "lendaria", 66))
_ladder("caderno", "nb_pages",
        ("pagina-1", "Primeira página", "Crie uma página no seu caderno.", "comum", 1),
        ("pagina-10", "Dez páginas", "Crie 10 páginas no caderno.", "rara", 10),
        ("pagina-50", "Caderno encadernado", "Crie 50 páginas no caderno.", "epica", 50))
_ladder("caderno", "nb_blocks",
        ("citacao-10", "Colecionador de citações", "Junte 10 trechos e citações nas páginas do caderno.", "comum", 10),
        ("citacao-100", "Mural de citações", "Junte 100 trechos e citações no caderno.", "rara", 100),
        ("citacao-500", "Florilégio", "Junte 500 trechos e citações no caderno.", "epica", 500))
_ladder("caderno", "nb_shared",
        ("pagina-aberta", "Página aberta", "Compartilhe uma página do caderno por link.", "comum", 1),
        ("pagina-aberta-10", "Caderno de portas abertas", "Compartilhe 10 páginas do caderno.", "rara", 10))

# ── Rede (só o que a pessoa oferece)
_ladder("comunidade", "posts",
        ("primeira-partilha", "Primeira partilha", "Publique algo na comunidade.", "comum", 1),
        ("partilha-25", "Voz na roda", "Publique 25 vezes na comunidade.", "rara", 25),
        ("partilha-100", "Cem partilhas", "Publique 100 vezes na comunidade.", "epica", 100),
        ("partilha-500", "Cronista da comunidade", "Publique 500 vezes na comunidade.", "lendaria", 500))
_ladder("comunidade", "photos",
        ("foto-1", "Primeira foto", "Publique uma foto na comunidade.", "comum", 1),
        ("foto-50", "Álbum de família", "Publique 50 fotos na comunidade.", "rara", 50),
        ("foto-250", "Memória em imagens", "Publique 250 fotos na comunidade.", "epica", 250))
_ladder("comunidade", "comments",
        ("comentario-1", "Primeira palavra", "Comente na publicação de outra pessoa.", "comum", 1),
        ("comentario-50", "Bom de conversa", "Comente 50 vezes em publicações de outras pessoas.", "rara", 50),
        ("comentario-250", "Palavra oportuna", "Comente 250 vezes em publicações de outras pessoas.", "epica", 250),
        ("comentario-1000", "Conselheiro da roda", "Comente 1.000 vezes em publicações de outras pessoas.", "lendaria", 1000))
_ladder("comunidade", "amens_given",
        ("amem-1", "Amém", "Diga Amém na publicação de outra pessoa.", "comum", 1),
        ("encorajador", "Encorajador", "Diga Amém em 50 publicações de outras pessoas.", "rara", 50),
        ("encorajador-300", "Barnabé", "Diga Amém em 300 publicações de outras pessoas.", "epica", 300),
        ("encorajador-1500", "Filho da consolação", "Diga Amém em 1.500 publicações de outras pessoas.", "lendaria", 1500))
_ladder("comunidade", "prayers_given",
        ("orei-1", "Orei por você", "Toque em Orei num pedido de oração de outra pessoa.", "comum", 1),
        ("roda-de-oracao", "Roda de oração", "Toque em Orei em 20 pedidos de oração de outras pessoas.", "rara", 20),
        ("roda-de-oracao-200", "Sentinela", "Toque em Orei em 200 pedidos de outras pessoas.", "epica", 200),
        ("roda-de-oracao-1000", "Intercessor de muitos", "Toque em Orei em 1.000 pedidos de outras pessoas.", "lendaria", 1000))
_ladder("comunidade", "friends",
        ("primeiro-amigo", "Primeiro amigo", "Faça a primeira amizade na comunidade.", "comum", 1),
        ("amigos-10", "Roda de amigos", "Tenha 10 amizades na comunidade.", "rara", 10),
        ("amigos-30", "Casa cheia", "Tenha 30 amizades na comunidade.", "epica", 30),
        ("amigos-100", "Amigo de muitos", "Tenha 100 amizades na comunidade.", "lendaria", 100))
_ladder("comunidade", "following",
        ("seguindo-1", "Seguindo de perto", "Siga uma pessoa ou página.", "comum", 1),
        ("seguindo-25", "Aprendendo com muitos", "Siga 25 pessoas ou páginas.", "rara", 25))

# ── Compartilhamentos
_ladder("compartilhar", "feed_shares",
        ("feed-1", "No meu feed", "Publique no seu feed algo do site (versículo, trilha, quiz, estudo).", "comum", 1),
        ("feed-20", "Mural da Palavra", "Publique 20 coisas do site no seu feed.", "rara", 20),
        ("feed-100", "Arauto", "Publique 100 coisas do site no seu feed.", "epica", 100))
_ladder("compartilhar", "dm_cards",
        ("mensagem-1", "Lembrei de você", "Mande algo do site a um amigo por mensagem.", "comum", 1),
        ("mensagem-25", "Carteiro de versículos", "Mande 25 coisas do site por mensagem.", "rara", 25),
        ("mensagem-150", "Cartas vivas", "Mande 150 coisas do site por mensagem.", "epica", 150))
_ladder("compartilhar", "dm_people",
        ("conversa-1", "Primeira conversa", "Mande mensagem a um amigo.", "comum", 1),
        ("conversa-10", "Muitas conversas", "Converse por mensagem com 10 pessoas.", "rara", 10),
        ("conversa-40", "Ponte entre pessoas", "Converse por mensagem com 40 pessoas.", "epica", 40))
_ladder("compartilhar", "outside_shares",
        ("fora-1", "Para fora do site", "Compartilhe algo pelo WhatsApp, por link ou por outro app.", "comum", 1),
        ("fora-25", "Semeador", "Compartilhe 25 vezes para fora do site.", "rara", 25),
        ("fora-100", "Semente em muitos campos", "Compartilhe 100 vezes para fora do site.", "epica", 100),
        ("fora-500", "Até os confins", "Compartilhe 500 vezes para fora do site.", "lendaria", 500))
_ladder("compartilhar", "share_channels",
        ("canais-3", "Por vários caminhos", "Compartilhe por 3 caminhos diferentes (feed, mensagem, WhatsApp, link, outros apps).", "rara", 3),
        ("canais-5", "Por todos os caminhos", "Compartilhe pelos 5 caminhos.", "epica", 5))
_ladder("compartilhar", "share_days",
        ("partilha-semana", "Toda semana", "Compartilhe algo em 7 dias diferentes.", "comum", 7),
        ("partilha-60", "Testemunha constante", "Compartilhe algo em 60 dias diferentes.", "epica", 60),
        ("partilha-365", "Um ano compartilhando", "Compartilhe algo em 365 dias diferentes.", "lendaria", 365))
_ladder("compartilhar", "marcos",
        ("marco-1", "Contei para os amigos", "Compartilhe um marco seu na comunidade.", "comum", 1),
        ("marco-10", "Dez marcos", "Compartilhe 10 marcos na comunidade.", "rara", 10))

# ── Comunidades e grupos
_ladder("grupos", "groups_joined",
        ("grupo-1", "Entrei na roda", "Entre numa comunidade.", "comum", 1),
        ("grupo-5", "Várias rodas", "Participe de 5 comunidades.", "rara", 5),
        ("grupo-15", "Em toda parte", "Participe de 15 comunidades.", "epica", 15))
_ladder("grupos", "groups_led",
        ("grupo-criado", "Abri a porta", "Crie uma comunidade ou página.", "rara", 1),
        ("grupo-criado-3", "Pastor de rebanhos", "Cuide de 3 comunidades ou páginas.", "epica", 3))
_ladder("grupos", "group_posts",
        ("grupo-post-1", "Falei no grupo", "Publique dentro de uma comunidade.", "comum", 1),
        ("grupo-post-50", "Coração do grupo", "Publique 50 vezes em comunidades.", "rara", 50),
        ("grupo-post-300", "Coluna da comunidade", "Publique 300 vezes em comunidades.", "epica", 300))
_ladder("grupos", "prayer_groups",
        ("grupo-oracao-1", "Grupo de oração", "Entre ou crie um grupo de oração.", "comum", 1),
        ("grupo-oracao-3", "Três rodas de oração", "Participe de 3 grupos de oração.", "rara", 3))
_ladder("grupos", "prayer_requests",
        ("pedido-1", "Pedi oração", "Faça um pedido num grupo de oração.", "comum", 1),
        ("pedido-20", "Carga dividida", "Faça 20 pedidos em grupos de oração.", "rara", 20))
_ladder("grupos", "prayer_groups_owned",
        ("grupo-oracao-criado", "Chamei para orar", "Crie um grupo de oração.", "rara", 1))

# ── Eventos
_ladder("eventos", "rsvps",
        ("evento-vou-1", "Eu vou", "Confirme presença num evento.", "comum", 1),
        ("evento-vou-10", "Agenda cheia", "Confirme presença em 10 eventos.", "rara", 10),
        ("evento-vou-50", "Presente em tudo", "Confirme presença em 50 eventos.", "epica", 50),
        ("evento-vou-200", "Peregrino das festas", "Confirme presença em 200 eventos.", "lendaria", 200))
_ladder("eventos", "events_attended",
        ("evento-fui-1", "Estive lá", "Participe de um evento que já aconteceu (com presença confirmada).", "comum", 1),
        ("evento-fui-12", "Um evento por mês", "Participe de 12 eventos.", "rara", 12),
        ("evento-fui-50", "Rosto conhecido", "Participe de 50 eventos.", "epica", 50))
_ladder("eventos", "events_online",
        ("evento-online-1", "Junto de longe", "Confirme presença num evento online.", "comum", 1),
        ("evento-online-20", "Sala virtual", "Confirme presença em 20 eventos online.", "rara", 20))
_ladder("eventos", "events_created",
        ("evento-criado-1", "Organizador", "Crie um evento.", "rara", 1),
        ("evento-criado-10", "Anfitrião", "Crie 10 eventos.", "epica", 10),
        ("evento-criado-50", "Mesa posta para muitos", "Crie 50 eventos.", "lendaria", 50))
_ladder("eventos", "event_guests",
        ("convidados-10", "Casa aberta", "Some 10 presenças confirmadas nos eventos que você criou.", "rara", 10),
        ("convidados-100", "Banquete", "Some 100 presenças confirmadas nos seus eventos.", "epica", 100),
        ("convidados-1000", "Multidão no monte", "Some 1.000 presenças confirmadas nos seus eventos.", "lendaria", 1000))

# ── Igrejas
_ladder("igrejas", "church_member",
        ("igreja-membro", "Tenho uma igreja", "Seja membro de uma igreja no site.", "comum", 1))
_ladder("igrejas", "church_days",
        ("igreja-30", "Primeiro mês na igreja", "Seja membro de uma igreja há 30 dias.", "comum", 30),
        ("igreja-365", "Um ano de igreja", "Seja membro de uma igreja há um ano.", "rara", 365),
        ("igreja-1095", "Raízes na igreja", "Seja membro de uma igreja há três anos.", "epica", 1095),
        ("igreja-3650", "Coluna da casa", "Seja membro de uma igreja há dez anos.", "lendaria", 3650))
_ladder("igrejas", "church_role",
        ("igreja-servindo", "Servindo", "Seja líder ou pastor numa igreja do site.", "rara", 1))
_ladder("igrejas", "church_created",
        ("igreja-cadastrada", "Pus a igreja no mapa", "Cadastre uma igreja.", "rara", 1))
_ladder("igrejas", "church_verified",
        ("igreja-verificada", "Igreja verificada", "Tenha uma igreja que você cadastrou verificada pela equipe.", "epica", 1))
_ladder("igrejas", "church_people",
        ("igreja-acolhe-10", "Porta de entrada", "Aprove 10 membros na igreja que você cuida.", "rara", 10),
        ("igreja-acolhe-100", "Casa de muitos", "Aprove 100 membros na igreja que você cuida.", "epica", 100))

# ── Estações e anos
_ladder("calendario", "christmas",
        ("natal-1", "Natal com a Palavra", "Tenha atividade no dia de Natal.", "rara", 1),
        ("natal-3", "Três Natais", "Tenha atividade em 3 Natais.", "epica", 3),
        ("natal-10", "Dez Natais", "Tenha atividade em 10 Natais.", "lendaria", 10))
_ladder("calendario", "easter",
        ("pascoa-1", "Ele vive", "Tenha atividade no domingo de Páscoa.", "rara", 1),
        ("pascoa-3", "Três Páscoas", "Tenha atividade em 3 domingos de Páscoa.", "epica", 3),
        ("pascoa-10", "Dez Páscoas", "Tenha atividade em 10 domingos de Páscoa.", "lendaria", 10))
_ladder("calendario", "holy_week",
        ("semana-santa", "Semana Santa inteira", "Tenha atividade em todos os dias, do Domingo de Ramos à Páscoa.", "epica", 1))
_ladder("calendario", "pentecost",
        ("pentecostes", "Pentecostes", "Tenha atividade no domingo de Pentecostes.", "rara", 1))
_ladder("calendario", "new_year",
        ("ano-novo", "Primeiro dia do ano", "Tenha atividade em 1º de janeiro.", "rara", 1),
        ("ano-novo-5", "Cinco anos novos", "Tenha atividade em 5 dias 1º de janeiro.", "lendaria", 5))
_ladder("calendario", "advent",
        ("advento", "Advento", "Tenha atividade nos 4 domingos do Advento de um mesmo ano.", "epica", 1))
_ladder("calendario", "full_months",
        ("doze-meses", "Doze meses", "Tenha atividade em todos os meses de um ano.", "epica", 1),
        ("doze-meses-3", "Três anos inteiros", "Tenha atividade em todos os meses de 3 anos diferentes.", "lendaria", 3))
_ladder("calendario", "active_years",
        ("anos-2", "Segundo ano", "Tenha atividade em 2 anos diferentes.", "rara", 2),
        ("anos-3", "Terceiro ano", "Tenha atividade em 3 anos diferentes.", "epica", 3),
        ("anos-5", "Cinco anos de Bíblia de Bolso", "Tenha atividade em 5 anos diferentes.", "lendaria", 5),
        ("anos-10", "Uma década", "Tenha atividade em 10 anos diferentes.", "lendaria", 10))
_ladder("calendario", "span_days",
        ("aniversario-1", "Um ano desde o primeiro passo", "Volte um ano depois do seu primeiro dia.", "rara", 365),
        ("aniversario-2", "Dois anos desde o primeiro passo", "Volte dois anos depois do seu primeiro dia.", "epica", 730),
        ("aniversario-5", "Cinco anos desde o primeiro passo", "Volte cinco anos depois do seu primeiro dia.", "lendaria", 1826))

ACHIEVEMENTS = tuple(_rows)
del _rows

ACHIEVEMENT_BY_SLUG = {a[0]: a for a in ACHIEVEMENTS}

# Mascotes: slug, nome, referência bíblica, frase curta
MASCOTS = {
    "cordeiro": ("Cordeiro", "Jo 10:27", "Reconhece a voz do pastor."),
    "pardal": ("Pardal", "Mt 10:29–31", "Nenhum cai sem que o Pai saiba."),
    "jumentinho": ("Jumentinho", "Zc 9:9", "Leva o Rei com humildade."),
    "formiga": ("Formiga", "Pv 6:6–8", "Trabalha um pouco a cada dia."),
    "pomba": ("Pomba", "Gn 8:11", "Volta com o ramo de oliveira."),
    "corca": ("Corça", "Sl 42:1", "Tem sede das águas."),
    "camelo": ("Camelo", "Gn 24", "Atravessa o deserto com constância."),
    "boi": ("Boi", "Pv 14:4", "Força para a colheita."),
    "aguia": ("Águia", "Is 40:31", "Renova as forças e voa alto."),
    "leao": ("Leão", "Pv 28:1", "Firme como um leão."),
    "peixe": ("Peixe", "Jo 6:9", "Pouco nas mãos de um menino, e sobrou para a multidão."),
    "corvo": ("Corvo", "1Rs 17:6", "Leva pão ao profeta no deserto."),
    "galo": ("Galo", "Lc 22:61–62", "Lembra que sempre dá para recomeçar."),
    "andorinha": ("Andorinha", "Sl 84:3", "Faz ninho perto do altar."),
    "cegonha": ("Cegonha", "Jr 8:7", "Conhece os seus tempos."),
    "abelha": ("Abelha", "Jz 14:8", "Faz mel onde ninguém espera."),
    "damao": ("Damão", "Pv 30:26", "Pequeno, faz a casa na rocha."),
    "cavalo": ("Cavalo", "Jó 39:19–22", "Não recua diante do desafio."),
    "coruja": ("Coruja", "Sl 102:6–7", "Vigia de noite e espera a manhã."),
    "baleia": ("Baleia", "Gn 1:21", "Criada para o mar profundo."),
}

# Níveis por pontos de conquista: pontos mínimos, título, mascote liberado.
# Os títulos descrevem um hábito, não santidade. Ninguém é "mais fiel" que outro por causa de um nível.
LEVELS = (
    (0, "Ouvinte", "cordeiro"),
    (30, "Aprendiz", "pardal"),
    (80, "Peregrino", "jumentinho"),
    (160, "Semeador", "formiga"),
    (280, "Caminhante constante", "pomba"),
    (450, "Guardião da Palavra", "corca"),
    (650, "Mordomo fiel", "camelo"),
    (850, "Lâmpada acesa", "boi"),
    (1050, "Árvore junto às águas", "aguia"),
    (1250, "Raiz profunda", "leao"),
    # Depois do nível 10 a estrada é longa de propósito: o catálogo tem conquistas para muitos anos.
    (1600, "Mão aberta", "peixe"),
    (2000, "Pão no deserto", "corvo"),
    (2450, "Sempre de volta", "galo"),
    (2950, "Ninho perto do altar", "andorinha"),
    (3500, "Conhecedor dos tempos", "cegonha"),
    (4150, "Favo de mel", "abelha"),
    (4900, "Casa na rocha", "damao"),
    (5800, "Sem recuar", "cavalo"),
    (6900, "Vigia da noite", "coruja"),
    (8200, "Mar profundo", "baleia"),
)

# Estágios da chama: dias mínimos, slug, nome
FLAME_STAGES = (
    (0, "apagada", "Apagada"),
    (1, "faisca", "Faísca"),
    (3, "chama", "Chama"),
    (7, "labareda", "Labareda"),
    (14, "fogueira", "Fogueira"),
    (30, "lampada", "Lâmpada"),
    (100, "sarca", "Sarça"),
)

# Sequências que merecem um aviso discreto quando são alcançadas.
STREAK_MILESTONES = (3, 7, 14, 30, 50, 100, 365)

# Dias de descanso: um a cada 7 dias ativos na sequência atual, guardando no máximo 2.
REST_EVERY, REST_MAX = 7, 2

# Raridades que podem virar marco na comunidade (comum nunca vira publicação).
SHAREABLE_TIERS = {"rara", "epica", "lendaria"}
MAX_PINNED = 3
