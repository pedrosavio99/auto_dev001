"""LIVRO DE ÁRVORES VERDES: guarda "esta árvore do git já passou na suíte completa" (por até 3 h) para a próxima tarefa não rodar a mesma suíte de novo."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

MAX_AGE_S = 3 * 3600          # prova mais velha que isto não vale (dependência, node, serviço mudam); 0 desliga o reaproveitamento
KEEP = 20


def _file(state_dir: Path) -> Path:
    return Path(state_dir) / "green_trees.json"


def _load(state_dir: Path) -> Dict[str, Any]:
    try:
        d = json.loads(_file(state_dir).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record(state_dir: Path, tree: str, cmd: str, total: int, passed: int, task: str, at: Optional[float] = None) -> None:
    """A suíte completa (`cmd`) passou, sem nenhuma falha, na árvore `tree` (hash do git do conteúdo testado)."""
    if not tree:
        return
    d = _load(state_dir)
    d[tree] = {"cmd": cmd, "total": total, "passed": passed, "task": task, "at": at if at is not None else time.time()}
    for old in sorted(d, key=lambda k: d[k].get("at", 0))[:-KEEP]:
        d.pop(old)
    try:
        _file(state_dir).parent.mkdir(parents=True, exist_ok=True)
        tmp = _file(state_dir).with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(_file(state_dir))
    except OSError:
        pass


def lookup(state_dir: Path, tree: str, cmd: str) -> Optional[Dict[str, Any]]:
    """A prova desta árvore com ESTE comando de teste, se ainda vale; senão None."""
    hit = _load(state_dir).get(tree) if tree else None
    if not hit or hit.get("cmd") != cmd or time.time() - hit.get("at", 0) > MAX_AGE_S:
        return None
    return hit


def forget(state_dir: Path, tree: str) -> None:
    d = _load(state_dir)
    if d.pop(tree, None) is not None:
        try:
            _file(state_dir).write_text(json.dumps(d))
        except OSError:
            pass
