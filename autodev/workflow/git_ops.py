"""GIT E WORKTREES do laço: cada tarefa roda num worktree descartável; aqui se cria, limpa, commita e protege testes. Sem decisão de produto: só mecânica de repositório."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from autodev.core.project import git, ProjectError
from autodev.engines import agent
from autodev.workflow import feedback
from autodev.workflow.runner_shared import GIT_ID, PLACEHOLDER


class GitOps:
    def _changes(self, cwd: Path) -> str:
        """O que o agente deixou no worktree neste turno (stat + patch curto)."""
        try:
            stat = git(cwd, "status", "--porcelain", check=False)
            patch = git(cwd, "diff", "HEAD", "--stat", check=False)
            return f"{stat}\n{patch}".strip()
        except Exception:
            return ""

    def _lock(self):
        lock = self.p.state_dir / "run.lock"
        if lock.exists():
            try:
                os.kill(int(lock.read_text()), 0)
                raise ProjectError(f"Já existe um run ativo (pid {lock.read_text()}). Veja `autodev status`.")
            except (ProcessLookupError, ValueError):
                pass
        lock.write_text(str(os.getpid()))
        return lock

    def _worktree(self, tid: str) -> Tuple[Path, str]:
        branch = f"autodev/{self.p.name}/{tid}"
        wt = self.p.worktrees / f"{self.p.name}-{tid}"
        self._cleanup(tid)
        git(self.p.repo, "worktree", "add", "-q", "-b", branch, str(wt), self.p.branch())
        return wt, branch

    def _cleanup(self, tid: str) -> None:
        branch = f"autodev/{self.p.name}/{tid}"
        wt = self.p.worktrees / f"{self.p.name}-{tid}"
        if wt.exists():
            git(self.p.repo, "worktree", "remove", "--force", str(wt), check=False)
            shutil.rmtree(wt, ignore_errors=True)
        git(self.p.repo, "worktree", "prune", check=False)
        git(self.p.repo, "branch", "-D", branch, check=False)

    def _untracked(self, cwd: Path) -> set:
        return {x for x in git(cwd, "ls-files", "--others", "--exclude-standard", "-z", check=False).split("\0") if x}

    def _drop_temp_dirs(self, wt: Path) -> None:
        """Pasta temporária de teste (`algo-b80En5`, do mkdtemp) que sobrou dentro de test_dirs nunca é entregável: sai antes do commit."""
        base = wt / self.p.rel
        for f in self._untracked(base):
            parts = Path(f).parts
            if not any(f.startswith(d.rstrip("/") + "/") for d in self.p.cfg["test_dirs"]):
                continue
            for part in parts[:-1]:
                m = re.search(r"-([A-Za-z0-9]{6})$", part)
                if m and (re.search(r"[A-Z]", m.group(1)) or sum(c.isdigit() for c in m.group(1)) >= 3):
                    (base / f).unlink(missing_ok=True)
                    break

    def _commit(self, wt: Path, msg: str) -> str:
        self._drop_temp_dirs(wt)
        git(wt, "add", "-A", "--", ".", ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.pyc")   # bytecode é sobra, nunca entrega
        if git(wt, "diff", "--cached", "--name-only").strip():      # só o que foi de fato preparado (sobra de bytecode não conta)
            git(wt, *GIT_ID, "commit", "-q", "-m", msg)
        return git(wt, "rev-parse", "--short", "HEAD")

    def _commit_only(self, wt: Path, names: List[str], msg: str) -> str:
        """Commit só destes arquivos: o resto do worktree (o código ainda em conferência) fica como está."""
        git(wt, "add", "--", *names)
        git(wt, *GIT_ID, "commit", "-q", "-m", msg)
        return git(wt, "rev-parse", "--short", "HEAD")

    def _restore_except(self, keep: str) -> None:
        """O analista não pode editar nada além do resumo: o que ele mexer fora disso é desfeito."""
        for ln in git(self.p.repo, "status", "--porcelain", check=False).splitlines():
            path = ln[3:].strip().strip('"')
            if path.endswith(keep) or path.startswith(".autodev"):
                continue
            tracked = git(self.p.repo, "ls-files", "--error-unmatch", path, check=False).strip()
            if tracked:
                git(self.p.repo, "checkout", "--", path, check=False)
            else:
                shutil.rmtree(self.p.repo / path, ignore_errors=True) if (self.p.repo / path).is_dir() else (self.p.repo / path).unlink(missing_ok=True)

    def _tree_key(self, wt: Path, ref: str) -> Optional[str]:
        """Impressão digital do que está no worktree (mudanças + arquivos novos), ou None se não der para calcular."""
        try:
            h = hashlib.sha256(f"{wt}\0{ref}\0{git(wt, 'rev-parse', 'HEAD')}\0{git(wt, 'diff', 'HEAD', '--binary')}".encode())
            for f in sorted(self._untracked(wt)):
                h.update(f"\0{f}\0".encode() + ((wt / f).read_bytes() if (wt / f).is_file() else b""))
            return h.hexdigest()
        except (OSError, UnicodeError, ProjectError, subprocess.SubprocessError):
            return None

    def _protect_tests(self, wt: Path, pdir: Path, ref: str, extra: Optional[List[str]] = None) -> List[str]:
        undone: List[str] = []
        for e in extra or []:   # arquivos imutáveis da tarefa (ex.: widget/handler de feedback)
            rel = str(self.p.rel / e) if str(self.p.rel) != "." else e
            if git(wt, "diff", "--name-only", ref, "--", rel, check=False).strip():
                undone.append(rel)
            git(wt, "checkout", ref, "--", rel, check=False)
        for d in self.p.cfg["test_dirs"]:
            rel = str((self.p.rel / d)) if str(self.p.rel) != "." else d
            changed = git(wt, "diff", "--name-status", ref, "--", rel).splitlines()
            for ln in changed:
                st, _, path = ln.partition("\t")
                if st.startswith("A"):
                    continue  # teste novo criado pelo builder: permitido (só soma)
                if "__pycache__/" in path or path.endswith(".pyc"):
                    continue  # bytecode reescrito por rodar a suíte (repo que o versiona): não é o modelo mexendo em teste, e nunca entra no commit
                git(wt, "checkout", ref, "--", path, check=False)
                undone.append(path)
        return undone

    def _placeholders(self, wt: Path, ref: str) -> str:
        diff = git(wt, "diff", ref, "--", ".", f":(exclude){self.p.rel}/tests", f":(exclude){self.p.rel}/test", check=False)
        hits = [ln[1:].strip()[:80] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++") and PLACEHOLDER.search(ln)]
        return "; ".join(hits[:3])

    @staticmethod
    def _cut_but_changed(wt: Path, r: agent.AgentResult) -> bool:
        """Chamada interrompida (tempo, passos, laço, orçamento) que deixou mudanças: o código decide pelos testes, não joga fora."""
        return not (r.infra or r.quota or agent._STOP.is_set()) and bool(git(wt, "status", "--porcelain").strip())
