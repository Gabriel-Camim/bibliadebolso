# Melhor Envio: ligar de verdade (passo a passo)

O site cota frete no checkout, compra a etiqueta e rastreia. O acesso dura 30 dias e é renovado sozinho (a renovação vale 45 dias).

## 1. Conta e aplicativo
1. Conta de produção em melhorenvio.com.br (pessoa física), com os documentos enviados: comprovante de endereço, documento com foto e selfie com o documento.
2. Menu **Integrações > Área Dev > Cadastrar aplicativo**. Preencha:
   - Nome: Bíblia de Bolso (loja)
   - Site: https://bibliadebolso.com
   - E-mail de suporte e técnico: o seu
   - URL de retorno (callback): `https://bibliadebolso.com/ademir/loja/melhorenvio/retorno`
   - Descrição: cotação de frete, compra e impressão de etiquetas e rastreio de uma loja própria.
3. Guarde o **Client ID** e o **Secret** (o secret nunca vai em chat, e-mail nem arquivo: só na Render).

## 2. Na Render (variáveis do serviço)
- `MELHOR_ENVIO_CLIENT_ID` e `MELHOR_ENVIO_CLIENT_SECRET`
- `MELHOR_ENVIO_ENV` = `production` (sem isso o site usa o sandbox)
- `MELHOR_ENVIO_CONTACT` = e-mail técnico (aparece no User-Agent)
- `MELHOR_ENVIO_WEBHOOK_SECRET` = segredo do aplicativo, se for usar os avisos de envio

## 3. No admin do site
1. `/ademir/loja/configuracao`: preencha CEP de origem, medidas e peso da caixa, dados do remetente (CPF/CNPJ, telefone, endereço) e marque "Usar cotação real no checkout".
2. Toque em **Conectar ao Melhor Envio**, autorize e volte. O painel passa a mostrar "Conectado" e até quando vale.
3. Faça uma cotação no checkout com um CEP real e confira os valores contra o painel do Melhor Envio.
4. Antes do primeiro pedido real: saldo na carteira do Melhor Envio (a compra da etiqueta debita dela) e CPF/CNPJ do destinatário (o site pede na hora da etiqueta).

## Se parar de cotar
O checkout volta sozinho para a tabela por estado. No admin, veja o estado da conexão: se disser que venceu, toque em "Conectar de novo".
