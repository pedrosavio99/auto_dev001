"""Planejamento, triagem de falhas e avaliação de objetivo. Sempre com o modelo FORTE;
o modelo fraco só executa tarefas pequenas. Tudo que o modelo devolve passa por validador de código."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from autodev.engines import modelmem
from autodev.engines.claude import claudemotor
from autodev.engines.groq import groqbrain
from autodev.knowledge import memory
from autodev.knowledge.context import repo_map
from autodev.quality import invariants, uxtasks
from autodev.workflow import requirements

TASK_SCHEMA = """Cada tarefa é um objeto:
  BUILD (código, sempre com teste executável):
  {"key":"nome-curto-unico","kind":"build","req":"R-01 (requisito que esta tarefa faz avançar)","title":"imperativo curto","goal":"o que muda para o usuário e por quê (2-4 frases)",
   "files":["arquivos de implementação a criar/editar (máx. 3)"],"test_file":"tests/<nome>.test.js (ou tests/test_<nome>.py)",
   "contract":"API EXATA que o teste importa: caminho, nomes exportados, assinaturas, retorno",
   "spec":["comportamento verificável com VALORES CONCRETOS esperados (mín. 3; 1 caso de borda/erro)"],
   "reads":["docs/arquivos que o executor deve ler antes (ex.: resultado de uma pesquisa)"],"depends_on":["key ou id"]}
  RESEARCH (estudar/baixar o que falta: docs, algoritmos, assets livres CC0/MIT, bibliotecas):
  {"key":"...","kind":"research","req":"R-01","title":"...","goal":"o que precisamos descobrir/obter e para quê",
   "spec":["perguntas a responder / itens a obter, concretos"],"outputs":["docs/research/<nome>.md","assets/<arquivo>..."],
   "depends_on":[]}"""

RULES = """Regras (quem executa é um modelo FRACO; seja concreto e pequeno):
- BUILD: no máximo 3 arquivos e ~150 linhas novas. Maior que isso, divida.
- Entregue algo VERIFICÁVEL rodando código. Nada de "melhorar/refatorar/polir" sem valor medível; a EXCEÇÃO é defeito de interface medido (relatório QUALIDADE DE INTERFACE: controle cru, transborda no celular, texto quebrado, contraste): corrigi-lo é tarefa válida, citando o achado.
- spec com valores esperados escritos à mão, nunca "funciona corretamente".
- contract é a única ponte entre quem escreve o teste e quem implementa: tem de ser exato.
- Ordene por dependência. Prefira primeiro um fluxo ponta a ponta mínimo e USÁVEL, depois aprofundar.
- Se faltar conhecimento ou material (algoritmo, formato de arquivo, modelo 3D/textura livre, doc de API), crie uma tarefa RESEARCH antes e faça o BUILD ler o resultado em `reads`.
- Não repita o que o mapa de código já mostra funcionando.
- Estrutura (vale para todo projeto, desde a primeira tarefa): um arquivo = uma responsabilidade, com uma linha no topo dizendo para que serve; arquivo novo até 300 linhas; organize por funcionalidade (servidor fino, regra separada do acesso a dados, uma tela por arquivo). Arquivo que já passa de 700 linhas não recebe responsabilidade nova: ela nasce em arquivo próprio, listado em `files`, e o contrato diz quem o carrega."""

UX_RUBRIC = """RÉGUA DE UX (julgue como designer sênior de produto, não como testador; se a evidência traz QUADROS DA TRANSIÇÃO, ABRA-OS em ordem e veja o movimento):
1) fluxo: dá para cumprir a ação principal sem instrução, em poucos cliques? 2) hierarquia: o olho sabe onde ir; só um botão principal? 3) feedback: cada ação responde na hora; espera, sucesso e erro dizem o que aconteceu em linguagem humana? 4) movimento: as trocas de tela/aba/lista têm transição curta e com propósito, ou piscam? 5) estados: vazio, carregando e erro existem e orientam? 6) consistência e identidade: parece UM produto com personalidade, ou um formulário genérico? 7) texto: sem jargão técnico.
Um defeito de UX concreto (cite a tela e o quadro/medida) pode virar `gap` mesmo com o requisito 'atendido' funcionalmente; as MEDIÇÕES de experiência da evidência valem mais que a sua impressão."""

POLICY = """Política para pedidos grandes (o sistema confere por código; descumprir = tarefa/entrega recusada):
- NADA de 'corrida de módulos': toda tarefa cita em `req` o requisito R-xx que faz avançar. Módulo sem requisito é lixo, mesmo com teste verde.
- A PRIMEIRA entrega de um produto web é um fluxo completo e USÁVEL (home real do produto, com a ação principal funcionando de ponta a ponta); só depois amplie.
- NUNCA crie página/painel que exiba o estado do próprio AutoDev, 'progresso da engine', testes, commits ou pipeline dentro do produto. A home é o produto.
- Integração externa (chave de API, provedor de IA) exige TELA de configuração + botão 'Testar conexão' + erro REAL visível (a mensagem do provedor), nunca falha silenciosa.
- TELA É EXPERIÊNCIA, não só HTML: toda tarefa que cria ou muda tela descreve no `goal` a ação principal (uma só), os estados de espera, vazio e erro (mensagem real) e a transição ao trocar conteúdo (150-250 ms); `spec` cobre esses estados. O código acrescenta o bloco [UX] sozinho, mas o que você escrever vale mais.
- INTERFACE: todo produto web usa a base `autodev-ui.css` + `autodev-ui.js` (instaladas por código; AutodevUI.toast/busy/transition) e é MEDIDO num navegador real (layout em 390/768/1280 px e comportamento: feedback de espera, transição, hover, foco, formulário, navegação). Defeito medido vira tarefa sozinho (origem ux:*); não crie tarefa de "polir" sem citar o achado.
- IDENTIDADE: a primeira tarefa de tela de um produto novo define no CSS dele `--ui-accent`, `--ui-font` e `--ui-radius` coerentes com o tema (nada de azul padrão genérico) e a hierarquia de títulos.
- Pedido com modo manual E modo por IA/linguagem natural = requisitos e tarefas SEPARADOS; o manual funciona sem IA e sem chave."""


def extract_json(text: str) -> Dict[str, Any]:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(raw)


def validate_task(t: Dict[str, Any], test_dirs: List[str], req_ids: Optional[List[str]] = None) -> List[str]:
    k, errs = t.get("key", "?"), []
    kind = t.get("kind", "build")
    if req_ids:
        r = re.match(r"R-\d{2,3}", str(t.get("req", "")))
        if not r or r.group(0) not in req_ids:
            errs.append(f"{k}: `req` deve citar um requisito existente ({', '.join(req_ids[:6])}…); tarefa sem requisito é 'corrida de módulos'")
    if not t.get("title") or not t.get("goal"):
        errs.append(f"{k}: falta title/goal")
    if kind == "research":
        if not t.get("outputs"):
            errs.append(f"{k}: research precisa de outputs (arquivos que provam o resultado)")
        for o in t.get("outputs") or []:
            if re.search(r"[*?<>\[\]{}]|\.\.\.|\s\(", str(o)):
                errs.append(f"{k}: output `{o}` não é um caminho exato; liste cada arquivo por nome (ex.: assets/models/arvore.glb), sem curingas, <placeholders> nem comentários")
        if not t.get("spec"):
            errs.append(f"{k}: research precisa de spec (o que responder/obter)")
    elif kind == "build":
        if not t.get("files") or len(t["files"]) > 4:
            errs.append(f"{k}: files deve ter de 1 a 4 arquivos")
        tf = t.get("test_file", "")
        if not tf or not any(tf.startswith(d + "/") for d in test_dirs):
            errs.append(f"{k}: test_file deve ficar em {test_dirs}")
        if len(t.get("spec", [])) < 3:
            errs.append(f"{k}: spec precisa de pelo menos 3 itens concretos")
        if len(t.get("contract", "")) < 20:
            errs.append(f"{k}: contract vazio/curto")
    else:
        errs.append(f"{k}: kind inválido '{kind}'")
    return errs


def _has_cycle(deps: Dict[str, set]) -> bool:
    seen, stack = set(), set()

    def dfs(n):
        if n in stack:
            return True
        if n in seen:
            return False
        stack.add(n)
        bad = any(dfs(d) for d in deps.get(n, ()) if d in deps)
        stack.discard(n); seen.add(n)
        return bad
    return any(dfs(k) for k in deps)


def validate_batch(tasks: List[Dict[str, Any]], test_dirs: List[str], known_ids: List[str], req_ids: Optional[List[str]] = None) -> List[str]:
    if not tasks:
        return ["nenhuma tarefa"]
    keys = [t.get("key") for t in tasks]
    errs = ["keys duplicadas"] if len(set(keys)) != len(keys) else []
    for t in tasks:
        errs += validate_task(t, test_dirs, req_ids)
        for d in t.get("depends_on", []):
            if d not in keys and d not in known_ids:
                errs.append(f"{t.get('key')}: depends_on '{d}' não existe")
    if _has_cycle({t["key"]: set(t.get("depends_on", [])) for t in tasks if "key" in t}):
        errs.append("dependências circulares")
    return errs


_STOP = set("de da do das dos para com em no na nos nas por ao aos que uma um os as se sem ser como mais ou e a o é ele ela isso este esta".split())


def _words(s: str) -> set:
    return {w for w in re.findall(r"[\wà-ú./-]{3,}", (s or "").lower()) if w not in _STOP}


def find_duplicate(store, t: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Tarefa JÁ NA FILA (pendente ou rodando) que resolve o mesmo problema? Mesmo arquivo de teste, ou títulos muito parecidos (Jaccard >= 0,6),
    ou parecidos (>= 0,4) mexendo nos mesmos arquivos. Cada feedback/sugestão repetida gerava a mesma correção de novo (4x 'Servir estáticos de Buffer')."""
    w, files = _words(t.get("title", "")), set(t.get("files") or [])
    for x in store.tasks():
        if x["status"] not in ("pending", "running"):
            continue
        if t.get("test_file") and x.get("test_file") == t["test_file"]:
            return x
        wx = _words(x.get("title", ""))
        j = len(w & wx) / max(1, len(w | wx))
        if j >= 0.6 or (j >= 0.4 and files & set(x.get("files") or [])):
            return x
    return None


