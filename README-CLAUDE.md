# bibliadebolso.com · versão Claude (v2)

## Como rodar
1. Copie `.env.example` para `.env` (ao lado de `app.py`) e preencha só o que for usar. Nunca envie o `.env` a ninguém.
2. Rode `python tools/preflight.py`: diz o que falta, se a Stripe está em teste ou produção e quais endereços cadastrar no Google, Facebook e Stripe. Não imprime segredos.
3. Duplo clique em `abrir-site.bat` (porta 5055). Ou `python app.py` com `PORT=5055`.
4. Testes: `python -m pytest tests -q`.

## O que há de novo nesta rodada
- **Modo escuro** legível em todas as telas (`static/night-fixes.css`).
- **Nota de estudo por versículo** (`ai_context.py`, `static/ai_context.js`): contexto, significado, aplicação e pergunta, em estrutura padronizada, mostrados com efeito de digitação sob o versículo (página inicial e Hoje). O texto é gerado **uma vez** para todos os versículos com `tools/gerar_contexto.py` (API de lote da OpenAI, metade do preço) e fica em `data/contexto.sqlite3`. Enquanto não existir, o site mostra a introdução do livro. O efeito de digitação é visual: o texto já está pronto.
- **Voz**: botão Ouvir (OpenAI `gpt-4o-mini-tts`, voz coral, com cache em disco e limite por visitante), microfone no estudo guiado (`gpt-4o-mini-transcribe`), modo "conversa por voz" (fala, resposta em streaming mais curta, leitura em áudio e escuta de novo). Sem chave, o navegador usa a voz do aparelho.
- **Trilhas de estudo** (antigos planos): 11 trilhas por necessidade (paz, dor, perdão, amor, coragem, propósito, Jesus em Marcos, oração, sabedoria), 62 dias, cada um com passagem, contexto, pergunta e prática. Retomar de onde parou, filtro por tema, conclusão rende insígnia e 30 pontos. `/planos/...` redireciona para `/trilhas/...` e o progresso antigo foi mantido.
- **System prompt** reescrito (`study.py`): método de resposta, tom, neutralidade entre tradições, segurança (CVV 188), limites e modo voz. Quem ainda usava o texto padrão antigo recebe o novo; texto editado em `/ademir/agente` não é tocado.
- **Loja da Bíblia NFC** (`shop.py`): vitrine, carrinho, frete próprio por região, cupons, PIX manual e Stripe (teste), pedidos, estoque, códigos NFC únicos, avaliações verificadas, gatilhos de compra com fatos reais (estoque baixo, frete grátis, desconto por quantidade, prazo de entrega), comissão de afiliado, painel em `/ademir/loja`.
- **Versículo do dia e sorteio** (`verse_quality.py`, `daily_verses.py`): lista escolhida à mão (~290 passagens) e filtro automático que descarta trechos que dependem do contexto, listas de nomes, ritos e violência. Títulos de salmo são removidos na exibição.
- **SEO e offline**: `robots.txt`, `sitemap.xml`, canonical, página offline e service worker que só guarda arquivos estáticos.

## Rodada 3: marketplace completo (admin em `/ademir`, barra de abas em todas as telas)
- **Métricas** `/ademir/metricas`: visitantes, DAU/WAU/MAU, funil (visita → conta → usou IA → assinou → pagou), origem/meio/campanha/dispositivo/navegador/idioma/horário, MRR, churn, pagantes x grátis, receita da loja, custo de IA total, por resposta, por usuário grátis e pago, economia do cache e margem. Telemetria própria em `telemetry.py` (`ai_usage`, `site_events`, `user_acquisition`), sem cookie novo, sem IP guardado, respeitando DNT/GPC.
- **Usuários (ICP)** `/ademir/usuarios`: perfil por conta (origem, UF pelo DDD, dispositivo, plano, perguntas, custo de IA, receita, margem), segmentos e CSV.
- **IA** `/ademir/ia`: arquitetura (RAG em espaço vetorial TF-IDF com as dimensões reais, memória da conversa, prompt, janela de contexto, cache de prompt, TTS/STT), uso e atribuição de tokens, perguntas restantes por pessoa, tamanho do banco e **configuração editável** (modelo, saída máxima, perguntas grátis, memória, voz, preços, cotação e teto mensal).
- **Catálogo** `/ademir/loja/catalogo`: anúncios de varejo e de **lote** (unidades por item, preço por faixa de quantidade, mínimo/máximo, custo e margem, frete por tabela/fixo/grátis, prazo extra de produção, estoque compartilhado com o produto-base). Página pública `/loja/atacado` com pedido de orçamento.
- **CRM/ERP** `/ademir/crm`: fila de expedição, nota fiscal **registrada manualmente** (número, chave, link), código de rastreio, e-mail de confirmação de compra e de rastreio ao cliente, clientes (segmentos, notas, tags, CSV), leads de atacado em funil, estoque e produção.
- **Afiliados** `/ademir/afiliados`: cadastro pelo admin (sem precisar de conta), link `/r/CÓDIGO` e cupom de 50% por 3 meses na assinatura da IA, comissão de 20% sobre o que o assinante realmente pagar (limite opcional de meses). **Campanhas** `/ademir/campanhas`: seguidores, alcance, posts/reels/stories, custo, brindes e resultado real (cadastros, assinaturas, vendas, comissões, CPA, ROI).
- **Cliente**: `/loja/pedido/<id>` com linha do tempo, previsão e rastreio; `/acompanhar` busca por número do pedido + e-mail.
- Custos de IA são **estimativas** a partir da tabela de preços editável em `/ademir/ia`; confira com a fatura da OpenAI.

## Rodada 3d: painel do usuário e planos por crédito
- **Botão "Admin"** do canto superior direito removido (o painel segue em `/ademir`, só por endereço).
- **Painel da conta** (`/conta`): Visão geral, Perfil (foto, @usuário, bio, igreja, cidade, versículo preferido, visibilidade privado/membros/público), Conta e dados (senha, baixar meus dados em JSON, excluir conta), Plano e uso, Faturas, Privacidade e permissões, Suporte (chamados com resposta no painel; admin em `/ademir/suporte`). O perfil público fica em `/u/seu_nome` e nasce **privado**. Foto: `pip install Pillow` recorta em quadrado e remove EXIF; sem Pillow aceita até 200 KB.
- **Planos por crédito** (admin em `/ademir/planos`): 1 crédito = R$ 0,01 de custo real de IA (mesmo registro do painel de IA). Padrão **Essencial R$ 29,99 = 1.200 créditos/mês**, mais **Plus R$ 59,99 = 2.600** e **Pro R$ 119,99 = 5.400** (valores iniciais; edite à vontade). Conta no saldo: respostas do guia, conversa ao vivo, transcrição e respostas lidas em voz. Não conta: leitura da Bíblia e áudio público dos versículos. Saldo zerado = a IA pausa até a renovação da assinatura (ou upgrade em `/conta/plano`, cobrança proporcional pela Stripe). O proprietário é ilimitado. A tela admin mostra a margem por plano (pior caso = gastar tudo) já descontando taxa do cartão e imposto (campos editáveis; confira com seu contador/contrato).
- **Páginas da Bíblia**: corrigida a letra espelhada por 2 s ao virar a página, e o véu da virada no tema escuro.

