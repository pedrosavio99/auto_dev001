"""Disjuntor por tarefa: conta as falhas REAIS de cada tarefa e decide escalar, dividir ou parar, em vez de repetir a mesma tentativa até 16 vezes."""
from __future__ import annotations

import json
from typing import Any, Dict, List

ESCALATE_AT = 2          # falhas: o motor forte assume o código desta tarefa (dentro do teto do dono)
SPLIT_AT = 3             # falhas (ou TIMEOUTS_AT estouros de tempo): a triagem recebe a ordem de dividir ANTES de gastar nova tentativa
TIMEOUTS_AT = 2
STOP_AT = 7              # falhas: a tarefa é encerrada; o requisito volta ao planejador, que cria outro caminho (medido: T-208 chegou a 16)


def history(store, tid: str) -> Dict[str, int]:
    """{falhas, tempo, bloqueios} de uma tarefa, lidos do registro de eventos. Falha de ambiente (cota/rede) não conta: a tarefa não tem culpa."""
    out = {"falhas": 0, "tempo": 0, "bloqueios": 0}
    marker = f'"{tid}"'
    try:
        with store.events_file.open() as f:
            for line in f:
                if marker not in line or '"task_failed"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("kind") != "task_failed" or e.get("task") != tid or e.get("infra"):
                    continue
                reason = str(e.get("reason", ""))
                out["falhas"] += 1
                out["tempo"] += 1 if "timeout de" in reason else 0
                out["bloqueios"] += 1 if "BLOQUEIO" in reason else 0
    except OSError:
        pass
    return out


def verdict(h: Dict[str, int]) -> str:
    """ok | escalar | dividir | parar, só pelo que foi medido."""
    if h["falhas"] >= STOP_AT:
        return "parar"
    if h["tempo"] >= TIMEOUTS_AT or h["falhas"] >= SPLIT_AT:
        return "dividir"
    if h["falhas"] >= ESCALATE_AT:
        return "escalar"
    return "ok"


def escalate(ladder: List[str], state: str, strong: str) -> List[str]:
    """Tarefa que já falhou várias vezes vai direto ao motor forte (96 a 100% de acerto medido), não ao quarto degrau do barato."""
    if state == "ok" or not strong:
        return list(ladder)
    return [strong] + [m for m in ladder if m != strong]


def hint(h: Dict[str, int]) -> str:
    """Texto para a triagem: o que já aconteceu com esta tarefa e o que se espera dela."""
    parts = [f"Esta tarefa já falhou {h['falhas']} vezes"]
    if h["tempo"]:
        parts.append(f"{h['tempo']} estouraram o tempo")
    if h["bloqueios"]:
        parts.append(f"{h['bloqueios']} foram bloqueio declarado pelo executor")
    return (", ".join(parts) + ". Repetir a mesma tarefa não funciona: divida em tarefas menores (cada uma com um arquivo e um teste), "
            "corrija o spec que o teste contradiz, ou remova se for inviável.")