def merge_origin(store, tid: str, origin: str) -> None:
    t = store.get(tid)
    if origin and origin not in (t.get("origin") or ""):
        store.update(tid, origin=((t.get("origin") or "") + " | " + origin)[:400])


def enqueue(store, tasks: List[Dict[str, Any]], origin: str, extra_deps: Optional[List[str]] = None, dedupe: bool = False) -> Dict[str, str]:
    """Grava tarefas validadas na fila; resolve keys -> ids. Devolve mapa key->id. Com `dedupe`, tarefa igual a uma que já está na fila NÃO é criada:
    a chave aponta para a existente (as dependências seguem valendo) e a origem é somada."""
    key_to_id, dups = {}, set()
    for t in tasks:
        d = find_duplicate(store, t) if dedupe else None
        if d:
            key_to_id[t["key"]] = d["id"]; dups.add(t["key"])
            merge_origin(store, d["id"], origin)
            store.event("tarefa_duplicada", nova=t["title"][:100], existente=d["id"])
            continue
        tid = store.next_id()
        key_to_id[t["key"]] = tid
        uxtasks.enrich(t)                                   # tela nova ou mudada nasce com estados, espera e transição no spec
        store.add({"id": tid, "kind": t.get("kind", "build"), "title": t["title"], "goal": t["goal"],
                   "files": t.get("files", []), "test_file": t.get("test_file"), "contract": t.get("contract", ""),
                   "spec": t.get("spec", []), "outputs": t.get("outputs", []), "reads": t.get("reads", []),
                   "req": (re.match(r"R-\d{2,3}", str(t.get("req", ""))) or [None])[0],
                   "origin": origin, "replans": 0, "depends_on": []})
    for t in tasks:
        if t["key"] in dups:
            continue
        deps = [key_to_id.get(d, d) for d in t.get("depends_on", [])] + list(extra_deps or [])
        store.update(key_to_id[t["key"]], depends_on=deps)
    return key_to_id


