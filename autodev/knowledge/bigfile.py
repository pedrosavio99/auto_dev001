"""Arquivo grande no pacote do modelo: começo, índice das definições com a linha e os trechos que a tarefa cita."""
from __future__ import annotations

import re
from typing import List, Optional, Set, Tuple

PY = (re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)"),)
JS = (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class)\s+([A-Za-z_$][\w$]*)"),
      re.compile(r"^ {0,4}(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)"),
      re.compile(r"""^.*?(?:===?|startsWith\(|match\()\s*["'`](/api/[\w\-/:.]*)["'`]"""),
      re.compile(r"^ {2,}(?:async\s+)?(?!(?:if|for|while|switch|catch|function|return)\b)([A-Za-z_$][\w$]*)\([^()]*\)\s*\{\s*$"))
HTML = (re.compile(r"""^.*?\bid=["']([\w\-]+)["']"""),)
CSS = (re.compile(r"^([^\s@/{}][^{}]*?)\s*\{"),)
PATTERNS = {".py": PY, ".js": JS, ".mjs": JS, ".cjs": JS, ".ts": JS, ".html": HTML, ".css": CSS}
# o que a tarefa cita: #id, rota de API, nome com maiúscula no meio ou _, e nome chamado com parênteses
CITED = re.compile(r"#([A-Za-z][\w\-]{2,})|(/api/[\w\-/]+)|\b([a-z]+[A-Z]\w*|[A-Za-z]+_\w+)\b|\b([A-Za-z_]\w{2,})\(")


def definitions(suffix: str, lines: List[str]) -> List[Tuple[int, str]]:
    out = []
    for n, line in enumerate(lines, 1):
        for pat in PATTERNS.get(suffix, ()):
            m = pat.match(line)
            if m:
                out.append((n, m.group(1).strip()[:48]))
                break
    return out


def cited(text: str) -> Set[str]:
    return {next(g for g in m if g) for m in CITED.findall(text)}


def _excerpts(lines: List[str], defs: List[Tuple[int, str]], names: Set[str], budget: int) -> str:
    """Primeiro as definições citadas (até a próxima definição, no máximo 45 linhas); depois as linhas que citam o nome."""
    starts = [n for n, _ in defs]
    spans: List[Tuple[int, int]] = []
    for n, name in defs:
        if name in names:
            nxt = next((s for s in starts if s > n), len(lines) + 1)
            spans.append((n, min(n + 45, nxt - 1)))
    defined = {name for _, name in defs}
    for name in sorted(names - defined, key=len, reverse=True):
        hits = [i for i, line in enumerate(lines, 1) if name in line][:2]
        spans += [(max(1, i - 4), min(len(lines), i + 12)) for i in hits]
    out, used, shown = [], 0, []
    for a, b in spans:
        if any(a <= y and b >= x for x, y in shown):
            continue
        block = f"--- linhas {a}-{b}\n" + "\n".join(lines[a - 1:b])
        if used + len(block) > budget:
            block = block[:max(0, budget - used)].rsplit("\n", 1)[0]
            if block.count("\n") < 3:
                continue
        out.append(block)
        shown.append((a, b))
        used += len(block) + 1
    return "\n".join(out)


def _index(defs: List[Tuple[int, str]], names: Set[str], budget: int) -> str:
    """`linha:nome` na ordem do arquivo; se não couber, os citados ficam e o resto é amostrado por inteiro (não só o começo)."""
    items = [f"{n}:{name} " for n, name in defs]
    total = sum(map(len, items))
    if total > budget:
        step = total / max(budget - 120, 200)
        keep = {int(i * step) for i in range(int(len(items) / step) + 1)}
        kept = [it for i, it in enumerate(items) if i in keep or defs[i][1] in names]
        items = kept + [f"(+{len(items) - len(kept)} definições: use grep) "]
    return "".join(items)[:budget]


def digest(suffix: str, text: str, task_text: str, limit: int) -> Optional[str]:
    """None = não dá para indexar (o chamador mostra o começo do arquivo, como antes)."""
    lines = text.splitlines()
    defs = definitions(suffix, lines)
    if len(defs) < 3:
        return None
    names = cited(task_text)
    excerpts = _excerpts(lines, defs, names, int(limit * 0.5))
    head = text[:int(limit * (0.1 if excerpts else 0.3))].rsplit("\n", 1)[0]
    index = _index(defs, names, limit - len(head) - len(excerpts) - 420)
    return (f"[arquivo grande: {len(lines)} linhas. Abaixo vão o começo, o índice das definições (linha:nome) e os trechos que a tarefa cita. "
            f"Leia o resto com read_file (offset = linha - 1, limit = 80) ou grep; não leia o arquivo inteiro.]\n"
            f"{head}\n=== índice\n{index}\n" + (f"=== trechos citados\n{excerpts}\n" if excerpts else ""))
