# Instruções para o Claude neste projeto

Site em Flask (templates em `templates/`, CSS e JS puros em `static/`). Leia `README-CLAUDE.md` para rodar e testar.

## Skills que devem ser usadas sempre

- **find-skills** (`.claude/skills/find-skills`): antes de começar uma tarefa nova, procure se existe uma skill pronta para ela (`npx skills find <assunto>`). Se o site skills.sh estiver bloqueado pela rede, procure no GitHub.
- **design-taste-frontend** (plugin `taste-skill`, de Leonxlnx/taste-skill): use em todo trabalho de interface, página nova ou revisão visual. Critique primeiro o problema maior; não invente selos, números ou promessas.
- **agent-browser** (plugin `agent-browser`, de vercel-labs/agent-browser): use para abrir o site local, ler a árvore de acessibilidade (`agent-browser snapshot -i`), clicar e tirar capturas. Instale com `npm i -g agent-browser`. Se já houver Chromium na máquina, aponte `AGENT_BROWSER_EXECUTABLE_PATH` para ele em vez de baixar outro.

Os dois plugins ficam em `.claude/settings.json`; o Claude Code pede para instalá-los quando abre a pasta.

## Regras de CSS

- `static/core.css` e `static/night-all.css` são pacotes gerados. Edite `site.css`, `accounts.css`, `tutorial.css`, `journey.css`, `subtons.css` (profundidade e subtons nos três temas, carregado depois do CSS da página), `night.css` e `night-fixes.css`, depois rode `python assets_build.py` (o app também regrava ao iniciar).
- Confira as mudanças visuais em 390px (celular), 1024px, 1280px e 1440px, nos temas dia, sépia e noite.
- Testes: `python -m pytest tests -q`.

## Regras de segurança dos templates

- O site envia uma política de conteúdo (CSP). Não escreva `onclick=`, `onsubmit=` nem outro `on...=` em HTML: use os atributos `data-confirm`, `data-print`, `data-scroll-to`, `data-open-details`, `data-select-all` (tratados em `static/site.js`).
- Todo `<script>` embutido precisa de `nonce="{{ csp_nonce() }}"`. Scripts novos de preferência em arquivo próprio em `static/`.
