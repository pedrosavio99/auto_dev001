"""Catraca de tamanho, por código: arquivo gigante não engorda sem aviso e arquivo novo não nasce gigante."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

BIG = 700          # linhas não vazias: acima disso o arquivo custa quase o dobro de tokens por entrega (medido em 14/12/2026)
GROWTH = 60        # quanto um arquivo gigante pode crescer numa tarefa sem aviso
NEW_WARN = 500     # arquivo novo acima disso: aviso
NEW_MAX = 700      # arquivo novo acima disso: recusado
CODE = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css", ".html")
OUTSIDE = re.compile(r"(^|/)(tests?|vendor|node_modules|dist|build)/|(^|/)test_|\.(test|spec)\.|\.min\.|autodev[-_](feedback|errors|ui)")

Change = Tuple[str, Optional[int], int]          # (caminho, linhas antes ou None se é novo, linhas agora)


def size(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def measured(path: str) -> bool:
    return path.endswith(CODE) and not OUTSIDE.search(path)


def refused(changes: List[Change]) -> str:
    """Só o que NASCE gigante reprova: o que já era grande nunca trava uma tarefa."""
    bad = [f"`{p}` nasce com {now} linhas (máximo {NEW_MAX}): divida por responsabilidade em arquivos menores"
           for p, before, now in changes if before is None and now > NEW_MAX and measured(p)]
    return "; ".join(bad[:3])


def nudge(changes: List[Change]) -> str:
    """Um aviso ao modelo dentro da mesma conversa (nunca reprova)."""
    out = []
    for p, before, now in changes:
        if not measured(p):
            continue
        if before is None and now > NEW_WARN:
            out.append(f"`{p}` é novo e já tem {now} linhas: separe em arquivos de uma responsabilidade cada.")
        elif before is not None and now > BIG and now - before > GROWTH:
            out.append(f"`{p}` já era grande e cresceu de {before} para {now} linhas: leve o código novo para um arquivo próprio e use-o a partir dali.")
    if not out:
        return ""
    return ("Os testes passam, mas há um ajuste de tamanho:\n- " + "\n- ".join(out[:3])
            + "\nSe separar quebrar algum teste existente (há teste que carrega só o arquivo antigo), deixe como está e responda que terminou.")