LONG = {"assess_turn": 2.0}          # a avaliação EXECUTA cenários no produto (escreve e roda scripts): 15 min não bastam para 6 requisitos


def _live_cb(store, model: str):
    """Planejar/avaliar/triar também mostram na tela o modelo que de fato responde (não o pedido) e quanto já gastaram."""
    tok, usd = [0], [0.0]
    try:
        store.update_active(model_live=model, tok_task=0, tok_turn=0, usd_task=0.0)
    except Exception:
        pass

    def cb(e: Dict[str, Any]) -> None:
        try:
            if e.get("modelo"):
                store.update_active(model_live=e["modelo"], chave=e.get("chave", ""))
            if isinstance(e.get("tokens"), int):
                tok[0] += e["tokens"]
                store.update_active(tok_turn=tok[0], tok_task=tok[0])
            if isinstance(e.get("custo"), (int, float)):
                usd[0] += e["custo"]
                store.update_active(usd_task=round(usd[0], 4))
        except Exception:
            pass
        store.live(e)
    return cb


def _ask(project, store, agent, prompt: str, label: str, validator: Callable[[Dict[str, Any]], List[str]], tries: int = 3):
    errs: List[str] = ["sem resposta"]
    data: Dict[str, Any] = {}
    cur = prompt

    def gate(text: str) -> Optional[str]:
        """O JSON é conferido DENTRO da chamada: recusado, o modelo corrige na mesma conversa em vez de outra chamada reexplorar o projeto do zero."""
        try:
            problems = validator(extract_json(text))
            why = ("O validador recusou o JSON:\n- " + "\n- ".join(problems[:12]) + "\nCorrija e responda de novo SÓ com o bloco ```json``` completo.") if problems else None
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            why = f"Sua resposta não trouxe um JSON válido ({str(e)[:160]}). Responda de novo SÓ com o bloco ```json``` pedido, completo."
        store.event("portao", task=None, phase=label, ok=not why, motivo=(why or "")[:200])      # mede se conferir na conversa ajuda
        return why

    for attempt in range(tries):
        model = claudemotor.model_for(project.cfg["models"]["plan"], label)       # Claude só onde rende (avaliar/triar) e se o dono ligou
        store.set_active(**{**store.active, "phase": label, "model": model})
        if hasattr(agent, "set_context"):
            agent.set_context(phase=label, attempt=attempt + 1, task=None, gate=gate)
        try:
            res = agent.run(cur, project.dir, model, int(project.cfg["agent_timeout"] * LONG.get(label, 1)), on_event=_live_cb(store, model))
        finally:
            if hasattr(agent, "clear_context"):
                agent.clear_context()
        store.transcript("_plano", label, model, cur, res)
        store.event(label, attempt=attempt + 1, ok=res.ok, seconds=round(res.seconds, 1), tokens=res.tokens, usd=round(getattr(res, "cost", 0.0) or 0.0, 5), model=res.model or model)
        if not res.ok:
            errs = [f"agente falhou: {res.error}"]
            continue
        try:
            data = extract_json(res.text)
            errs = validator(data)
        except (json.JSONDecodeError, ValueError, KeyError) as e:
            data, errs = {}, [f"JSON inválido: {e}"]
        if not getattr(res, "infra", ""):
            try:                                          # veredito do validador: alimenta o livro-razão (quem pode ir na frente) e a memória de acertos
                groqbrain.record(label, groqbrain.engine_of(res.model or model), not errs)
                modelmem.record(res.model or model, label, None, None, not errs, res.tokens, getattr(res, "cost", 0.0) or 0.0, res.seconds)
            except OSError:
                pass
        if not errs:
            return data, []
        cur = prompt + "\n\n# SUA RESPOSTA ANTERIOR FOI REJEITADA PELO VALIDADOR\n- " + "\n- ".join(errs) + "\nCorrija e responda de novo."
    return data, errs