## Conversa ao vivo (Realtime)

- Card "Conversa ao vivo" no chat de estudo. O navegador fala direto com a OpenAI por WebRTC; o servidor só gera uma **chave temporária** (a chave real nunca sai dele), confere os minutos do mês e mede o tempo.
- A IA tem a ferramenta `buscar_passagens`: antes de citar um versículo ela consulta o banco do site (`/api/realtime/buscar`) e usa só o texto devolvido.
- Ajustes em `/ademir/ia > Conversa ao vivo`: modelo (`gpt-realtime-2.1` padrão; o `gpt-realtime-2` funciona até 1/jun/2027), voz, minutos por mês (assinantes e grátis, padrão 60 e 0) e duração máxima por conversa. Custo estimado por minuto na tabela de preços (editável).
- NÃO verificado com a OpenAI de verdade (sem chave no ambiente de desenvolvimento): confira o primeiro teste em `/estudar/<id>`. Se a OpenAI recusar algum campo opcional da sessão, o servidor tenta de novo com a versão simples (sem legenda do que você disse).

## Voz (leitura em voz alta)

- **Principal: ElevenLabs.** Ponha `ELEVENLABS_API_KEY` no `.env`, reinicie, abra `/ademir/ia` e use o card **Voz**: escolha a voz (de preferência em português, adicionada da Voice Library à sua conta), o modelo (`eleven_v4`, com `eleven_multilingual_v2` de reserva automática) e ouça lado a lado com a OpenAI antes de decidir.
- **Reserva: OpenAI**, voz `marin` (a recomendada pela OpenAI para qualidade). Se o provedor escolhido falhar, o outro é tentado.
- **Prazo:** a OpenAI desliga `gpt-4o-mini-tts` e `tts-1-hd` em **6/jan/2027**; o substituto (`gpt-realtime-2.1-mini`) não atende `/v1/audio/speech`. Depois dessa data, só a ElevenLabs lê em voz alta.
- Os botões "Ouvir" de `/hoje`, da oração e do humor agora usam a mesma voz (texto assinado pelo servidor, ninguém usa o site como voz grátis). A voz do aparelho só entra se a voz natural falhar, e o site avisa.
- A referência vira fala ("Primeira Coríntios, capítulo 13, versículos 4 a 7") antes de ir ao provedor, o que melhora muito a naturalidade.
- Custo: ElevenLabs cobra por caractere (tabela editável em `/ademir/ia`); o mesmo texto nunca é cobrado duas vezes (cache em `instance/tts`). No servidor, aponte `APP_DATA_DIR` para um disco que persiste.

