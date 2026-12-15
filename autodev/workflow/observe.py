"""POR DENTRO DE UM PROJETO: o caminho de uma tarefa (nós, arestas, motores, espera) e os logs dela, montados do disco por código.

Lê `events.jsonl` (o que o código mediu), o fim de `live.jsonl` (o que o agente está fazendo), `status.json` e `tasks.json`. Só leitura, sem modelo.
A execução mostrada é a ÚLTIMA da tarefa (do último `task_start` dela até a próxima tarefa começar); as anteriores só são contadas."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from autodev.core.store import Store, tail_jsonl
from autodev.knowledge import diagnose
from autodev.workflow import flowmap, obstext, team

# o caminho de uma tarefa na arquitetura atual, na ordem (a triagem é o desvio de quem falha)
NODES = [("fila", "Fila e prioridade"), ("worktree", "Worktree isolado"), ("base", "Suíte base"), ("teste", "Teste primeiro"),
         ("construir", "Construir"), ("portao", "Portão na conversa"), ("verificar", "Verificação física"), ("integrar", "Merge e evidência"),
         ("triagem", "Triagem")]
LABEL = dict(NODES)
PATH = [n for n, _ in NODES if n != "triagem"]

PHASE_NODE = {"preparando": "worktree", "suíte base": "base", "escrevendo teste": "teste", "tester": "teste", "implementando": "construir",
              "builder": "construir", "repairer": "construir", "consertando a suíte": "construir", "researcher": "construir",
              "verificando": "verificar", "integrando": "integrar", "triagem": "triagem", "triage_turn": "triagem"}
DOING = {"plan_turn": "planejando ou avaliando", "triage_turn": "fazendo triagem", "tester": "escrevendo um teste", "builder": "escrevendo código",
         "repairer": "consertando um erro", "researcher": "pesquisando"}
WAITING = "todos os modelos"            # como o motor avisa que a volta inteira falhou e ele vai esperar
LIVE_BYTES = 3 * 1024 * 1024            # o registro ao vivo cresce sem limite: só o fim interessa
MAX_LOGS = 400
MAX_TASKS = 20
_CARDS: Dict[str, tuple] = {}           # pasta de estado -> (assinatura dos arquivos, resumo): o orquestrador pergunta a cada 2,5 s


def _window(events: List[Dict[str, Any]], tid: str) -> List[Dict[str, Any]]:
    """Os eventos da última execução da tarefa: a escolha na fila, e do `task_start` até outra tarefa começar."""
    starts = [i for i, e in enumerate(events) if e.get("kind") == "task_start" and e.get("task") == tid]
    if not starts:
        return [e for e in events if e.get("task") == tid]
    first = starts[-1]
    out = [e for e in events[max(0, first - 30):first] if e.get("kind") == "task_pick" and e.get("task") == tid][-1:]
    for i in range(first, len(events)):
        e = events[i]
        if i > first and e.get("kind") == "task_start":
            break
        if e.get("task") == tid or (not e.get("task") and e.get("kind") == "triage_turn"):      # a triagem não anota a tarefa
            out.append(e)
    return out


def _graph(window: List[Dict[str, Any]]) -> Dict[str, Any]:
    nodes = {n: {"id": n, "rotulo": label, "turnos": 0, "tokens": 0, "segundos": 0.0, "passou": 0, "falhas": 0, "nota": "", "ultimo": ""}
             for n, label in NODES}
    backs: Dict[tuple, int] = {}

    def mark(nid: str, ok: Optional[bool], note: str = "") -> None:
        n = nodes[nid]
        if ok is not None:
            n["passou" if ok else "falhas"] += 1
            n["ultimo"] = "passou" if ok else "falhou"
        if note:
            n["nota"] = str(note)[:220]

    def back(a: str, b: str) -> None:
        backs[(a, b)] = backs.get((a, b), 0) + 1

    for e in window:
        k = e.get("kind")
        if k == "task_pick":
            mark("fila", True, e.get("motivos"))
        elif k == "task_start":
            mark("fila", True); mark("worktree", True, e.get("title"))
        elif k == "suite_base":
            mark("base", True, e.get("line"))
        elif k == "tarefa_adiada":
            mark("base", False, e.get("reason"))
        elif k in ("agent_turn", "triage_turn"):
            nid = "triagem" if k == "triage_turn" else PHASE_NODE.get(e.get("phase"), "construir")
            n = nodes[nid]
            n["turnos"] += 1; n["tokens"] += int(e.get("tokens") or 0); n["segundos"] += float(e.get("seconds") or 0)
            mark(nid, bool(e.get("ok")), "" if e.get("ok") else e.get("error"))
        elif k == "teste_recusado":
            mark("teste", False, e.get("motivo")); back("teste", "teste")
        elif k == "test_red":
            mark("teste", True, e.get("line"))
        elif k == "portao":
            nid = PHASE_NODE.get(e.get("phase"), "")
            if nid == "construir":
                mark("portao", bool(e.get("ok")), e.get("motivo"))
                if not e.get("ok"):
                    back("portao", "construir")
        elif k == "attempt_failed":
            mark("verificar", False, e.get("line")); back("verificar", "construir")
        elif k == "verificacao" and e.get("ok"):
            mark("verificar", True, e.get("linha")); nodes["verificar"]["segundos"] += float(e.get("seconds") or 0)
        elif k == "task_done":
            if not nodes["verificar"]["passou"]:
                mark("verificar", True, e.get("tests"))
            mark("integrar", True, "commit " + str(e.get("commit") or ""))
        elif k == "task_error":
            mark("integrar" if "merge" in str(e.get("error")) else "construir", False, e.get("error"))
        elif k == "task_failed":
            back("verificar" if nodes["verificar"]["falhas"] else "construir", "triagem")
        elif k == "replanned":
            mark("triagem", True, e.get("analysis")); back("triagem", "fila")
    return {"nodes": nodes, "backs": backs}


def _engines(window: List[Dict[str, Any]], now_model: str) -> List[Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}

    def get(name: str) -> Dict[str, Any]:
        return out.setdefault(name, {"modelo": name, "turnos": 0, "ok": 0, "tokens": 0, "pedido": [], "agora": False})
    for e in window:
        if e.get("kind") != "agent_turn":
            continue
        m = get(e.get("model_real") or e.get("model") or "?")
        m["turnos"] += 1; m["ok"] += bool(e.get("ok")); m["tokens"] += int(e.get("tokens") or 0)
        if e.get("model") and e["model"] != m["modelo"] and e["model"] not in m["pedido"]:
            m["pedido"].append(e["model"])
    if now_model:
        get(now_model)["agora"] = True
    return sorted(out.values(), key=lambda m: (not m["agora"], -m["tokens"], m["modelo"]))


def _short_path(text: str) -> str:
    """Caminho de worktree é ruído: fica o relativo ao projeto."""
    head, sep, tail = str(text).partition("/.worktrees/")
    if not sep:
        return str(text)
    cut = head.rfind(" /")
    return (head[:cut + 1] if cut >= 0 else "") + tail.partition("/")[2]


def _system_line(e: Dict[str, Any]) -> Optional[tuple]:
    """(nó, nível, texto) de um evento do sistema; None = não é notícia."""
    k = e.get("kind")
    if k == "task_pick":
        return "fila", "info", f"escolhida na fila: {e.get('motivos', '')}"
    if k == "task_start":
        return "worktree", "info", "tarefa começou num worktree novo"
    if k == "suite_base":
        return "base", "info", f"suíte antes da tarefa: {e.get('line', '')}"
    if k == "tarefa_adiada":
        return "base", "aviso", f"voltou para a fila sem ser tentada: os testes já falhavam antes dela ({e.get('reason', '')})"
    if k == "suite_ja_verde":
        return "base", "ok", "os testes já passam: nada a consertar"
    if k == "teste_recusado":
        return "teste", "aviso", f"teste recusado: {e.get('motivo', '')}"
    if k == "teste_antigo_atualizado":
        return "teste", "aviso", f"teste antigo atualizado em {e.get('arquivo', '')}:{e.get('linha', '')} — antes `{e.get('antes', '')}`, agora `{e.get('depois', '')}`"
    if k == "test_red":
        return "teste", "ok", f"teste nasceu vermelho ({e.get('cases', '?')} casos)"
    if k == "agent_turn":
        nid = PHASE_NODE.get(e.get("phase"), "construir")
        who = e.get("model_real") or e.get("model")
        txt = obstext.call(str(who), float(e.get("seconds") or 0), int(e.get("tokens") or 0))
        return nid, "info" if e.get("ok") else "erro", txt if e.get("ok") else f"{txt} Falhou: {obstext.human(str(e.get('error', '')))}"
    if k == "portao":
        ok = e.get("ok")
        return "portao", "ok" if ok else "aviso", "portão aprovou" if ok else f"portão devolveu: {e.get('motivo', '')}"
    if k == "attempt_failed":
        return "verificar", "erro", f"tentativa {e.get('attempt')} reprovada: {e.get('line', '')}"
    if k == "verificacao":
        return ("verificar", "ok", f"verificação aprovou: {e.get('linha', '')}") if e.get("ok") else None
    if k == "task_done":
        return "integrar", "ok", f"integrada em {e.get('commit', '')}: {e.get('tests', '')}"
    if k == "task_failed":
        return "triagem", "erro", f"falhou: {e.get('reason', '')}"
    if k == "task_error":
        return "integrar" if "merge" in str(e.get("error")) else "construir", "erro", f"erro interno: {e.get('error', '')}"
    if k == "triage_turn":
        return "triagem", "info" if e.get("ok") else "erro", f"triagem respondeu ({e.get('model', '?')})"
    if k == "replanned":
        return "triagem", "aviso", f"plano ajustado: {e.get('analysis', '')}"
    if k == "scope_extra":
        return "integrar", "aviso", f"mexeu fora do escopo: {e.get('arquivos', '')}"
    if k == "suite_instavel":
        return "verificar", "aviso", f"teste instável: {e.get('testes', '')}"
    return None


def _logs(window: List[Dict[str, Any]], live: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    repeated: Dict[tuple, Dict[str, Any]] = {}

    def add(t: float, origem: str, nivel: str, no: str, texto: str, detalhe: str = "", modelo: str = "") -> None:
        raw = _short_path(texto)[:400]
        shown = obstext.human(raw)
        item = {"t": t, "desde": t, "origem": origem, "nivel": nivel, "no": no, "etapa": LABEL.get(no, no), "texto": shown,
                "bruto": raw if shown != raw else "", "detalhe": str(detalhe)[:900], "modelo": modelo, "vezes": 1}
        if origem == "motor" or raw.startswith("agente iniciado"):      # o mesmo aviso ou chamada em laço vira UMA linha com a contagem
            key = (no, shown)
            if key in repeated:
                old = repeated[key]
                old.update(t=t, bruto=item["bruto"], vezes=old["vezes"] + 1)
                return
            repeated[key] = item
        out.append(item)

    for e in window:
        line = _system_line(e)
        if line:
            add(e.get("t") or 0, "sistema", line[1], line[0], line[2])
    for j in live:
        tipo, no, t = j.get("tipo"), PHASE_NODE.get(j.get("fase"), "construir"), j.get("t") or 0
        text, model = str(j.get("resumo", "")), str(j.get("modelo") or "")
        if tipo == "ferramenta":
            if j.get("estado") == "feito":
                add(t, "ferramenta", "info", no, obstext.tool(str(j.get("ferramenta", "?")), _short_path(text)), j.get("saida", ""), model)
        elif tipo == "erro":
            add(t, "motor", "erro", no, text, "", model)
        elif tipo == "cota":
            add(t, "motor", "aviso", no, text, "", model)
        elif tipo == "resposta":
            add(t, "agente", "info", no, "resposta do agente", text, model)
        elif tipo == "inicio":
            add(t, "agente", "info", no, text, "", model)
    out.sort(key=lambda x: x["t"])
    return out[-MAX_LOGS:]


def _waiting(live: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Quantas voltas sem nenhum motor responder desde a última vez que o agente avançou. Sai do registro ao vivo: o `cota` do status.json
    some a cada nova tentativa, justamente enquanto o laço continua."""
    rounds, since, msg, why = 0, 0.0, "", []
    for j in reversed(live):
        tipo, text = j.get("tipo"), str(j.get("resumo", ""))
        if tipo in ("ferramenta", "pensamento", "resposta"):
            break
        if tipo == "cota" and text.startswith(WAITING):
            rounds += 1; since = j.get("t") or since; msg = msg or text
        elif tipo == "erro" and obstext.human(text[:400]) not in why and len(why) < 4:
            why.append(obstext.human(text[:400])[:220])
    return {"msg": msg[:300], "voltas": rounds, "desde": since, "motivos": why} if rounds else None