def _queue_summary(store, limit: int = 25) -> str:
    rows = [f"{t['id']} [{t['status']}] ({t.get('kind', 'build')}) {t['title']}" for t in store.tasks()[-limit:]]
    return "\n".join(rows) or "(fila vazia)"


def plan(project, store, agent, idea: str, max_tasks: int = 8) -> Tuple[List[Dict[str, Any]], List[str]]:
    cfg = project.cfg
    reqs = requirements.load(project)
    req_ids = [i["id"] for i in reqs["items"]] if reqs else None
    prompt = (
        f"Você é o PLANEJADOR de um sistema autônomo de desenvolvimento.\n\n# PROJETO {project.name}\n{project.brief()}\n\n"
        f"# MAPA DO CÓDIGO ATUAL\n{repo_map(project.dir, cfg['src_dirs'], [], 6000)}\n\n"
        f"# FILA ATUAL\n{_queue_summary(store)}\n\n# REGRAS IMUTÁVEIS (o sistema as impõe por código; não as planeje, não as contradiga)\n{invariants.rules_text(project)}\n\n# PEDIDO DO USUÁRIO\n{idea}\n\n"
        + (f"# REQUISITOS AINDA NÃO ATENDIDOS (a matriz que define 'pronto'; core primeiro; cada tarefa deve avançar um deles)\n{requirements.render(reqs, only_pending=True)}\n\n" if reqs else "")
        + (mem + "\n\n" if (mem := memory.context(project, idea)) else "")
        + f"{RULES}\n\n{POLICY}\n\n{TASK_SCHEMA}\n\n{memory.DECISIONS_SCHEMA}\n\n"
        f"Gere no máximo {max_tasks} tarefas. Responda APENAS com um bloco ```json {{\"tasks\":[...],\"decisions\":[...opcional]}}```. "
        f"Você pode ler arquivos do projeto, mas NÃO altere nada."
    )
    known = [t["id"] for t in store.tasks()]
    data, errs = _ask(project, store, agent, prompt, "plan_turn",
                      lambda d: validate_batch(d.get("tasks", []), cfg["test_dirs"], known, req_ids))
    if errs:
        return [], errs
    tasks = data["tasks"][:max_tasks]
    m = enqueue(store, tasks, origin=f"plan:{idea[:80]}", dedupe=True)
    memory.record_from_model(project, store, data, "plano")
    store.event("planned", count=len(tasks), idea=idea[:120])
    return [store.get(i) for i in m.values()], []


