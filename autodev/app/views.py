"""O QUE A TELA LÊ: linha do tempo, estado, tarefa, transcrição, diagnóstico, caixas-pretas e o mapa do fluxo de tokens. Só leitura do disco do projeto."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

from autodev.core.project import home, Project, ProjectError
from autodev.core.store import Store
from autodev.engines import runopts
from autodev.knowledge import diagnose, learning, memory
from autodev.workflow import blackbox, board, flowmap, observe, obstext, planner, priority, requirements, suggestions, timing
from autodev.app import common


class Views:
    def ideas(self, p: Project) -> List[Dict[str, Any]]:
        f = p.state_dir / "ideas.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []

    def timeline(self, name: str, since: float = 0.0, limit: int = 500) -> Dict[str, Any]:
        """Conversa unificada: ideias do usuário + ferramentas do agente (ao vivo) + eventos do sistema, em ordem de tempo."""
        p = self.project(name)
        s = Store(p.state_dir, p.name)
        items: List[Dict[str, Any]] = []
        for i in self.ideas(p):
            if i["t"] >= since:
                items.append({"src": "idea", **i})
        for i in suggestions.load(p):
            if i["t"] >= since:
                items.append({"src": "idea", "kind": "sugestao", "t": i["t"], "text": f"Sugestão {i['id']}: {i['text']}"})
        gem = runopts.gemini_on()
        text, _ = common._read_from(s.live_file, -1, first_tail=500000, cap=600000)
        for l in text.splitlines():
            try:
                j = json.loads(l)
            except ValueError:
                continue
            if not gem and j.get("tipo") in ("cota", "erro") and "gemini" in str(j.get("resumo", "")):
                continue                                          # aviso antigo de um motor cancelado: só polui o histórico
            if j.get("t", 0) >= since:
                items.append({"src": "live", **j})
        text, _ = common._read_from(s.events_file, -1, first_tail=200000, cap=300000)
        for l in text.splitlines():
            try:
                j = json.loads(l)
                t = j.get("t") or time.mktime(time.strptime(j["ts"], "%Y-%m-%d %H:%M:%S"))
            except (ValueError, KeyError):
                continue
            if t >= since and j.get("kind") not in ("plan_turn", "assess_turn", "triage_turn", "requisitos_turn"):
                if not gem and j.get("kind") == "attempt_failed" and str(j.get("model", "")).startswith("gemini"):
                    j.pop("model")                                # era o nome do degrau, não quem respondeu
                items.append({"src": "event", "t": t, **j})
        items.sort(key=lambda x: x["t"])
        return {"items": items[-limit:], "now": time.time()}

    # ---------- leitura de estado ----------
    def state(self, name: str) -> Dict[str, Any]:
        p = self.project(name)
        store = Store(p.state_dir, p.name)
        tasks = store.tasks()
        status = json.loads(store.status_file.read_text()) if store.status_file.exists() else {}
        fbdir = p.dir / p.cfg.get("product", {}).get("feedback_dir", "feedback")
        reqs = requirements.load(p)
        try:
            needs = json.loads((p.state_dir / "needs.json").read_text()) if (p.state_dir / "needs.json").exists() else None
        except (ValueError, OSError):
            needs = None
        return {
            "stop": diagnose.stop_reason(store.tail_events(300), self.runner(p)["running"]), "autopilot": self.pilot.info(name),
            "problems": diagnose.problems(tasks, needs, suggestions.load(p)),
            "memory": [i for i in memory.load(p.state_dir) if i["kind"] in ("decisao", "regra") or i.get("pin")][-40:], "memoryTotal": len(memory.load(p.state_dir)),
            "globalMemory": len(memory.gload()), "learning": learning.summary(store), "orphans": [i["id"] for i in priority.orphans(tasks, reqs)], "suggestions": suggestions.load(p), "requirements": reqs["items"] if reqs else [], "coverage": requirements.coverage(reqs) if reqs else None, "needs": needs,
            "project": p.name, "dir": str(p.dir), "runner": self.runner(p),
            "goal": (p.state_dir / "goal.txt").read_text()[:400] if (p.state_dir / "goal.txt").exists() else "",
            "counts": store.counts(), "total": len(tasks), "active": status.get("active", {}), "suite": status.get("suite", {}),
            "tasks": [{k: t.get(k) for k in ("id", "title", "kind", "status", "attempts", "model", "error", "depends_on", "commit", "origin", "replans")} for t in tasks],   # texto longo (goal/spec) só em /api/task
            "lessons": store.lessons(6), "now": time.time(), "isProduct": bool(p.cfg.get("product")), "codeFiles": len(planner.code_files(p.dir)),
            "product": {**self.product_info(name), "canRun": bool((p.cfg.get("product") or {}).get("serve_cmd"))},
            "pendingFeedback": len([f for f in fbdir.glob("fb-*.json") if '"status": "novo"' in f.read_text()]) if fbdir.exists() else 0,
        }

    def task(self, name: str, tid: str) -> Dict[str, Any]:
        p = self.project(name)
        store = Store(p.state_dir, p.name)
        d = store.dir / "transcripts" / tid
        files = []
        for f in sorted(d.glob("*.md")) if d.exists() else []:
            txt = f.read_text(errors="ignore")
            resp = txt.split("## Resposta do agente\n", 1)[-1].split("\n## Prompt enviado", 1)[0].strip()
            files.append({"file": f.name, "head": txt.split("\n\n", 1)[0][:300], "resposta": resp[:300]})
        return {"task": store.get(tid), "transcripts": files}

    def transcript(self, name: str, tid: str, file: str) -> str:
        p = self.project(name)
        f = (p.state_dir / "transcripts" / tid / Path(file).name)
        return f.read_text(errors="ignore")[:200000] if f.exists() else "(não encontrado)"

    def doctor(self) -> Dict[str, Any]:
        def run(cmd):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
                return (r.stdout + r.stderr).strip().splitlines()[0][:120] if (r.stdout + r.stderr).strip() else "ok"
            except Exception as e:
                return f"AUSENTE ({e})"
        return {"claude": run(["claude", "--version"]), **({"agy": run(["agy", "--version"])} if runopts.gemini_on() else {}),
                "node": run(["node", "--version"]), "git": run(["git", "--version"]),
                "python": sys.version.split()[0], "disco_livre_mb": shutil.disk_usage(self.root).free // 2**20,
                "projetos": {k: str(v) for k, v in self.projects().items()}, "raiz": str(self.root), "estado": str(home())}

    # ---------- por dentro de um projeto (modal do Orquestrador) ----------
    def observe(self, name: str, task: str = "") -> Dict[str, Any]:
        p = self.project(name)
        d = observe.snapshot(p.state_dir, task, bool(self.runner(p)["running"]))
        return {"projeto": p.name, **d, "relatorio": obstext.report(p.name, d)}

    # ---------- quadro (kanban) ----------
    def board(self, name: str = "", dias: float = 7) -> Dict[str, Any]:
        """Cartões, tempos, previsão e equipe de um projeto (`name`) ou de todos (name vazio)."""
        found = self.projects()
        data = []
        for n in [name] if name else list(found):
            try:
                p = self.project(n)
                s = Store(p.state_dir, p.name)
                try:
                    active = json.loads(s.status_file.read_text()).get("active") or {}
                except (OSError, ValueError, AttributeError):
                    active = {}
                data.append({"nome": n, "tarefas": s.tasks(), "eventos": timing.read_events(s.events_file), "ativo": active,
                             "rodando": bool(self.runner(p)["running"]), "ideias": suggestions.load(p)})
            except (ProjectError, OSError, ValueError):
                if name:
                    raise
        return {**board.build(data, dias=dias), "projeto": name, "nomes": list(found)}

    # ---------- caixa-preta ----------
    def blackboxes(self, name: str) -> List[Dict[str, Any]]:
        p = self.project(name)
        return [{"file": f.name, "kb": f.stat().st_size // 1024, "when": time.strftime("%d/%m %H:%M:%S", time.localtime(f.stat().st_mtime))}
                for f in sorted(blackbox.dir_for(p).glob(f"{p.name}-*.zip"), reverse=True)]

    # ---------- mapa do fluxo de tokens (todos os projetos) ----------
    def flow(self, dias: float = 0, agora: float = 0) -> Dict[str, Any]:
        dirs = {}
        for name, d in self.projects().items():
            try:
                dirs[name] = Project(d).state_dir
            except ProjectError:
                pass
        since = (agora or time.time()) - dias * 86400 if dias > 0 else None
        return flowmap.overview(dirs, since)