def _recent(events: List[Dict[str, Any]], tasks: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: List[str] = []
    for e in reversed(events):
        if e.get("kind") == "task_start" and e.get("task") not in seen:
            seen.append(e["task"])
            if len(seen) >= MAX_TASKS:
                break
    return [{"id": i, "title": str(tasks.get(i, {}).get("title", ""))[:90], "status": tasks.get(i, {}).get("status", "")} for i in seen]


def snapshot(state_dir: Path, task: str = "", running: bool = False) -> Dict[str, Any]:
    state_dir = Path(state_dir)
    store = Store(state_dir, state_dir.name)
    tasks = {t["id"]: t for t in store.tasks()}
    events = list(flowmap.read_events(state_dir))
    try:
        status = json.loads(store.status_file.read_text())
    except (OSError, ValueError):
        status = {}
    active = dict(status.get("active") or {}) if running else {}
    recent = _recent(events, tasks)
    tid = task or active.get("task") or (recent[0]["id"] if recent else "")
    mine = bool(tid) and active.get("task") == tid
    phase = str(active.get("phase") or "")
    busy = DOING.get(phase, phase) or "entre uma tarefa e outra"        # rodando sem etapa desta tarefa: nunca é "parada"
    base = {"tarefas": recent, "rodando": running, "now": time.time(), "fazendo": busy if running and not (mine and PHASE_NODE.get(phase)) else ""}
    # quem trabalha agora vale para o projeto todo, mesmo olhando uma tarefa antiga
    tail = [j for j in tail_jsonl(store.live_file, 64 * 1024) if j.get("task") == active.get("task")] if running else []
    base["agora_equipe"] = team.current(active, tail, running)
    if not tid or (tid not in tasks and not any(r["id"] == tid for r in recent)):
        return {**base, "equipe": team.roster([], events, base["agora_equipe"], base["now"]), "tarefa": None, "agora": None, "nos": [], "arestas": [], "motores": [], "espera": None, "logs": [], "resumo": [],
                "totais": {"turnos": 0, "tokens": 0, "segundos": 0, "execucoes": 0}}
    window = _window(events, tid)
    start = next((e.get("t") or 0 for e in window if e.get("kind") == "task_start"), 0)
    live = [j for j in tail_jsonl(store.live_file, LIVE_BYTES) if j.get("task") == tid and (j.get("t") or 0) >= start - 1]
    graph = _graph(window)
    nodes, current = graph["nodes"], PHASE_NODE.get(active.get("phase"), "") if mine else ""
    reached = max([PATH.index(n) for n in PATH if nodes[n]["passou"] or nodes[n]["falhas"] or n == current], default=-1)
    for nid, n in nodes.items():
        if nid == current:
            n["estado"] = "agora"
        elif n["ultimo"]:
            n["estado"] = "feito" if n["ultimo"] == "passou" else "falhou"
        else:                                   # sem evento e já ficou para trás: não rodou nesta execução (ex.: o teste já existia)
            n["estado"] = "pulado" if nid in PATH and PATH.index(nid) < reached else "pendente"
        n["segundos"] = round(n["segundos"])
        del n["ultimo"]
    edges = [{"de": a, "para": b, "tipo": "segue", "vezes": 0} for a, b in zip(PATH, PATH[1:])]
    edges += [{"de": a, "para": b, "tipo": "volta", "vezes": v} for (a, b), v in graph["backs"].items()]
    waiting = _waiting(live) if mine else None
    t = tasks.get(tid, {})
    total = {"turnos": sum(n["turnos"] for n in nodes.values()), "tokens": sum(n["tokens"] for n in nodes.values()),
             "segundos": sum(n["segundos"] for n in nodes.values()),
             "execucoes": sum(1 for e in events if e.get("kind") == "task_start" and e.get("task") == tid)}
    out = {**base, "equipe": team.roster(window, events, base["agora_equipe"], base["now"]),
            "tarefa": {"id": tid, "title": str(t.get("title", ""))[:160], "status": t.get("status", ""), "attempts": t.get("attempts", 0),
                       "req": t.get("req") or ""},
            "agora": {"no": current, "fase": active.get("phase", ""), "modelo": active.get("model_live") or active.get("model") or "",
                      "tentativa": active.get("attempt", 0), "tokens": active.get("tok_task", 0)} if mine else None,
            "nos": [nodes[n] for n, _ in NODES], "arestas": edges,
            "motores": _engines(window, (active.get("model_live") or "") if mine else ""),
            "espera": waiting, "logs": _logs(window, live), "totais": total}
    out["resumo"] = obstext.summary(out)
    return out


def _signature(state_dir: Path, running: bool) -> tuple:
    sig: List[Any] = [running]
    for name in ("events.jsonl", "live.jsonl", "status.json", "tasks.json"):
        try:
            st = (state_dir / name).stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig)


def card(state_dir: Path, running: bool) -> Dict[str, Any]:
    """O resumo que mora no card do Orquestrador: o caminho da tarefa, onde está, a espera por motor e, parado, por que parou."""
    state_dir = Path(state_dir)
    sig = _signature(state_dir, running)
    hit = _CARDS.get(str(state_dir))
    if hit and hit[0] == sig:
        return hit[1]
    d = snapshot(state_dir, running=running)
    wait, task = d["espera"] or {}, d["tarefa"] or {}
    out = {"tarefa": task.get("id", ""), "titulo": task.get("title", "")[:90], "agora": (d["agora"] or {}).get("no", ""),
           "nos": [{k: n[k] for k in ("id", "rotulo", "estado", "falhas")} for n in d["nos"]], "fazendo": d["fazendo"],
           "espera": wait.get("voltas", 0), "motivos": wait.get("motivos", [])[:3], "fim": ""}
    events = [] if running else tail_jsonl(state_dir / "events.jsonl", 200_000)
    if events:
        out["fim"] = diagnose.stop_reason(events, False)["texto"]
    _CARDS[str(state_dir)] = (sig, out)
    return out