TEMPLATE_MARK = "(1-3 frases: o que o produto faz"
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".rb", ".php", ".c", ".cpp", ".cs", ".html", ".css", ".vue", ".svelte"}
SKIP_DIRS = {".git", "node_modules", ".autodev", ".worktrees", "__pycache__", "tests", "test", "vendor", "dist", "build", ".venv", "venv", "feedback"}


def code_files(root) -> List[str]:
    out: List[str] = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".")]
        for f in fn:
            if os.path.splitext(f)[1].lower() in CODE_EXT:
                out.append(os.path.relpath(os.path.join(dp, f), root))
        if len(out) > 400:
            break
    return out


def needs_analysis(project) -> bool:
    """Pasta que já tem código mas cujo CONTEXT.md ainda é o modelo em branco: ninguém estudou o que existe."""
    return TEMPLATE_MARK in project.brief() and len(code_files(project.dir)) >= 2


def analyze(project, store, agent) -> Tuple[bool, str]:
    """O modelo forte ESTUDA a pasta e devolve o resumo; o CÓDIGO grava o CONTEXT.md (o modelo não edita nada)."""
    cfg = project.cfg
    files = code_files(project.dir)
    prompt = (
        f"Você é o ANALISTA de um sistema autônomo de desenvolvimento. Esta pasta JÁ TEM código. Estude-a de verdade "
        f"(leia os arquivos principais com suas ferramentas, veja como roda e como testa) e escreva o RESUMO DO PROJETO "
        f"que todo desenvolvedor futuro lerá antes de mexer.\n\n# PASTA\n{project.dir}\n\n# ARQUIVOS DE CÓDIGO ({len(files)})\n"
        + "\n".join(files[:80]) + f"\n\n# MAPA\n{repo_map(project.dir, cfg['src_dirs'], [], 4000)}\n\n"
        f"# COMANDO DE TESTE CONFIGURADO\n{cfg['test_cmd']}\n\n"
        f"Responda APENAS com o markdown do resumo (começando com `# `), no máximo 3000 caracteres, com estas seções:\n"
        f"## O que é\n## Como rodar e testar (comandos REAIS que você conferiu)\n## Estrutura (pastas/arquivos principais e o que cada um faz)\n"
        f"## O que já funciona de verdade / o que é só esqueleto ou está quebrado\n## Convenções (linguagem, estilo, o que não usar)\n"
        f"Seja honesto: afirme só o que viu no código. NÃO altere nenhum arquivo."
    )
    cur, err = prompt, "sem resposta"
    for attempt in range(2):
        pm = claudemotor.model_for(cfg["models"]["plan"], "analise")
        store.set_active(task=None, phase="analisando o projeto", model=agent.shown(pm))
        res = agent.run(cur, project.dir, pm, cfg["agent_timeout"], on_event=_live_cb(store, pm))
        store.transcript("_plano", "analise", pm, cur, res)
        if not res.ok:
            err = f"agente falhou: {res.error}"; continue
        text = res.text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        i = text.find("# ")
        text = text[i:] if i >= 0 else text
        if not text.startswith("# ") or len(text) < 400:
            err = "o resumo precisa começar com '# ' e ter pelo menos 400 caracteres"
        elif len(text) > 3500:
            err = f"o resumo tem {len(text)} caracteres; o máximo é 3500 — resuma"
        elif TEMPLATE_MARK in text:
            err = "o resumo ainda contém o texto-modelo; escreva o conteúdo real"
        else:
            (project.dir / cfg["brief"]).write_text(text + "\n")
            store.event("analyzed", chars=len(text), arquivos=len(files))
            return True, ""
        cur = prompt + f"\n\n# SUA RESPOSTA ANTERIOR FOI REJEITADA\n{err}\nCorrija e responda de novo."
    return False, err


