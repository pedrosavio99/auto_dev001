# AutoDev

Laço autônomo de desenvolvimento que roda **na sua máquina**. Você descreve o que quer; o AutoDev quebra o pedido em tarefas pequenas, escreve o **teste primeiro**, deixa um modelo de IA editar os arquivos num espaço descartável e só aceita (faz o *merge*) o que passou nos testes. Quem escolhe a tarefa, monta o contexto, roda os testes e decide se está pronto é **código**, não o modelo.

> Este repositório é **software livre (licença MIT)** e feito para a comunidade: o programa (`autodev/`), os lançadores para Linux e Windows (`launchers/`), uma **página de download com manual, pronta para o Netlify** (`site/`), guias de contribuição e testes automáticos. O link de download é **um organismo vivo**: cada atualização do repositório gera sozinha os pacotes novos (veja [Publicar no Netlify](#publicar-a-página-de-download-no-netlify)). O que **não** foi testado está dito em [Limites conhecidos](#limites-conhecidos).

**Quer ajudar?** Leia o [CONTRIBUTING.md](CONTRIBUTING.md): não precisa programar (relatar problema, testar no Windows/macOS, melhorar texto e traduzir também contam).

## Sumário

1. [Como funciona](#como-funciona)
2. [O que é preciso ter](#o-que-é-preciso-ter)
3. [Como rodar](#como-rodar) (Linux, Windows, macOS, a partir do repositório)
4. [Primeiros 5 minutos](#primeiros-5-minutos)
5. [Motores de IA e chaves](#motores-de-ia-e-chaves) (incluindo **Baixar todas as chaves**)
6. [Testar o produto de cada projeto](#testar-o-produto-de-cada-projeto) (botão **Rodar produto** e `autodev play`)
7. [Comandos](#comandos)
8. [Regras que o código impõe](#regras-que-o-código-impõe)
9. [Onde ficam as coisas](#onde-ficam-as-coisas) (e a [arquitetura](docs/ARCHITECTURE.md): 7 camadas, mapa de módulos, como estender)
10. [Publicar a página de download no Netlify](#publicar-a-página-de-download-no-netlify) (inclui [Subir para o GitHub](#subir-para-o-github), link de download automático, variáveis `REPO_URL` e outras)
11. [Comunidade open source](#comunidade-open-source)
12. [Gerar esta pasta de novo](#gerar-esta-pasta-de-novo)
13. [Testes](#testes)
14. [Segurança e privacidade](#segurança-e-privacidade)
15. [Solução de problemas](#solução-de-problemas)
16. [Limites conhecidos](#limites-conhecidos)

---

## Como funciona

```
  sua ideia
     |
     v
 [planejar]  ->  fila de tarefas pequenas (até 3 arquivos, ~150 linhas, cada uma ligada a um requisito R-xx)
     |
     v   para cada tarefa, num worktree git descartável:
 [testar primeiro]  o teste nasce VERMELHO (falha sem a implementação)
 [construir]        o modelo edita os arquivos; um "portão" de código confere o "terminei" na mesma conversa
 [verificar]        a suíte roda de verdade; só exit code 0 com a contagem de testes lida do runner vale
     |
     +-- passou -> merge no repositório + evidência em .autodev/<projeto>/evidence/
     +-- falhou -> triagem, outra abordagem, outro motor; nunca "quase pronto"
     |
     v
 [avaliar]  requisitos R-xx provados no navegador (Firefox + sonda de uso real) -> "pronto" só com todos os core atendidos
```

Princípios que o código faz valer (não são sugestões ao modelo):

- **Nada está pronto sem prova física**: teste rodado, exit code 0, contagem lida do runner, evidência em arquivo.
- **Teste primeiro**, com valores esperados escritos à mão; testes não são editados para passar.
- **Ligado ou não existe**: módulo que ninguém usa no fluxo do produto é lixo, mesmo com teste verde.
- **Falha de ambiente não é culpa da tarefa**: cota, rede e modelo fora do ar são reconhecidos e esperam ou trocam de motor.
- **Memória**: decisões fixadas pelo dono (`autodev memory add "..."`) valem mais que o gosto do modelo; uma sessão nova lê `.autodev/<projeto>/HANDOFF.md` e continua sem perguntar nada.

Veja a lista completa de comandos e comportamentos em [`docs/COMANDOS.txt`](docs/COMANDOS.txt) e as regras de trabalho em [`docs/AGENTS.md`](docs/AGENTS.md).

## O que é preciso ter

| Item | Obrigatório? | Para quê |
|---|---|---|
| Python **3.10 ou mais novo** | sim | o AutoDev inteiro só usa a biblioteca padrão do Python (nenhum `pip install`) |
| `git` | sim | cada tarefa roda num *worktree* e faz *merge* |
| Um navegador | sim | o painel é uma página local (`http://127.0.0.1:47831/`) |
| Node.js 18+ | só se o projeto usar node | rodar o produto e os testes de projetos node (como o gamecraft) |
| Um motor de IA configurado | para o AutoDev **trabalhar** | chave DeepSeek, Groq ou SenseNova, ou o Claude Code logado na máquina (veja [Motores](#motores-de-ia-e-chaves)). Sem motor você ainda abre o painel e **testa os produtos**. |
| Firefox + `playwright==1.49.1` | opcional | prova de requisitos no navegador (sonda de uso real); sem eles o avaliador usa capturas de tela |

## Como rodar

### Linux (Ubuntu, Debian, Fedora, Arch...)

**Pelo pacote baixado** (na página de download do projeto, ou gerado por você com `python3 scripts/build-packages.py`, que cria `build/packages/autodev-linux.tar.gz`):

```bash
tar xzf autodev-linux.tar.gz
cd autodev-launcher
./Iniciar-AutoDev.sh          # abre o painel no navegador
./Testar-Produtos.sh          # sobe o produto de cada projeto e mostra os endereços
./instalar-atalho.sh          # (opcional) cria o ícone "AutoDev" no menu de aplicativos
```

**Pelo repositório** (esta pasta): o mesmo, com os scripts em `launchers/`:

```bash
./launchers/Iniciar-AutoDev.sh
# ou direto:
./bin/autodev app             # abre o painel
./bin/autodev --help          # todos os comandos
```

O lançador confere Python, git e Node antes de abrir e, se faltar algo, diz **o comando para instalar** na sua distribuição. O log fica em `~/.autodev/app.log`. Dica: `ln -s "$PWD/bin/autodev" ~/.local/bin/autodev` deixa o comando `autodev` disponível em qualquer pasta.

### Windows (10 versão 2004 ou mais novo, e 11) — via WSL2

O AutoDev usa recursos de Linux (git em paralelo com trava de arquivo, processos e sinais). No Windows ele roda **dentro do WSL2**, o Linux que o próprio Windows traz:

1. **Uma vez**: PowerShell como administrador, `wsl --install`, reiniciar, abrir o "Ubuntu" no menu Iniciar e criar usuário e senha. No Ubuntu: `sudo apt update && sudo apt install -y python3 git curl` (e `nodejs npm` se for usar projetos node).
2. Extraia o `autodev-windows.zip` numa pasta sua (ex.: `C:\AutoDev`).
3. Dois cliques em **`Iniciar-AutoDev.bat`** — o painel abre no navegador do Windows (o WSL2 repassa `127.0.0.1`).
4. Dois cliques em **`Testar-Produtos.bat`** para subir os produtos e ver os endereços.

Os `.bat` só conferem o WSL (e explicam como instalar se faltar) e chamam o lançador Linux. Texto completo no `LEIA-ME-WINDOWS.txt` do zip. **Honestidade**: nesta máquina de desenvolvimento só foi possível testar o lado Linux; os `.bat` seguem um padrão simples e conhecido (`wsl --cd`), mas não foram executados num Windows de verdade.

### macOS

Não foi testado. Python 3.10+, git e `./launchers/Iniciar-AutoDev.sh` devem funcionar; botões que chamam `xdg-open` (abrir pasta no sistema) são específicos de Linux.

## Primeiros 5 minutos

1. Abra o painel (`Iniciar-AutoDev.sh`).
2. **Motores** (rodapé da barra lateral): cole suas chaves de API na caixa **Adicionar chaves** — pode colar vários provedores de uma vez; o prefixo diz qual é qual. Clique **Testar** em cada uma.
3. **Abrir pasta**: escolha uma pasta de projeto existente (ela vira projeto AutoDev na hora) ou digite o caminho de uma nova.
4. Escreva a ideia na caixa de baixo e envie. O AutoDev planeja e trabalha sozinho; acompanhe ao vivo.
5. Clique **Rodar produto** (botão no topo do projeto) para abrir o que foi construído no navegador.
6. Atualizou o AutoDev (`git pull`) ou mexeu no código? Clique **Reabrir app** (rodapé da barra lateral): o app reinicia na mesma porta, a aba recarrega sozinha e os projetos em andamento continuam rodando. O **Rodar produto** aberto pelo app é fechado (é só abrir de novo).

Pela linha de comando é o mesmo caminho: `autodev init ./meu-projeto`, `autodev -C ./meu-projeto do "uma ideia"`, `autodev -C ./meu-projeto status`.

## Motores de IA e chaves

O AutoDev tem quatro motores. Todos são opcionais; ligue os que você tem (tela **Motores**, uma página por motor):

| Motor | O que é | Como entra |
|---|---|---|
| **DeepSeek** (principal) | pago por token; saldo real lido de graça | chave `sk-...` (32 hexadecimais) |
| **SenseNova** | cota medida pelo AutoDev | chave `sk-...` |
| **Groq** | API rápida; o limite é **por organização**, não por chave | chave `gsk_...` |
| **Claude** | o Claude Code desta máquina (`claude -p`), pela assinatura logada **ou** por chave de API | chave `sk-ant-...` ou login do Claude Code |

O código escolhe o motor mais barato que costuma acertar aquele tipo de tarefa e só escala para o mais forte depois que o barato falha (memória de acertos por modelo/tarefa em `~/.autodev/modelmem.json`).

### Ver, copiar e baixar todas as chaves

A tela mostra as chaves mascaradas por padrão (`gsk_…ab12`), mas você pode **levá-las com você**:

- Em cada chave: **Mostrar** (revela inteira) e **Copiar**.
- Em **Motores → Adicionar chaves → Levar as chaves com você**:
  - **Baixar todas as chaves (.txt)** — um arquivo, agrupado por provedor, com um aviso de segurança;
  - **Baixar (.json)** — o mesmo em JSON;
  - **Copiar todas** — copia o texto para a área de transferência.
- **Restaurar em outra máquina**: abra Motores → Adicionar chaves e **cole o arquivo .txt inteiro**. As linhas que começam com `#` são ignoradas e o prefixo de cada chave diz o provedor.

Como isso é protegido: as chaves inteiras só saem por um pedido explícito da própria tela (`POST /api/keys/export` com o cabeçalho `x-autodev-intent: export-keys` e `Host` local, o que barra páginas de outros sites e *DNS rebinding*), a resposta não é guardada em cache e nada é gravado em log, evento ou relatório. O arquivo baixado é seu: **quem o tem usa as suas contas**.

Onde ficam: `~/.autodev/deepseek.json`, `sensenova.json`, `groq.json`, `anthropic.json` — permissão 600, fora de qualquer repositório. Nunca copie chave para dentro de um projeto.

## Testar o produto de cada projeto

### Botão "Rodar produto"

No topo de cada projeto aparece **Rodar produto**: sobe o servidor do produto numa porta livre e abre no navegador (vira **Abrir produto** + botão de desligar enquanto está no ar). O botão aparece em **todo** projeto que tiver algo para abrir — inclusive os que já existiam e os que você criar depois. O AutoDev descobre sozinho, olhando a pasta, **sem escrever nada no seu projeto**:

| O que o AutoDev encontra | Como sobe | Tipo |
|---|---|---|
| `public/` (ou `static/`, `www/`) com `.html` + servidor node (`src/server.js`, `server.js`...) | `node src/server.js` com `PORT` | `web` |
| mesmas páginas + servidor Python (`src/server.py`, `app.py`, `main.py`...) | `PYTHONPATH=. python3 -m src.server "$PORT"` (a variável de porta lida pelo código, como `PORT` ou `PORTA`, também é preenchida) | `web-lite` |
| só páginas `.html` (em `public/` ou `index.html` na raiz) | servidor estático do Python na pasta certa | `web-lite` |
| biblioteca, script, só testes | nada para abrir — sem botão | — |

Quer um comando diferente? Escreva `"product": {"type": "web", "serve_cmd": "make serve", "port_env": "PORT"}` no `autodev.json` do projeto — o que o dono escreve vale mais. Quer **desligar** a detecção? `"product": false`. Projeto novo e vazio ganha o botão assim que o primeiro servidor/página aparecer.

### `autodev play` — testar todos de uma vez

O mesmo botão, em linha de comando, para todos os projetos conhecidos (os registrados no painel e os de `projetos/*/autodev.json`):

```bash
autodev play --list         # quem tem produto para abrir e como sobe
autodev play                # sobe TODOS e abre cada um no navegador
autodev play gamecraft      # só um
autodev play --no-browser   # só imprime os endereços
```

Cada produto sobe numa porta própria (`✓ markting: http://127.0.0.1:41231/`); `Ctrl+C` desliga tudo. No pacote baixado: `Testar-Produtos.sh` / `Testar-Produtos.bat`.

## Comandos

`autodev --help` lista tudo; o principal:

| Comando | O que faz |
|---|---|
| `autodev app` | abre o painel ao vivo (porta 47831; se ocupada, escolhe a próxima) |
| `autodev play [nome...]` | sobe o produto de cada projeto (veja acima) |
| `autodev init <pasta>` | prepara uma pasta como projeto (cria `autodev.json`, `CONTEXT.md`, testes mínimos) |
| `autodev do "ideia"` | planeja + executa + avalia até ficar pronto |
| `autodev run` | executa a fila de tarefas |
| `autodev status` / `tasks` / `dashboard` | estado atual, tarefas, painel no terminal |
| `autodev verify` | roda a suíte completa agora e grava evidência |
| `autodev check [--apply]` | confere as regras imutáveis (`--apply` instala o painel de erros visíveis e a base de interface) |
| `autodev ui [--only tipos] [--page /x]` | mede a **experiência de uso** do produto rodando (feedback de espera, animação nas trocas, hover, foco, formulários, navegação, layout em 390/768/1280 px); o laço faz isso sozinho e cria as tarefas de conserto |
| `autodev memory [show\|add\|search\|handoff]` | memória durável: decisões do dono e lições |
| `autodev feedback [list\|ingest]` | feedback dos usuários do produto vira tarefas |
| `autodev bundle` | gera a **caixa-preta** (.zip) com tudo para diagnóstico |
| `autodev release [--out PASTA]` | monta esta pasta-repositório (veja [Gerar esta pasta de novo](#gerar-esta-pasta-de-novo)) |

Use `-C <pasta>` antes do comando para apontar um projeto de fora (`autodev -C ~/meu-projeto status`).

## Regras que o código impõe

Valem para todo projeto e não dependem de o modelo "lembrar":

1. **Botão de Feedback + servidor que guarda**, em todas as páginas de produto web **node** (`autodev check`).
2. **Erros visíveis**: painel vermelho com o erro real de JavaScript/rede/API (`autodev-errors.js`; `autodev check --apply` instala).
3. **"Pronto" = requisitos core atendidos com evidência** + sonda de uso real limpa (`.autodev/<projeto>/requirements.json`).
4. Integração com chave de API exige **tela de configuração + "Testar conexão" + erro real visível**; modo manual e modo por IA são requisitos separados.
5. **UX medida, não presumida**: todo produto web recebe `autodev-ui.css` + `autodev-ui.js` (movimento, estados, botão ocupado, toast) e o AutoDev usa o produto de verdade num navegador (simulando servidor lento, sem gravar nada) para medir fluidez e usabilidade; cada defeito vira uma tarefa com teste escrito por código. Toda tarefa de tela já nasce com estados de espera/vazio/erro e transição no escopo.
6. **Tarefas pequenas** (≤3 arquivos, ~150 linhas) com contrato exato; falha de ambiente (cota, rede, modelo) nunca vira lição nem culpa da tarefa.

## Onde ficam as coisas

```
autodev-repo/
  README.md  LICENSE  CONTRIBUTING.md  CODE_OF_CONDUCT.md  SECURITY.md     a cara do projeto e as regras da comunidade
  .env.example           variáveis do site (REPO_URL e outras) com explicação
  .github/               modelos de issue e de pull request; testes automáticos; publicação de versões (Release)
  bin/                   autodev (CLI) e autodev-app (um clique)
  autodev/               o programa (Python, só biblioteca padrão) e seus testes em autodev/tests/ — 7 camadas, veja docs/ARCHITECTURE.md
    core/                projeto, store, verificação, edição (não depende de ninguém)
    engines/             motores de IA (groq/, deepseek/, sense/, claude/), chaves, cotas, custo
    knowledge/           memória, aprendizado, diagnóstico, contexto
    quality/             sonda de uso real, auditoria de UX/UI, regras imutáveis
    workflow/            o laço: planejar, construir, verificar, avaliar; piloto automático
    delivery/            release, pacotes de download, `autodev play`
    app/                 servidor local + painel (ui/: index.html, ui.css, js/)
    templates/           widgets de feedback/erros e os modelos desta montagem
  launchers/             Iniciar-AutoDev e Testar-Produtos (.sh e .bat), atalho, LEIA-ME-WINDOWS
  site/                  FONTE da página: início, manual, comunidade, 404, estilo (HTML estático)
  scripts/               build-packages.py (gera os pacotes) e build-site.mjs (monta o site)
  netlify.toml           o que o Netlify roda a cada push
  docs/                  COMANDOS.txt (referência completa), AGENTS.md (regras de trabalho) e ARCHITECTURE.md (arquitetura)
```

Não há pacote pronto guardado no git: ele seria velho na próxima mudança. `build/` e `dist/` são gerados e ficam fora do git.

Dados fora do repositório (nunca vão para o git):

- `~/.autodev/` — chaves (`*.json`, permissão 600), memória global, rotas aprendidas, `app.log`, lista de projetos (`projects.json`).
- `<repositório do projeto>/.autodev/<projeto>/` — tarefas, eventos, evidências, `HANDOFF.md`, `requirements.json`, caixas-pretas.
- `<repositório do projeto>/.worktrees/` — cópias descartáveis onde o modelo trabalha.

## Publicar a página de download no Netlify

O site (`site/`) é **HTML estático**: início com downloads, **manual completo** (instalar no Linux e no Windows, chaves, produtos, solução de problemas) e página da **comunidade**. Sem servidor, sem banco, sem cookies, sem coleta.

### Subir para o GitHub

No site do GitHub crie um repositório **vazio** (sem README, sem licença, sem .gitignore: o repositório já traz os três). Depois, dentro desta pasta:

```bash
git remote add origin https://github.com/SEU_USUARIO/SEU_REPOSITORIO.git
git branch -M main
git push -u origin main
```

- Na primeira vez o GitHub pede login: use seu usuário e um **token de acesso pessoal** como senha (GitHub > Settings > Developer settings > Personal access tokens, permissão `repo`), ou uma chave SSH (`git@github.com:SEU_USUARIO/SEU_REPOSITORIO.git` no lugar do endereço https).
- Erro `remote origin already exists`: troque o endereço com `git remote set-url origin <endereço>`.
- Erro `rejected` / `fetch first`: o repositório do GitHub não estava vazio. Não force: faça `git pull origin main --allow-unrelated-histories`, resolva o que o git mostrar e envie de novo.
- Daqui em diante, a cada atualização: `git add -A && git commit -m "o que mudou" && git push`. O Netlify republica sozinho.

### O link de download que se atualiza sozinho (o "organismo vivo")

```
 você (ou qualquer contribuidor) faz git push / aceita um pull request
        |
        v
 Netlify detecta o push e roda (netlify.toml):
     python3 scripts/build-packages.py   -> gera autodev-linux.tar.gz e autodev-windows.zip DESTE código,
                                            com versão (data do commit + hash do conteúdo) e SHA-256
     node scripts/build-site.mjs         -> monta o site, coloca versão e hashes na página
        |
        v
 https://seu-site.netlify.app/downloads/autodev-linux.tar.gz   <- endereço FIXO, sempre a versão atual
 https://seu-site.netlify.app/downloads/latest.json            <- diz a versão atual (para scripts e futuras checagens do app)
```

Nenhum pacote fica guardado no git, então **não existe link velho**: mudou o código, mudou o download. A cada versão etiquetada (`git tag v1.2.0 && git push --tags`) o GitHub também cria uma **Release** com os pacotes (`.github/workflows/release.yml`).

### Passo a passo (uma vez; nada é publicado sem você)

1. **Suba o repositório no GitHub** (público, para a comunidade): veja [Subir para o GitHub](#subir-para-o-github) logo abaixo.
2. No Netlify: **Add new site > Import an existing project > GitHub** e escolha o repositório. **Não preencha nada**: o `netlify.toml` já traz o comando de build e a pasta publicada (`dist`).
3. Em **Site configuration > Environment variables**, crie as variáveis abaixo (a principal é `REPO_URL`) e faça um novo deploy (**Deploys > Trigger deploy**).
4. Pronto: a partir daí, cada `git push` publica sozinho.

### Variáveis de ambiente do site

Todas são opcionais, só aceitam endereços `https://` e **são públicas** (aparecem na página). Modelo comentado em [`.env.example`](.env.example).

| Variável | Para quê | Se não definir |
|---|---|---|
| `REPO_URL` | endereço do repositório (`https://github.com/voce/autodev`): botões Código, Issues, Releases e o rodapé | a página mostra "o endereço do repositório será publicado aqui" |
| `ISSUES_URL`, `RELEASES_URL` | só se forem diferentes do padrão | `REPO_URL` + `/issues` e `/releases` |
| `DISCUSSIONS_URL` | botão "Conversar" (GitHub Discussions) | o botão não aparece |
| `CHAT_URL` | Discord, Matrix, Telegram... | o botão não aparece |
| `DONATE_URL` | GitHub Sponsors, Open Collective... | o link não aparece |
| `SITE_URL` | endereço final do site: gera `robots.txt` e `sitemap.xml` | não gera |
| `SITE_TITLE` | nome no topo da página (padrão `AutoDev`) | `AutoDev` |

Endereço malformado (sem `https://`, com aspas ou espaços) **derruba o build com uma mensagem clara**, em vez de publicar link quebrado. **Nunca** coloque chaves de API no Netlify: o AutoDev guarda as chaves só na máquina de cada pessoa.

### Testar localmente antes de publicar

```bash
python3 scripts/build-packages.py
REPO_URL=https://github.com/voce/autodev node scripts/build-site.mjs
python3 -m http.server 8080 --directory dist      # abra http://127.0.0.1:8080/
```

### Sem GitHub e sem conectar nada

Rode os dois comandos acima e arraste a pasta `dist/` em <https://app.netlify.com/drop>; ou, com o CLI (`npm i -g netlify-cli`, `netlify login`): `netlify deploy --dir dist --prod`. Nesse caminho o link só atualiza quando você repetir o processo; o caminho conectado ao GitHub é o automático.

### Custo e disponibilidade

O plano gratuito do Netlify serve esse tipo de site. Segundo a [documentação de planos por créditos](https://docs.netlify.com/manage/accounts-and-billing/billing/billing-for-credit-based-plans/credit-based-pricing-plans/), o plano gratuito traz 300 créditos por mês e a banda custa 20 créditos por GB: com pacotes menores que 1 MB, isso comporta milhares de downloads por mês; ao acabar os créditos o projeto fica pausado até o ciclo seguinte. Cada build também consome créditos. Confira os números atuais na sua conta: o Netlify já mudou essas regras mais de uma vez.

**Atenção**: o site e o repositório são públicos. Os pacotes não contêm chaves nem caminhos pessoais (a montagem **recusa** terminar se achar).

## Comunidade open source

- **Licença MIT** ([LICENSE](LICENSE)): usar, estudar, modificar e redistribuir, inclusive comercialmente, mantendo o aviso de copyright.
- **Como contribuir**: [CONTRIBUTING.md](CONTRIBUTING.md) (jeitos de ajudar, onde há trabalho de verdade, regras do projeto, passo a passo do pull request).
- **Conduta**: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). **Segurança**: [SECURITY.md](SECURITY.md) (vulnerabilidade não vai em issue pública).
- **Modelos prontos** de issue (problema, ideia) e de pull request em `.github/`; os **testes rodam sozinhos** em cada pull request.
- Precisa de ideias? Comece por [Limites conhecidos](#limites-conhecidos): cada item é um convite (Windows nativo, macOS, feedback para produtos Python, novos motores).

## Gerar esta pasta de novo

Quem **mantém** o AutoDev numa máquina de trabalho (onde ele está instalado junto de projetos) gera esta pasta-repositório por código a partir do próprio programa:

```bash
./bin/autodev release --out ../autodev-repo
```

Isso recria `README.md`, licença e guias, `bin/`, `autodev/`, `docs/`, `launchers/`, `site/`, `scripts/`, `.github/` e `netlify.toml`, e **preserva o `.git`**. **Recusa** uma pasta existente que não seja de uma montagem anterior (nada é apagado) e **recusa terminar** se achar chave de API ou caminho pessoal (a mensagem diz o arquivo, nunca repete o segredo). Depois é só `git add -A && git commit && git push`: o Netlify faz o resto.

Quem só **contribui** não precisa disso: edite os arquivos direto e abra o pull request. Para mudar este texto, edite `autodev/templates/release/README.md`.

## Testes

```bash
PYTHONPATH=. python3 -m unittest discover -s autodev/tests -p "test_*.py"
```

A suíte cobre o laço, os motores (com servidores de mentira, sem gastar um centavo e sem chamar o `claude` real), o painel (incluindo "sem emojis" e ids únicos), a detecção de produto, o cofre de chaves, o `autodev play` e esta própria montagem (que roda os testes dentro da pasta gerada e prova, de ponta a ponta, que mudar o repositório muda o link de download). Alguns testes de navegador precisam de Firefox/Playwright; sem eles esses testes são pulados ou avisam.

## Segurança e privacidade

- O painel escuta **só em `127.0.0.1`** e recusa qualquer cliente que não seja local.
- Chaves: arquivos `600` em `~/.autodev`, fora do git; a tela mostra máscara; a chave inteira só sai pelo pedido explícito de **Mostrar / Copiar / Baixar** (descrito acima).
- Os motores de IA recebem o código das tarefas que você manda trabalhar (é assim que eles editam); escolha os motores de acordo com o que pode sair da sua máquina.
- O site de download não coleta nada e roda com uma política de segurança que proíbe script e estilo embutidos (CSP no `netlify.toml`).
- Nunca coloque chaves em `CONTEXT.md`, em testes ou em qualquer arquivo do projeto: a memória global e a montagem barram padrões de chave, mas o melhor controle é você.

## Solução de problemas

| Sintoma | O que fazer |
|---|---|
| "FALTA: Python 3.10" | instale pelo gerenciador da sua distribuição (o lançador mostra o comando) |
| Mudei o código / atualizei e a tela está velha | botão **Reabrir app** (rodapé da barra lateral). Se o app é antigo e não tem o botão, feche e abra uma vez pelo ícone |
| O painel não abre | `tail -n 30 ~/.autodev/app.log`; a porta 47831 pode estar ocupada (o AutoDev usa a próxima livre — veja a porta em `~/.autodev/app.json`) |
| Windows: nada acontece ao dar dois cliques | confirme o WSL2 (`wsl -l -v` num terminal) e que o Ubuntu foi aberto uma vez; veja `LEIA-ME-WINDOWS.txt` |
| **Rodar produto** não aparece | o projeto não tem página `.html` nem servidor para abrir; ou o `autodev.json` tem `"product": false`; ou escreva o `serve_cmd` à mão |
| **Rodar produto** diz "o servidor saiu na hora" | a mensagem traz o final do log real do servidor (falta `npm install`? versão do Node?) |
| Todos os motores aparecem "em espera" | cota acabou ou chave recusada: **Testar** na página do motor mostra o erro real do provedor |
| Um teste node falha por versão | o AutoDev troca o Node velho do PATH pelo do `nvm`; sem `nvm`, instale Node 18+ |
| Quer mandar diagnóstico | `autodev bundle` (ou o botão de caixa-preta) gera um .zip com tudo; o botão **Feedback** do painel também anexa |

## Limites conhecidos

- **Windows só via WSL2** — não há versão nativa (o código usa travas de arquivo e sinais de processo do Linux). Os `.bat` não foram executados num Windows real.
- **macOS não testado.**
- Produtos **Python e só-HTML** ganham o botão **Rodar produto** e o `autodev play`, mas a regra de Feedback (hoje escrita em Node) só vale para produtos web **node**; produtos `web-lite` ainda não têm o botão de Feedback automático.
- O AutoDev **precisa de ao menos um motor de IA** para trabalhar; sem chave ele só abre o painel e roda produtos.
- O painel foi desenhado para um navegador moderno (Chrome, Firefox, Edge) em tela de computador.
- Nada aqui é declarado "100% pronto": o que vale é o que o AutoDev mediu em cada projeto (`.autodev/<projeto>/evidence/`).
