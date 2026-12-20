"""Estado em arquivos JSON legíveis: tasks.json, events.jsonl, status.json (+ lessons.md)."""
from __future__ import annotations

import json
import marshal
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PENDING, RUNNING, DONE, FAILED, DROPPED = "pending", "running", "done", "failed", "dropped"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


_TASKS: Dict[str, tuple] = {}        # arquivo -> (assinatura, tarefas serializadas): o app relê o mesmo tasks.json várias vezes por pedido


# quem quiser saber de cada lição registrada se inscreve aqui: (pasta de estado, texto, arquivos). O store não conhece quem escuta.
LESSON_LISTENERS: List[Callable[[Path, str, Optional[List[str]]], None]] = []


def tail_jsonl(path: Path, max_bytes: int) -> List[Dict[str, Any]]:
    """Os registros do FIM de um .jsonl grande (só linhas inteiras); linha quebrada é pulada."""
    try:
        with Path(path).open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - max_bytes))
            data = f.read()
    except OSError:
        return []
    lines = data.split(b"\n")
    if size > max_bytes:
        lines = lines[1:]                       # a primeira veio cortada
    out = []
    for ln in lines:
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


class Store:
    def __init__(self, state_dir: Path, project_name: str):
        self.dir = state_dir
        self.project = project_name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tasks_file = self.dir / "tasks.json"
        self.events_file = self.dir / "events.jsonl"
        self.status_file = self.dir / "status.json"
        self.lessons_file = self.dir / "lessons.md"
        self.live_file = self.dir / "live.jsonl"
        self.crash_file = self.dir / "crash.log"
        self.active: Dict[str, Any] = {}
        self._owns_active = False           # só quem chamou set_active (o laço) manda no "active" do status.json
        self.suite: Dict[str, Any] = {}
        if self.status_file.exists():  # a última suíte medida sobrevive entre comandos
            try:
                self.suite = json.loads(self.status_file.read_text()).get("suite", {}) or {}
            except (json.JSONDecodeError, OSError):
                pass

    # ---- tarefas ----
    def tasks(self) -> List[Dict[str, Any]]:
        """Sempre uma cópia nova (quem chama pode mexer); só interpreta o JSON de novo quando o arquivo muda."""
        try:
            st = self.tasks_file.stat()
        except FileNotFoundError:
            return []
        key, sig = str(self.tasks_file), (st.st_ino, st.st_mtime_ns, st.st_size)
        hit = _TASKS.get(key)
        if hit and hit[0] == sig:
            return marshal.loads(hit[1])
        data = json.loads(self.tasks_file.read_text())
        _TASKS[key] = (sig, marshal.dumps(data))
        return data

    def _save(self, tasks: List[Dict[str, Any]]) -> None:
        _atomic_write(self.tasks_file, json.dumps(tasks, indent=2, ensure_ascii=False))

    def get(self, tid: str) -> Optional[Dict[str, Any]]:
        return next((t for t in self.tasks() if t["id"] == tid), None)

    def next_id(self) -> str:
        nums = [int(t["id"][2:]) for t in self.tasks() if t["id"].startswith("T-") and t["id"][2:].isdigit()]
        return f"T-{(max(nums) + 1) if nums else 1:03d}"

    def add(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        tasks = self.tasks()
        if any(t["id"] == spec["id"] for t in tasks):
            raise ValueError(f"tarefa {spec['id']} já existe")
        now = time.time()
        t = {"status": PENDING, "attempts": 0, "error": None, "commit": None, "evidence": None,
             "depends_on": [], "files": [], "spec": [], "contract": "", "created": now, "updated": now, **spec}
        tasks.append(t)
        self._save(tasks)
        return t

    def update(self, tid: str, **fields: Any) -> Dict[str, Any]:
        tasks = self.tasks()
        for t in tasks:
            if t["id"] == tid:
                t.update(fields)
                t["updated"] = time.time()
                self._save(tasks)
                return t
        raise KeyError(tid)

    def ready(self) -> List[Dict[str, Any]]:
        tasks = self.tasks()
        done = {t["id"] for t in tasks if t["status"] in (DONE, DROPPED)}
        ready = [t for t in tasks if t["status"] == PENDING and all(d in done for d in t["depends_on"])]
        return sorted(ready, key=lambda t: t.get("priority", 100))   # estável: mantém a ordem do plano dentro da prioridade

    def blocked(self) -> List[Dict[str, Any]]:
        tasks = self.tasks()
        done = {t["id"] for t in tasks if t["status"] in (DONE, DROPPED)}
        return [t for t in tasks if t["status"] == PENDING and not all(d in done for d in t["depends_on"])]

    # ---- eventos (tudo aqui é produzido pelo código, nunca pelo modelo) ----
    def event(self, kind: str, **fields: Any) -> None:
        rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "t": time.time(), "kind": kind, **fields}
        with self.events_file.open("a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.write_status()

    def tail_events(self, n: int = 40) -> List[Dict[str, Any]]:
        if not self.events_file.exists():
            return []
        lines = self.events_file.read_text().splitlines()[-n:]
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
        return out

    def set_active(self, **fields: Any) -> None:
        self.active = {**fields, "since": time.time(), "pid": os.getpid()} if fields else {}
        self._owns_active = True
        self.write_status()

    def update_active(self, **fields: Any) -> None:
        """Atualiza campos do estado ativo SEM zerar o relógio (modelo ao vivo, tokens gastos)."""
        if self.active:
            self.active.update(fields)
            self.write_status()

    def counts(self) -> Dict[str, int]:
        c = {PENDING: 0, RUNNING: 0, DONE: 0, FAILED: 0, DROPPED: 0}
        for t in self.tasks():
            c[t["status"]] = c.get(t["status"], 0) + 1
        return c

    def _active_on_disk(self) -> Dict[str, Any]:
        """Quem está sendo feito segundo o último status gravado: o app registrar um evento não pode apagar o que o laço está fazendo.
        Só vale se o laço que gravou ainda está vivo (senão sobraria um fantasma "trabalhando")."""
        try:
            active = json.loads(self.status_file.read_text()).get("active") or {}
            os.kill(int(active["pid"]), 0)
            return active
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            return {}

    def write_status(self) -> None:
        tasks = self.tasks()
        payload = {
            "project": self.project,
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "counts": self.counts(),
            "total": len(tasks),
            "active": self.active if self._owns_active else self._active_on_disk(),
            "suite": self.suite,
            "tasks": [{k: t.get(k) for k in ("id", "title", "status", "attempts", "model", "error", "commit")}
                      for t in tasks],
        }
        _atomic_write(self.status_file, json.dumps(payload, indent=2, ensure_ascii=False))

    # ---- registro AO VIVO: cada ferramenta/mensagem do agente, no instante em que acontece ----
    def live(self, brief: Dict[str, Any]) -> None:
        rec = {"ts": time.strftime("%H:%M:%S"), "t": time.time(), "task": self.active.get("task"),
               "fase": self.active.get("phase"), "modelo": self.active.get("model"), **brief}
        with self.live_file.open("a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.active["last_live"] = rec["t"]
        if brief.get("tipo") == "cota":                       # esperando cota/fallback: a tela mostra "aguardando cota"
            self.active["cota"] = {"msg": str(brief.get("resumo", ""))[:300], "t": rec["t"]}
            self.write_status()
        elif self.active.get("cota") and brief.get("tipo") in ("ferramenta", "pensamento", "resposta", "inicio"):
            self.active.pop("cota", None)
            self.write_status()

    def crash(self, where: str, tb: str) -> None:
        with self.crash_file.open("a") as f:
            f.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} em {where} ===\n{tb}\n")
        self.event("crash", onde=where, erro=tb.strip().splitlines()[-1][:200])

    # ---- transcrições completas: para o MANTENEDOR entender o que o agente fez de verdade ----
    def transcript(self, task_id: str, label: str, model: str, prompt: str, res, changes: str = "") -> Path:
        d = self.dir / "transcripts" / task_id
        d.mkdir(parents=True, exist_ok=True)
        n = len(list(d.glob("*.md"))) + 1
        f = d / (f"{n:02d}-" + re.sub(r"[^\w.:+-]+", "_", f"{label}-{model}") + ".md")      # nome de modelo pode ter "/"
        f.write_text(
            f"# {task_id} · {label} · {model}\n- quando: {time.strftime('%Y-%m-%d %H:%M:%S')}\n- ok: {res.ok}\n"
            f"- segundos: {res.seconds:.1f}\n- tokens: {res.tokens}\n- erro: {res.error or '-'}\n\n"
            f"## Mudanças deixadas no worktree\n```\n{changes or '(nenhuma)'}\n```\n\n"
            f"## Resposta do agente\n{res.text or '(vazia)'}\n\n## Prompt enviado (completo)\n{prompt}\n")
        return f

    # ---- lições (memória útil: curta e injetada nos prompts) ----
    def add_lesson(self, text: str, files: Optional[List[str]] = None) -> None:
        with self.lessons_file.open("a") as f:
            f.write(f"- {time.strftime('%Y-%m-%d')}: {text.strip()[:300]}\n")
        for listener in LESSON_LISTENERS:                        # a lição também entra na memória pesquisável (`knowledge.memory` se registra aqui)
            listener(self.dir, text.strip(), files)

    def lessons(self, n: int = 8) -> str:
        if not self.lessons_file.exists():
            return ""
        return "\n".join(self.lessons_file.read_text().splitlines()[-n:])