def triage(project, store, agent, task: Dict[str, Any], failure: str) -> Tuple[str, List[str]]:
    """Tarefa falhou/ficou bloqueada: o modelo forte decide mudar o PLANO (adicionar, modificar, remover).
    Devolve (resumo, erros). O estado da tarefa original é ajustado aqui."""
    cfg = project.cfg
    prompt = (
        f"Você é o TRIAGISTA de um sistema autônomo. Uma tarefa falhou mesmo após várias tentativas de um modelo fraco.\n"
        f"Decida como mudar o PLANO para destravar. Causas comuns: tarefa grande demais (divida), falta um pré-requisito "
        f"(crie tarefa antes), falta conhecimento/material (crie RESEARCH), contrato/spec errado (corrija), "
        f"o teste exige algo irreal (corrija o spec), tarefa obsoleta ou inviável (remova).\n\n"
        f"# PROJETO {project.name}\n{project.brief()}\n\n# MAPA DO CÓDIGO\n{repo_map(project.dir, cfg['src_dirs'], task.get('files', []), 5000)}\n\n"
        f"# FILA\n{_queue_summary(store)}\n\n{memory.context(project, task.get('title', '') + ' ' + task.get('goal', '') + ' ' + failure[-400:]) or ''}\n\n# TAREFA QUE FALHOU ({task['id']}, replans={task.get('replans', 0)})\n"
        f"{json.dumps({k: task.get(k) for k in ('kind', 'title', 'goal', 'files', 'test_file', 'contract', 'spec', 'outputs', 'reads')}, ensure_ascii=False, indent=1)}\n\n"
        f"# FALHA (saída real)\n{failure[-3500:]}\n\n{RULES}\n\n{POLICY}\n\n{TASK_SCHEMA}\n\n"
        f"{memory.DECISIONS_SCHEMA}\nSe a causa for CONFLITO entre contratos/testes de tarefas diferentes, registre em `decisions` qual contrato vale daqui pra frente.\n\n"
        f"Responda APENAS com ```json {{\"analysis\":\"causa em 1-2 frases\",\"decisions\":[...opcional],\"actions\":[\n"
        f"  {{\"op\":\"add\",\"before\":true,\"task\":{{...tarefa...}}}},   // before=true: a tarefa que falhou passa a depender dela\n"
        f"  {{\"op\":\"modify\",\"id\":\"{task['id']}\",\"fields\":{{\"contract\":\"..\",\"spec\":[..],\"files\":[..],\"goal\":\"..\"}}}},\n"
        f"  {{\"op\":\"drop\",\"id\":\"T-xxx\",\"reason\":\"..\"}}\n]}}```"
    )

    def check(d: Dict[str, Any]) -> List[str]:
        acts = d.get("actions")
        if not acts:
            return ["actions vazio: proponha ao menos uma ação (add/modify/drop)"]
        adds = [a["task"] for a in acts if a.get("op") == "add"]
        for t_ in adds:                       # tarefa nova da triagem herda o requisito da que falhou
            if task.get("req") and not t_.get("req"):
                t_["req"] = task["req"]
        errs = validate_batch(adds, cfg["test_dirs"], [t["id"] for t in store.tasks()]) if adds else []
        ids = {t["id"] for t in store.tasks()}
        for a in acts:
            if a.get("op") in ("modify", "drop") and a.get("id") not in ids:
                errs.append(f"ação {a.get('op')} com id inexistente {a.get('id')}")
            if a.get("op") not in ("add", "modify", "drop"):
                errs.append(f"op inválida {a.get('op')}")
        return errs

    data, errs = _ask(project, store, agent, prompt, "triage_turn", check, tries=2)
    if errs:
        return "", errs
    before_ids: List[str] = []
    for a in data["actions"]:
        if a["op"] == "add":
            m = enqueue(store, [a["task"]], origin=f"triage:{task['id']}")
            if a.get("before", True):
                before_ids += list(m.values())
        elif a["op"] == "modify":
            allowed = {k: v for k, v in a.get("fields", {}).items()
                       if k in ("title", "goal", "files", "test_file", "contract", "spec", "outputs", "reads", "depends_on")}
            store.update(a["id"], **allowed)
        elif a["op"] == "drop":
            store.update(a["id"], status="dropped", error=f"removida pelo triagista: {a.get('reason', '')[:200]}")
    cur = store.get(task["id"])
    if cur["status"] != "dropped":
        store.update(task["id"], status="pending", attempts=0, replans=cur.get("replans", 0) + 1,
                     depends_on=list(dict.fromkeys(cur["depends_on"] + before_ids)), error=None)
    memory.record_from_model(project, store, data, f"triagem:{task['id']}")
    store.add_lesson(f"{task['id']} falhou e o plano mudou: {data.get('analysis', '')}", task.get("files"))
    store.event("replanned", task=task["id"], analysis=data.get("analysis", "")[:200], actions=len(data["actions"]))
    return data.get("analysis", ""), []


