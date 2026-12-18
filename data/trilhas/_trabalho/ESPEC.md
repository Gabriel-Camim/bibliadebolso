# Especificação dos roteiros das trilhas profundas

Cada trilha é um arquivo `data/trilhas/_trabalho/roteiros/<slug>.json` (UTF-8, indent=1, ensure_ascii=False).
O roteiro define passagens e o foco de cada lição; o texto das lições é escrito depois, em lote, por outro modelo,
que recebe o texto real das passagens. Por isso o roteiro precisa ser preciso nas referências e claro no foco.

## Campos da trilha

```json
{
 "slug": "genesis-comecos",            // minúsculas, sem acento, hífens; único
 "title": "Gênesis: começos",          // até 40 caracteres, como no catálogo
 "family": "livros",                   // livros | temas | historias | parabolas | imagens | necessidades
 "category": "jesus",                  // paz | dor | relacoes | rumo | jesus | oracao | sabedoria (a mais próxima)
 "icon": "book",                       // um de: book leaf heart path flame compass emblem feather search sun route
 "colors": ["#2f3f5a", "#4d6286", "#dfe8f6"],  // capa: tecido escuro, tecido mais claro, dourado/claro do título
 "cover": "arvore",                    // cena da capa: lago aurora encontro casa subida campo barco mesa lamparina lira arvore ovelha colinas
 "minutes": 12,
 "description": "Uma ou duas frases do que a trilha percorre (até 200 caracteres).",
 "need": "Para quem é, em uma frase começando por 'Você ...' (até 140 caracteres).",
 "introducao": "Um parágrafo (400 a 700 caracteres) que abre a trilha: por que esse livro ou tema importa e o que atravessa as lições.",
 "levar": ["3 frases curtas: o que a pessoa leva desta trilha"],
 "encerramento": "Um parágrafo curto (até 400 caracteres) para o último dia.",
 "deuterocanonico": false,             // true se a trilha usa Tobias, Judite, Sabedoria, Sirácida, Baruc ou Macabeus
 "licoes": [ ... ]
}
```

Cores: o primeiro tom é escuro (fundo da capa, contraste alto com o terceiro), o segundo é o mesmo matiz um pouco
mais claro, o terceiro é claro e quente (título e gravura). Varie os matizes entre trilhas; nada de neon.

## Campos de cada lição

```json
{"titulo": "Luz antes do sol",               // até 60 caracteres, concreto, sem clichê
 "passagem": ["GEN", 1, 1, 13],               // [livro, capítulo, primeiro, último] num só capítulo, 5 a 25 versículos
 "apoio": [["JHN", 1, 1, 5]],                 // 0 a 2 passagens paralelas que iluminam a principal
 "chave": ["GEN", 1, 3],                      // versículo-chave (dentro da passagem principal), para memorizar
 "foco": "1 a 3 frases: o que a lição ensina, que conexão bíblica vale explorar, que pergunta de vida ela toca."}
```

Códigos dos livros: GEN EXO LEV NUM DEU JOS JDG RUT 1SA 2SA 1KI 2KI 1CH 2CH EZR NEH EST JOB PSA PRO ECC SNG ISA JER
LAM EZK DAN HOS JOL AMO OBA JON MIC NAM HAB ZEP HAG ZEC MAL TOB JDT WIS SIR BAR 1MA 2MA MAT MRK LUK JHN ACT ROM 1CO 2CO
GAL EPH PHP COL 1TH 2TH 1TI 2TI TIT PHM HEB JAS 1PE 2PE 1JN 2JN 3JN JUD REV.
A numeração dos versículos segue a Bíblia Portuguesa Mundial (Salmos com a numeração hebraica, como nas bíblias evangélicas).

## Regras editoriais

- Uma trilha de livro percorre o livro em ordem, escolhendo as seções que melhor mostram o seu fio; não é resumo de capítulos.
- Uma trilha de tema, imagem ou personagem anda pela Bíblia inteira quando faz sentido (Antigo e Novo Testamento).
- Variedade: não repita a mesma passagem principal em duas trilhas, a não ser que seja inevitável.
- Temas em que as tradições discordam (batismo, eucaristia, Maria, fim dos tempos, predestinação): o foco pede que a
  lição apresente as leituras das tradições, sem tomar partido. Apocalipse: leitura pelos símbolos, sem datas nem previsões.
- Nada contra judeus ("alguns fariseus", "líderes do templo"). Sem teologia da prosperidade, sem culpa.
- Português do Brasil, sem travessão (—).

## Conferência

Depois de escrever, rode `python tools/trilhas_lote.py validar` na pasta do projeto e corrija até não sobrar
problema nos seus arquivos. Para conferir o texto de uma passagem:
`python -c "import trails_deep as t; print([r['text'] for r in t.passage('GEN',1,1,5)])"`.
Confira de fato que cada passagem diz o que o foco afirma.

## Conexões candidatas (opcional, recomendado)

Quando a lição tem este banco, o modelo que escreve só pode escolher conexões dele, com o texto real em mãos. Sem
ele, o modelo propõe as conexões e o crítico confere cada uma contra o texto real. Formato:

```json
"conexoes_candidatas": [
  {"ref": ["PSA", 23, 1, 4], "por_que": "O pastor que conduz: a mesma imagem que Jesus retoma."},
  ...
]
```

- De 5 a 7 por lição, cada uma com 1 a 6 versículos de um só capítulo, fora da passagem principal e do apoio.
- Leia o texto de cada uma no banco local e escreva em "por_que" (até 140 caracteres) a ligação que o texto
  REALMENTE sustenta. Nada de ligação que dependa de outra tradução ou de tradição externa.
- Misture Antigo e Novo Testamento quando fizer sentido. Evite repetir a mesma conexão em lições da mesma trilha.
