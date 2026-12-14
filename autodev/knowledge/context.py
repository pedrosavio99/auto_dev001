"""Pacote de contexto montado por CÓDIGO com orçamento fixo — o modelo nunca começa cego."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

from autodev.knowledge import bigfile

SKIP_DIRS = {"node_modules", ".git", ".autodev", ".worktrees", "__pycache__", "dist", "build", ".venv"}
CODE_EXT = {".js", ".mjs", ".ts", ".py", ".html", ".css"}
EXPORT_JS = re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:class|function\*?|const|let|var)\s+([A-Za-z_$][\w$]*)", re.M)
EXPORT_LIST = re.compile(r"^\s*export\s*\{([^}]*)\}", re.M)
PY_DEF = re.compile(r"^(?:class|def)\s+([A-Za-z_]\w*)", re.M)
REL_IMPORT = re.compile(r"""(?:from\s+|import\s*\(?\s*|require\(\s*)["'](\.{1,2}/[^"']+)["']""")


def _symbols(path: Path, text: str) -> List[str]:
    if path.suffix in (".js", ".mjs", ".ts"):
        syms = EXPORT_JS.findall(text)
        for grp in EXPORT_LIST.findall(text):
            syms += [s.split(" as ")[-1].strip() for s in grp.split(",") if s.strip()]
        return syms
    if path.suffix == ".py":
        return PY_DEF.findall(text)
    return []


DOC_PY = re.compile(r'''\A(?:\s*(?:#[^\n]*)?\n)*(?:from __future__[^\n]*\n\s*)?[rbu]?(?:"""|\'\'\')\s*([^\n"\']+)''')
DOC_WEB = re.compile(r"\A(?:\s*(?:['\"]use strict['\"];?|<!DOCTYPE[^>]*>|<html[^>]*>|#![^\n]*))*\s*(?://|/\*+|<!--)\s*\*?\s*([^\n]+)", re.I)


def _purpose(suffix: str, text: str) -> str:
    """A primeira linha de docstring/comentário do arquivo: o contrato do módulo, sempre em dia com o código."""
    m = (DOC_PY if suffix == ".py" else DOC_WEB).match(text[:600])
    return m.group(1).replace("*/", "").replace("-->", "").strip()[:80] if m else ""


def repo_map(root: Path, src_dirs: List[str], focus: List[str], budget: int) -> str:
    entries: Dict[str, List[str]] = {}
    for sd in src_dirs:
        base = root / sd
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.suffix not in CODE_EXT or any(s in p.parts for s in SKIP_DIRS):
                continue
            rel = p.relative_to(root)
            text = p.read_text(errors="ignore")
            syms = _symbols(p, text)
            why = _purpose(p.suffix, text)
            line = f"{rel} ({text.count(chr(10)) + 1}L)" + (f" — {why}" if why else "") + (f": {', '.join(syms[:12])}" if syms else "")
            entries.setdefault(str(rel.parent), []).append(line)
    focus_dirs = {str(Path(f).parent) for f in focus}
    out, used = [], 0
    for d in sorted(entries, key=lambda d: (d not in focus_dirs, d)):
        block = "\n".join(entries[d]) if (d in focus_dirs or used < budget * 0.7) else f"{d}/ ({len(entries[d])} arquivos)"
        if used + len(block) > budget:
            block = f"{d}/ ({len(entries[d])} arquivos)"
        out.append(block)
        used += len(block) + 1
    return "\n".join(out) or "(projeto ainda sem código)"


def _read(path: Path, limit: int) -> str:
    t = path.read_text(errors="ignore")
    return t if len(t) <= limit else t[:limit] + f"\n/* ...cortado ({len(t)} chars) */"


def relevant_files(root: Path, task: dict, budget: int) -> str:
    """Arquivos da tarefa + o que eles importam (1 nível) + o teste."""
    seen: List[Path] = []

    def add(p: Path):
        p = p.resolve()
        if p.is_file() and p not in seen:
            seen.append(p)

    names = list(task.get("files", [])) + ([task["test_file"]] if task.get("test_file") else [])
    for n in names:
        add(root / n)
    for p in list(seen):
        for imp in REL_IMPORT.findall(p.read_text(errors="ignore")):
            for cand in (p.parent / imp, p.parent / (imp + ".js"), p.parent / (imp + ".mjs"), p.parent / imp / "index.js"):
                if cand.is_file():
                    add(cand)
                    break
    out, used = [], 0
    wanted = " ".join(str(x) for k in ("title", "goal", "contract", "spec", "error") for x in ([task.get(k)] if isinstance(task.get(k), str) else task.get(k) or []))
    for p in seen:
        try:
            rel = p.relative_to(root.resolve())
        except ValueError:
            continue
        per = min(7000, max(1500, budget - used))
        if used >= budget:
            out.append(f"### {rel}\n(omitido por orçamento)")
            continue
        text = p.read_text(errors="ignore")
        body = (bigfile.digest(p.suffix, text, wanted, per) if len(text) > per else None) or _read(p, per)
        out.append(f"### {rel}\n```\n{body}\n```")
        used += len(body)
    return "\n\n".join(out) or "(nenhum arquivo existente ainda)"


def build_pack(project, root: Path, store, task: dict, extra: str = "", budget: Optional[int] = None) -> str:
    """`budget` (caracteres) só vem quando o motor tem janela pequena (ex.: Groq com poucos tokens/min): o pacote é remontado menor, com
    as seções que não passam por orçamento (lições, feedback) também cortadas. Sem ele, nada muda."""
    cfg = project.cfg
    slim = budget is not None and budget < cfg["context_chars"]
    budget = budget if slim else cfg["context_chars"]
    focus = list(task.get("files", [])) + ([task["test_file"]] if task.get("test_file") else [])
    parts = [
        f"# PROJETO {project.name}\n{project.brief()}",
        f"# MAPA DO CÓDIGO (arquivo, linhas, exports)\n{repo_map(root, cfg['src_dirs'], focus, int(budget * 0.2))}",
    ]
    from autodev.knowledge import memory
    mem = memory.recall(store.dir, " ".join([task.get("title", ""), task.get("goal", ""), " ".join(focus), " ".join(map(str, task.get("spec", [])))]), int(budget * 0.12))
    if mem:
        parts.append(f"# MEMÓRIA DO PROJETO (decisões e regras já tomadas — OBEDEÇA; lições de falhas passadas desta área — não repita)\n{mem}")
    lessons = store.lessons()
    if lessons and slim:
        lessons = lessons[-int(budget * 0.08):]
    if lessons:
        parts.append(f"# LIÇÕES JÁ APRENDIDAS NESTE PROJETO (não repita)\n{lessons}")
    parts.append(f"# ARQUIVOS RELEVANTES\n{relevant_files(root, task, int(budget * 0.45))}")
    if extra:
        parts.append(extra[-int(budget * 0.2):] if slim else extra)
    return "\n\n".join(parts)
