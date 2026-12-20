"""ORQUESTRADOR: trabalhar em vários projetos ao mesmo tempo sem pisar um no outro.

Regras (todas por código, persistidas em ~/.autodev/orchestrator.json):
  - `max_parallel`: quantos projetos trabalham ao mesmo tempo (a cota do modelo é compartilhada: mais paralelismo = cota some mais rápido).
  - Fila de espera: "rodar quando houver vaga". Quando um projeto termina, o próximo da fila começa sozinho.
  - Duas pastas do MESMO repositório git rodam juntas só se o trabalhador em execução protege o git (selo caps.json + flock em project.git);
    com um trabalhador antigo a segunda espera na fila, em vez de dar erro.
  - Cota esgotada em qualquer projeto vira aviso global (o `agent.py` espera/reserva sozinho; o orquestrador só mostra e não abre mais vagas).
Tudo é lido do disco/processos reais; nada é autodeclarado."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from autodev.core.project import home, Project, ProjectError, worker_is_repo_safe
from autodev.core.store import Store
from autodev.workflow import observe

DEFAULT_MAX = 2
MAX_LIMIT = 6
TICK = 4.0
LOAD_GATE = 1.5         # carga por núcleo acima da qual a fila NÃO abre vaga nova (com algum projeto já rodando); o que roda segue


def cfg_file() -> Path:
    return home() / "orchestrator.json"


class Orchestrator:
    def __init__(self, harness, tick: float = TICK):
        self.h = harness
        self.tick_s = tick
        self.lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.last_error = ""
        self.espera = ""                  # por que a fila está parada agora (a tela mostra), vazio = nada segurando

    # ---------------- configuração persistida ----------------
    def load(self) -> Dict[str, Any]:
        try:
            d = json.loads(cfg_file().read_text())
        except (OSError, ValueError):
            d = {}
        mx = d.get("max_parallel")
        return {"max_parallel": mx if isinstance(mx, int) and 1 <= mx <= MAX_LIMIT else DEFAULT_MAX,
                "queue": [x for x in d.get("queue", []) if isinstance(x, str)], "auto": bool(d.get("auto", True))}

    def save(self, d: Dict[str, Any]) -> None:
        cfg_file().parent.mkdir(parents=True, exist_ok=True)
        tmp = cfg_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1))
        tmp.replace(cfg_file())

    def set_max(self, n: int) -> Dict[str, Any]:
        with self.lock:
            d = self.load()
            d["max_parallel"] = max(1, min(MAX_LIMIT, int(n)))
            self.save(d)
        return self.overview()

    def set_auto(self, on: bool) -> Dict[str, Any]:
        with self.lock:
            d = self.load(); d["auto"] = bool(on); self.save(d)
        return self.overview()

    def enqueue(self, name: str) -> Dict[str, Any]:
        if name not in self.h.projects():
            return {"ok": False, "erro": f"projeto '{name}' não encontrado"}
        with self.lock:
            d = self.load()
            if name not in d["queue"] and not self.h.runner(self.h.project(name))["running"]:
                d["queue"].append(name)
                self.save(d)
        self.tick()
        return {"ok": True, **self.overview()}

    def start_now(self, name: str) -> Dict[str, Any]:
        """O dono clicou "Iniciar agora": vale mesmo com o início automático desligado (ele só governa a fila andar sozinha)."""
        if name not in self.h.projects():
            return {"ok": False, "erro": f"projeto '{name}' não encontrado"}
        with self.lock:
            d, world = self.load(), self._world()
            info = next((p for p in world["projects"] if p["name"] == name), {})
            busy = any(p["running"] and p.get("repo") == info.get("repo") and not p.get("repoSafe", True) for p in world["projects"] if p["name"] != name)
            if not info.get("running"):
                if world["running"] >= d["max_parallel"] or busy:
                    d["queue"] = d["queue"] if name in d["queue"] else d["queue"] + [name]
                else:
                    res = self.h.start(name)
                    if not res.get("ok"):
                        return {"ok": False, "erro": res.get("erro")}
                    d["queue"] = [x for x in d["queue"] if x != name]
                self.save(d)
        return {"ok": True, **self.overview()}

    def dequeue(self, name: str) -> Dict[str, Any]:
        with self.lock:
            d = self.load(); d["queue"] = [x for x in d["queue"] if x != name]; self.save(d)
        return {"ok": True, **self.overview()}

    # ---------------- leitura do mundo real ----------------
    def _info(self, name: str) -> Dict[str, Any]:
        try:
            p = self.h.project(name)
            s = Store(p.state_dir, p.name)
            run = self.h.runner(p)
            status = json.loads(s.status_file.read_text()) if s.status_file.exists() else {}
            from autodev.workflow import requirements
            from autodev.knowledge import diagnose
            cov = requirements.coverage(requirements.load(p))
            probs = diagnose.problems(s.tasks(), None, [])
            return {"name": name, "dir": str(p.dir), "repo": str(p.repo), "running": run["running"], "since": run.get("since"), "pid": run.get("pid"),
                    "repoSafe": (not run["running"]) or worker_is_repo_safe(p.state_dir, run.get("pid")),
                    "counts": s.counts(), "active": self._active(s, status), "coverage": cov if cov["total"] else None,
                    "failed": len(probs), "ready": len(s.ready()), "product": bool(p.cfg.get("product"))}
        except (ProjectError, OSError, ValueError) as e:
            return {"name": name, "erro": str(e), "running": False, "counts": {}, "active": {}, "repo": ""}

    @staticmethod
    def _active(s, status):
        a = dict(status.get("active") or {})
        t = next((x for x in s.tasks() if x["id"] == a.get("task")), None)
        if t:
            a["title"] = t.get("title", "")[:90]
        return a

    def _world(self) -> Dict[str, Any]:
        """Todos os projetos como estão agora, quantos rodam e quais esperam cota."""
        projs = [self._info(n) for n in self.h.projects()]
        running = [p for p in projs if p["running"]]
        return {"projects": projs, "running": len(running), "quota": [p["name"] for p in running if (p.get("active") or {}).get("cota")]}

    def overview(self) -> Dict[str, Any]:
        d = self.load()
        world = self._world()
        projs = world["projects"]
        running = [p for p in projs if p["running"]]
        by_repo: Dict[str, List[str]] = {}
        for p in projs:
            by_repo.setdefault(p.get("repo", ""), []).append(p["name"])
        for p in projs:
            if "erro" not in p:                                        # só a tela precisa do caminho; o `tick` não paga por ele
                p["trilha"] = observe.card(self.h.project(p["name"]).state_dir, p["running"])
            p["queued"] = d["queue"].index(p["name"]) + 1 if p["name"] in d["queue"] else 0
            p["sharesRepoWith"] = [n for n in by_repo.get(p.get("repo", ""), []) if n != p["name"]]
            p["blockedBy"] = next((q["name"] for q in running if q["name"] != p["name"] and q.get("repo") and q["repo"] == p.get("repo") and not q.get("repoSafe", True)), "")
        return {"max_parallel": d["max_parallel"], "auto": d["auto"], "queue": d["queue"], "running": len(running), "slots": max(0, d["max_parallel"] - len(running)),
                "quota": world["quota"], "projects": projs, "now": time.time(), "erro": self.last_error, "espera": self.espera}

    # ---------------- decisão ----------------
    def tick(self) -> List[str]:
        """Abre vagas: inicia o próximo da fila quando há vaga, sem conflito de repositório e sem cota esgotada. Devolve os iniciados."""
        started: List[str] = []
        with self.lock:
            d = self.load()
            self.espera = ""
            if not d["auto"] or not d["queue"]:
                return started
            ov = self._world()
            slots = d["max_parallel"] - ov["running"]
            load, cores = os.getloadavg()[0], os.cpu_count() or 1
            if getattr(self.h, "gate_load", False) and ov["running"] and load > cores * LOAD_GATE:
                slots = 0                                       # máquina sobrecarregada: não soma mais um projeto; quem já roda continua
                self.espera = f"carga {load:.1f} em {cores} núcleos (acima de {LOAD_GATE:g} por núcleo): espero esfriar para abrir outra vaga"
            keep: List[str] = []
            running_repos = {p["repo"] for p in ov["projects"] if p["running"] and p.get("repo") and not p.get("repoSafe", True)}   # só bloqueia repo com trabalhador sem proteção
            for name in d["queue"]:
                info = next((p for p in ov["projects"] if p["name"] == name), None)
                if not info or info["running"]:
                    continue                                    # sumiu da lista ou já está rodando: sai da fila
                if slots <= 0 or ov["quota"] or (info.get("repo") and info["repo"] in running_repos):
                    keep.append(name)                           # espera a vez (sem vaga, cota esgotada ou mesmo repositório ocupado)
                    continue
                res = self.h.start(name)
                if res.get("ok"):
                    started.append(name); slots -= 1
                    # o trabalhador recém-criado já nasce com a proteção (selo escrito em Runner.__init__)
                elif "nada para fazer" in str(res.get("erro", "")):
                    continue                                    # fila vazia: não adianta esperar
                else:
                    self.last_error = f"{name}: {res.get('erro')}"[:200]
                    keep.append(name)
            d["queue"] = keep
            self.save(d)
        return started

    # ---------------- laço em segundo plano ----------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop():
            while not self._stop.wait(self.tick_s):
                try:
                    self.tick()
                except Exception as e:                           # o orquestrador nunca derruba o app
                    self.last_error = f"{type(e).__name__}: {e}"[:200]
        self._thread = threading.Thread(target=loop, daemon=True, name="autodev-orchestrator")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
