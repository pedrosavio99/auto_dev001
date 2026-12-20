"""Teste afetado primeiro: dos testes do projeto, os que citam o arquivo que a tarefa mexeu rodam antes da suíte inteira (falha rápida, sem 7 min de CPU)."""
from __future__ import annotations

import re
from typing import Dict, List

MAX_FILES = 6


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return "test" in name.lower() or "/tests/" in f"/{path}" or "/test/" in f"/{path}"


def select(changed: List[str], tests: Dict[str, str], own: str = "") -> List[str]:
    """Arquivos de teste (dos `tests` = caminho -> texto) que mencionam um arquivo de código mudado, menos o da própria tarefa (já rodou)."""
    names = {c.rsplit("/", 1)[-1].rsplit(".", 1)[0] for c in changed if not _is_test(c)}
    names.discard("")
    if not names:
        return []
    rx = re.compile(r"(?<![\w$])(?:" + "|".join(re.escape(n) for n in sorted(names)) + r")(?![\w$])")
    return [p for p, text in sorted(tests.items()) if p != own and rx.search(text)][:MAX_FILES]
