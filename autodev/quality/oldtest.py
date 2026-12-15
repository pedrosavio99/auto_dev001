"""Teste antigo que contradiz a tarefa: que linhas podem ser liberadas e o que pode mudar nelas (só o valor esperado)."""
from __future__ import annotations

import re
from typing import Set

ASSERTION = re.compile(r"\bassert|\bexpect\(|\.should\b")
CITED_LINE = re.compile(r"(?i)(?:linhas?\s+|\.(?:py|js|mjs|cjs|ts)`?:)(\d+)(?:\s*(?:,|e)\s*(\d+))?")
STRING = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`')
COMMENT = re.compile(r"(?:(?<=;)|(?<=\s))(?://|#).*$")
VALUE = re.compile(r"(?<![\w.])-?\d[\d_]*(?:\.\d+)?(?![\w.])|\b(?:true|false|True|False|null|None|undefined)\b")
MAX_LINES = 3


def mask(line: str) -> str:
    """A verificação sem os valores: textos, números e booleanos viram §; o comentário sai."""
    return " ".join(VALUE.sub("§", COMMENT.sub("", STRING.sub("§", line))).split())


def released(reason: str, path: str, base: str, current: str) -> Set[int]:
    """Linhas de `current` que o bloqueio citou (número ou o próprio código), são verificações e já existiam antes da tarefa."""
    if path not in reason and path.rsplit("/", 1)[-1] not in reason:
        return set()
    old = {x.strip() for x in base.splitlines()}
    cited = {int(n) for m in CITED_LINE.findall(reason) for n in m if n}
    flat = " ".join(reason.split())
    out = set()
    for n, line in enumerate(current.splitlines(), 1):
        code = line.strip()
        if code in old and ASSERTION.search(code) and (n in cited or (len(code) >= 15 and " ".join(code.split()) in flat)):
            out.add(n)
    return out if len(out) <= MAX_LINES else set()


def violation(before: str, after: str, allowed: Set[int]) -> str:
    """Vazio = a mudança só trocou valores esperados nas linhas liberadas."""
    a, b = before.splitlines(), after.splitlines()
    if len(a) != len(b):
        return "o número de linhas não muda: troque só o valor na própria linha (o motivo vai num comentário no fim dela)"
    for n, (x, y) in enumerate(zip(a, b), 1):
        if x == y:
            continue
        if n not in allowed:
            return f"a linha {n} não está liberada"
        if mask(x) != mask(y):
            return f"linha {n}: só o valor esperado pode mudar; a verificação continua a mesma"
    return ""
