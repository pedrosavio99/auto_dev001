"""Orçamento de CPU do painel: a resposta de cada pergunta da tela vale por um prazo proporcional ao custo de calculá-la (no máximo ~4% de um núcleo por pergunta)."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

VOLATILE = {"live.jsonl", "events.jsonl", "status.json", "runner.log", "MOTORES.md", "HANDOFF.md", "autopilot.json"}   # mudam o tempo todo: ficam de fora da marca


def folder_stamp(d: Path) -> Tuple:
    """Marca dos arquivos de estado de um projeto (nome, data, tamanho), sem os que mudam a cada segundo: mudou algo de verdade = marca nova."""
    out = []
    try:
        for f in d.iterdir():
            if f.name not in VOLATILE and f.is_file():
                st = f.stat()
                out.append((f.name, st.st_mtime_ns, st.st_size))
    except OSError:
        pass
    return tuple(sorted(out))


class Memo:
    """`get(chave, fn)` devolve a última resposta enquanto ela vale. O prazo é custo/`duty` (entre `lo` e `hi` s): conta de 0,2 s vale por 5 s,
    então várias abas e vários pedidos por segundo gastam o mesmo que um. Ação do dono (`clear`) zera tudo. Quem chega junto espera o primeiro."""

    def __init__(self, duty: float = 0.04, lo: float = 1.0, hi: float = 10.0, clock: Callable[[], float] = time.monotonic):
        self.duty, self.lo, self.hi, self.clock = duty, lo, hi, clock
        self._val: Dict[Any, Tuple[float, Any, Any]] = {}      # chave -> (vale até, resposta, marca dos arquivos)
        self._locks: Dict[Any, threading.Lock] = {}
        self._mx = threading.Lock()

    def get(self, key: Any, fn: Callable[[], Any], stamp: Optional[Callable[[], Any]] = None, lo: Optional[float] = None) -> Any:
        """`stamp` (opcional) devolve a marca dos arquivos de que a resposta depende; marca nova vale mais que o prazo. `lo`: prazo mínimo desta chave."""
        with self._mx:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            mark = stamp() if stamp else None
            hit = self._val.get(key)
            if hit and self.clock() < hit[0] and hit[2] == mark:
                return hit[1]
            t0 = self.clock()
            value = fn()                                       # erro sobe e nada fica guardado
            end = self.clock()
            self._val[key] = (end + min(self.hi, max(self.lo if lo is None else lo, (end - t0) / self.duty)), value, mark)
            return value

    def clear(self) -> None:
        with self._mx:
            self._val.clear()
