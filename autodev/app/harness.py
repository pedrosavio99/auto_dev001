"""O HARNESS do app: o objeto que sabe de projetos e pastas e que reúne, por herança, as responsabilidades de `runs`, `views`, `products`, `engines_api` e `intake`. Os métodos de cada uma estão no módulo de mesmo nome."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple

from autodev.core.project import home, known_projects, Project, ProjectError
from autodev.engines import pings
from autodev.workflow import supervisor
from autodev.workflow.orchestrator import Orchestrator
from autodev.app.common import ROOT
from autodev.app.engines_api import EnginesApi
from autodev.app.intake import Intake
from autodev.app.products import Products
from autodev.app.runs import RunControl
from autodev.app import throttle
from autodev.app.views import Views


class Harness(RunControl, Views, Products, EnginesApi, Intake):
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.gate_load = True          # a fila do orquestrador respeita a carga da máquina (os testes com harness falso ficam de fora)
        self.on_reopen = None          # preenchido por serve(): pede ao servidor para terminar e se relançar
        self.procs: Dict[str, subprocess.Popen] = {}
        self.fb_dir = home() / "harness" / "feedback"
        self.err_log = home() / "harness" / "ui-errors.log"
        self.last_box = 0.0
        self.rate: Dict[str, List[float]] = {}
        self.products: Dict[str, Tuple[subprocess.Popen, int]] = {}
        self.memo = throttle.Memo()    # respostas da tela com orçamento de CPU (zera a cada ação do dono)
        self.orch = Orchestrator(self)
        self.pilot = supervisor.Supervisor(self)
        self.pinger = pings.Pinger(self)

    # ---------- projetos ----------
    def projects(self) -> Dict[str, Path]:
        return known_projects(self.root)

    def project(self, name: str) -> Project:
        d = self.projects().get(name)
        if not d:
            raise ProjectError(f"projeto '{name}' não encontrado")
        return Project(d)

    def open_folder(self, name: str) -> Dict[str, Any]:
        p = self.project(name)
        subprocess.Popen(["xdg-open", str(p.dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}

    def new_project(self, name: str, idea: str) -> Dict[str, Any]:
        slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")[:40] or "projeto"
        d = self.root / "projetos" / slug
        if (d / "autodev.json").exists():
            return {"ok": False, "erro": f"o projeto '{slug}' já existe"}
        Project.init(d)
        res = self.start(slug, idea)
        return {**res, "projeto": slug}

    # ---------- pastas (workspaces), como no harness do DeepSeek ----------
    def add_folder(self, path: str) -> Dict[str, Any]:
        d = Path(os.path.expanduser(path.strip())).resolve()
        if not str(d) or str(d) == "/":
            return {"ok": False, "erro": "pasta inválida"}
        if d.exists() and not d.is_dir():
            return {"ok": False, "erro": "isso é um arquivo, não uma pasta"}
        try:
            p = Project.init(d)
        except Exception as e:
            return {"ok": False, "erro": f"não consegui preparar a pasta: {e}"}
        return {"ok": True, "projeto": p.name, "dir": str(p.dir)}

    def remove_folder(self, name: str) -> Dict[str, Any]:
        d = self.projects().get(name)
        if not d:
            return {"ok": False, "erro": "não encontrada"}
        if self.runner(Project(d))["running"]:
            return {"ok": False, "erro": "pare o trabalho antes de tirar a pasta da lista"}
        f = home() / "projects.json"
        cur = json.loads(f.read_text()) if f.exists() else []
        f.write_text(json.dumps([x for x in cur if Path(x).resolve() != Path(d).resolve()], indent=1))
        return {"ok": True, "obs": "só saiu da lista; os arquivos da pasta não foram tocados"}

    def fs(self, path: str) -> Dict[str, Any]:
        d = Path(os.path.expanduser(path or "~")).resolve()
        if not d.is_dir():
            d = d.parent if d.parent.is_dir() else Path.home()
        subs = []
        try:
            for c in sorted(d.iterdir(), key=lambda x: x.name.lower()):
                if c.is_dir() and not c.name.startswith("."):
                    subs.append({"name": c.name, "path": str(c), "project": (c / "autodev.json").exists()})
        except PermissionError:
            pass
        return {"path": str(d), "parent": str(d.parent) if d.parent != d else None, "dirs": subs[:400], "isProject": (d / "autodev.json").exists()}