## Gerar as notas de estudo sem pagar API (modelo aberto no seu PC)
1. Instale o Ollama (https://ollama.com/download).
2. Duplo clique em `notas-1-amostra.bat`: baixa o `qwen3:8b` e gera 20 notas em `amostra-notas.txt` para você avaliar.
3. Se gostar, `notas-2-gerar-tudo.bat` gera todas (as do versículo do dia e do sorteio primeiro). Pode parar e continuar quando quiser.
Modelo maior = melhor texto e mais lento: `qwen3:14b` (12-16 GB de VRAM) ou `qwen3:32b` (24 GB); edite a linha `set MODELO=` nos dois `.bat`. Cada nota passa por validação (formato, tamanho, português do Brasil, sem Markdown) e as reprovadas são refeitas.
Sem placa de vídeo o processo é muito lento. Alternativa gratuita com limite diário: `--api openai --url https://api.groq.com/openai/v1 --chave-env GROQ_API_KEY --modelo llama-3.3-70b-versatile`.

## Gerar as notas de estudo pela OpenAI (paga, uma vez)
```
python tools/gerar_contexto.py estimar        # custo aproximado, sem gastar
python tools/gerar_contexto.py rapido --n 20  # 20 versículos agora, para avaliar a qualidade
python tools/gerar_contexto.py enviar         # envia os lotes
python tools/gerar_contexto.py status
python tools/gerar_contexto.py baixar         # grava em data/contexto.sqlite3
```
Custo estimado: cerca de US$ 12 para os 38 mil versículos (confira os preços atuais). Leia as 20 amostras antes de enviar tudo.

## Stripe: continua em TESTE
Nada foi ligado em produção. Para ir ao ar no futuro: chaves `sk_live_`, novo webhook com o `whsec_` de produção, `PUBLIC_BASE_URL` https, domínio verificado no Resend, e um pedido real de baixo valor para conferir ponta a ponta.

## Login com Google
O erro `redirect_uri_mismatch` some quando o endereço exato é cadastrado em Google Cloud > APIs e serviços > Credenciais > seu ID de cliente > URIs de redirecionamento autorizados. Para o `.bat`: `http://127.0.0.1:5055/auth/google/callback`. Para o site: `https://SEU-DOMINIO/auth/google/callback`.

## Rodada 3e: velocidade, voz em fluxo e botões do versículo

- **Menos idas ao banco remoto (Turso).** Conta e resumo da jornada ficam em cache de 15 s / 30 s (apagados quando o próprio servidor altera a conta ou a jornada); contadores diários e histórico vão para uma fila gravada em lote a cada ~4 s por um thread (`core.defer_write`, `core.flush_deferred`); leituras independentes viajam juntas (`core.query_many`, `turso_db.Connection.query_many/execute_batch`). Nos testes (`TESTING`) tudo grava na hora. Página inicial: de 11 para 3 consultas; `/hoje`: de 365 para 4.
- **Servidor.** gzip para HTML/CSS/JS/JSON (estáticos comprimidos uma vez e guardados em memória), 16 threads do waitress (`WEB_THREADS`), aquecimento dos versículos do dia ao iniciar (`app.warm_up`), `touch-action: manipulation` e retorno visual ao toque.
- **Voz.** `GET /api/voz/fluxo` (`t=` texto assinado, `verse=`, `chat=`): primeira frase curta em fluxo (ElevenLabs `/stream` ou OpenAI) e o restante em paralelo; o arquivo completo vai para o cache em disco; o registro de uso é feito depois do áudio. O navegador usa `<audio src>`; se não aceitar fluxo, volta ao modo antigo (POST + blob) e, por fim, à voz do aparelho. **Não foi possível testar contra a ElevenLabs/OpenAI reais; só com respostas simuladas.**
- **Interface.** "x" para fechar "Conversa ao vivo" (com atalho para reabrir); grade de ações do versículo (ouvir, copiar, WhatsApp, compartilhar, imagem, navegar, favoritar, memorizar, marcar página); contraste do modo noite corrigido no estudo guiado e no cartão ao vivo; 5 s de "pensando" antes de a nota do versículo começar a aparecer (toque para pular).

## Rodada 3f: sair da conta, cards de planos, ElevenLabs ao vivo e sprint de desempenho

- **Sair da conta** no painel (`/conta`, menu lateral) e no menu do celular (POST `/sair`).
- **Planos.** "Assinar plano de IA" mostra cards lado a lado: Grátis, Essencial, Plus, Pro (só os publicados em `/ademir/planos`), cada um com preço, créditos, ≈perguntas, ≈minutos ao vivo e botão próprio.
- **Conversa ao vivo com ElevenLabs.** Em `/ademir/ia > Conversa ao vivo` escolha "Quem fala": OpenAI Realtime ou ElevenLabs (agente de voz). O passo a passo para criar o agente está no próprio painel (Security: liberar overrides de System prompt, First message, Language e Voice ID; ferramenta client `buscar_passagens` com parâmetro `consulta`). O servidor pede uma URL assinada à ElevenLabs (a chave nunca vai ao navegador) e o navegador usa o SDK hospedado aqui (`static/vendor/elevenlabs/`, ver `tools/vendor-elevenlabs.md`). Minutos, limites e cobrança seguem as mesmas regras da OpenAI. **Não testado contra a ElevenLabs real; só com respostas simuladas.**
- **Desempenho.**
  - Toda página logada agora faz no máximo **1 ida ao Turso** (era de 5 a 10 nas telas de conta, planos, estudo): leituras em lote (`core.query_many`, `plans.usage_with`, `plans.catalog_batch`, `billing.portal_statement`). Teste: `test_logged_in_pages_cost_at_most_one_round_trip`.
  - Arquivos do site: 7 CSS + 3 JS viraram 3 pacotes (`core.css`, `night-all.css`, `core.js`), gerados por `assets_build.py` a partir dos arquivos de sempre (o app regrava sozinho se um fonte mudar; também dá para rodar `python assets_build.py`). Páginas pedem 7 a 19 arquivos em vez de 14 a 27.
  - Imagem das colinas em versão de 800 px para celular e miniaturas (de 193 KB para 82 KB) e pré-carregada no leitor.
  - Service worker com *navigation preload* e cache limpo a cada deploy.

## Tutorial novo ("A jornada")
- Tela cheia: abertura, 8 etapas em que a pessoa mexe de verdade (aproximar o chaveiro, ações do versículo, abrir o livro e grifar, escolher uma trilha e concluir a lição, cartão de memorização, estudo com a IA e conversa ao vivo, acender a vela e dizer amém, missões da jornada). O número de etapas sai da lista `CHAPTERS` em `static/tour.js`; para acrescentar uma, inclua o capítulo e o nome em `STOPS` e um final com confete e atalhos. O céu muda de hora a cada etapa, a ovelhinha anda pela trilha, e "Mostrar no site" acende um holofote no botão de verdade.
- Carrega sob demanda: `tutorial.js` (pequeno, vai em todas as páginas) só baixa `tour.js` + `tour.css` quando alguém abre (ou chega perto do botão). Nada do tutorial altera dados; só `POST /tutorial/visto`.
- No celular pequeno o botão "?" do topo some; o menu ganhou "Tutorial".
- Teclado: setas, Esc. Respeita `prefers-reduced-motion`. Se mudar `tour.js/tour.css`, nada a regerar (só `core.*` e `night-all.css` são pacotes: `python assets_build.py`).


## Rodada 3h: loja rápida, olho de senha, sons e trilhas

- **Loja**: `shop.prime(db, extra)` traz configurações, produtos, fretes (e consultas extras) em UMA ida ao banco e guarda em `g.shop_snap`;
  `setting()`, `shipping_for()`, `cart_items()` e `available()` leem desse instantâneo quando ele existe. Só handlers de leitura chamam `prime()`
  (vitrine, produto, carrinho, atacado, frete, GET do checkout, adicionar/atualizar carrinho). Handlers que gravam e voltam a ler NÃO devem usar.
  `/loja` com um só produto renderiza a página dele direto (sem redirecionar). Teste: `test_logged_in_pages_cost_at_most_one_round_trip`.
- **Senha**: `site.js` envolve todo `input[type=password]` em `.pw-field` com botão `.pw-toggle` (volta a "oculto" ao enviar e ao sair da página).
- **Sons** (`static/sound.js`, carregado sob demanda pelo botão `data-sound-open`): efeitos sintetizados com Web Audio (tap, page, flip, mark, spark,
  chime, level, soft, on/off), tocam só se a pessoa ligou (começa desligado; preferências em localStorage só com aceite, senão sessionStorage).
  Outros módulos pedem som com `window.dispatchEvent(new CustomEvent("biblia:sound", {detail:"chime"}))` ou `data-sfx="nome"` no elemento (`none` silencia).
- **Trilhas**: `python tools/make_audio.py` gera `static/audio/{amanhecer,calmaria,noite-estrelada}.m4a` (96 s, laço, síntese própria; precisa de numpy, scipy, ffmpeg).
  O service worker não intercepta `/static/audio/` (pedidos Range). A música abaixa quando outro áudio (voz) toca.

## Rodada 3i

- **Folheador** (`bible_browser.js`, `/biblia/paginas.json`): barra de páginas abaixo do livro; arrastar faz folhas voarem, soltar navega. Teclado com debounce de 600 ms.
- **/oracao** (`prayer.py`, `oracao.html/css/js`): altar virtual com velas, luz, Jesus ouvindo, silêncio com tempo e trilha `presenca` (4ª faixa, `tools/make_audio.py presenca`).
- **Sons**: brisa no menu/barra, papel ao virar página. `sound.js` expõe `pick(id)` e `state`, e dispara `biblia:sound-state`.

## Melhor Envio (`melhor_envio.py`)

- Variáveis na Render: `MELHOR_ENVIO_TOKEN`, `MELHOR_ENVIO_ENV` (`sandbox` padrão | `production`), `MELHOR_ENVIO_CONTACT`, `MELHOR_ENVIO_WEBHOOK_SECRET`.
- Ligar em `/ademir/loja/configuracao` ("Frete real · Melhor Envio"): CEP de origem, caixa, remetente. Desligado ou sem token, a loja usa a tabela por estado.
- Checkout: `/loja/frete/opcoes?cep=` devolve opções com total; o servidor recota e confere `me_service` no POST (o preço nunca vem do navegador). Se a API cair, o pedido segue pela tabela.
- Pedido no painel: comprar etiqueta (cart → checkout com saldo da carteira → generate), imprimir, atualizar rastreio. Webhook: `POST /loja/webhook/melhorenvio` com `X-ME-Signature` (HMAC-SHA256 do corpo com o segredo do app).
- Login oficial (OAuth): `MELHOR_ENVIO_CLIENT_ID` + `MELHOR_ENVIO_CLIENT_SECRET` na Render; botão "Conectar ao Melhor Envio" em `/ademir/loja/configuracao`. Tokens ficam na tabela `me_oauth` (um ambiente por vez), renovados antes de vencer (margem de 10 min) e uma vez após um 401. O `MELHOR_ENVIO_TOKEN` fixo continua como alternativa sem renovação. Endereço de retorno: `<site>/ademir/loja/melhorenvio/retorno`. Passo a passo em `MELHOR-ENVIO.md`. As URLs `/oauth/authorize` e `/oauth/token` seguem a documentação e o padrão OAuth2, mas não foram chamadas de verdade daqui.
- Testes: `tests/test_melhor_envio.py` e `tests/test_melhor_envio_oauth.py` (API simulada). Nunca foi chamada a API real a partir daqui (a rede do contêiner não alcança o Melhor Envio).

## Narrador da Bíblia (ver NARRACAO.md)

- Gerador no PC: `tools/gerar_biblia_audio.py` (+ `narracao-1-piloto.bat`, `narracao-2-gerar-tudo.bat`), lógica em `bible_narration.py`. Saída `LIVRO/NNN.mp3|json` + `index.json`; mp3 a 32 kbps CBR, então bytes→segundos é exato.
- Site: `bible_narration.base_url()` (`BIBLE_AUDIO_BASE_URL` https, ou `instance/biblia-audio`/`BIBLE_AUDIO_DIR` servido por `/biblia/audio/...` com Range). Sem áudio, o botão "Ouvir" nem é renderizado.
- Player: `static/narrator.js` (barra sticky; destaca `li.narrating`; vira páginas pelo evento `bible:go` ouvido em `bible_browser.js`; segue para o próximo capítulo narrado). O desk traz `data-chapter-leaves` = [[folha local, primeiro, último, número global]].
- Upload para R2: `tools/enviar_audio_r2.py` (boto3, não testado contra R2 real). Nunca foi chamada a ElevenLabs real daqui; o gerador foi testado com um servidor de mentira.

## Rodada Fable: segurança, velocidade, retrospectiva e busca rápida

- **Política de conteúdo (CSP)** em toda página HTML (`app.py`, `response_headers`): scripts só do próprio site ou com o nonce da página (`{{ csp_nonce() }}`). `CSP_MODE=report` só avisa no console; `CSP_MODE=off` desliga (saída de emergência). Regras para quem edita templates: **nunca** `onclick=`/`onsubmit=` embutido (use `data-confirm="texto"`, `data-confirm-when="campo=valor"`, `data-print`, `data-scroll-to="id"`, `data-open-details="id"`, `data-select-all`, tratados em `site.js`) e todo `<script>` embutido leva `nonce="{{ csp_nonce() }}"`. O teste `tests/test_fable_round.py` falha se alguém esquecer.
- **Falha corrigida**: confirmações como `onsubmit="return confirm('Bloquear {{ person.name }}?')"` deixavam um nome de perfil virar código (o HTML desfaz o escape antes do JavaScript ler). Agora o texto é só dado (`data-confirm`).
- **Arquivos do CSS com impressão**: o servidor reescreve `url(...)` de cada CSS com `?v=<impressão>` (`linked_css` em `app.py`). Antes as duas fontes e as imagens do CSS eram baixadas duas vezes na primeira visita e ficavam só 1 dia no cache. Início no celular: de 589 kB para 380 kB; Praticar: de 803 kB para 388 kB (medido aqui, sem cache).
- **Pedido 404 em toda abertura** de Início e Hoje (`/biblia/narracao/versiculo/<id>`, com 18 kB de página de erro) deixou de existir: sem narrador publicado a página nem pergunta (`data-verse-clips` no `<body>`).
- **Erros para scripts**: pedido feito por `fetch` recebe JSON curto `{ok:false, message, status}` em vez da página de erro.
- **Retrospectiva** (`retrospective.py`, `/retrospectiva`, `/retrospectiva/<ano>`): o ano da pessoa só com o que ela registrou (dias ativos por mês, melhor sequência, leituras, trilhas, quiz, oração, anotações, humor). Quadro sem dado não aparece; com menos de 3 dias a página convida a começar. Imagem de compartilhar desenhada no navegador. Convite em Hoje e na Jornada de 1º/dez a 31/jan.
- **Busca rápida** (`static/atalhos.js`, `/atalhos.json`): Ctrl+K, ⌘K ou "/" em qualquer página; vai a destinos do site, trilhas, referências ("jo 3 16", "salmo 23") e palavras na Bíblia. Carrega só no primeiro uso; sem JS o botão segue levando a `/buscar`.
- **Celular**: aviso de cookies compacto; `/oracao/diario` e as abas da comunidade não vazam mais para o lado.

## Agenda e convites de eventos

- `/eventos/agenda` (em `events.py`, `templates/events_agenda.html`): calendário do mês e lista dos eventos em que a pessoa confirmou presença (`vou`), marcou interesse (`talvez`), espera vaga ou que ela organiza. `?mes=AAAA-MM` troca o mês e `?filtro=` filtra.
- Convite a amigos: `POST /eventos/<id>/convidar` grava em `event_invites` (um por amigo, por quem convidou; até 60 por evento) e avisa no sino (`evento_convite`). O convite aparece na agenda do convidado até ele responder.
- `/eventos/<id>.ics` entrega o evento para o calendário do celular. O endereço exato só entra para quem pode vê-lo no site.
- Tabela nova exige subir `SCHEMA_VERSION` em `app.py` e regravar `tests/schema_fingerprint.txt` (o teste diz o valor).

## Passada de desempenho e estabilidade (dez/2026)

- **Leituras adiantadas no banco remoto** (`turso_db.Connection.read_ahead`, `core._plan_reads` / `core._learn_reads`). Cada leitura no Turso é uma viagem pela rede e as páginas faziam dezenas, uma depois da outra (até 154 numa lição de trilha). Agora o servidor lembra, por tipo de página, a lista de leituras que ela fez da última vez; na visita seguinte a primeira leitura leva a lista inteira na mesma viagem. Regras que mantêm o resultado igual: só vale a mesma instrução com os mesmos parâmetros; qualquer escrita descarta o que foi adiantado (e a leitura seguinte adianta de novo o que falta); nada vale além de 4 s; só `SELECT`; só em `GET`. O que fica guardado é o formato das perguntas (com o id da conta e os trechos do endereço como marcadores), nunca as respostas. Medido com o transporte de ensaio em 1.538 endereços e 3 perfis: páginas com mais de uma ida ao banco caíram de 767 para 35, e o máximo de 154 para 6. A primeira visita a cada tipo de página depois de um reinício ainda custa o de antes (é ela que ensina o plano). `READ_AHEAD=0` desliga. Não muda nada no SQLite local (PC e homologação), onde não há rede. **Não foi medido contra o Turso real**, só com o transporte de ensaio dos testes.
- **Leitura que falha na rede é tentada de novo** uma vez (conexão reaproveitada que o servidor já tinha fechado). Era a causa do erro 500 em `/praticar` de 19/12. Escritas continuam com uma tentativa só. Depois de uma leitura que falha, a conexão da página segue utilizável.
- **`executemany` em blocos de 200 por viagem**: a fila de eventos de visita fazia uma viagem por linha com a transação de escrita aberta.
- **Pool HTTPS com 40 vagas** (eram 12 para 16 threads + gravador).
- **Erros 500 corrigidos**: salvar `/conta/perfil` com o @ vazio apagava o @ e derrubava toda página da comunidade em que a pessoa aparecia para os outros (agora o campo vazio mantém o @, e um perfil sem @ vira link para o início da comunidade); dispensar sugestão de uma conta inexistente.
- Testes: `tests/test_read_ahead.py` (regras das leituras adiantadas, nova tentativa, blocos, mesmo HTML com e sem) e `tests/test_stability_pass.py`.

## Stories da comunidade (`stories.py`)

- Faixa no topo do feed (Para você e Seguindo): **Novo story** primeiro, depois o seu (se houver), amigos e quem você segue. Anel dourado = tem story que você não viu.
- **Editor em tela cheia** (`/comunidade/stories/novo`, `static/stories.js`): no celular abre a câmera dentro da página (galeria e virar câmera ao lado do disparador); se a câmera for negada, cai para a câmera do aparelho (`capture`) ou a galeria. No computador: escolher, arrastar ou colar a foto, ou usar a webcam. A foto é enquadrada com o dedo (arrastar, pinça, roda do mouse, dois toques) e sai do navegador já recortada em 9:16 (1080×1920). Texto (3 estilos, tamanho) e versículo (busca por referência ou palavra em `/comunidade/stories/versiculos`) vão por cima e são arrastados; a posição fica em `stories.layout` (JSON validado em `clean_layout`). Frase sem foto usa os 5 fundos fixos. Versículo pode ir sobre uma foto. A ação "No story" da página inicial abre o editor com o versículo. Só essa página libera a câmera no `Permissions-Policy`. Sem JavaScript sobra um formulário simples com os mesmos campos. Público: amigos (padrão), amigos de amigos ou público.
- Fica 24 horas. Publicar um story novo apaga os vencidos e as fotos deles.
- Visualizador em tela cheia (`/comunidade/stories/<@>`): barras de progresso, toque à esquerda/direita, segurar pausa, setas e Esc no teclado; sem JavaScript cada story tem endereço próprio (`?s=`).
- Quem publicou vê quem viu e quem disse Amém. Amém avisa no sino uma vez. Responder vira mensagem direta (só entre amigos).
- Denúncia entra na fila da moderação (`kind='story'`); 3 pessoas diferentes tiram do ar até a análise. Vale a porta de 12 anos, o beta fechado e a suspensão.
- O cartão do story é sempre 9:16 e as medidas do texto seguem a largura dele (`cqw`), então editor e visualizador mostram a mesma coisa em qualquer tela. **Não testado em aparelho de verdade**: câmera, pinça e teclado do celular foram conferidos só com câmera simulada no Chromium.
- Limite de 20 stories por dia. Tabelas: `stories`, `story_views`, `story_amens` (SCHEMA_VERSION 45; a 45 acrescenta `stories.layout`).

## Equipe com papéis, transmissões ao vivo e cursos (dez/2026)

- **Equipe e permissões** (`staff.py`): cada página, comunidade ou igreja tem papéis (prontos: Administração, Secretaria, Mídia, Moderação, Moderação do chat, Ensino; dá para criar outros) e cada papel é uma lista das 9 permissões de `staff.PERMS` (publicar, moderar, chat, membros, eventos, cursos, lives, editar, equipe). A pessoa só entra depois de aceitar o convite. Toda tela pergunta `staff.can(db, group_id, user, "<permissão>")`. O dono pode tudo; o 'mod' antigo continua podendo tudo menos gerir a equipe; quem entra por papel **não** vira 'mod', então um teste antigo esquecido nega acesso, nunca dá a mais. Telas: `/comunidade/g/<slug>/painel` (o que resolver agora, atalhos por permissão, publicações automáticas), `/equipe/papeis`, `/equipe/registro` (quem fez o quê, 180 dias, sem nome de quem foi recusado ou removido).
- **Transmissões** (`lives.py`, `static/lives.js`): sala agendada antes (`/comunidade/g/<slug>/ao-vivo/nova`, só link do YouTube), "Quero assistir" / "Vou presencialmente", aviso no sino quando começa (para quem marcou e para quem ligou "avisar em todas"), tela ao vivo com conversa por consulta periódica (4 a 10 s, resposta guardada 2 s por sala), Amém, pedido de oração, moderação (apagar, silenciar, modo lento, aviso fixado, só membros, pausar), reprise e números para a equipe. Começa sozinha no horário se já tem link; ao vivo há mais de 6 h é encerrada. **O player do YouTube não foi visto funcionando** (o ambiente de desenvolvimento não alcança o YouTube); o cache e os limites em memória valem por processo.
- **Cursos** (`courses.py`, `static/courses.js`): vitrine em `/comunidade/cursos` com "Continuar" e "Concluídos", faixa "Continuar" no feed, painel do criador com abas Aulas, Alunos e Ajustes, aula em tela própria com rascunho por aula, "Ver como aluno", módulos por rótulo. Aula com progresso não é apagada (vira "Tirar do curso"); curso arquivado continua abrindo para quem se inscreveu. Sino: `curso_aula_nova`, `curso_retomar` (7 dias parado, via `events.flush_reminders`).
- **Publicações automáticas** (`staff.AUTOPOST`, ligadas e desligadas no painel): curso publicado, marcos de 10/50/100 conclusões (desligado por padrão) e uma publicação por transmissão, cujo cartão mostra o estado atual (agendada, ao vivo, reprise). Nada pessoal é publicado sozinho: primeira aula e curso concluído só oferecem.
- **Igrejas**: diretório com busca única, filtros (Hoje, Com transmissão, Tem acessibilidade, denominação), próximo culto no cartão e selo "Ao vivo agora"; faixa "Visite" com "Como chegar" para quem não é membro; "Seguir", "Vou visitar" e "Sou membro" em degraus.
- Homologação (`STAGING=1`): a Igreja Esperança nasce com Beto na Mídia, Clara convidada para moderar o chat, um curso com 3 aulas, uma transmissão ao vivo e outra agendada (`staging._seed_team_courses_lives`).
- SCHEMA_VERSION 47 (a 46 ficou com outro PR que está na homologação).

## Navegação leve (comunidade, perfil e conta)

- **Fotos de perfil ficam no navegador.** `/avatar/<id>?v=` e `/comunidade/foto/<id>?v=` mantêm o `Cache-Control: private, max-age=86400` (antes o `response_headers` de `app.py` trocava por `no-store` e cada rosto era pedido de novo, com uma ida ao banco, em toda página). Trocar a foto muda o `?v=`.
- **Pré-carregamento na comunidade e nos eventos.** As regras de `speculationrules` em `templates/base.html` agora cobrem feed, amigos, lista de grupos, perfis, publicações e eventos. Ficam de fora os endereços cujo GET muda algo (avisos, mensagens, stories e a página de um grupo marcam como visto) e os formulários (`/novo`, `/nova`, `/editar`). Ao criar uma rota GET que grava, acrescente-a à lista `not`.
- **Menos idas ao banco.** `social._decorate`, `social._mark_pins` e `timeline.decorate` leem em lote (`query_many`); marcar avisos como lidos e `timeline.mark_seen` usam `core.defer_write` (a página não espera a gravação e o plano de leituras adiantadas não é descartado). Medido com o banco remoto simulado: avisos e página de grupo de 5 para 1 ida em visita repetida; feed na primeira visita de 63 para 43.
- **Celular.** Barra do topo e barra de abas sem `backdrop-filter` abaixo de 48rem (cor opaca do tema). O desfoque era redesenhado a cada quadro da rolagem.
- **Salvar publicação** sem recarregar (`data-save` em `_post.html`, tratado em `static/social.js`).
- Ainda por fazer (maior ganho restante): juntar as ~20 leituras avulsas do perfil (`social.profile`) e da página de grupo, a moldura da comunidade (`_community.html`) em uma leitura só, e carregar o MapLibre (1 MB) só quando o mapa aparece.
- **Medir a produção.** Com a conta do dono aberta, toda página devolve o cabeçalho `Server-Timing` (`app;dur=` tempo do servidor em ms e `db` com as idas ao banco remoto). Aparece na aba Rede do navegador; ninguém além do dono recebe. Na homologação (`HOMOLOGACAO=1`) qualquer conta aberta recebe, porque lá não há login do Google.

## Páginas de datas cristãs (`datas_cristas.py`)

- Temas em `journey_content.THEMES` cujo slug está em `datas_cristas.SEASONS`: Ano Novo, Quaresma (Quarta-feira de Cinzas), Sexta-feira Santa, Páscoa, Dia das Mães, Pentecostes, Corpus Christi, Dia do Pastor (Lei 14.970/2024, 2º domingo de junho), Dia dos Pais e Natal. A Páscoa sai do algoritmo anônimo gregoriano; as outras datas móveis contam a partir dela.
- Cada página abre (rota, índice, `/humor` e mapa do site) 30 dias antes da primeira vez que a data acontece a partir de `LAUNCH_DATE` (22/12/2026) e **não sai mais do ar**. Antes disso, 404.
- A data mais próxima (hoje ou nos próximos 30 dias) vai primeiro na lista de `/versiculos-sobre`, de `/humor` e de "Outros temas", com "Em breve: …" ou "Hoje é …". A página mostra a próxima ocorrência ("Páscoa de 2027: domingo, 28 de março").
- O agendador (`/loja/tarefas`) devolve em `datas_cristas` os endereços que abriram no dia. Não grava nada e não avisa ninguém.
- Testes: `tests/test_datas_cristas.py`.
## Aviso de páginas novas (IndexNow)

- `indexnow.py`: uma vez por dia (horário de Brasília), a rotina de `/loja/tarefas` avisa ao IndexNow (`https://api.indexnow.org/indexnow`, que repassa a Bing, Yandex, Seznam, Naver e outros) os endereços do sitemap que são novos ou mudaram. **O Google não usa o IndexNow**: para ele continuam o `sitemap.xml` e o Search Console. A resposta da rotina traz `"indexnow": {"enviadas", "pendentes"}` ou `{"pulado": motivo}`; nunca a chave.
- **Chave**: `INDEXNOW_KEY` (opcional) ou, sem ela, 32 hexadecimais derivados do `SECRET_KEY` (HMAC-SHA256 de um rótulo fixo; estável entre deploys e sem revelar o segredo). O buscador confere em `https://<domínio>/<chave>.txt` (`seo.indexnow_key`); qualquer outro `.txt` continua 404 e `/robots.txt` tem regra própria. Trocar o `SECRET_KEY` troca a chave, o que é normal: o buscador busca o arquivo de novo.
- **O que vai**: `seo.sitemap_entries()` dá `(caminho, versão)` de tudo o que está no sitemap (o `sitemap.xml` sai dela e é idêntico ao de antes). A versão muda com o conteúdo de trilhas, lições, livros, humores e temas; capítulos da Bíblia e páginas fixas só pelo endereço. O que já foi avisado fica como impressões curtas (12 hexadecimais) em `community_settings` (`indexnow_estado`, ~70 kB; `indexnow_dia` e `indexnow_falha` são pequenos). Fica no banco porque a Render gratuita apaga o disco (`APP_DATA_DIR`) a cada deploy e a cada vez que o serviço dorme; com arquivo, a primeira leva sairia de novo várias vezes por dia. Sem tabela nova.
- **Ritmo**: todas as páginas que não são da Bíblia (~600 hoje) e no máximo 2.000 da Bíblia por dia (`BIBLE_PER_DAY`), então os ~5 mil capítulos e aberturas entram em 3 dias; depois só o que for novo. No máximo 10.000 por pedido (limite do protocolo). 200/202 = aceito; outro código ou falha de rede deixa pendente, vai para o log como aviso e tenta de novo depois de 6 h.
- **Só na produção**: pulado com `HOMOLOGACAO=1`, `STAGING=1`, `IS_PULL_REQUEST=true` (prévia da Render), `PREVIEW=1`, sem `PUBLIC_BASE_URL` https, com endereço local ou com o provisório `*.onrender.com`. Nos testes só roda com `INDEXNOW_TEST` e com `requests.post` simulado (`tests/test_indexnow.py`). **Nunca foi chamado o IndexNow de verdade daqui.**
- Opcional: cadastrar o site no Bing Webmaster Tools mostra os envios e a indexação; o IndexNow não exige.
## Lembrete de leitura por e-mail (`reading_reminder.py`)

- Caixa "Me lembrar por e-mail quando eu passar 3 dias sem ler" em `/conta/privacidade#lembrete-leitura`. Desligada para todos, inclusive contas antigas; marcar grava a hora do aceite (`reading_reminders.consented_at`). Sair com um toque: `/lembrete-de-leitura/sair/<token>` (GET pergunta, POST apaga; sem CSRF, como os outros links de sair).
- Corre no agendador (`/loja/tarefas`, chave `lembrete_leitura`), só das 9h às 20h de Brasília, até 200 por rodada, pelo mesmo envio do Resend (`RESEND_API_KEY` + `PASSWORD_EMAIL_FROM`; na homologação nada sai).
- "Ler" = qualquer ação em `journey_events` (dia de Brasília) ou abertura no histórico de leitura (`library_history`, só de quem ligou o histórico). Visitas (`site_events`) não contam. Lido por último no dia D: o e-mail sai a partir de D+4 (três dias inteiros sem ler). Quem nunca leu conta a partir do aceite.
- No máximo um a cada 7 dias e um só por pausa (o próximo exige voltar a ler). Cada envio é reservado antes de sair; se o envio falha, a reserva volta e a rodada para.
- O e-mail leva ao próximo dia da trilha começada, senão ao último capítulo aberto na Bíblia, senão a `/hoje`. Tabela nova: SCHEMA_VERSION 51.

## Arrecadação das igrejas, etapa 2: base e políticas (`fundraising.py`)

- **Políticas versionadas** em `/ademir/arrecadacao/politicas` (só o dono do site; `/ademir/arrecadacao` abre nela até a visão geral existir). Cada gravação cria uma linha nova em `fund_policy_versions` com a política inteira em JSON, quem, quando e o motivo (obrigatório, 5+ letras). Nada é editado no lugar. `fundraising.policy(db)` devolve a versão em vigor (a de número maior; sem gravação, os padrões com `version=0`); `fundraising.policy_version(db, n)` devolve a versão que uma campanha guardou. Regra nova acrescentada depois entra com o padrão nas versões antigas.
- **Nasce desligado e sem taxa.** Não liga com a taxa vazia (`is_open` também confere). Recusa taxa (padrão ou por categoria) que leva a contribuição mínima inteira, ou que com a tarifa estimada do cartão deixa a igreja sem nada; teto de 90 dias menor que a meta da primeira campanha; mínimo acima do máximo; valores sugeridos fora da faixa; e outras combinações (`validate`). Uma tela aberta antes de outra gravação não sobrescreve a versão mais nova.
- **Tela**: grupos de regras como na maquete `final/ademir-politicas.html`, linha alterada marcada com o valor anterior, erro na própria linha, prévia em reais (contribuições exemplo no cartão: taxa, tarifa estimada, quanto chega à igreja e quanto chegava), simulador, histórico com comparação (`?comparar=N`) e barra de salvar com a lista das mudanças. Toda conta é do servidor: `static/fund_admin.js` só manda o formulário como prévia (`acao=previa&formato=json`) e aplica a resposta. Sem script, "Ver o que muda" faz o mesmo recarregando. CSS em `static/fund_admin.css` (fora do pacote de todo visitante).
- **Parar tudo** (`acao=parar`, motivo de 10+ letras e a palavra SUSPENDER): fica em `fund_settings` fora das versões e vale na hora. `fundraising.stopped(db)` diz desde quando, quem e por quê; `fundraising.accepting(db)` é a pergunta que as etapas de contribuição precisam fazer antes de abrir a folha ou a sessão da Stripe. Retomar apaga a marca. Tudo vai para `fund_audit`.
- **Equipe**: permissões novas `arrecadacao` e `tesouraria` (`staff.MONEY`), só em igrejas. O 'mod' antigo não ganha nenhuma das duas; a Administração pronta também não; papel pronto **Tesouraria** com as duas (só em igrejas que ainda não tinham papéis copiados). Só o responsável dá, tira ou edita papel com permissão do dinheiro.
- Tabelas novas `fund_settings`, `fund_policy_versions`, `fund_audit`: SCHEMA_VERSION 52. **Não conferido num navegador** (o ambiente desta etapa não tinha Chromium); a marcação e os textos foram testados pelo servidor.

## Arrecadação das igrejas, etapa 3: termos e assinatura (`fund_sign.py`)

- **Versões dos termos** em `/ademir/arrecadacao/termos` (só o dono do site): termo de adesão da igreja e termo da campanha. Um rascunho por tipo, com número (1.0, 1.1, 2.0), texto em Markdown simples (cláusulas com `## `, campos como `{igreja.nome}`; campo desconhecido é recusado), compromissos (um por linha, marcados um a um por quem assina), prévia com dados de exemplo e comparação com a versão em vigor. Publicar exige a revisão jurídica (nome do advogado e data, ou “sem revisão”, que a tela marca em vermelho e as telas de assinatura mostram como “Texto provisório: aguarda revisão de advogado”). O texto padrão começa com **TEXTO PROVISÓRIO** e depende de advogado. Publicada, a versão não muda mais: gatilhos em `fund_contract_versions` abortam mudança de texto, número, revisão e data, e a exclusão; a única mudança é virar “aposentada” quando a seguinte é publicada. Adesão pode pedir nova assinatura (`requires_reaccept`).
- **Hash**: `fund_sign.normalize` (NFC, `\n`, sem espaço no fim da linha) e SHA-256 do texto final, já com os campos preenchidos. A fotografia JSON do que se assina (igreja, política, versão, compromissos) também tem SHA-256.
- **Registro de evidências** `fund_signatures`, só inclusão: gatilhos abortam todo UPDATE e todo DELETE. Guarda texto assinado e hash, fotografia e hash, conta, nome, CPF cifrado (mais HMAC para busca e os 3 últimos números), cargo, base dos poderes, compromissos aceitos, nome digitado, como entrou (Google, Facebook, senha) e quando, código por e-mail (para onde, mascarado, e quando foi confirmado), IP, navegador, hora UTC e de Brasília, código de verificação `BB-ASS-XXXX-XXXX` e a corrente (`prev_hash` único, `row_hash = SHA-256(prev_hash + campos)`). `verify_chain()` aponta a primeira linha alterada; `/ademir/arrecadacao/assinaturas` mostra a corrente e exporta as evidências de cada assinatura em JSON (CPF mascarado).
- **Cifra do CPF sem a biblioteca cryptography**: fluxo HMAC-SHA256 com nonce aleatório e etiqueta HMAC (cifra e depois autentica), chaves derivadas de `FUND_CPF_KEY` ou, sem ela, da `SECRET_KEY`. Limite: construção montada aqui, sem auditoria; protege de quem lê o banco sem a chave. **Trocar a SECRET_KEY sem pôr a antiga em `FUND_CPF_KEY` deixa os CPFs guardados ilegíveis** (a corrente continua conferindo). Trocar por AES-GCM quando a dependência for aprovada (o prefixo `v1:` permite conviver).
- **`fund_sign.sign(db, user, ...)`** é o serviço das próximas etapas (termo da campanha, segunda chave, aditivos): confere conta com e-mail, entrada recente (`reauth_minutes` da política, padrão 10 min; `accounts.mark_sign_in` grava `auth_at`/`auth_via` na sessão em toda entrada; sessões antigas sem a marca contam como antigas), versão e hashes iguais aos da tela lida, dados de quem assina (CPF com dígito conferido, nome digitado igual ao nome), código de 6 números (10 min, 5 tentativas, novo só depois de 60 s, até 6 por hora; só o HMAC fica no banco) e, quando pedido, pessoa diferente (`forbid_users`). Erros viram `SignError` com o estado da maquete; só a tentativa errada do código é gravada.
- **Tela do termo de adesão** `/comunidade/g/<slug>/arrecadacao/adesao` (só o responsável pela página assina; o dono do site vê para conferir, sem assinar): resumo, texto com sumário e campos destacados, baixar o texto (`termo.txt`) e imprimir, compromissos, quem assina, entrada recente e código, nome digitado como assinatura. Todos os estados de erro da maquete. “Entrar de novo” guarda o que foi preenchido (CPF cifrado) em `fund_sign_drafts` por 24 h e volta para a tela. Em homologação (`STAGING=1`) nenhum e-mail sai e a tela mostra o código de teste. **Não está ligada a campanhas ainda** (etapas 5 e 6).
- **Comprovante** `/assinaturas/<id>` (quem assinou, tesouraria da igreja e dono do site), também por e-mail. **Verificação pública** `/assinaturas/verificar?codigo=`: confere a corrente até a assinatura e o elo seguinte, e mostra documento, versão, “Ana S., presidente” e data, sem CPF, IP, e-mail ou nome completo.
- **Tudo atrás da chave do módulo**: com a arrecadação desligada em /ademir, a tela de adesão, o texto e a verificação dão 404 para todos menos o dono do site.
- Tabelas novas `fund_contract_versions`, `fund_signatures`, `fund_sign_codes`, `fund_sign_drafts`: SCHEMA_VERSION 53. **Não conferido num navegador** (sem Chromium neste ambiente); marcação, textos e estados testados pelo servidor em `tests/test_fund_sign.py`.

## Arrecadação das igrejas, etapa 4: liberação da igreja e Stripe Connect (`fund_connect.py`)

- **Antes de começar** `/comunidade/g/<slug>/arrecadacao` (responsável pela página, equipe com `arrecadacao` ou `tesouraria`, e o dono do site para conferir): lista do que falta para receber, com quem resolve cada item, como a etapa 1 do assistente (`final/criar.html`): termo de adesão, pedido de liberação, análise da Bíblia de Bolso e conta na Stripe (com as pendências da Stripe em frases). Quem é da equipe vê o que falta e pode lembrar o responsável por e-mail, uma vez por dia (`/arrecadacao/avisar`). Atalho “Arrecadação” no painel da página. Com o módulo desligado, 404 para todos menos o dono do site.
- **Pedido de liberação** `/comunidade/g/<slug>/arrecadacao/liberar`: só o responsável (`groups.owner_id`; nem a equipe nem o dono do site pedem pela igreja). Pré-requisitos: termo de adesão em vigor assinado (`fund_sign`) e página com a idade mínima da política (`church_min_age_days`). Razão social, CNPJ com dígitos conferidos (aceita o alfanumérico), nome e e-mail de quem responde, declaração. Pendente ou recusado, pode corrigir e reenviar; liberado ou suspenso, só o dono do site muda (409).
- **Análise** `/ademir/arrecadacao/igrejas` (submenu com a contagem de pedidos): sinais da página (idade, membros confirmados, cultos, equipe, mesmo CNPJ em outra página), dados do pedido, termo assinado, contas na Stripe por ambiente. Aprovar (só com o termo em vigor assinado e com os dados que o dono viu: o formulário leva o instante do pedido), recusar e suspender com motivo de 10+ letras, reativar, modo de cobrança e “Conferir na Stripe agora”. Tudo em `fund_audit`; o responsável recebe e-mail de cada decisão (o sino fica para a etapa dos avisos).
- **Conta conectada**: uma em uso por igreja e por ambiente (índice único parcial em `fund_stripe_accounts`; a desautorizada fica aposentada e a seguinte usa outra chave de idempotência `fund-account-<ambiente>-<igreja>-<geração>`). Criada com `controller` (painel completo, tarifas pagas pela conta, perdas e coleta pela Stripe), `card_payments` e `transfers`, Pix pedido à parte (sem Pix a igreja recebe por cartão), CNPJ e razão social preenchidos, MCC 8661. Cadastro por Account Link com volta em `/arrecadacao/stripe/volta` (lê a conta na hora) e link vencido em `/arrecadacao/stripe/renovar`. No modo de política “aberto”, a igreja cadastra a conta enquanto a análise corre; no “convite” (padrão), só depois de liberada. Na homologação (`STAGING=1`), conta simulada, sem chamar a Stripe.
- **Cobrança direta pronta**: `billing._stripe(..., account="acct_...")` manda o cabeçalho `Stripe-Account`. O modo “cobrança com destino” (o do PR 75) fica guardado por igreja (`fund_accounts.charge_mode`), e `receiver(db, igreja, campaign)` aceita o da campanha quando ela existir.
- **`fund_connect.receiver(db, group_id, campaign=None)`** é a pergunta da etapa de contribuição: conta e modo só com a igreja liberada, adesão em dia e a conta do ambiente atual pronta (`charges_enabled` e cartão ativo; no modo com destino, também o repasse). Conta de teste nunca recebe em produção; simulada só na homologação. Não confere a chave do módulo nem o “Parar tudo” (`fundraising.accepting`).
- **Webhook** `POST /stripe/connect/webhook`: assinatura com qualquer um dos segredos de `STRIPE_CONNECT_WEBHOOK_SECRET` (separados por vírgula, para a troca), 5 minutos de tolerância, ambiente igual ao do servidor, conta conhecida e do mesmo ambiente (senão 400, nada gravado). `fund_events` guarda cada evento aplicado: repetido responde 204 sem reaplicar. `account.updated` e `capability.updated` atualizam o estado (um evento mais antigo que o estado guardado não volta o relógio); `account.application.deauthorized` aposenta a conta e avisa a igreja; quando a Stripe para os recebimentos ou surge pendência vencida, o responsável recebe e-mail.
- Corrigido junto: o `base.html` importa o ícone do site com o nome `icon`, e o import do pai vence o do filho, então os ícones das telas de termo, comprovante, verificação e políticas saíam vazios. As telas da arrecadação agora usam `icon as fsi` (e `faicon` nas políticas); teste confere que nenhuma tem `<path d="">`.
- Tabelas novas `fund_accounts`, `fund_stripe_accounts`, `fund_events`: SCHEMA_VERSION 54. Configuração: `STRIPE_CONNECT_WEBHOOK_SECRET` (ver `STRIPE-PRODUCAO.md`, passo 4b). **Nunca foi chamada a Stripe real daqui**; testes com a Stripe simulada em `tests/test_fund_connect.py`. **Não conferido num navegador** (sem Chromium neste ambiente).
