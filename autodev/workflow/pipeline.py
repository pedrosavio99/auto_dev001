"""ESTEIRA DE ETAPAS DO TOPO: em que etapa (Planejador, Testador, Construtor, Conferente) a tarefa está agora, o que já passou e o que travou.

Entrada: o estado ativo (`active`: fase, modelo, tarefa, desde quando, último sinal, cota), os últimos eventos e o instante `now`.
Saída: dict com `stages` (uma entrada por etapa), `support` (se travou, motivo em 1 linha, ação sugerida), `task` e `tok_task`.
Não faz: não lê disco, não chama rede, não lê o relógio (o `now` entra por parâmetro). Só decide com o que recebe.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

STAGES = (("plan", "Planejador"), ("tester", "Testador"), ("builder", "Construtor"), ("assess", "Conferente"))
PHASE_STAGE = {
    "plan_turn": "plan", "plan": "plan",
    "tester": "tester",
    "builder": "builder", "repairer": "builder", "researcher": "builder",
    "assess_turn": "assess", "assess": "assess",
}
ACTION_COTA = "Esperar a cota renovar ou trocar de modelo"
ACTION_SILENCIO = "Reiniciar a etapa se o silêncio continuar"
ACTION_ERRO = "Dar uma dica ou trocar de modelo"
REASON_MAX = 160


def pipeline_state(active: Optional[Dict[str, Any]], events: List[Dict[str, Any]], now: float, *, stall_seconds: int = 120) -> Dict[str, Any]:
    active = active or {}
    cur = _current_index(active)
    task = str(active.get("task") or "")
    stall = _stall(active, events, task, now, stall_seconds) if cur is not None else None
    stages = [_stage(i, sid, label, cur, active, now, stall) for i, (sid, label) in enumerate(STAGES)]
    support = {"active": stall is not None, "reason": stall[0] if stall else "", "action": stall[1] if stall else ""}
    tok_task = sum(int(e.get("tokens") or 0) for e in events if task and e.get("kind") == "agent_turn" and e.get("task") == task)
    return {"stages": stages, "support": support, "task": task, "tok_task": tok_task}


def _current_index(active: Dict[str, Any]) -> Optional[int]:
    want = PHASE_STAGE.get(str(active.get("phase") or ""))
    for i, (sid, _) in enumerate(STAGES):
        if sid == want:
            return i
    return None


def _stage(i: int, sid: str, label: str, cur: Optional[int], active: Dict[str, Any], now: float,
           stall: Optional[Tuple[str, str]]) -> Dict[str, Any]:
    if cur is None or i > cur:
        status = "pending"
    elif i < cur:
        status = "done"
    else:
        status = "stalled" if stall else "active"
    here = cur is not None and i == cur
    return {
        "id": sid, "label": label, "status": status,
        "model": str(active.get("model") or "") if here else "",
        "elapsed_s": max(0, int(now - _num(active.get("since"), now))) if here else 0,
        "reason": stall[0] if status == "stalled" else "",
    }


def _stall(active: Dict[str, Any], events: List[Dict[str, Any]], task: str, now: float, stall_seconds: int) -> Optional[Tuple[str, str]]:
    """Por que a etapa atual travou, ou None. Ordem: cota, silêncio do modelo, dois turnos seguidos falhos da tarefa."""
    cota = active.get("cota")
    if cota:
        msg = cota.get("msg") if isinstance(cota, dict) else cota
        return _line(str(msg or "Esperando a cota do modelo")), ACTION_COTA
    last = active.get("last_live")
    if isinstance(last, (int, float)) and now - last > stall_seconds:
        return _line(f"sem sinal do modelo há {int(now - last)}s"), ACTION_SILENCIO
    if task:
        last_two = [e for e in events if e.get("kind") == "agent_turn" and e.get("task") == task][-2:]
        if len(last_two) == 2 and all(e.get("ok") is False for e in last_two):
            return _line("2 turnos seguidos falharam: " + str(last_two[-1].get("error") or "sem mensagem")), ACTION_ERRO
    return None


def _line(text: str) -> str:
    """Uma linha só, sem quebra, cortada no limite."""
    one = " ".join(text.split())
    return one if len(one) <= REASON_MAX else one[:REASON_MAX - 1] + "…"


def _num(v: Any, default: float) -> float:
    return float(v) if isinstance(v, (int, float)) else default
