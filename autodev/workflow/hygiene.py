"""Higiene da fila: tarefas pendentes que pedem a mesma coisa viram uma só (medido: 71 duplicadas por semana e 195 de feedback pendentes no gamecraft)."""
from __future__ import annotations

from typing import List, Tuple

from autodev.workflow import planner

JACCARD = 0.6            # o mesmo limite de `planner.find_duplicate`: título quase igual
JACCARD_FILES = 0.4      # ...ou parecido mexendo nos mesmos arquivos
PROTECTED = ("sugestao",)    # pedido direto do dono nunca é descartado por código


def merge_similar(store) -> List[Tuple[str, str]]:
    """Descarta a pendente mais nova que repete uma mais antiga. Devolve [(descartada, mantida)]. Nunca toca em conserto, pedido do dono,
    tarefa que outra espera (dependência) nem em tarefa que já rodou."""
    tasks = store.tasks()
    needed = {d for t in tasks for d in (t.get("depends_on") or [])}
    pend = [t for t in tasks if t["status"] == "pending" and not t.get("repair_base") and not int(t.get("attempts") or 0)
            and not str(t.get("origin") or "").startswith(PROTECTED) and t["id"] not in needed and not t.get("depends_on")]
    keep: List[dict] = [t for t in tasks if t["status"] in ("pending", "running") and t not in pend]
    out: List[Tuple[str, str]] = []
    for t in sorted(pend, key=lambda x: x["id"]):
        w, files = planner._words(t.get("title", "")), set(t.get("files") or [])
        twin = None
        for x in keep:
            wx = planner._words(x.get("title", ""))
            j = len(w & wx) / max(1, len(w | wx))
            if t.get("req") and x.get("req") and t["req"] != x["req"]:
                continue                                                 # requisitos diferentes: não é o mesmo pedido, mesmo com título parecido
            if j >= JACCARD or (j >= JACCARD_FILES and files & set(x.get("files") or [])):
                twin = x
                break
        if twin is None:
            keep.append(t)
            continue
        planner.merge_origin(store, twin["id"], str(t.get("origin") or ""))
        store.update(t["id"], status="dropped", error=f"duplicada de {twin['id']}: o mesmo pedido já está na fila")
        store.event("fila_enxugada", task=t["id"], mantida=twin["id"], titulo=str(t.get("title", ""))[:100])
        out.append((t["id"], twin["id"]))
    return out
