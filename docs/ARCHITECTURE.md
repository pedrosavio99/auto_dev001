# Arquitetura do AutoDev

Este documento é para **pessoas e agentes** que vão ler, consertar ou estender o AutoDev. Leia em ordem na primeira vez; depois use a tabela
["Quero mexer em..."](#quero-mexer-em) como índice.

## A ideia em quatro linhas

1. O **código** decide e verifica (escolhe a tarefa, roda os testes, lê o resultado, faz o merge). O **modelo** só edita arquivos num worktree descartável.
2. Nada está "pronto" sem prova física: teste rodado, contagem lida do runner, evidência em disco.
3. O que nenhum modelo pode esquecer vira **regra imutável** instalada por código (feedback, erros visíveis, base de UI).
4. Tudo que o AutoDev sabe fica em **arquivos legíveis** (`tasks.json`, `events.jsonl`, `memory.jsonl`, `requirements.json`): quem retoma lê o disco, não a conversa.

## As camadas

O pacote `autodev/` tem sete pastas. **Uma pasta só importa as de cima da lista** (as de índice menor). `tests/test_architecture.py` faz essa regra
valer: ele falha se alguém importar para cima, criar ciclo, deixar um módulo sem docstring ou crescer um arquivo além de 700 linhas.

```
  app         o painel ao vivo (servidor local + tela)      ← apresentação; ninguém a importa (só o cli)
  delivery    release, pacotes de download, `autodev play`  ← levar o AutoDev e os produtos às pessoas
  workflow    o laço: planejar, construir, verificar, avaliar, supervisionar
  quality     medir o produto rodando + regras imutáveis
  knowledge   memória, aprendizado, diagnóstico, contexto
  engines     quem responde: modelos, chaves, cotas, custo
  core        projeto, store, verify, edição: não importa ninguém
```

Fora das camadas: `paths.py` (onde as coisas ficam no disco; qualquer um pode importar) e `cli.py` (o ponto de entrada; importa de todas).

Dependência permitida: `core ← engines ← knowledge ← quality ← workflow ← delivery ← app`. Exemplo: `workflow/runner.py` pode importar `quality/uxtasks.py`; o
contrário nunca. Quando você sentir vontade de importar "para cima", o código está na camada errada ou falta uma interface (um *gancho* que o de cima
registra no de baixo; veja `engines/pings.ON_CHANGE`, `engines/base.recovery_probe` e `core/store.LESSON_LISTENERS`).

## Mapa dos módulos

Gerado das docstrings: para mudar uma linha, mude a docstring do módulo e rode `autodev map --write`. Um teste falha se este bloco ficar velho.

<!-- MAPA:INICIO (gerado por `autodev map`; não edite à mão) -->

**Raiz do pacote** (`autodev/`)

- `cli.py` — CLI: autodev init|plan|run|do|study|status|dashboard|tasks|verify|retry|drop|use
- `paths.py` — Onde as coisas ficam no disco.

**`core/`** — NÚCLEO — as peças que todo o resto usa e que não conhecem nenhuma outra camada.

- `assets.py` — Validação de arquivos baixados POR FORMATO (cabeçalho/estrutura), nunca pela palavra do modelo.
- `editing.py` — Edição de arquivo para modelo fraco: a troca tolera diferença de espaço/indentação (como o Codex e o Aider), o erro mostra o trec…
- `project.py` — Projeto = pasta com `autodev.json`.
- `store.py` — Estado em arquivos JSON legíveis: tasks.json, events.jsonl, status.json (+ lessons.md).
- `testcheck.py` — Confere por CÓDIGO o teste que o tester escreveu: vermelho válido (não é erro de sintaxe nem import inventado) e não frágil.
- `toolchain.py` — FERRAMENTAS DO AMBIENTE: o app aberto pelo ícone não lê o `.bashrc`, então enxerga o `node` velho do sistema e não o do nvm.
- `verify.py` — Verificação física: roda os comandos, lê contagens do próprio runner, grava evidência.

**`engines/`** — MOTORES — quem responde: modelos de IA, chaves, cotas, custo.

- `agent.py` — PORTA ÚNICA DOS MOTORES: monta a cadeia de modelos (reservas, cota, Gemini desligado), escolhe quem responde e repete com polític…
- `base.py` — Base comum dos motores: o resultado de uma chamada (`AgentResult`), a classificação de falha de infraestrutura (cota/modelo/rede)…
- `credits.py` — CRÉDITOS À VISTA: uma linha por motor na barra lateral, com o número que importa de cada um (o do DeepSeek em destaque: é dinheir…
- `keyvault.py` — Cofre de leitura: ver, copiar e BAIXAR todas as chaves que o dono colou (Claude, DeepSeek, SenseNova, Groq).
- `modelmem.py` — MEMÓRIA DE ACERTOS: o AutoDev lembra QUAL modelo acertou QUAL tarefa e escolhe por dinheiro, não por palpite.
- `pings.py` — PINGS: verificação ATIVA de cota.
- `runopts.py` — OPÇÕES DE EXECUÇÃO (globais): "continuar sem parar até a cota acabar".
- `usage.py` — USO DO AGY (semanal): o que o AutoDev consumiu e quando cada modelo sem cota volta — tudo lido de dados REAIS.
- `claude/` — Motor Claude (opcional): o Claude Code desta máquina via `claude -p` (`claudemotor`: assinatura ou chave, teto diário) e o agente…
  - `claude_agent.py` — CLAUDE CODE COMO MOTOR: o Claude do AutoDev é o `claude` desta máquina, em modo sem tela (`claude -p`), e não mais o Claude reven…
  - `claudemotor.py` — CLAUDE COMO MOTOR OPCIONAL — desligado por padrão; ligado, entra só onde cada token dele rende mais, com teto diário MEDIDO.
- `deepseek/` — Motor DeepSeek (principal): chave e saldo real em dólar (`deepseekkeys`), agente pago por token com cache de prefixo (`deepseek_a…
  - `deepseek_agent.py` — AGENTE SOBRE O DEEPSEEK: o mesmo laço de ferramentas do Groq/SenseNova (`groq_agent.run_loop`), com o que é próprio do DeepSeek:
  - `deepseekkeys.py` — DEEPSEEK: o motor principal (a assinatura do Gemini foi cancelada).
- `groq/` — Motor Groq: chaves em pool (`groqkeys`), laço de ferramentas (`groq_agent`, reaproveitado por DeepSeek e SenseNova) e a medição d…
  - `groq_agent.py` — AGENTE SOBRE O GROQ: o Groq é só uma API de chat (não edita arquivos).
  - `groqbrain.py` — CÉREBRO DO GROQ: só age quando o interruptor do Groq está ligado e há chave.
  - `groqkeys.py` — CHAVES GROQ: várias chaves em rodízio para o Groq assumir o papel do Gemini quando ele acaba.
- `openrouter/` — Motor OpenRouter: chaves e limites (`orkeys`) e o laço de agente sobre a API dele (`or_agent`).
  - `or_agent.py` — AGENTE SOBRE O OPENROUTER: mesmo laço de ferramentas do Groq (`groq_agent.run_loop`), com o rodízio e os limites do OpenRouter.
  - `orkeys.py` — CHAVES OPENROUTER: várias chaves em rodízio, limite grátis medido por dia e por minuto, e o lugar do OpenRouter na cadeia de mode…
- `sense/` — Motor SenseNova: chaves coladas numa caixa só e cota MEDIDA (`sensekeys`), agente com o mesmo laço de ferramentas do Groq (`sense…
  - `sense_agent.py` — AGENTE SOBRE O SENSENOVA: mesmo laço de ferramentas do Groq (`groq_agent.run_loop`), com a escolha de chave/pool do SenseNova.
  - `sensekeys.py` — CHAVES SENSENOVA: várias chaves em rodízio, como o Groq, mas com a medida certa para um plano de CRÉDITOS (não de tokens/minuto).

**`knowledge/`** — CONHECIMENTO — o que o AutoDev lembra e aprende, e o contexto que monta para o modelo.

- `bigfile.py` — Arquivo grande no pacote do modelo: começo, índice das definições com a linha e os trechos que a tarefa cita.
- `context.py` — Pacote de contexto montado por CÓDIGO com orçamento fixo — o modelo nunca começa cego.
- `diagnose.py` — DIAGNÓSTICO EM PORTUGUÊS CLARO, por CÓDIGO: "algo precisa de você" nunca aparece sem dizer O QUE é, POR QUÊ e o que o AutoDev faz…
- `learning.py` — APRENDER COM OS PRÓPRIOS ERROS — barato (por código, zero token de modelo) e MEDIDO (a dica prova que ajudou, ou é aposentada).
- `memory.py` — MEMÓRIA DURÁVEL — o AutoDev não pode ser um assistente com Alzheimer.

**`quality/`** — QUALIDADE DO PRODUTO — medir o produto rodando e garantir, por CÓDIGO, o que nenhum modelo pode esquecer.

- `invariants.py` — REGRAS IMUTÁVEIS (feedback, erros visíveis, base de UI), impostas pelo CÓDIGO e não por prompt: o sistema não aceita 'pronto' enq…
- `modular.py` — Catraca de tamanho, por código: arquivo gigante não engorda sem aviso e arquivo novo não nasce gigante.
- `oldtest.py` — Teste antigo que contradiz a tarefa: que linhas podem ser liberadas e o que pode mudar nelas (só o valor esperado).
- `playwright_check.py` — O navegador automatizado (Playwright) que a sonda e as auditorias usam: existe ou não existe nesta máquina.
- `probe.py` — SONDA DE USO REAL: um navegador de verdade (Playwright + Firefox) abre o produto rodando e USA como uma pessoa: abre as páginas,…
- `uiquality.py` — QUALIDADE DE INTERFACE MEDIDA (navegador de verdade, sem LLM): abre cada página no celular (390 px), no tablet (768 px) e no desk…
- `uxaudit.py` — AUDITORIA DE EXPERIÊNCIA DE USO (UX), por COMPORTAMENTO, num navegador de verdade (Chromium; Firefox como reserva).
- `uxtasks.py` — ROTINA DE UX: da medição à tarefa, sem depender do gosto do modelo.
- `visual.py` — Verificação VISUAL aterrada em código: roda o produto de verdade, tira capturas de tela num Firefox real e entrega os arquivos ao…

**`workflow/`** — FLUXO DE TRABALHO — o laço autônomo: planejar, escolher a tarefa, construir, verificar, avaliar, repetir; e cuidar dele em pé.

- `bench.py` — PROVA A/B DO HARNESS: refaz tarefas já concluídas, num clone sem remoto, com DUAS versões do AutoDev e o MESMO modelo.
- `blackbox.py` — CAIXA-PRETA: um pacote .zip com TUDO que explica o que aconteceu (estado, eventos, ao vivo, transcrições, git, ambiente).
- `builder.py` — CONSTRUIR uma tarefa: prompts do testador e do construtor, a escada de modelos, a checagem por código do que foi construído e o r…
- `feedback.py` — Feedback de usuários -> tarefas de correção.
- `flowmap.py` — MAPA DO FLUXO DE TOKENS: por projeto, quanto cada etapa (planejar, teste, construir, avaliar, triagem) gastou, quanto virou entre…
- `git_ops.py` — GIT E WORKTREES do laço: cada tarefa roda num worktree descartável; aqui se cria, limpa, commita e protege testes.
- `goal.py` — O MANDATO (`autodev do`): planejar → executar → avaliar em rodadas, mais a auditoria de UX periódica e a evidência final.
- `handoff.py` — DOCUMENTOS GERADOS POR CÓDIGO a partir do disco: o HANDOFF.md (retomar sem perguntar nada) e o livro de motores MOTORES.md (o que…
- `observe.py` — POR DENTRO DE UM PROJETO: o caminho de uma tarefa (nós, arestas, motores, espera) e os logs dela, montados do disco por código.
- `obstext.py` — FRASES PARA GENTE: traduz as mensagens técnicas do laço e monta o resumo e o relatório do "Por dentro" (tela, botão Copiar e `aut…
- `orchestrator.py` — ORQUESTRADOR: trabalhar em vários projetos ao mesmo tempo sem pisar um no outro.
- `planner.py` — Planejamento, triagem de falhas e avaliação de objetivo.
- `priority.py` — ESCOLHER O MELHOR CAMINHO — por CÓDIGO, com motivo legível em cada escolha (nenhum modelo gasto para ordenar a fila).
- `report.py` — Relatório de diagnóstico: o que o sistema FEZ de verdade (eventos + transcrições), para o mantenedor corrigir o sistema.
- `requirements.py` — MATRIZ DE REQUISITOS: o que o USUÁRIO FINAL precisa ver funcionando, extraído do pedido e medido item a item.
- `research.py` — TAREFAS DE PESQUISA: o relatório com fontes e licença livre, conferido por código.
- `runner.py` — O LAÇO AUTÔNOMO, uma tarefa por vez: o CÓDIGO escolhe a tarefa, monta o contexto, roda os testes, decide e faz o merge; o modelo…
- `runner_shared.py` — Constantes e a exceção que o laço e seus mixins (`git_ops`, `builder`, `research`, `goal`) compartilham.
- `suggestions.py` — CAIXA DE SUGESTÕES: o dono escreve observações no app enquanto o AutoDev trabalha; o CÓDIGO as guarda, vira requisito na matriz (…
- `supervisor.py` — PILOTO AUTOMÁTICO — o AutoDev se retoma sozinho; o dono só é chamado quando reiniciar não adianta.
- `team.py` — A equipe de agentes vista de fora: o papel de cada um, o que nunca faz, quem está trabalhando agora e em quê (montado por código).

**`delivery/`** — ENTREGA — levar o AutoDev e os produtos até as pessoas.

- `archmap.py` — O MAPA DO CÓDIGO, gerado das docstrings: cada pasta e cada módulo com uma linha que diz o que ele é.
- `legacy.py` — PONTEIROS DOS CAMINHOS ANTIGOS: antes da arquitetura em camadas cada módulo era solto em `autodev/` (`autodev.runner`, `autodev.a…
- `packaging.py` — Pacotes de download (Linux .tar.gz, Windows .zip) feitos A PARTIR DO PRÓPRIO REPOSITÓRIO, a cada build.
- `play.py` — `autodev play`: sobe o PRODUTO de cada projeto (gamecraft, markting, entregadores...
- `release.py` — `autodev release`: monta a PASTA-REPOSITÓRIO do AutoDev, pronta para git, para o Netlify e para rodar em qualquer máquina.

**`app/`** — APP — o painel ao vivo (servidor local + tela).

- `common.py` — Constantes e utilitários do app que todos os módulos de `app` usam (posição dos arquivos, processo vivo?, leitura incremental de…
- `engines_api.py` — A API da tela de MOTORES (chaves, Groq, DeepSeek, SenseNova, Claude, opções, pings) e o consumo de tokens.
- `harness.py` — O HARNESS do app: o objeto que sabe de projetos e pastas e que reúne, por herança, as responsabilidades de `runs`, `views`, `prod…
- `intake.py` — ENTRADAS DO DONO E DO PRODUTO: caixa de sugestões, memória/decisões, feedback do botão do produto e erros da própria tela.
- `lifecycle.py` — VIDA DO APP: instância única (porta e arquivo app.json), abrir o navegador, e REABRIR (o mesmo processo se relança na mesma porta…
- `products.py` — RODAR PRODUTO: sobe e derruba o servidor do produto de cada projeto (botão "Rodar produto").
- `reopen.py` — O CONTRATO DE "REABRIR APP": a trava do pedido (só a tela do próprio app), a marca da execução (`STARTED`, que a tela espera muda…
- `routes.py` — AS ROTAS HTTP do app: `make_handler(harness)` devolve o manipulador que liga cada URL a um método do Harness (JSON, estáticos, ev…
- `runs.py` — CONTROLE DO TRABALHADOR de cada projeto: estado, iniciar, parar, reiniciar (carrega código novo), refazer tarefa e resolver pendê…
- `server.py` — O APP (painel ao vivo): ponto de entrada estável.
- `views.py` — O QUE A TELA LÊ: linha do tempo, estado, tarefa, transcrição, diagnóstico, caixas-pretas e o mapa do fluxo de tokens.

<!-- MAPA:FIM -->

## O caminho de uma tarefa

`workflow/runner.py` (`Runner.run`) é o laço. Para cada tarefa:

1. **Antes do laço:** `feedback.ingest` (feedback do produto vira tarefa), `invariants.ensure` (regra imutável violada vira tarefa de prioridade máxima),
   `_ux_audit_if_due` (a cada 8 tarefas concluídas, a auditoria de UX gera tarefas).
2. **Escolha:** `priority.rank` ordena a fila por valor com motivo legível; ninguém ordena à mão. Entre uma tarefa e outra o laço absorve sugestões do dono
   (`suggestions`), confere se o código do AutoDev mudou (`supervisor.code_stamp`: se sim, o trabalhador reinicia sozinho para carregá-lo) e faz checkpoint de avaliação.
3. **Execução** (`Runner.run_task`, num worktree novo, `git_ops`): `builder._build` (tarefa comum), `research._research` ou `builder._repair`.
   O **testador** escreve o teste primeiro (`core/testcheck` exige vermelho pelo motivo certo), o **construtor** implementa; cada chamada ao modelo passa
   por `engines/agent.call_with_policy` (cadeia de modelos, reservas, cota, repetição).
4. **Verificação por código** (`core/verify`): roda a suíte do projeto, lê a contagem do runner, compara com a base. O modelo não opina sobre "passou".
5. **Fim:** `_finish` faz merge, instala a base de UI se a tarefa mexeu em tela, atualiza `HANDOFF.md`. Falhou: `_fail` e a triagem (`planner`) decidem
   tentar de novo, dividir ou desistir; `knowledge/learning` mede se a dica ajudou.
6. **Avaliação** (`planner.assess` + `requirements`): só "pronto" quando os requisitos core estão **provados executando** (sonda de uso real em `quality/probe`)
   e as regras imutáveis passam.

Quem cuida do laço em pé: `workflow/supervisor` (retoma, reinicia, recarrega) e `workflow/orchestrator` (vários projetos ao mesmo tempo). O trabalhador de
cada projeto é um processo **próprio** (sessão separada): fechar ou reabrir o app não o mata.

## Quero mexer em...

| Quero... | Mexa em | Teste |
|---|---|---|
| mudar **como a fila é ordenada** | `workflow/priority.py` | `test_priority.py` |
| mudar **o que o testador/construtor recebe** | `workflow/builder.py` (prompts), `knowledge/context.py` (pacote) | `test_flow.py`, `test_harness.py` |
| mudar **como a tarefa é conferida** | `core/verify.py`, `core/testcheck.py`, `workflow/builder._check_build` | `test_acerto.py`, `test_verify_capture.py` |
| mudar **quando um requisito vira "atendido"** | `workflow/requirements.py`, `workflow/planner.py` (avaliação) | `test_requirements.py`, `test_verification.py` |
| acrescentar **uma regra imutável** | `quality/invariants.py` (uma `Invariant`) + modelo em `templates/` | `test_feedback.py`, `test_ux.py` |
| acrescentar **um tipo de achado de UX** | `quality/uxaudit.py` (medir) + `quality/uxtasks.REMEDY` (conserto) | `test_ux.py`, `test_uxroutine.py` |
| mudar **a base visual** dos produtos | `templates/design/autodev-ui.css` e `.js` | `test_ux.py`, `test_uiquality.py` |
| mexer **num motor de IA** | a pasta do motor em `engines/` | `test_groq.py`, `test_deepseek.py`, `test_sensenova.py`, `test_claude_agent.py` |
| mudar **a escolha do modelo / reservas / cota** | `engines/agent.py`, `engines/groq/groqbrain.py`, `engines/modelmem.py` | `test_groqbrain.py`, `test_groq.py` |
| mudar **uma tela ou endpoint** do app | `app/routes.py` (URL), `app/harness.py` ou o mixin certo (`runs`, `views`, `products`, `engines_api`, `intake`), a tela em `app/ui/` (`index.html`, `ui.css`, `js/<área>.js`) | `test_app.py`, `test_ui*.py` |
| ver **por dentro** de uma tarefa (grafo e logs) | `workflow/observe.py`, `app/ui/js/observe.js` | `test_observe.py` |
| mudar **o piloto automático** | `workflow/supervisor.py` | `test_supervisor.py` |
| mudar **o repositório/site publicado** | `delivery/release.py`, `templates/release/` | `test_release.py` |
| entender **o que o AutoDev lembra** | `knowledge/memory.py`, `workflow/handoff.py` | `test_memory.py` |

## Como acrescentar...

**Um motor de IA novo.** Hoje isso toca 3 lugares (e é o ponto a melhorar, veja "Dívidas"): (1) crie `engines/<motor>/` com `<motor>keys.py` (chaves, cota)
e `<motor>_agent.py` (o laço de ferramentas; reaproveite `groq/groq_agent.run_loop` como DeepSeek e SenseNova fazem); (2) ligue-o em `engines/agent.py`
(`call_model` pelo prefixo do modelo, `model_chain` para entrar na cadeia, `_without_gemini` se ele puder ser a última reserva); (3) mostre-o em `engines/credits.py`
e na tela de Motores (`app/engines_api.py`). Dependa só de `engines/base.py`, nunca de `engines/agent.py` (é o que evita o ciclo).

**Uma regra imutável.** Acrescente uma `Invariant` em `quality/invariants.py` com: como saber se vale (`applies`), como checar (`check`), como consertar por código
(`fix`) e a tarefa que o `ensure` cria quando não der. Os arquivos que o código instala ficam em `templates/` e **nunca** são editados pelo modelo.

**Um comando de linha.** `cli.py`: um `add_parser`, o nome em `KNOWN`, uma função `cmd_*`. Comando que não precisa de projeto retorna antes de `Project.find`.

**Um endpoint.** `app/routes.py` liga a URL; a lógica vai num método do mixin certo do `Harness` (ou num módulo novo de `app/` se for uma responsabilidade nova).
Ação que muda coisa no computador do dono exige o cabeçalho `x-autodev-intent` e `Host` local (veja `keyvault` e `app/reopen.py`).

## Regras para agentes (e pessoas)

- **Caminho de arquivo** vem de `autodev/paths.py`. Nunca `Path(__file__).parents[n]`: mover um módulo não pode quebrar caminho.
- **Importe em caminho absoluto** (`from autodev.core import project`), uma linha por módulo, no topo do arquivo. Importar dentro de função só para quebrar ciclo
  legítimo ou para carregar algo pesado/opcional (Playwright), e com um comentário dizendo qual.
- **Arquivo novo = docstring de uma linha que o explica** (o mapa acima sai dela). Pasta nova = camada nova em `test_architecture.CAMADAS`, `__init__.py` com docstring e este documento.
- **Arquivo passou de 700 linhas?** Divida por responsabilidade (o padrão do repositório é a classe-mixin: `runner.py` → `git_ops`, `builder`, `research`, `goal`; `app/server.py` → `harness`, `runs`, `views`, ...).
- **Estado compartilhado** entre motores mora em `engines/base.py`. Se duas peças precisam uma da outra, uma delas é gancho (lista de funções) da outra; não importe ao contrário.
- **Teste primeiro**, valor esperado escrito à mão, e rode `autodev/tests/test_architecture.py` antes de dar por terminado.
- **Não afrouxe a medição nem o teste de arquitetura para passar.** Corrija o código ou a camada.

## Dívidas conhecidas (só podem diminuir)

- `engines/agent.py` conhece cada motor pelo nome (3 lugares para acrescentar um). O desenho certo é um **registro de motores** (cada pasta se registra) para acrescentar um motor ser só criar a pasta.
- Os testes (`autodev/tests/`) estão numa pasta plana de 40+ arquivos; agrupar por camada quando passar de 60.

## Caminhos antigos

Até a refatoração, os módulos eram todos soltos em `autodev/` (`autodev/runner.py`, `autodev/agent.py`...). Eles foram movidos para as pastas acima. Para que processos
que já estavam rodando não quebrem, a instalação em uso mantém por um tempo **arquivos-ponteiro** nos caminhos antigos (cada um só reencaminha para o módulo novo; `autodev shims` lista, `autodev shims --remove`
apaga quando nenhum processo antigo resta; `delivery/legacy.py` explica). Eles nunca vão para o repositório. Código novo **nunca** usa o caminho antigo.

| Antes | Agora |
|---|---|
| `project, store, verify, editing, testcheck, toolchain, assets` | `core/` |
| `agent, runopts, credits, keyvault, pings, usage, modelmem` | `engines/` (`agent` agora separa `base.py`) |
| `groqkeys, groq_agent, groqbrain` | `engines/groq/` (`adjust_chain` e `view` passaram de `groqkeys` para `groqbrain`) |
| `deepseekkeys, deepseek_agent` · `sensekeys, sense_agent` · `claudemotor, claude_agent` | `engines/deepseek/` · `engines/sense/` · `engines/claude/` |
| `memory, learning, diagnose, context` | `knowledge/` (`memory.handoff/ledger` agora em `workflow/handoff.py`) |
| `visual, probe, uiquality, uxaudit, uxtasks, invariants` | `quality/` |
| `runner, planner, priority, requirements, suggestions, feedback, supervisor, orchestrator, report, blackbox, bench` | `workflow/` |
| `release, packaging, play` | `delivery/` |
| `app/ui.html` (1.700 linhas) | `app/ui/` (`index.html`, `ui.css`, `js/*.js` por área) |
| `app/server.py` (917 linhas) | `app/` (`harness`, `runs`, `views`, `products`, `engines_api`, `intake`, `routes`, `lifecycle`, `reopen`, `common`; `server.py` reexporta) |
