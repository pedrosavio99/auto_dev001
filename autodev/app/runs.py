"""CONTROLE DO TRABALHADOR de cada projeto: estado, iniciar, parar, reiniciar (carrega código novo), refazer tarefa e resolver pendência. O trabalhador é um processo próprio (sessão separada): parar o app não o mata."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Dict, Optional

from autodev.core.project import Project, ProjectError, worker_is_repo_safe

RUNNER_NICE = 10          # os projetos rodam em prioridade menor que a do desktop: o PC não trava quando a CPU enche (o que o projeto abre herda)


def runner_cmd(cmd: list) -> list:
    """O comando do projeto atrás do `nice` (mesmo processo, só prioridade menor); sem `nice` na máquina, roda como está."""
    return ["nice", "-n", str(RUNNER_NICE), *cmd] if shutil.which("nice") else cmd
from autodev.core.store import Store
from autodev.engines import runopts
from autodev.knowledge import diagnose
from autodev.workflow import resources, suggestions, supervisor
from autodev.app import common
from autodev.app.common import PKG_PARENT


class RunControl:
    def runner(self, p: Project) -> Dict[str, Any]:
        f = p.state_dir / "app_run.json"
        info = json.loads(f.read_text()) if f.exists() else {}
        pr = self.procs.get(p.name)
        if pr is not None and pr.poll() is not None:      # colhe o zumbi: processo filho terminou
            info["exit"] = pr.returncode
            self.procs.pop(p.name, None)
            info["pid"] = None
        running = common._alive(info.get("pid")) and (pr is None or pr.poll() is None)
        return {"running": running, "pid": info.get("pid") if running else None, "since": info.get("started"),
                "cmd": info.get("cmd"), "lastExit": info.get("exit")}

    def start(self, name: str, idea: Optional[str] = None, by_pilot: bool = False) -> Dict[str, Any]:
        p = self.project(name)
        if self.runner(p)["running"]:
            return {"ok": False, "erro": "já está trabalhando"}
        if not by_pilot:
            supervisor.resume(p.state_dir)                # o dono mandou iniciar: o piloto volta e o disjuntor zera
        for other, od in self.projects().items():          # duas pastas do mesmo repositório disputariam o mesmo git
            try:
                op = Project(od)
                if other != name and op.repo == p.repo:
                    r = self.runner(op)
                    if r["running"] and not worker_is_repo_safe(op.state_dir, r["pid"]):   # trabalhador antigo: não serializa o git
                        return {"ok": False, "erro": f"a pasta '{other}' (mesmo repositório git) está trabalhando com uma versão que não protege o git em paralelo; espere ou pare ela primeiro"}
            except ProjectError:
                pass
        store = Store(p.state_dir, p.name)
        if idea:
            with (p.state_dir / "ideas.jsonl").open("a") as f:
                f.write(json.dumps({"t": time.time(), "text": idea}, ensure_ascii=False) + "\n")
            args = ["do", idea]
        elif (p.state_dir / "goal.txt").exists():
            args = ["do", "--no-plan"]          # continua a fila e AVALIA se a ideia foi atendida
        elif store.ready() or store.tasks():
            args = ["run"]
        else:
            return {"ok": False, "erro": "nada para fazer: escreva uma ideia"}
        if args[0] == "do":
            args += ["--rounds", "12"]                       # pedido grande: muitas rodadas avaliar→fechar lacunas (o teto real é turnos/horas)
        args += runopts.budget_args()                         # teto generoso (250 turnos/6 h) ou, se o dono pediu, sem teto até a cota acabar
        cmd = [sys.executable, "-m", "autodev.cli", "-C", str(p.dir), *args]
        p.state_dir.mkdir(parents=True, exist_ok=True)
        log = open(p.state_dir / "runner.log", "a", buffering=1)
        log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} $ {' '.join(cmd[2:])[:200]} ===\n")
        env = {**os.environ, "PYTHONPATH": f"{PKG_PARENT}:{os.environ.get('PYTHONPATH', '')}", "PYTHONUNBUFFERED": "1"}
        pr = subprocess.Popen(runner_cmd(cmd), cwd=str(p.dir), stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        log.close()   # o filho já tem a sua cópia do descritor
        self.procs[p.name] = pr
        (p.state_dir / "app_run.json").write_text(json.dumps({"pid": pr.pid, "started": time.time(), "cmd": " ".join(args)[:300]}))
        store.event("app_start", comando=" ".join(args)[:120], pid=pr.pid)
        return {"ok": True, "pid": pr.pid}

    def _kill(self, pid: int) -> None:
        os.kill(pid, signal.SIGTERM)

        def hard():
            time.sleep(10)
            if common._alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        threading.Thread(target=hard, daemon=True).start()

    def stop(self, name: str) -> Dict[str, Any]:
        """Parar é decisão do DONO: pausa o piloto automático para ele não brigar (Iniciar/Reiniciar o religa)."""
        p = self.project(name)
        supervisor.pause(p.state_dir, "parado por você")
        r = self.runner(p)
        if not r["running"]:
            return {"ok": True, "obs": "já estava parado"}
        pid = r["pid"]
        Store(p.state_dir, p.name).event("app_stop", pid=pid)
        self._kill(pid)
        return {"ok": True}

    def stop_everything(self, grace: float = 6.0) -> int:
        """Fechar a janela do AutoDev: para TODO projeto que está trabalhando e tudo o que ele abriu (testes e navegadores moram em outras sessões).
        Não pausa o piloto: ao abrir de novo o trabalho retoma sozinho. SIGTERM primeiro (o laço grava o estado), SIGKILL no que sobrar. Devolve quantos projetos parou."""
        roots: Dict[int, str] = {}
        for name in self.projects():
            try:
                p = self.project(name)
                r = self.runner(p)
            except (ProjectError, OSError, ValueError):
                continue
            if r["running"] and r["pid"]:
                roots[int(r["pid"])] = name
                Store(p.state_dir, p.name).event("app_stop", pid=r["pid"], por="janela fechada")
        if not roots:
            return 0
        procs = resources.scan()
        victims = set(roots)
        for pid in roots:
            victims |= resources.descendants(procs, pid)

        def signal_all(sig: int) -> None:
            for pid in victims:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
        signal_all(signal.SIGTERM)
        end = time.time() + grace
        while time.time() < end and any(common._alive(pid) for pid in victims):
            for pr in self.procs.values():
                pr.poll()                                      # colhe o zumbi dos que o app mesmo iniciou
            time.sleep(0.1)
        procs = resources.scan()                               # o que nasceu no meio do caminho também sai
        for pid in roots:
            victims |= resources.descendants(procs, pid)
        signal_all(signal.SIGKILL)
        for pr in self.procs.values():
            pr.poll()
        return len(roots)

    def restart(self, name: str, by_pilot: bool = False, wait: float = 25.0) -> Dict[str, Any]:
        """Reinicia o trabalhador (para carregar código novo, destravar ou recomeçar limpo): para, espera sair e inicia de novo.
        O estado das tarefas fica salvo; a que estava rodando volta para a fila. Não pausa o piloto."""
        p = self.project(name)
        r = self.runner(p)
        if r["running"]:
            Store(p.state_dir, p.name).event("app_restart", pid=r["pid"], por="piloto" if by_pilot else "dono")
            self._kill(r["pid"])
            end = time.time() + wait
            while time.time() < end and common._alive(r["pid"]):
                time.sleep(0.5)
            if common._alive(r["pid"]):
                return {"ok": False, "erro": "o trabalhador não saiu a tempo; tente de novo"}
        return self.start(name, by_pilot=by_pilot)

    def retry(self, name: str, tid: str, note: str) -> Dict[str, Any]:
        p = self.project(name)
        if self.runner(p)["running"]:
            return {"ok": False, "erro": "pare o trabalho antes de reabrir uma tarefa"}
        store = Store(p.state_dir, p.name)
        t = store.get(tid)
        if not t:
            return {"ok": False, "erro": "tarefa não existe"}
        goal = t.get("goal", "")
        if note.strip():
            goal += f"\n\nORIENTAÇÃO DO USUÁRIO (vale mais que o resto): {note.strip()[:1500]}"
        store.update(tid, status="pending", attempts=0, error=None, replans=0, goal=goal)
        store.event("retry", task=tid, nota=note.strip()[:120])
        return {"ok": True}

    def resolve(self, name: str, by_pilot: bool = False) -> Dict[str, Any]:
        """'Resolver sozinho': reabre TODAS as tarefas falhas (com a triagem e a memória atuais) e retoma o trabalho. Só o que depende de
        decisão de produto fica esperando você."""
        p = self.project(name)
        if self.runner(p)["running"]:
            return {"ok": False, "erro": "já está trabalhando"}
        store = Store(p.state_dir, p.name)
        ids = []
        for t in store.tasks():
            if t["status"] == "failed" and not diagnose.diagnose(t)["precisa_de_voce"]:
                store.update(t["id"], status="pending", attempts=0, replans=0, error=None, revives=0)
                ids.append(t["id"])
        for s in suggestions.load(p):
            if s["status"] == "erro":
                suggestions.retry(p, s["id"])
        (p.state_dir / "needs.json").unlink(missing_ok=True)
        store.event("resolver_sozinho", tarefas=",".join(ids))
        res = self.start(name, by_pilot=by_pilot)
        return {**res, "reabertas": ids}

    # ---------- controlar o processo de trabalho ----------
    def event(self, name: str, kind: str, **f: Any) -> None:
        p = self.project(name)
        Store(p.state_dir, p.name).event(kind, **f)
