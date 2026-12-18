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

# slug, nome, ícone (icons.html), forma da medalha
CATEGORIES = (
    ("constancia", "Constância", "flame", "circle"),
    ("palavra", "Palavra", "book", "square"),
    ("trilhas", "Trilhas", "route", "shield"),
    ("memoria", "Memória", "layers", "hex"),
    ("quiz", "Quiz", "target", "diamond"),
    ("coracao", "Coração e oração", "heart", "drop"),
    ("comunidade", "Comunidade", "users", "circle"),
)
CATEGORY_BY_SLUG = {c[0]: c for c in CATEGORIES}

# slug, título, como conseguir, categoria, raridade, estatística, mínimo
ACHIEVEMENTS = (
    # Constância
    ("primeiro-passo", "Primeiro passo", "Conclua a primeira atividade.", "constancia", "comum", "days", 1),
    ("tres-dias", "Três dias seguidos", "Mantenha a sequência por 3 dias.", "constancia", "comum", "best_streak", 3),
    ("uma-semana", "Uma semana de Palavra", "Mantenha a sequência por 7 dias.", "constancia", "rara", "best_streak", 7),
    ("duas-semanas", "Duas semanas acesas", "Mantenha a sequência por 14 dias.", "constancia", "rara", "best_streak", 14),
    ("um-mes", "Um mês de constância", "Mantenha a sequência por 30 dias.", "constancia", "epica", "best_streak", 30),
    ("cinquenta-dias", "Cinquenta dias", "Mantenha a sequência por 50 dias.", "constancia", "epica", "best_streak", 50),
    ("cem-dias", "Sarça que não se apaga", "Mantenha a sequência por 100 dias.", "constancia", "lendaria", "best_streak", 100),
    ("um-ano", "Um ano de caminhada", "Mantenha a sequência por 365 dias.", "constancia", "lendaria", "best_streak", 365),
    ("caminhante-1", "Caminhante · bronze", "Some 30 dias com alguma atividade.", "constancia", "comum", "days", 30),
    ("caminhante-2", "Caminhante · prata", "Some 100 dias com alguma atividade.", "constancia", "rara", "days", 100),
    ("caminhante-3", "Caminhante · ouro", "Some 250 dias com alguma atividade.", "constancia", "epica", "days", 250),
    ("recomeco", "Recomeço", "Volte depois de uma pausa de 7 dias ou mais.", "constancia", "comum", "comebacks", 1),
    # Palavra
    ("leitor-fiel", "Leitor fiel", "Leia o versículo do dia 10 vezes.", "palavra", "comum", "verses_read", 10),
    ("leitor-fiel-50", "Leitor fiel · prata", "Leia o versículo do dia 50 vezes.", "palavra", "rara", "verses_read", 50),
    ("leitor-fiel-200", "Leitor fiel · ouro", "Leia o versículo do dia 200 vezes.", "palavra", "epica", "verses_read", 200),
    # Trilhas
    ("no-plano", "Na trilha", "Conclua 5 dias de trilhas de estudo.", "trilhas", "comum", "plan_days", 5),
    ("passo-a-passo", "Passo a passo", "Conclua um dia de trilha em 7 dias seguidos.", "trilhas", "rara", "plan_run", 7),
    ("trilheiro", "Trilha concluída", "Chegue ao fim de uma trilha de estudo.", "trilhas", "rara", "trails_done", 1),
    ("tres-trilhas", "Três caminhos", "Conclua 3 trilhas.", "trilhas", "rara", "trails_done", 3),
    ("sete-temas", "Todos os temas", "Conclua uma trilha de cada um dos 7 temas.", "trilhas", "epica", "trail_themes", 7),
    ("mapa-completo", "Mapa completo", "Conclua todas as trilhas.", "trilhas", "lendaria", "trails_all", 1),
    ("primeira-aula", "Primeira aula", "Conclua uma aula de um curso de uma página.", "trilhas", "comum", "course_lessons", 1),
    ("curso-concluido", "Curso concluído", "Chegue ao fim de um curso de uma página.", "trilhas", "rara", "courses_done", 1),
    ("tres-cursos", "Aluno dedicado", "Conclua 3 cursos.", "trilhas", "epica", "courses_done", 3),
    ("dez-cursos", "Discípulo de longa estrada", "Conclua 10 cursos.", "trilhas", "lendaria", "courses_done", 10),
    ("caderno-aberto", "Caderno aberto", "Escreva a primeira anotação no caderno de uma trilha.", "trilhas", "comum", "notes", 1),
    ("caderno-cheio", "Caderno cheio", "Escreva 20 anotações no caderno das trilhas.", "trilhas", "rara", "notes", 20),
    # Memória
    ("memoria-5", "Memória em formação", "Guarde 5 versículos para memorizar.", "memoria", "comum", "cards", 5),
    ("memoria-20", "Cofre da memória", "Guarde 20 versículos para memorizar.", "memoria", "rara", "cards", 20),
    ("firme", "Firme na memória", "Domine 3 versículos na memorização.", "memoria", "rara", "mastered", 3),
    ("firme-10", "Raízes firmes", "Domine 10 versículos na memorização.", "memoria", "epica", "mastered", 10),
    ("revisor", "Revisor dedicado", "Revise versículos em 50 dias diferentes.", "memoria", "rara", "memo_reviews", 50),
    # Quiz
    ("quiz-perfeito", "Quiz perfeito", "Acerte as 5 perguntas do quiz do dia.", "quiz", "comum", "perfect_quizzes", 1),
    ("quiz-10", "Dez quizzes", "Complete o quiz do dia 10 vezes.", "quiz", "comum", "quizzes", 10),
    ("quiz-50", "Cinquenta quizzes", "Complete o quiz do dia 50 vezes.", "quiz", "epica", "quizzes", 50),
    # Coração e oração
    ("coracao-aberto", "Coração aberto", "Explore 5 humores diferentes.", "coracao", "comum", "moods", 5),
    ("todos-os-humores", "Todas as estações", "Explore os 12 humores.", "coracao", "rara", "moods", 12),
    ("intercessor", "Intercessor", "Ore com um grupo de oração 10 vezes.", "coracao", "comum", "group_prayers", 10),
    ("intercessor-100", "Intercessor fiel", "Ore com um grupo de oração 100 vezes.", "coracao", "epica", "group_prayers", 100),
    ("dia-completo", "Dia completo", "Cumpra as três missões de um dia.", "coracao", "comum", "quests", 1),
    ("dia-completo-30", "Trinta dias completos", "Cumpra as três missões em 30 dias.", "coracao", "epica", "quests", 30),
    # Comunidade (só o que a pessoa oferece)
    ("primeira-partilha", "Primeira partilha", "Publique algo na comunidade.", "comunidade", "comum", "posts", 1),
    ("primeiro-amigo", "Primeiro amigo", "Faça a primeira amizade na comunidade.", "comunidade", "comum", "friends", 1),
    ("encorajador", "Encorajador", "Diga Amém em 50 publicações de outras pessoas.", "comunidade", "rara", "amens_given", 50),
    ("roda-de-oracao", "Roda de oração", "Toque em Orei em 20 pedidos de oração de outras pessoas.", "comunidade", "rara", "prayers_given", 20),
)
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
