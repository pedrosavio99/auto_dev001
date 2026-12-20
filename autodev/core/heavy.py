"""Vagas de trabalho pesado (suíte de testes, navegador) compartilhadas por TODOS os processos do AutoDev: nunca mais que a máquina aguenta."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

from autodev import paths

ENV_HELD = "AUTODEV_HEAVY_HELD"      # o comando rodado DENTRO de uma vaga herda isto e não pede outra (senão dois pedidos aninhados se travam)
ENV_SLOTS = "AUTODEV_HEAVY_SLOTS"    # número de vagas; 0 desliga a trava
ENV_BROWSERS = "AUTODEV_HEAVY_BROWSERS"   # quantos navegadores juntos (padrão 1; 0 desliga); cada um continua ocupando também uma vaga geral
BROWSER_KIND = "navegador"
WAIT_LOG_S = 2.0                     # espera maior que isto vira linha em resources.jsonl (é o que o dono precisa ver para saber por que algo demorou)
MAX_WAIT = 900.0                     # passou disso esperando: segue sem vaga, porque laço parado é pior que máquina cheia
_local = threading.local()


def _dir() -> Path:
    return paths.home() / "heavy"


def slots() -> int:
    """Quantos trabalhos pesados juntos: AUTODEV_HEAVY_SLOTS, senão `heavy.json` ({"slots": n}) em ~/.autodev, senão metade dos núcleos (mínimo 1)."""
    raw = os.environ.get(ENV_SLOTS, "").strip()
    if raw.isdigit():
        return int(raw)
    try:
        n = json.loads((_dir().parent / "heavy.json").read_text()).get("slots")
        if isinstance(n, int) and not isinstance(n, bool) and n >= 0:
            return n
    except (OSError, ValueError, AttributeError):
        pass
    return max(1, (os.cpu_count() or 2) // 2)


def browsers() -> int:
    """Quantos navegadores (Playwright) juntos: AUTODEV_HEAVY_BROWSERS, senão `heavy.json` ({"browsers": n}), senão 1. Medido: dois ao mesmo tempo passavam de 140% de CPU e 1,5 GB."""
    raw = os.environ.get(ENV_BROWSERS, "").strip()
    if raw.isdigit():
        return int(raw)
    try:
        n = json.loads((_dir().parent / "heavy.json").read_text()).get("browsers")
        if isinstance(n, int) and not isinstance(n, bool) and n >= 0:
            return n
    except (OSError, ValueError, AttributeError):
        pass
    return 1


def _try(d: Path, n: int, kind: str, prefix: str = "slot") -> Optional[int]:
    for i in range(n):
        fd = os.open(d / f"{prefix}-{i}.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            continue
        os.ftruncate(fd, 0)
        os.write(fd, json.dumps({"pid": os.getpid(), "kind": kind, "since": time.time()}).encode())
        return fd
    return None


@contextlib.contextmanager
def slot(kind: str = "trabalho", poll: float = 0.4, timeout: float = MAX_WAIT) -> Iterator[float]:
    """Espera uma vaga, segura-a durante o bloco e devolve (no `as`) quantos segundos esperou. A vaga é um `flock`: se o processo morrer, o
    sistema a solta. Pedido dentro de uma vaga já segurada (mesma thread, ou comando filho dela) passa direto."""
    n = slots()
    if n <= 0 or getattr(_local, "depth", 0) or os.environ.get(ENV_HELD):
        yield 0.0
        return
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    bfd = None
    nb = browsers() if kind == BROWSER_KIND else 0
    if nb:                                            # primeiro a vaga de navegador, depois a geral (sempre nesta ordem: ninguém se trava)
        bfd = _try(d, nb, kind, "browser")
        while bfd is None and time.time() - t0 < timeout:
            time.sleep(poll)
            bfd = _try(d, nb, kind, "browser")
    fd = _try(d, n, kind)
    while fd is None and time.time() - t0 < timeout:
        time.sleep(poll)
        fd = _try(d, n, kind)
    waited = time.time() - t0
    if waited >= WAIT_LOG_S:
        _log_wait(kind, waited)
    _local.depth = 1
    try:
        yield waited
    finally:
        _local.depth = 0
        for f in (fd, bfd):
            if f is not None:
                os.close(f)                           # fechar solta o flock


def _log_wait(kind: str, waited: float) -> None:
    try:
        with paths.resources_log().open("a") as f:
            f.write(json.dumps({"tipo": "espera_vaga", "t": round(time.time(), 1), "vaga": kind, "esperou_s": round(waited, 1), "pid": os.getpid(), "cwd": os.getcwd()},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


def status() -> Dict[str, Any]:
    """Quantas vagas existem e quem segura cada uma agora (lido do disco, vale para todos os processos)."""
    n, held = slots(), []
    d = _dir()
    for i in range(n):
        f = d / f"slot-{i}.lock"
        try:
            fd = os.open(f, os.O_RDONLY)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                fcntl.flock(fd, fcntl.LOCK_UN)        # ninguém segura
            except OSError:
                try:
                    held.append(json.loads(f.read_text() or "{}"))
                except (OSError, ValueError):
                    held.append({})
        finally:
            os.close(fd)
    return {"slots": n, "held": held}


def child_env(env: Dict[str, str]) -> Dict[str, str]:
    """Ambiente para o comando que roda DENTRO da vaga: marca que a vaga já foi pega."""
    return {**env, ENV_HELD: "1"}