def _slice_block(reqs: Dict[str, Any], slice_items: List[Dict[str, Any]], project) -> str:
    """Prompt da fatia: os requisitos a PROVAR agora (com cenário) + os demais só como contexto (sem cenário, sem custo de leitura)."""
    ids = {i["id"] for i in slice_items}
    rows = []
    for i in slice_items:
        rows.append(f"- {i['id']} [{i['prioridade']}] (último status: {i['status']}; motivo da verificação: {i.get('_porque', 'pendente')}) {i['titulo']}\n"
                    f"    cenário: {i['cenario']}" + (f"\n    última evidência: {str(i.get('evidencia', ''))[:200]}" if i.get("evidencia") else ""))
    others = [i for i in reqs["items"] if i["id"] not in ids and i["status"] != "substituido"]
    return (f"# REQUISITOS PARA PROVAR AGORA ({len(slice_items)} de {len(reqs['items'])}; os demais entram nas próximas avaliações)\n"
            "Para CADA um, EXECUTE o cenário de verdade: suba o produto, abra no navegador real (Firefox/Playwright) e faça os passos como a pessoa faria. "
            "Em `executado` ponha true SÓ se você de fato rodou os passos do cenário e viu o resultado (false se apenas leu código/capturas: nesse caso o requisito NÃO pode ser `atendido`); em `evidencia` escreva o que você VIU/RODOU. Se não conseguiu executar, diga o que impediu e use `parcial` (nunca `atendido` sem ter visto funcionar). "
            f"Capturas úteis: salve em {project.evidence_dir}. Não gaste tempo com requisitos fora desta lista.\n" + "\n".join(rows) + "\n\n"
            f"# OUTROS REQUISITOS (só contexto e ids para `req` das tarefas; NÃO julgue agora)\n{requirements.render({'items': others}, with_scenario=False)}\n\n")


