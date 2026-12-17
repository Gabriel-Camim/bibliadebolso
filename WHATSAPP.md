# Avisos e relatórios no WhatsApp

O site manda para o **seu** número: pedido pago, reembolso, estoque baixo e um relatório diário. Usa a API oficial
(WhatsApp Cloud API, da Meta). Código em `notify.py`; tela em `/ademir/notificacoes`.

## O que você faz (uma vez)
1. Em developers.facebook.com, crie um app do tipo "Empresa" e adicione o produto **WhatsApp**.
2. Em WhatsApp > Configuração da API, anote o **Phone number ID** (não é o telefone). A Meta dá um número de teste; para
   usar o seu, cadastre-o ali.
3. Em Configurações da empresa > Usuários do sistema, crie um usuário do sistema, dê acesso ao app e gere um **token
   permanente** com a permissão `whatsapp_business_messaging`. (O token temporário de 24 h serve só para teste.)
4. Na Render, defina (nunca no código): `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID`, `WHATSAPP_TO` (seu número com DDI e DDD,
   só dígitos, ex.: `5511999990000`). Se usar o número de teste da Meta, cadastre o seu número como destinatário permitido.
5. Em `/ademir/notificacoes`, clique em "Enviar mensagem de teste".

## Janela de 24 horas
Texto livre só chega se você escreveu para o número do site nas últimas 24 h. Para receber sempre, crie na Meta um
**modelo de mensagem** (categoria Utilidade) com UM texto variável no corpo, por exemplo `Aviso do site: {{1}}`, espere a
aprovação e defina `WHATSAPP_TEMPLATE=nome_do_modelo` (e `WHATSAPP_LANG`, se não for `pt_BR`).

## Relatório diário
Defina `CRON_TOKEN` e agende (cron da Render, ou qualquer agendador) uma chamada a
`https://SEU-DOMINIO/loja/tarefas` com o cabeçalho `X-Cron-Token: SEU_CRON_TOKEN` (de hora em hora para os lembretes,
e uma vez por dia com `?relatorio=1`). O token no cabeçalho não aparece nos registros de acesso. Essa mesma rotina envia e-mails pendentes e a fila de
avisos. O botão "Enviar relatório agora" faz o mesmo sob demanda.

## Como é seguro
- O aviso entra na fila na mesma transação do pagamento; se o WhatsApp cair, ele é reenviado (até 5 tentativas).
- Falha no WhatsApp nunca atrapalha o pedido nem o webhook da Stripe.
- O token só existe na variável de ambiente e nunca é impresso nem gravado.
