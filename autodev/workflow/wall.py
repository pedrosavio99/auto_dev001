"""Muro: teste de teto (tamanho, limite) que várias tarefas diferentes quebram; vira UM conserto de folga e as tarefas que mexem no mesmo arquivo esperam por ele."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List

from autodev.quality import impacted

FILE = "wall.json"
MIN_TASKS = 2               # tarefas DIFERENTES batendo no mesmo teste (a mesma tarefa tentando 5 vezes é uma só)
MAX_NAMES = 3               # mais falhas que isto de uma vez é regressão de verdade, não teto
QUIET_S = 24 * 3600         # muro cujo conserto falhou não volta a ser aberto por um dia
LEAD = re.compile(r"^\d+:\s*")
PATH = re.compile(r"[\w./-]+\.(?:js|mjs|cjs|ts|py|html|css)\b")


def _load(state_dir: Path) -> Dict[str, Any]:
    try:
        d = json.loads((Path(state_dir) / FILE).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(state_dir: Path, d: Dict[str, Any]) -> None:
    try:
        Path(state_dir).mkdir(parents=True, exist_ok=True)
        (Path(state_dir) / FILE).write_text(json.dumps(d, ensure_ascii=False))
    except OSError:
        pass


def _find(name: str, tests: Dict[str, str]) -> str:
    core = LEAD.sub("", name).strip()[:60]
    return next((p for p, text in sorted(tests.items()) if core and core in text), "")


def record(state_dir: Path, names: List[str], task: str, tests: Dict[str, str]) -> None:
    """A suíte completa falhou, depois que o teste da tarefa passou, nestes poucos testes: anota quem quebrou o quê (`tests` = caminho -> texto)."""
    if not names or len(names) > MAX_NAMES:
        return
    d = _load(state_dir)
    for name in names:
        e = d.setdefault(name, {"file": _find(name, tests), "tasks": [], "hits": 0, "closed": 0.0})
        e["file"] = e.get("file") or _find(name, tests)
        if time.time() - float(e.get("closed") or 0) < QUIET_S:
            continue
        e["hits"] = int(e.get("hits", 0)) + 1
        if task not in e["tasks"]:
            e["tasks"].append(task)
    _save(state_dir, d)


def hot(state_dir: Path) -> List[str]:
    """Arquivos de teste que já quebraram em portão, os mais reincidentes primeiro (rodam antes de tudo no teste afetado)."""
    d = _load(state_dir)
    files: Dict[str, int] = {}
    for e in d.values():
        if e.get("file"):
            files[e["file"]] = files.get(e["file"], 0) + int(e.get("hits", 0))
    return [f for f, _ in sorted(files.items(), key=lambda kv: (-kv[1], kv[0]))]


def active(state_dir: Path) -> List[Dict[str, Any]]:
    """Muros abertos: o mesmo teste já derrubou tarefas diferentes e ninguém abriu folga ainda."""
    out = []
    for name, e in sorted(_load(state_dir).items()):
        if e.get("file") and len(e.get("tasks", [])) >= MIN_TASKS and not float(e.get("closed") or 0):
            out.append({"name": name, "file": e["file"], "tasks": list(e["tasks"]), "hits": int(e.get("hits", 0))})
    return out


def close(state_dir: Path, name: str, why: str = "") -> None:
    """O conserto acabou (entregue ou desistido): o muro sai da lista; `why` fica gravado."""
    d = _load(state_dir)
    if name in d:
        d[name].update(closed=time.time(), why=why, tasks=[], hits=0)
        _save(state_dir, d)


def touching(entry: Dict[str, Any], files: List[str], tests: Dict[str, str], blurb: str = "") -> bool:
    """A tarefa mexe num arquivo que o teste do muro cita."""
    return bool(mentioned(entry, files, tests, blurb))


def _cites(text: str, path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    return bool(re.search(r"(?<![\w$.-])" + re.escape(base) + r"(?![\w$])", text))


def _subjects(entry: Dict[str, Any], text: str) -> List[str]:
    """Os arquivos de código que o teste MEDE: os caminhos do NOME do teste que falhou; só se o nome não cita nenhum, os do arquivo de teste inteiro
    (o corpo cita também o que só prepara o cenário, como o servidor que o teste sobe)."""
    def paths(src: str) -> List[str]:
        got = [p.lstrip("./") for p in dict.fromkeys(PATH.findall(src))]
        return [p for p in got if p and not p.rsplit("/", 1)[-1].startswith(".") and not impacted._is_test(p)]
    return paths(str(entry.get("name", ""))) or paths(text)


def mentioned(entry: Dict[str, Any], files: List[str], tests: Dict[str, str], blurb: str = "") -> List[str]:
    """Arquivos do muro que a tarefa mexe: os que ela DECLARA (`files`) e os que o texto dela cita (`blurb` = leituras, meta, contrato, spec),
    porque quem declara só um módulo novo costuma editar o arquivo grande para ligá-lo (T-254 do gamecraft escapava só pelos `files`)."""
    text = tests.get(entry.get("file", ""), "")
    if not text:
        return []
    subjects = _subjects(entry, text)
    out = [f for f in files if any(f == p or f.endswith("/" + p) or p.endswith("/" + f) or _cites(p, f) for p in subjects)]
    for p in subjects:
        if p not in out and _cites(blurb, p):
            out.append(p)
    return out


def key(name: str) -> str:
    return hashlib.md5(LEAD.sub("", name).encode()).hexdigest()[:6]


def fix_task(entry: Dict[str, Any], src: List[str]) -> Dict[str, Any]:
    """A tarefa de conserto, escrita por código: abrir folga movendo blocos coesos do arquivo para módulos próprios, sem mexer em teste."""
    k = key(entry["name"])
    ext = entry["file"].rsplit(".", 1)[-1]
    folder = entry["file"].rsplit("/", 1)[0] if "/" in entry["file"] else "tests"
    test_file = f"{folder}/test_folga_{k}.{ext}" if ext == "py" else f"{folder}/folga_{k}.test.{ext}"
    short = LEAD.sub("", entry["name"])[:80]
    return {"kind": "build", "priority": 0, "replans": 2, "origin": f"auto:muro:{k}", "files": src[:3], "test_file": test_file,
            "title": f"Abrir folga no teto do teste: {short}"[:110],
            "goal": (f"O teste `{short}` ({entry['file']}) é um teto que {', '.join(src[:3])} já encosta: {len(entry['tasks'])} tarefas diferentes "
                     f"({', '.join(entry['tasks'][:5])}) quebraram nele e gastaram dezenas de milhões de tokens. Mova blocos coesos para módulos próprios, "
                     f"sem mudar comportamento, até sobrar folga de pelo menos 10% no que ele mede."),
            "contract": f"{src[0]} passa a importar os módulos novos; a API pública e o comportamento não mudam; os testes existentes ficam como estão.",
            "spec": [f"o teste `{short}` continua passando", f"um teste novo mede o MESMO limite que `{entry['file']}` e exige pelo menos 10% de folga abaixo do teto",
                     f"os blocos movidos de {src[0]} vão para arquivos novos de até 300 linhas, cada um com uma responsabilidade",
                     "nenhum teste existente é editado e a suíte inteira continua verde"]}
