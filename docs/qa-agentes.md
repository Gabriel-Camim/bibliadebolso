# Equipe de QA da Bíblia de Bolso

Dez [perfis de projeto do Codex](https://learn.chatgpt.com/docs/agent-configuration/subagents), todos com `gpt-6.3-astra` explícito. Eles são chamados pelo coordenador da sessão. A presença dos perfis no repositório não inicia processos nem adiciona agendamento, workflow de CI, credenciais ou deploy.

## Rodar a primeira revisão

1. Abra esta branch no Codex Desktop/CLI e verifique se **GPT-6.3 Astra** está disponível na sessão. Não troque de modelo em silêncio se a conta recusar. O reconhecimento/execução dos perfis depende da versão e conta do Codex.
2. Selecione permissões de **somente leitura** no agente principal, use um checkout limpo, sem segredos e sem acesso externo; desabilite conectores/MCP para a sessão. Na CLI, use `codex --sandbox read-only --ask-for-approval never` (mantenha rede desabilitada no sandbox). Os perfis herdam as permissões do principal; o texto do perfil não cria um sandbox próprio.
3. Envie o pedido abaixo. Para uma passagem rápida de PR, acione só os perfis relacionados ao diff. Para uma passagem completa, use todos em ondas de até cinco, respeitando o limite real da sessão.

> Rode a equipe de QA em modo somente leitura. Revise o diff indicado ou os últimos commits de main. Acione cada um dos 10 perfis qa-* uma única vez em até duas ondas de cinco, respeitando o limite disponível; não substitua por outro modelo. Espere todos, elimine duplicatas e me entregue um relatório privado P0–P3 com evidência e arquivo:linha. Separe achados sustentados pelo código, suspeitas que exigem teste isolado e melhorias. Liste quem concluiu, quem falhou e o que não pôde ser testado. Sem alterações, rede, GitHub writes, compras, dados reais, varredura ou deploy.

| Perfil | Especialidade |
| --- | --- |
| `qa-leitura-nfc` | Leitura bíblica, chegada pelo NFC, busca e compartilhamento |
| `qa-loja-checkout` | Loja NFC, carrinho, frete, pedidos e atacado |
| `qa-pagamentos-premium` | Assinatura, faturas, estornos e concessão de Premium |
| `qa-social-moderacao` | Comunidade, stories, amizades, eventos e moderação |
| `qa-ia-voz` | Estudo com IA, contexto, voz, cotas e fallbacks |
| `qa-seguranca-privacidade` | Auditoria defensiva estática de controles e privacidade |
| `qa-desempenho-backend` | Desempenho de Flask, consultas, cache e trabalho por requisição |
| `qa-velocidade-frontend` | Velocidade percebida, renderização, mídia e cache no navegador |
| `qa-ux-ui` | Interface, acessibilidade e consistência de fluxos |
| `qa-mobile-first` | Mobile-first: menus, toque, câmera, scroll e estados responsivos |

## Fluxo de revisão contínua

Comece com uma rodada por PR grande ou antes de liberar uma versão, não dez rodadas por commit. O coordenador repassa só achados confirmados ou próximos testes, deduplica pelo arquivo/regra e mantém suspeitas fora da lista de correções obrigatórias. P0 = fluxo vital parado ou risco confirmado de dados; P1 = fluxo crítico afetado; P2 = regressão localizada; P3 = melhoria. Só o mantenedor decide o que vira issue, tarefa do Claude ou PR. Nenhum perfil pode publicar sozinho.

A passagem padrão é estática. Teste visual real, NFC físico, carga, assinaturas de sandbox ou fluxos com conta exigem uma sessão controlada e isolada, sem dados reais e com integrações simuladas. Achados de segurança são tratados só por revisão defensiva estática e em canal privado, sem exploração.
