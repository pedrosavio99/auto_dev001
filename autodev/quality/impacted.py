"""Teste afetado primeiro: dos testes do projeto, os que citam o arquivo que a tarefa mexeu rodam antes da suíte inteira (falha rápida, sem 7 min de CPU)."""
from __future__ import annotations

import re
from typing import Dict, List, Sequence

MAX_FILES = 6


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return "test" in name.lower() or "/tests/" in f"/{path}" or "/test/" in f"/{path}"


def select(changed: List[str], tests: Dict[str, str], own: str = "", hot: Sequence[str] = ()) -> List[str]:
    """Arquivos de teste (dos `tests` = caminho -> texto) a rodar antes da suíte inteira, no máximo MAX_FILES, sem o da própria tarefa (já rodou).
    Primeiro os `hot` (já quebraram em portão, mesmo sem citar o arquivo: é o teto que falha); depois quem cita o arquivo mudado, o que cita mais vezes na frente."""
    names = {c.rsplit("/", 1)[-1].rsplit(".", 1)[0] for c in changed if not _is_test(c)}
    names.discard("")
    if not names:
        return []
    rx = re.compile(r"(?<![\w$])(?:" + "|".join(re.escape(n) for n in sorted(names)) + r")(?![\w$])")
    first = [p for p in hot if p in tests and p != own]
    cites = sorted(((len(rx.findall(text)), p) for p, text in tests.items() if p != own and p not in first and rx.search(text)), key=lambda x: (-x[0], x[1]))
    return (first + [p for _, p in cites])[:MAX_FILES]