def assess(project, store, agent, idea: str, evidence: str, max_new: int = 5, findings: Optional[List[Dict[str, Any]]] = None) -> Tuple[Dict[str, Any], List[str]]:
    """Quando a fila acaba: o pedido foi atendido DE VERDADE? Veredito POR REQUISITO; quem decide 'done' é o CÓDIGO
    (todos os core atendidos com evidência e nenhum achado grave da sonda). Se não, quais tarefas fecham as lacunas?"""
    cfg = project.cfg
    reqs = requirements.load(project)
    req_ids = [i["id"] for i in reqs["items"]] if reqs else None
    blk = requirements.blockers(findings)
    # VERIFICAÇÃO EM FATIAS: poucos requisitos por turno, provados no navegador, em vez de 38 olhados de relance
    slice_items: List[Dict[str, Any]] = []
    if reqs:
        live = [i for i in reqs["items"] if i["status"] != "substituido"]
        slice_items = requirements.verification_slice(reqs, store.tasks()) or requirements.pending(reqs)[:requirements.SLICE]
        if len(slice_items) >= len(live):
            slice_items = []                                      # a matriz inteira cabe: avalia tudo
    sliced = bool(slice_items)
    slice_ids = [i["id"] for i in slice_items] if sliced else (req_ids or [])
    stale_before = len(requirements.stale(reqs, store.tasks())) if reqs else 0
    prompt = (
        f"Você é o AVALIADOR cético de um sistema autônomo. A fila de tarefas acabou. Decida se o pedido do usuário "
        f"foi realmente atendido do ponto de vista de quem vai USAR o produto. Testes verdes NÃO bastam: confira se o "
        f"fluxo existe ponta a ponta, se está ligado (não é código solto), e se funciona. Você pode ler arquivos e "
        f"executar comandos (ex.: iniciar o servidor, rodar o demo) — mas NÃO altere arquivos do projeto. "
        f"Se a evidência listar CAPTURAS DE TELA, ABRA cada arquivo de imagem (view_file) e julgue o que aparece de verdade "
        f"(tela em branco, erro, layout quebrado e botão ausente reprovam). "
        f"{UX_RUBRIC}\n\n"
        f"A SONDA DE USO REAL é evidência OBRIGATÓRIA e medida por código: um requisito afetado por um ACHADO GRAVE dela "
        f"(erro de JS, tela em branco, painel falso, botões mortos, link quebrado) NÃO pode ser 'atendido'.\n\n"
        f"# PROJETO {project.name}\n{project.brief()}\n\n# PEDIDO ORIGINAL\n{idea}\n\n"
        + (_slice_block(reqs, slice_items, project) if sliced else
           (f"# REQUISITOS (dê um veredito para CADA um, refazendo o cenário: abra o produto, use como a pessoa usaria)\n{requirements.render(reqs)}\n\n" if reqs else ""))
        + (mem + "\n\n" if (mem := memory.context(project, idea)) else "")
        + f"# MAPA DO CÓDIGO\n{repo_map(project.dir, cfg['src_dirs'], [], 6000)}\n\n# TAREFAS\n{_queue_summary(store, 40)}\n\n"
        f"# EVIDÊNCIA MEDIDA PELO SISTEMA\n{evidence}\n\n{RULES}\n\n{POLICY}\n\n{TASK_SCHEMA}\n\n"
        + ((f"Responda APENAS com ```json {{\"summary\":\"o que você PROVOU e o que falta, honesto\",\"requirements\":[um veredito para CADA requisito da fatia: {', '.join(slice_ids)}, no formato "
           "{\"id\":\"R-01\",\"status\":\"atendido|parcial|falhou|substituido\",\"executado\":true|false,\"evidencia\":\"o que você VIU/RODOU\",\"decisao\":\"[M-xxx], só para substituido\"}],"
           f"\"gaps\":[tarefas novas com `req`, no máximo {max_new}, SÓ para requisito da fatia que falhou/está incompleto por FALTA DE CÓDIGO; se faltou só prova, não crie tarefa]}}```. "
           "Quem decide se está pronto é o sistema; não escreva done. Use `substituido` SÓ quando uma decisão FIXADA do dono (com id) contradiz o requisito; cite o id em `decisao`." ) if sliced else
          "Responda APENAS com ```json {\"summary\":\"o que funciona e o que falta, honesto\","
           "\"requirements\":[{\"id\":\"R-01\",\"status\":\"atendido|parcial|falhou|nao_verificado|substituido\",\"evidencia\":\"o que você VIU/RODOU (obrigatória para atendido)\",\"decisao\":\"[M-xxx], só para substituido\"}],"
           f"\"gaps\":[...tarefas novas com `req`, no máximo {max_new}, para o que não está atendido...]}}```. "
           "Quem decide se está pronto é o sistema, contando os requisitos core atendidos; não escreva done. "
           "Use `substituido` SÓ quando uma decisão FIXADA do dono (acima, com id) contradiz o requisito e cumpri-lo desobedeceria o dono; cite o id em `decisao` (o sistema confere)."
           if reqs else
           f"Responda APENAS com ```json {{\"done\":true|false,\"summary\":\"o que funciona e o que falta, honesto\","
           f"\"gaps\":[...tarefas novas, no máximo {max_new}, só se done=false...]}}```")
    )
    known = [t["id"] for t in store.tasks()]

    def check(d: Dict[str, Any]) -> List[str]:
        if reqs is None:
            if not isinstance(d.get("done"), bool):
                return ["campo done (true/false) obrigatório"]
            if d["done"]:
                return []
            gaps = d.get("gaps", [])
            return validate_batch(gaps, cfg["test_dirs"], known) if gaps else ["done=false exige gaps com novas tarefas"]
        vs = d.get("requirements")
        if not isinstance(vs, list) or not all(isinstance(v, dict) for v in vs):
            return ["requirements (lista de vereditos por requisito) obrigatório"]
        got = {v.get("id") for v in vs}
        errs = [f"requisito desconhecido {x}" for x in sorted(str(g) for g in got if g not in req_ids)]
        if set(slice_ids) - got:
            errs.append("faltam vereditos para: " + ", ".join(sorted(set(slice_ids) - got)))
        if errs:
            return errs
        done, _, _ = requirements.decide(reqs, vs, findings, memory.load(project.state_dir))
        if done:
            return []
        gaps = d.get("gaps", [])
        if sliced and not any(v.get("status") == "falhou" for v in vs):      # fatia sem defeito provado: faltou prova ou já há tarefa — não obriga a inventar tarefa
            return validate_batch(gaps, cfg["test_dirs"], known, req_ids) if gaps else []
        why = "requisitos core não atendidos" + (" e achados graves da sonda" if blk else "")
        return validate_batch(gaps, cfg["test_dirs"], known, req_ids) if gaps else [f"{why}: devolva gaps (tarefas com `req`) que fechem as lacunas"]

    data, errs = _ask(project, store, agent, prompt, "assess_turn", check, tries=2)
    if errs:
        return {}, errs
    if reqs is not None:
        done, cov, _ = requirements.decide(reqs, data["requirements"], findings, memory.load(project.state_dir))
        requirements.apply_verdicts(project, data["requirements"], findings)
        data["done"], data["coverage"] = done, cov
        data["blockers"] = [f"{f['kind']} {f['page']}" for f in blk]
        left = len(requirements.stale(requirements.load(project), store.tasks()))
        data["verificados"], data["restam_verificar"] = len(slice_ids) if sliced else len(req_ids or []), left
        data["reverify"] = bool(sliced and left and left < stale_before)      # ainda há requisito sem prova atual e esta rodada andou: próxima fatia
        if data["done"] and left:                                              # 'pronto' só com TODOS provados depois da última mudança
            data["done"] = False
    if not data["done"]:
        enqueue(store, data.get("gaps", [])[:max_new], origin="assess")
    store.event("assessed", done=data["done"], summary=data.get("summary", "")[:300],
                **({"atendidos": data["coverage"]["atendidos"], "total": data["coverage"]["total"],
                    "core": f"{data['coverage']['core_atendidos']}/{data['coverage']['core_total']}",
                    "verificados": data["verificados"], "restam_verificar": data["restam_verificar"]} if reqs is not None else {}))
    return data, []
