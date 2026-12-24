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
- **SEO e offline**: `robots.txt`, `sitemap.xml`, canonical, página offline e service worker que só guarda arquivos estáticos. O `robots.txt` fecha aos buscadores as variações do gerador de cartões (`/cartao/<id>?estilo=...`, regra `Disallow: /cartao/*?`), mantendo abertas a página limpa `/cartao/<id>` e as imagens `/cartao/<id>.png?...` (`robots_guard.PATTERN_RULES`; testes em `tests/test_robots_cartao.py`).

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

## Posição no Google (Search Console) — `search_console.py`

- Toda **segunda** (Brasília) o relatório diário do WhatsApp ganha a seção 📈 Posição no Google: últimos 7 dias com dados completos (termina 3 dias antes de hoje, porque o Search Console fecha os números com 2 a 3 dias de atraso) contra os 7 dias anteriores — cliques, impressões, posição média, as 3 buscas que mais trouxeram cliques e as buscas acompanhadas (`WATCH`: salmo 91, salmo 23, versículo do dia, bíblia online, versículos sobre ansiedade, versículos para o ano novo), com posição, cliques e ↑/↓. **↑ = melhorou** (para a posição, ↑ quer dizer que o site subiu: número menor). Busca com e sem acento conta junto. O mesmo quadro aparece em `/ademir/metricas` (guardado 6 h; falha, 10 min). Nada vai para os usuários. Na segunda o relatório pode passar de 900 caracteres (limite do modelo do WhatsApp): aí sai em mais de uma mensagem, a partir da segunda marcada "(2/3)" (`notify._parts`); a ordem é diário, mapa do site, posição no Google e visitas do Google.
- Sem chave: "falta ligar o Search Console". Qualquer erro vira uma linha curta e o relatório sai igual (pedidos com tempo de 3 s + 8 s, as três consultas em paralelo, teto de 20 s).
- Variáveis na Render: `GSC_SERVICE_ACCOUNT_JSON` (conteúdo do arquivo JSON da chave; também aceita o arquivo em base64) e, opcional, `GSC_SITE` (padrão `sc-domain:bibliadebolso.com`; se a propriedade for do tipo "prefixo do URL", use `https://bibliadebolso.com/`).

