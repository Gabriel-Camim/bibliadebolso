# Rede social cristã + mapa de eventos (branch `feature/rede-social-eventos`)

Desenvolvimento em homologação. Nada daqui vai para a `main` (produção) até ser aprovado.

## Escopo

1. **Rede social cristã**: perfil público opcional, seguir pessoas, feed, publicações (texto + versículo), curtir (“Amém”), comentar, pedidos de oração, denúncia e moderação.
2. **Mapa de eventos**: mapa visual para criar e descobrir eventos (cultos, estudos, encontros) por localização, com data, descrição, organizador e confirmação de presença.

## Princípios

- Tudo **desligado por padrão** (chave no Admin), como as doações.
- **Privacidade primeiro (LGPD)**: perfil e localização são opt-in; local exato do evento só aparece para quem confirmou presença, a critério do organizador; nunca guardar localização do usuário.
- **Moderação desde o dia 1**: denunciar, ocultar, bloquear, fila no Admin, limites de publicação por pessoa.
- Menores de idade: sem mensagens diretas e sem perfil público por padrão.
- Mudanças de banco **sempre** com bump de `SCHEMA_VERSION` (app.py).

## Decisões em aberto (a combinar)

- Provedor de mapa (MapLibre + OpenStreetMap = sem custo por acesso; ou Google Maps).
- Geocodificação de endereço (busca de CEP/endereço).
- Quem pode criar evento (qualquer conta, só contas verificadas, igrejas cadastradas).
- Perfil de igreja/organização.

## Etapas

1. Base: tabelas, blueprint, flag no Admin, perfil.
2. Feed e publicações, curtidas, comentários, denúncia/moderação.
3. Eventos: criar/editar, lista, página do evento, presença.
4. Mapa visual: pins, busca por área, criar evento clicando no mapa.
5. Notificações, e-mails, SEO das páginas públicas, testes e carga.
