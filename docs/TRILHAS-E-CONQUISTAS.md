# Trilhas, conquistas, níveis, mascotes e foguinho

Construído sobre a branch da rede social. Nada vai para a `main` sem aprovação do dono.

## O que mudou
- **Trilhas**: mapa da trilha com estações (o mascote fica no dia atual), caderno privado por dia (`trail_notes`), página de chegada
  em `/trilhas/<slug>/concluida` (datas reais, caderno relido, versículo de fechamento, próxima trilha), estante com
  Em andamento / Para começar / Concluídas, carimbo nas capas concluídas. `reading_plans.css` passou a usar os tokens do tema (sépia e noite).
- **Conquistas** (`achievements_content.py`, `achievements.py`): 41 conquistas em 7 grupos e 4 raridades. As 13 insígnias antigas
  continuam com o mesmo nome. Quem já tinha histórico recebe as conquistas com a data real em que cruzou cada marca, sem aviso.
- **Níveis**: 10 níveis pelos pontos de conquista (comum 10, rara 25, épica 60, lendária 150), cada um com título e mascote.
  A pessoa escolhe título, mascote e quem vê a jornada em `/jornada/vitrine`. Mascotes são SVG em `templates/_mascots.html`.
- **Foguinho**: estágios (faísca, chama, labareda, fogueira, lâmpada, sarça). A cada 7 dias seguidos a pessoa guarda 1 dia de descanso
  (até 2), que cobre um dia perdido. Calculado do histórico, sem tabela nova. Sem aviso quando a chama apaga.
- **Comunidade**: perfil com mascote, título, chama e 3 conquistas fixadas, aba Conquistas. Marcos (`posts.kind='marco'` +
  `achievement_posts`) só saem pelo botão Compartilhar: nunca comum, no máximo 1 por dia, regra de 16+, público amigos por padrão.
  Gancho para a rede: `achievements.emit(db, user_id, evento)`. Leitura sem login: `achievements.public_showcase(db, user_id, viewer)`.
- Exportação de dados inclui conquistas, vitrine e caderno. Tudo apaga em cascata com a conta.

## Homologação
`STAGING=1 APP_DATA_DIR=/tmp/demo python app.py`, entre como **Ana**: ela tem 40 dias de histórico, uma trilha concluída com caderno,
uma em andamento e um marco no feed.

## Trilhas profundas (rodada 2)

- Conteúdo em `data/trilhas/<slug>.json`, carregado por `trails_deep.py` e somado a `reading_plans.PLANS` (família, introdução, lições ricas). O texto bíblico vem sempre da Bíblia do site.
- Cada lição: abertura, contexto, passagem, passagens de apoio, ensinamento em parágrafos, palavra-chave opcional, conexões (com o versículo mostrado ao abrir), curiosidade marcada (consenso, tradição, debate), pergunta, pergunta para grupo, prática, oração e frase.
- Conferência automática: `python tools/gerar_trilhas.py conferir` (toda referência existe; todo trecho entre aspas duplas aparece igual nas passagens usadas). Citações que não são da Bíblia usam aspas simples ‘ ’. Os testes rodam o conferidor em todas as trilhas.
- Orçamento: `python tools/gerar_trilhas.py orcamento --licoes 468` (modo econômico escolhido: Sonnet 5.5 escreve, Haiku 5.5 critica).
- Geração em lote: `tools/trilhas_lote.py` (roteiro, enviar, receber, publicar). Rode no seu computador com `pip install anthropic` e `ant auth login`; a nuvem não alcança a API. Nada é publicado sem o conferidor limpo e `--revisado-por`.
- Filtro por tipo em `/trilhas?familia=`. "Avisar um erro" abre um chamado de suporte na categoria "Erro no conteúdo de estudo".
- Cursos das páginas: `achievements.emit(db, uid, "aula_concluida" | "curso_concluido", {...})` viram atividade do dia e alimentam 4 conquistas novas.
