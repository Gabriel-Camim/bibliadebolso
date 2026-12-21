# Stripe em produção: checklist (nada disto foi ligado)

O site continua em **modo de teste**. Este roteiro é para o dia em que você decidir cobrar de verdade. Ordem sugerida:

1. **Conta Stripe ativada** para receber em BRL (dados da empresa/CPF, conta bancária, descrição na fatura).
2. **Planos de produção**. Preço e texto de teste e de produção são separados. Com a chave live no `.env`, abra `/ademir/checkout` (Essencial) e `/ademir/planos` (Plus/Pro), confira preço, créditos e margem e **publique** cada um. Enquanto não publicados, a vitrine não vende.
3. **Chaves**: no `.env` (só você mexe), troque `STRIPE_SECRET_KEY` por `sk_live_...` (ou uma chave restrita `rk_live_...` com permissão para Checkout Sessions, Subscriptions, Prices, Customers, Invoices e Billing Portal).
4. **Webhook de produção**: em Stripe > Desenvolvedores > Webhooks, endereço `https://SEU-DOMINIO/webhooks/stripe`, eventos de checkout, subscription, invoice, refund e dispute. Copie o `whsec_` novo para `STRIPE_WEBHOOK_SECRET`.
5. **Portal do cliente** (Configurações > Billing > Portal do cliente): permitir cancelar, trocar cartão e ver faturas. Para evitar downgrade que burle o saldo, deixe "trocar plano" desligado (o upgrade é feito pelo site).
6. **Domínio**: `PUBLIC_BASE_URL=https://SEU-DOMINIO` (https obrigatório), `SECRET_KEY` longa, banco persistente (Turso ou disco) e backup.
7. **E-mail**: domínio verificado no Resend (`RESEND_API_KEY`, `PASSWORD_EMAIL_FROM`) e `SUPPORT_EMAIL`.
8. **Custos reais**: confira em `/ademir/ia` o preço dos modelos e a cotação do dólar; em `/ademir/planos` ajuste taxa do cartão (Stripe Brasil costuma ser ~3,99% + R$ 0,39 por cartão, confirme no seu contrato) e o imposto com seu contador. Meta: margem de pior caso positiva em todos os planos.
9. **Texto legal**: termos, política de privacidade (já cita IA, voz e Stripe), política de cancelamento e reembolso (CDC, 7 dias para compra online) e dados do responsável (`CONTROLLER_NAME`, `PRIVACY_CONTACT`).
10. **Ensaio**: rode `python tools/preflight.py`, assine o Essencial com seu cartão, confira o recibo, o saldo em `/conta/plano`, faça um upgrade para Plus (cobrança proporcional), peça o reembolso no portal da Stripe e confira se o acesso é retirado. Só depois divulgue.

Pontos que só a Stripe real confirma (o código foi testado com respostas simuladas): criação do Price no upgrade, cobrança proporcional, `payment_behavior=error_if_incomplete` com cartão recusado, e o formato exato dos eventos de produção.
Nota fiscal e envio das chaves NFC continuam fora do sistema, como combinado.

## Arrecadação das igrejas (nada disto foi ligado)

O código está pronto, mas nunca falou com a Stripe Connect de verdade. O que só você pode fazer, nesta ordem:

1. **Converse com um contador e um advogado** antes de abrir: se a intermediação de contribuições pede algum registro ou contrato com as igrejas, como emitir nota da taxa e quais impostos incidem sobre ela. Peça também que revisem os trechos sobre contribuições em `/termos` e `/privacidade`.
2. **Ative o Connect** no painel da Stripe e preencha o perfil de plataforma. O site cria contas Express para as igrejas e recebe a taxa em cada cobrança. No perfil, a plataforma assume reembolsos e contestações. Confirme com a Stripe se arrecadação para igrejas é aceita na sua conta.
3. **Ligue o Pix** nas formas de pagamento da sua conta e das contas conectadas. O site pede o Pix para cada igreja; se a Stripe não liberar, ela ainda pode receber por cartão.
4. **Chave da Stripe**: se usar uma chave restrita (`rk_live_...`), ela também precisa de permissão para Connect (contas e links de cadastro), PaymentIntents e reembolsos.
5. **Webhook**: no mesmo destino `https://SEU-DOMINIO/webhooks/stripe`, com eventos da sua conta, confira se estes estão marcados:
   - `checkout.session.completed`
   - `checkout.session.expired`
   - `checkout.session.async_payment_succeeded`
   - `refund.created`, `refund.updated`, `refund.failed`
   - `charge.dispute.funds_withdrawn`, `charge.dispute.funds_reinstated`
6. **Defina a taxa** em `/ademir/arrecadacao`. Preencha a tarifa da Stripe conforme o seu contrato e veja a coluna "Sobra": a tarifa e as contestações saem do saldo do site. Enquanto a taxa estiver vazia, nada abre. Mudar a taxa depois só vale para campanhas novas.
7. **Ensaio com valor baixo**: libere uma igreja de confiança, complete o cadastro dela na Stripe, publique uma campanha e contribua uma vez com cartão e outra com Pix. Confira no painel da Stripe quanto foi para a igreja, a taxa e a tarifa. Depois reembolse pelo painel do site e veja se a parte da igreja e a taxa voltaram.
8. **Só então divulgue.** Antes de aprovar cada igreja, confira o CNPJ no site da Receita e se quem pede responde por ela.
