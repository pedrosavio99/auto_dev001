"""ESCOLHER O MELHOR CAMINHO — por CÓDIGO, com motivo legível em cada escolha (nenhum modelo gasto para ordenar a fila).

O que os números reais do gamecraft mostraram: 103 tarefas feitas e só 3 de 30 requisitos core atendidos; 12 tarefas em R-09 e ele segue
'parcial'; R-16 (core, "falhou") sem NENHUMA tarefa na fila; R-10 (core) contradiz uma decisão fixada do dono e tornava o 'pronto' impossível;
e a avaliação rodava a cada 6 a 38 tarefas, então a fila trabalhava às cegas. Daí quatro mecanismos:

  1. RANKING POR VALOR: dentro da mesma prioridade explícita (0 = conserto/regra imutável, 50 = pedido do dono, 100 = demais), a tarefa que
     mais aproxima o produto de 'pronto' vem antes: requisito core > extra; falhou > parcial > não verificado; quem destrava outras tarefas;
     quem FECHA o que falta de um requisito; feedback do dono. Defeito visível (falhou) vence funcionalidade nova.
  2. ANTI-ACÚMULO: um requisito que já recebeu PILE tarefas e segue sem fechar não ganha mais tarefas na frente das outras: o problema não é
     falta de código, é verificação/abordagem. A tarefa perde pontos e o motivo diz isso.
  3. CHECKPOINT: avalia a cada CHECKPOINT_EVERY tarefas (ou cedo, quando um requisito acumula tarefas sem fechar), em vez de só quando a
     fila acaba. A avaliação realimenta as prioridades acima.
  4. SEM CAMINHO: requisito core não atendido sem nenhuma tarefa pendente é 'órfão' — o código manda planejar tarefas para ele, em vez de
     esperar que o avaliador se lembre.
Não classifica 'design' versus 'entrega' por palavra-chave (frágil): o que separa defeito de funcionalidade é o status medido do requisito."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Set, Tuple

CHECKPOINT_EVERY = 12        # tarefas concluídas sem avaliação -> avalia
PILE = 5                     # tarefas feitas num requisito que não fechou -> para de empilhar
PILE_EARLY_MIN = 4           # acúmulo + este mínimo de tarefas novas desde a última avaliação -> checkpoint antecipado
DEBT_MIN = 3                 # requisitos core sem prova atual (dívida de verificação) que disparam checkpoint...
DEBT_EVERY = 4               # ...assim que houver este mínimo de tarefas novas (cada avaliação prova uma fatia)
MAX_ORPHAN_TASKS = 6

W_CORE = 25
W_STATUS = {"falhou": 30, "parcial": 20, "nao_verificado": 12, "atendido": 4}
W_NO_REQ = -5
W_LEVERAGE, CAP_LEVERAGE = 6, 24
W_FINISH = 15
W_ORIGIN = {"feedback": 15, "triage": 10, "assess": 8, "sugestao": 10, "ux": 6}
W_PILE, CAP_PILE = 5, 25
W_BIG_FILES = -3             # por arquivo além de 3

FINISHED = ("done", "dropped")


def _reqs_of(task: Dict[str, Any]) -> List[str]:
    r = task.get("req")
    return [x for x in (r if isinstance(r, list) else [r]) if x]


def _dependents(tasks: List[Dict[str, Any]]) -> Dict[str, int]:
    """Quantas tarefas AINDA NÃO feitas dependem (direta ou indiretamente) de cada tarefa."""
    live = {t["id"]: t for t in tasks if t["status"] not in FINISHED}
    rev: Dict[str, List[str]] = {}
    for t in live.values():
        for d in t.get("depends_on", []):
            rev.setdefault(d, []).append(t["id"])
    out: Dict[str, int] = {}

    def walk(i: str, seen: Set[str]) -> None:
        for c in rev.get(i, []):
            if c not in seen:
                seen.add(c); walk(c, seen)
    for t in tasks:
        s: Set[str] = set()
        walk(t["id"], s)
        out[t["id"]] = len(s)
    return out


def score(task: Dict[str, Any], tasks: List[Dict[str, Any]], reqs: Optional[Dict[str, Any]], dep: Optional[Dict[str, int]] = None) -> Tuple[int, List[str]]:
    """(pontos, motivos). Função pura: mesmo estado, mesma ordem."""
    items = {i["id"]: i for i in (reqs or {}).get("items", [])}
    dep = dep if dep is not None else _dependents(tasks)
    pts, why = 0, []
    rids = [r for r in _reqs_of(task) if r in items]
    if not rids:
        pts += W_NO_REQ; why.append("sem requisito ligado")
    else:
        it = max((items[r] for r in rids), key=lambda i: (i["prioridade"] == "core", W_STATUS.get(i["status"], 0)))
        if it["prioridade"] == "core":
            pts += W_CORE; why.append(f"{it['id']} é core")
        pts += W_STATUS.get(it["status"], 0)
        if it["status"] != "atendido":
            why.append(f"{it['id']} {it['status']}")
        for rid in rids:
            others = [t for t in tasks if t["id"] != task["id"] and rid in _reqs_of(t) and t["status"] not in FINISHED]
            if not others and items[rid]["status"] != "atendido":
                pts += W_FINISH; why.append(f"fecha o que falta de {rid}"); break
        for rid in rids:
            done_n = sum(1 for t in tasks if rid in _reqs_of(t) and t["status"] == "done")
            if done_n >= PILE and items[rid]["status"] != "atendido":
                pts -= min(CAP_PILE, W_PILE * (done_n - PILE + 1))
                why.append(f"{rid} já teve {done_n} tarefas e não fechou: verificar antes de insistir"); break
    n = dep.get(task["id"], 0)
    if n:
        pts += min(CAP_LEVERAGE, W_LEVERAGE * n); why.append(f"destrava {n} tarefa(s)")
    org = str(task.get("origin") or "").split(":")[0]
    if org in W_ORIGIN:
        pts += W_ORIGIN[org]; why.append({"feedback": "feedback do dono", "triage": "destrava tarefa travada", "assess": "lacuna apontada na avaliação", "sugestao": "pedido do dono", "ux": "defeito de experiência medido"}[org])
    extra = max(0, len(task.get("files") or []) - 3)
    if extra:
        pts += W_BIG_FILES * extra; why.append("tarefa grande")
    return pts, why


def rank(tasks: List[Dict[str, Any]], reqs: Optional[Dict[str, Any]], only: Optional[str] = None) -> List[Dict[str, Any]]:
    """Tarefas prontas na ordem de execução. Cada uma ganha `_score` e `_why` (campos voláteis; não vão para o disco)."""
    done = {t["id"] for t in tasks if t["status"] in FINISHED}
    ready = [t for t in tasks if t["status"] == "pending" and all(d in done for d in t.get("depends_on", []))]
    dep = _dependents(tasks)
    out = []
    for pos, t in enumerate(ready):
        pts, why = score(t, tasks, reqs, dep)
        out.append((not t.get("repair_base"), t.get("priority", 100), -pts, pos, {**t, "_score": pts, "_why": why}))
    out.sort(key=lambda x: x[:4])                                   # suíte vermelha: o conserto vai na frente de tudo
    return [x[4] for x in out if not only or x[4]["id"] == only]


# ---------------------------------------------------------------- checkpoint e órfãos
def done_since_assess(store) -> List[str]:
    """Ids de tarefas concluídas depois da última avaliação."""
    out: List[str] = []
    try:
        for ln in store.events_file.read_text(errors="ignore").splitlines():
            if '"assessed"' in ln and '"kind": "assessed"' in ln:
                out = []
            elif '"kind": "task_done"' in ln:
                try:
                    out.append(json.loads(ln).get("task"))
                except ValueError:
                    pass
    except OSError:
        pass
    return [x for x in out if x]


def needs_checkpoint(store, tasks: List[Dict[str, Any]], reqs: Optional[Dict[str, Any]]) -> Optional[str]:
    """Motivo (texto) se já vale avaliar agora; None se não."""
    recent = done_since_assess(store)
    if len(recent) >= CHECKPOINT_EVERY:
        return f"{len(recent)} tarefas concluídas desde a última avaliação"
    if reqs and len(recent) >= DEBT_EVERY:
        from autodev.workflow import requirements
        debt = [i for i in requirements.stale(reqs, tasks) if i["prioridade"] == "core"]
        if len(debt) >= DEBT_MIN:
            return f"{len(debt)} requisitos core sem prova atual (verificação em fatias de {requirements.SLICE})"
    if reqs and len(recent) >= PILE_EARLY_MIN:
        items = {i["id"]: i for i in reqs["items"]}
        by = {t["id"]: t for t in tasks}
        for rid, it in items.items():
            if it["status"] == "atendido":
                continue
            total = sum(1 for t in tasks if t["status"] == "done" and rid in _reqs_of(t))
            new = sum(1 for tid in recent if rid in _reqs_of(by.get(tid, {})))
            if total >= PILE and new >= 2:
                return f"{rid} acumulou {total} tarefas e segue sem fechar"
    return None


def orphans(tasks: List[Dict[str, Any]], reqs: Optional[Dict[str, Any]], verified_only: bool = False) -> List[Dict[str, Any]]:
    """Requisitos CORE não atendidos sem nenhuma tarefa viva (pendente/rodando) que os faça avançar.
    `verified_only`: só os que já foram PROVADOS depois da última mudança (lacuna confirmada). Sem prova atual, planejar tarefa é chute:
    o requisito pode já estar pronto e só faltar verificar."""
    if not reqs:
        return []
    if verified_only:
        from autodev.workflow import requirements
        unproven = {i["id"] for i in requirements.stale(reqs, tasks)}
        reqs = {**reqs, "items": [i for i in reqs["items"] if i["id"] not in unproven]}
    live: Set[str] = set()
    for t in tasks:
        if t["status"] in ("pending", "running"):
            live.update(_reqs_of(t))
    bad = [i for i in reqs["items"] if i["prioridade"] == "core" and i["status"] not in ("atendido", "substituido") and i["id"] not in live]
    return sorted(bad, key=lambda i: (W_STATUS.get(i["status"], 0) * -1, i["id"]))
