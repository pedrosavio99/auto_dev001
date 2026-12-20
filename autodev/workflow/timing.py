"""TEMPO DAS TAREFAS, por código, a partir dos eventos: quanto cada uma trabalhou de verdade, quanto costuma levar e quanto falta para a fila."""
from __future__ import annotations

import json
import math
import random
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

END = ("task_done", "task_failed", "tarefa_adiada")          # o trabalho naquela tarefa acabou
GAP = ("app_start", "app_stop", "app_restart")               # o laço parou: o tempo parado não é tempo de tarefa
TURNS = ("agent_turn", "triage_turn")
MIN_ESTIMATE = 3
MIN_FORECAST = 5
RUNS = 300
FIELDS = ("t", "kind", "task", "phase", "seconds", "tokens", "ok", "attempt")     # o resto do evento (textos longos) o quadro não usa
_cache: Dict[str, Tuple[int, List[Dict[str, Any]]]] = {}                           # arquivo -> (bytes já lidos, eventos enxutos)
_lock = threading.Lock()


def read_events(path: Path) -> List[Dict[str, Any]]:
    """Os eventos do projeto, lendo só o que foi acrescentado desde a última vez (o registro só cresce; 12 mil linhas por consulta pesariam)."""
    with _lock:
        try:
            size = Path(path).stat().st_size
        except OSError:
            return []
        done, events = _cache.get(str(path), (0, []))
        if size < done:                                   # arquivo recriado
            done, events = 0, []
        if size > done:
            with open(path, "rb") as f:
                f.seek(done)
                chunk = f.read(size - done)
            end = chunk.rfind(b"\n") + 1                  # linha pela metade fica para a próxima
            fresh = []
            for line in chunk[:end].splitlines():
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    fresh.append({k: e[k] for k in FIELDS if k in e})
            events = events + fresh
            _cache[str(path)] = (done + end, events)
        return events


def spans(events: List[Dict[str, Any]], live: str = "", now: float = 0.0) -> Dict[str, Dict[str, Any]]:
    """Por tarefa: segundos ATIVOS (somando todas as execuções), início, fim, execuções, tokens, segundos de modelo por fase e a tentativa que entregou.
    O laço de um projeto faz uma tarefa por vez: cada `task_start` fecha o anterior. Sem evento de fim (laço morto), vale até o último sinal.
    `live` = tarefa que está rodando AGORA (essa conta até `now`)."""
    out: Dict[str, Dict[str, Any]] = {}
    cur: Optional[List[Any]] = None                          # [tarefa, início, último sinal]

    def row(tid: str) -> Dict[str, Any]:
        return out.setdefault(tid, {"ativo_s": 0.0, "inicio": None, "fim": None, "execucoes": 0, "tokens": 0, "fases": {}, "tentativa": None, "entregue_em": None})

    def close(end: Optional[float] = None) -> None:
        nonlocal cur
        if cur:
            tid, start, last = cur
            end = last if end is None else end
            r = row(tid)
            r["ativo_s"] += max(0.0, end - start)
            r["fim"] = end
            cur = None

    for e in events:
        kind, tid, t = e.get("kind"), e.get("task"), e.get("t") or 0.0
        if tid and kind in TURNS:
            row(tid)["tokens"] += int(e.get("tokens") or 0)
        if kind in GAP:
            close()
            continue
        if kind == "task_start" and tid:
            close()
            r = row(tid)
            r["execucoes"] += 1
            if r["inicio"] is None:
                r["inicio"] = t
            cur = [tid, t, t]
            continue
        if cur and tid == cur[0]:
            cur[2] = t
            if kind in TURNS:
                phase = e.get("phase") if kind == "agent_turn" else kind
                f = row(tid)["fases"]
                f[phase] = f.get(phase, 0.0) + float(e.get("seconds") or 0)
            if kind in END:
                if kind == "task_done":
                    row(tid)["tentativa"], row(tid)["entregue_em"] = e.get("attempt"), t
                close(t)
    if cur:
        close(max(now, cur[2]) if live and cur[0] == live else None)
    for r in out.values():
        r["ativo_s"] = round(r["ativo_s"])
    return out


def percentile(values: List[float], pct: int) -> float:
    """Posição mais próxima (nearest-rank): devolve sempre um valor que aconteceu."""
    s = sorted(values)
    return s[max(0, math.ceil(pct * len(s) / 100) - 1)]


def estimate(samples: List[float]) -> Optional[Dict[str, Any]]:
    """Quanto uma tarefa costuma levar: metade fica abaixo de p50, 85% abaixo de p85. Sem histórico bastante, nada (não se inventa prazo)."""
    if len(samples) < MIN_ESTIMATE:
        return None
    return {"p50": round(percentile(samples, 50)), "p85": round(percentile(samples, 85)), "n": len(samples)}


def forecast(n: int, samples: List[float], waste: float) -> Optional[Dict[str, Any]]:
    """Quanto trabalho falta para `n` tarefas, sorteando do histórico (Monte Carlo com semente fixa: a mesma pergunta dá a mesma resposta).
    `waste` = tempo total gasto / tempo do que foi entregue (retrabalho e falhas também custam)."""
    if n <= 0:
        return {"p50": 0, "p85": 0, "n": len(samples)}
    if len(samples) < MIN_FORECAST:
        return None
    rnd = random.Random(0)
    totals = [sum(rnd.choices(samples, k=n)) * waste for _ in range(RUNS)]
    return {"p50": round(percentile(totals, 50)), "p85": round(percentile(totals, 85)), "n": len(samples)}
