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
   só dígitos, ex.: `5511999990000`; para vários administradores, separe por vírgula: `5511999990000,5521988887777`). Se usar o número de teste da Meta, cadastre o seu número como destinatário permitido.
5. Em `/ademir/notificacoes`, clique em "Enviar mensagem de teste".

## Janela de 24 horas
Texto livre só chega se você escreveu para o número do site nas últimas 24 h. Para receber sempre, crie na Meta um
**modelo de mensagem** (categoria Utilidade) com UM texto variável no corpo, por exemplo `Aviso do site: {{1}}`, espere a
aprovação e defina `WHATSAPP_TEMPLATE=nome_do_modelo` (e `WHATSAPP_LANG`, se não for `pt_BR`).

## Agendador e relatório diário
O arquivo `.github/workflows/agendador.yml` chama `/loja/tarefas` de hora em hora, com o token no cabeçalho
`X-Cron-Token`, e pede o relatório uma vez por dia, às 8h de Brasília. Essa rotina também envia e-mails pendentes,
lembretes de eventos e de oração e a fila de avisos. Para ligar, defina `CRON_TOKEN` na Render e o segredo `CRON_TOKEN`
no GitHub (mesmo valor). O botão "Enviar relatório agora" faz o relatório sob demanda.

## Como é seguro
- O aviso entra na fila na mesma transação do pagamento; se o WhatsApp cair, ele é reenviado (até 5 tentativas).
- Falha no WhatsApp nunca atrapalha o pedido nem o webhook da Stripe.
- O token só existe na variável de ambiente e nunca é impresso nem gravado.

## Versículo do dia para os leitores (desligado por padrão)
Quem quiser marca em **Conta > Privacidade > Versículo do dia** a hora (Brasília) e o canal: e-mail, WhatsApp ou os
dois. Nada vem marcado, e cada mensagem traz um link para parar de receber. O envio sai pelo mesmo agendador de
`/loja/tarefas`, uma vez por dia por pessoa (o dia é marcado antes de enviar, então nunca sai duas vezes). Código em
`verse_mail.py`.

O e-mail já funciona. O WhatsApp só aparece na tela e só envia quando estas variáveis existem na Render:
- `VERSE_WHATSAPP=1` (a chave; sem ela nada muda);
- `WHATSAPP_VERSE_TEMPLATE=nome_do_modelo` e, se não for `pt_BR`, `WHATSAPP_VERSE_LANG`;
- o mesmo `WHATSAPP_TOKEN` e `WHATSAPP_PHONE_ID` dos avisos da loja.

Antes de ligar:
1. **Número próprio.** O número de teste da Meta só entrega para até 5 destinatários cadastrados à mão. Para os
   leitores, registre um número seu na conta do WhatsApp Business, com nome de exibição aprovado.
2. **Modelo.** Crie um modelo com três variáveis no corpo, nesta ordem: `{{1}}` referência, `{{2}}` texto do
   versículo, `{{3}}` link para sair. As variáveis não podem ficar no começo nem no fim. Exemplo:
   `Bom dia! O versículo de hoje é {{1}}: “{{2}}”. Para não receber mais, toque em {{3}} quando quiser.`
   Um conteúdo diário que a pessoa assinou costuma ser classificado pela Meta como **Marketing**, que é a categoria
   mais cara.
3. **Custo.** A Meta cobra cada mensagem de modelo entregue. Multiplique o número de pessoas que marcaram WhatsApp
   pelo preço do modelo no Brasil, por dia, antes de ligar.

Se a pessoa trocar o celular da conta, o aceite do número antigo é apagado e ela precisa marcar de novo.
