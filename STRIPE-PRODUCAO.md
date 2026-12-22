# Stripe em produção: checklist (nada disto foi ligado)

O site continua em **modo de teste**. Este roteiro é para o dia em que você decidir cobrar de verdade. Ordem sugerida:

1. **Conta Stripe ativada** para receber em BRL (dados da empresa/CPF, conta bancária, descrição na fatura).
2. **Planos de produção**. Preço e texto de teste e de produção são separados. Com a chave live no `.env`, abra `/ademir/checkout` (Essencial) e `/ademir/planos` (Plus/Pro), confira preço, créditos e margem e **publique** cada um. Enquanto não publicados, a vitrine não vende.
3. **Chaves**: no `.env` (só você mexe), troque `STRIPE_SECRET_KEY` por `sk_live_...` (ou uma chave restrita `rk_live_...` com permissão para Checkout Sessions, Subscriptions, Prices, Customers, Invoices e Billing Portal).
4. **Webhook de produção**: em Stripe > Desenvolvedores > Webhooks, endereço `https://SEU-DOMINIO/webhooks/stripe`, eventos de checkout, subscription, invoice, refund e dispute. Copie o `whsec_` novo para `STRIPE_WEBHOOK_SECRET`.
4b. **Arrecadação das igrejas (Connect)**: ative o Connect na conta Stripe e crie um segundo destino de webhook do tipo "Contas conectadas", endereço `https://SEU-DOMINIO/stripe/connect/webhook`, com os eventos `account.updated`, `capability.updated` e `account.application.deauthorized` (as etapas de contribuição acrescentam os de pagamento). Copie o `whsec_` para `STRIPE_CONNECT_WEBHOOK_SECRET`. Confirme com a Stripe Brasil: conta conectada com painel completo para igreja (associação religiosa com CNPJ), Pix em conta conectada e cobrança direta.
5. **Portal do cliente** (Configurações > Billing > Portal do cliente): permitir cancelar, trocar cartão e ver faturas. Para evitar downgrade que burle o saldo, deixe "trocar plano" desligado (o upgrade é feito pelo site).
6. **Domínio**: `PUBLIC_BASE_URL=https://SEU-DOMINIO` (https obrigatório), `SECRET_KEY` longa, banco persistente (Turso ou disco) e backup.
7. **E-mail**: domínio verificado no Resend (`RESEND_API_KEY`, `PASSWORD_EMAIL_FROM`) e `SUPPORT_EMAIL`.
8. **Custos reais**: confira em `/ademir/ia` o preço dos modelos e a cotação do dólar; em `/ademir/planos` ajuste taxa do cartão (Stripe Brasil costuma ser ~3,99% + R$ 0,39 por cartão, confirme no seu contrato) e o imposto com seu contador. Meta: margem de pior caso positiva em todos os planos.
9. **Texto legal**: termos, política de privacidade (já cita IA, voz e Stripe), política de cancelamento e reembolso (CDC, 7 dias para compra online) e dados do responsável (`CONTROLLER_NAME`, `PRIVACY_CONTACT`).
10. **Ensaio**: rode `python tools/preflight.py`, assine o Essencial com seu cartão, confira o recibo, o saldo em `/conta/plano`, faça um upgrade para Plus (cobrança proporcional), peça o reembolso no portal da Stripe e confira se o acesso é retirado. Só depois divulgue.

Pontos que só a Stripe real confirma (o código foi testado com respostas simuladas): criação do Price no upgrade, cobrança proporcional, `payment_behavior=error_if_incomplete` com cartão recusado, e o formato exato dos eventos de produção.
Nota fiscal e envio das chaves NFC continuam fora do sistema, como combinado.
