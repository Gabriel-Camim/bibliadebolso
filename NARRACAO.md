# Narração da Bíblia com a voz da ElevenLabs

A narração é gerada **uma vez**, no seu PC, e servida como arquivos. O site não chama a ElevenLabs ao ouvir, então ouvir não gasta créditos e começa na hora.

## Passo a passo

1. **Piloto (cerca de US$ 1):** dê dois cliques em `narracao-1-piloto.bat`. Ele pede o ID da voz (o de `/ademir/ia`) e gera 6 capítulos em `biblia-audio\`. Ouça. Se a voz ou o ritmo não agradarem, ajuste `--speed`, `--stability` e `--style` e rode de novo com `--refazer`.
2. **Ver no site local:** copie `biblia-audio` para `instance\biblia-audio` e abra o site: aparece o botão **Ouvir** na Bíblia (só nos capítulos já gerados).
3. **Gerar tudo:** `narracao-2-gerar-tudo.bat`. Mostra o custo antes de começar. Dá para parar e continuar quando quiser.
4. **Publicar:** envie a pasta para um bucket Cloudflare R2 (`python tools/enviar_audio_r2.py biblia-audio`), publique o bucket num domínio (por exemplo `audio.bibliadebolso.com`), libere CORS para `https://bibliadebolso.com` e defina `BIBLE_AUDIO_BASE_URL` na Render. Sem essa variável, o botão fica escondido.

## Números

- Corpus: 4.871.050 caracteres de texto narrável (títulos falados incluídos); 66 livros: 3.970.501.
- Duração: cerca de 90 h (74 h nos 66 livros). Em 32 kbps: cerca de 1,3 GB (1,06 GB).
- Custo: modelos Multilingual/v3/v4 gastam 1 crédito por caractere; Flash gasta 0,5. O preço por mil créditos depende do seu plano: confira o seu e rode `--dry-run --preco-por-mil <valor>` para ver o total.

## Detalhes

- Cada capítulo vira `LIVRO/NNN.mp3` + `LIVRO/NNN.json` (duração e instante de cada versículo), mais `index.json`.
- A fala é "Livro, capítulo N." e depois os versículos, sem ler os números. Versículos vazios do corpus são pulados.
- Capítulos longos são divididos entre versículos (até 4.500 caracteres) e a ElevenLabs recebe o texto vizinho para manter a entonação (`previous_text`/`next_text`).
- Se o modelo recusar o endpoint com tempos, o gerador cai para tempos estimados (marcados com `"est":1`); o destaque do versículo fica aproximado.
- Trocar voz, modelo ou ajustes numa pasta já usada é recusado (uma Bíblia com duas vozes soa estranha). Use outra pasta ou `--refazer`.
- A chave `ELEVENLABS_API_KEY` vem do ambiente ou do `.env` do projeto e nunca é impressa.
