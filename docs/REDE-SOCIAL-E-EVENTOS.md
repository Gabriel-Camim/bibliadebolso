# Rede social cristã + aba Eventos

Desenvolvimento fora da produção. Nada daqui vai para a `main` sem aprovação do dono.

## Decisão de produto (17/dez)

- **Feed aberto no centro**, estilo Facebook. Grupos e páginas, trilhas em grupo, oração e eventos alimentam o feed.
- Proposta completa: documento "Rede social cristã: trilhas, oração e eventos" no projeto.

## Sprint 0 (esta branch)

- O trabalho da branch antiga `feature/rede-social-eventos` (igual a `archive/rede-social`) foi **portado arquivo por arquivo**
  para a main atual. A branch antiga não tem histórico em comum com a main e partia de 13/dez; mesclá-la apagaria trabalho novo.
- Módulos: `community.py` (chave geral, denúncias), `social.py` (feed, publicações, Amém, comentários, seguir, grupos e páginas),
  `events.py` (mapa MapLibre + OpenFreeMap, busca de endereço, presença, eventos online), `staging.py` (demonstração).
- **Perfil único**: a comunidade usa `user_profiles` (o mesmo de `/conta/perfil`). A tabela `profiles` da branch antiga deixou de existir.
  Ganhar um @ na comunidade não muda a visibilidade da conta; com perfil privado, a página da pessoa na comunidade mostra só nome e publicações.
- Tudo desligado para o público até o dono ligar em `/ademir/comunidade`.

## Demonstração local

```
STAGING=1 APP_DATA_DIR=/tmp/demo python app.py
```

Abra `/homologacao` e entre como o dono, a Ana, o Beto ou a Clara. Usa um banco SQLite descartável com dados de exemplo.
`STAGING=1` com banco Turso é recusado na inicialização, porque a demonstração entra como o dono com um toque.
É diferente de `HOMOLOGACAO=1`, que é o ambiente de ensaio do site inteiro.

## Mapa e endereços

- Mapa: OpenFreeMap (sem chave, sem custo, sem garantia de disponibilidade). Plano B: PMTiles do Brasil servido por nós.
- Endereço: Nominatim público aceita no máximo 1 busca por segundo e proíbe autocompletar; a busca roda só ao tocar em "buscar",
  passa pelo servidor com cache. `GEOCODER_URL` troca o servidor.

## Próximos sprints

1. Amizades e feed (feito): pedido e aceite, público de cada publicação, amigos de amigos com sugestões, bloqueio, avisos. Falta: regra para menores (o cadastro ainda não pede data de nascimento).
2. Grupos e páginas dentro do feed, com migração dos grupos de oração atuais.
3. Trilha em grupo: conversa do dia, progresso coletivo, marcos no feed.
4. Eventos: aba com mapa e lista, evento de grupo, lembrete, agenda (.ics).
5. Notificações e moderação: sino, e-mail opcional, painel, bloqueio, exportação de dados.
6. Acabamento, carga, SEO só de eventos públicos e beta fechado.
