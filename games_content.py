"""Conteúdo dos jogos de Praticar (jogos novos). Os textos bíblicos vêm do acervo; aqui ficam só as referências."""

# Linha do tempo: (rank cronológico, evento, referência para quem quiser ler). Ordem aproximada, do mais antigo ao mais novo.
TIMELINE = [
    (1, "A criação do mundo", "Gênesis 1"),
    (2, "Noé e o dilúvio", "Gênesis 6–9"),
    (3, "O chamado de Abraão", "Gênesis 12"),
    (4, "José é levado ao Egito", "Gênesis 37–41"),
    (5, "O êxodo: a travessia do mar", "Êxodo 14"),
    (6, "Os Dez Mandamentos no Sinai", "Êxodo 20"),
    (7, "A queda dos muros de Jericó", "Josué 6"),
    (8, "Davi derrota Golias", "1 Samuel 17"),
    (9, "Salomão constrói o Templo", "1 Reis 6"),
    (10, "Elias no monte Carmelo", "1 Reis 18"),
    (11, "O exílio na Babilônia", "Daniel 1"),
    (12, "Neemias reconstrói os muros de Jerusalém", "Neemias 2–6"),
    (13, "O nascimento de Jesus", "Lucas 2"),
    (14, "O batismo de Jesus", "Mateus 3"),
    (15, "O Sermão do Monte", "Mateus 5–7"),
    (16, "A crucificação", "Lucas 23"),
    (17, "A ressurreição de Jesus", "Lucas 24"),
    (18, "O dia de Pentecostes", "Atos 2"),
    (19, "A conversão de Paulo", "Atos 9"),
]

# Quem disse? (livro, capítulo, versículo, quem falou). A fala é conferida no acervo na hora de montar a rodada.
SPEAKERS = [
    ("JOS", 24, 15, "Josué"), ("RUT", 1, 16, "Rute"), ("1SA", 17, 45, "Davi"), ("1KI", 3, 9, "Salomão"),
    ("JOB", 19, 25, "Jó"), ("ISA", 6, 8, "Isaías"), ("LUK", 1, 38, "Maria"), ("MAT", 16, 16, "Pedro"),
    ("JHN", 1, 29, "João Batista"), ("JHN", 11, 27, "Marta"), ("JHN", 20, 28, "Tomé"), ("GEN", 22, 8, "Abraão"),
    ("EXO", 3, 11, "Moisés"), ("MAT", 8, 8, "O centurião"), ("1SA", 3, 10, "Samuel"),
]