Como ligar (uma vez):
1. Em https://console.cloud.google.com escolha (ou crie) um projeto. Em **APIs e serviços > Biblioteca**, procure **Google Search Console API** e clique em **Ativar**.
2. Em **IAM e administrador > Contas de serviço**, **Criar conta de serviço** (nome: `relatorio-search-console`). Não precisa dar papel nenhum no projeto; conclua.
3. Abra a conta criada > aba **Chaves** > **Adicionar chave > Criar nova chave > JSON**. Um arquivo `.json` é baixado. Guarde-o só com você.
4. Copie o e-mail da conta de serviço (termina em `.iam.gserviceaccount.com`).
5. No Search Console (https://search.google.com/search-console), abra a propriedade **bibliadebolso.com** > **Configurações > Usuários e permissões > Adicionar usuário**, cole o e-mail e escolha a permissão **Restrito** (só leitura, já basta para os relatórios de desempenho). Só um proprietário da propriedade consegue adicionar.
6. Na Render, no serviço do site > **Environment**, crie `GSC_SERVICE_ACCOUNT_JSON` e cole o conteúdo inteiro do arquivo JSON. Salve (a Render reinicia o site).
7. Para conferir sem esperar a segunda: abra `/ademir/metricas` e veja o quadro "Posição no Google".

Se der "HTTP 403", o e-mail da conta de serviço não foi adicionado à propriedade (ou foi em outra propriedade; confira `GSC_SITE`). Se o Google Cloud não deixar criar a chave JSON, a organização bloqueia chaves de conta de serviço (política `iam.disableServiceAccountKeyCreation`); crie o projeto numa conta pessoal do Google. Não testado contra o Google de verdade daqui: só com respostas simuladas (`tests/test_posicao_google.py`).

## Saúde do mapa do site (relatório de segunda)

- Às segundas, o relatório diário do WhatsApp ganha a linha `🩺 Mapa do site: N páginas conferidas, todas ok` (ou `X com problema` e até 5 linhas como `· /biblia/XYZ/3: erro 500`, `· /humor/x: lenta (3,2 s)`, `· /p: sem descrição`, `redireciona para /y`, `canônico aponta para /z`). O sitemap deve listar só endereços finais e canônicos, então redirecionamento e canônico diferente também contam como problema; lenta = mais de 2 s.
- Quem roda: só o agendador (`/loja/tarefas?relatorio=auto` ou `=1`, `shop._sitemap_health`), só às segundas (hora de Brasília, `shop._brt_today`) e só com o WhatsApp configurado (nunca na homologação). O botão "relatório" do painel não confere nada. Se o envio falhar, a rotina seguinte do mesmo dia reaproveita o resultado (guardado na memória do processo). Uma falha na conferência vira a linha "a conferência falhou (Erro)" e o relatório sai assim mesmo. A resposta JSON da rotina só traz números (`mapa_do_site`), porque aparece no log público do GitHub.
- Como confere (`seo.check_sitemap`): abre as páginas de `seo.sitemap_paths()` (a mesma lista do `sitemap.xml`) por dentro, com `app.test_client()`, como visitante sem conta: sem rede, sem banda da hospedagem. Cada página leva `DNT`/`Sec-GPC` e a marca `biblia.health_check` no pedido, que `telemetry.record_event` e `core.record_reading` respeitam (não vira visita em `site_events` nem leitura em `daily_metrics`).
- Tempo: 20 s por rodada (`HEALTH_BUDGET`; o curl do agendador desiste em 90 s). Toda rodada abre as páginas principais; depois segue de onde a rodada anterior parou, primeiro fora da Bíblia (até metade do tempo) e depois capítulos e aberturas da Bíblia. O ponto de parada fica em `shop_settings`, chave `sitemap_health_cursor` (`"fora,bíblia"`), então o mapa inteiro é coberto em algumas semanas qualquer que seja a velocidade do servidor. Aqui (PC de desenvolvimento) 20 s cobrem ~2.300 das 5.586 páginas; a Render gratuita é bem mais lenta, então lá a volta completa deve levar mais semanas. Testes: `tests/test_saude_mapa.py`.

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

## Cartão do versículo (`verse_card.py`, `card_backgrounds.py`)
- Formatos: conversa 4:5, status 9:16 (texto longe das faixas do WhatsApp) e quadrado 1:1. Versículo que não cabe vira 2 ou mais cartões ("1 de 2"), nunca cortado.
- Fundos: os 4 clássicos, 6 cores e degradês (`cor-vinho`...) e 6 famílias desenhadas por código com 12 variações (`colinas-3`...). A guarda de leitura (`card_backgrounds.guard`) escolhe letra clara ou escura e põe véu atrás do texto até passar de 4,5:1. Desenhos saem em JPEG; o resto em PNG (nunca WebP: o WhatsApp do Android vira figurinha).
- Endereço curto: cada escolha (versículo, fundo, formato) vira uma receita em `card_recipes` com código de 5 letras; o cartão leva `bibliadebolso.com/c/<código>` no rodapé e `/c/<código>` é a página de quem recebe (noindex, conta a abertura e marca a origem `cartao`). Robôs não criam receitas.
- Imagens (`/cartao/<id>.png|jpg` e `/c/<código>.png|jpg`) não tocam na sessão (`core.SESSIONLESS_ENDPOINTS`), para a Cloudflare guardar.
- Funil em `/ademir/metricas` (`metrics.card_funnel`): abriu, trocou fundo e formato, mexeu no texto, usou foto, baixou, compartilhou, voltou por um cartão, contas novas.
- Editor em abas (Texto, Fundo, Formato, Trecho). As escolhas do Texto (`verse_card.options`: letra, tamanho, alinhamento, cor, destaque, assinatura) e o trecho (`ate`) entram na receita só quando diferem do padrão, então o cartão sem mudanças mantém a receita e a imagem de antes. A prévia é a própria imagem do servidor.
- Formatos também Tela do celular (1080x2340) e Telão (1920x1080, margem própria em `FORMATOS[...]["margin"]`).
- Cor da letra: só as de `legible_colors` (4,5:1 no fundo); assinatura limpa por `clean_signature` (sem link, e-mail, telefone) e nunca passa para o "Fazer o meu" de quem recebe.
- Sua foto: `cartao-foto.js` monta o cartão no aparelho (foto nunca enviada) sobre a camada de texto transparente de `/c/<código>/camada.png`.
- Modelos (`card_templates`, até 3 por conta): guardam o jeito do cartão, não o versículo.
- Cartão de hoje (`verse_card.daily_cards`, `static/cartao-dia.js`): no /hoje, status e papel de parede com o fundo desenhado do dia (`daily_style`, igual para todos), miniatura por `?mini=1`. A receita fica na memória do processo; `prerender_daily` deixa status, tela e retrato prontos.
- Coleções (`/cartoes`, `/cartoes/<tema>`): cartões prontos das datas de `journey_content.THEMES` já abertas (`datas_cristas.published`), com o fundo de `FUNDO_DO_TEMA`, pelo endereço do versículo (sem receita). No sitemap vão as coleções e a página de cartão dos versículos da lista do versículo do dia, com `<image:image>` (`seo.sitemap_images`). A saúde do mapa conta como robô e não cria receitas.
- Acervo de artes (`card_art.py`, `/ademir/cartoes/fundos`): nada é gerado. O dono busca em acervos abertos (The Met, Art Institute of Chicago, Wikimedia Commons; Pixabay com `PIXABAY_API_KEY`) e só entram licenças com uso comercial livre e sem obrigação de crédito ou de compartilhar igual (domínio público, CC0, licença Pixabay). Cada arte guarda a ficha (origem, autor, licença), fica pendente até o dono aprovar e vai para o R2 (`object_store.py`, pasta `cartoes/fundos/` do bucket dos áudios), porque o disco da Render some a cada deploy. Aprovadas viram o estilo `arte-<id>` (JPEG, véu da guarda de leitura), aparecem no gerador em rodízio por versículo (`card_art.rotation`) e com crédito; a ficha pública fica em `/cartoes/creditos`.
- WhatsApp do versículo do dia com o cartão de hoje no cabeçalho: pronto, mas desligado. Liga com `VERSE_WHATSAPP_IMAGE=1`, só depois de a Meta aprovar um modelo com cabeçalho de imagem (o WhatsApp do versículo em si já depende de `VERSE_WHATSAPP=1`). Cada mensagem de modelo é cobrada pela Meta.
- E-mail do versículo do dia: leva o cartão de hoje em retrato (`daily_mail_image`) por endereço absoluto, num HTML simples com o texto junto (`verse_mail.compose`). Se o desenho falhar, sai só o texto.
