"""Projeto = pasta com `autodev.json`. Também concentra os helpers de git."""
from __future__ import annotations

import fcntl
import json
import os
import re
import shlex
import subprocess
import threading
from pathlib import Path
from typing import Optional

from autodev.core import verify

CONFIG_NAME = "autodev.json"

DEFAULTS = {
    "name": None,
    "brief": "CONTEXT.md",          # resumo curto do projeto (<= ~3000 chars) injetado em todo prompt
    "test_cmd": None,                # suíte completa (roda na pasta do projeto)
    "test_file_cmd": None,           # um arquivo de teste: use {file} (caminho) e/ou {name} (só o nome)
    "smoke_cmd": None,               # opcional: verificação extra (ex.: abrir no navegador headless)
    "src_dirs": ["src", "lib", "public"],
    "test_dirs": ["tests", "test"],
    "models": {
        "plan": "claude-sonnet-5-5-high",
        "test": ["gemini-3.8-flash-high", "gemini-4-neon-high"],
        "build": ["gemini-3.8-flash-high", "gemini-4-neon-high", "claude-sonnet-5-5-high"],
    },
    "attempts_per_model": 2,
    "agent_timeout": 900,
    "test_timeout": 300,
    "context_chars": 40000,
}


def home() -> Path:
    import os
    return Path(os.environ.get("AUTODEV_HOME") or Path.home() / ".autodev")


def register(directory: Path) -> None:
    f = home() / "projects.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    cur = json.loads(f.read_text()) if f.exists() else []
    cur = [x for x in cur if (Path(x) / CONFIG_NAME).exists()]      # poda projetos que sumiram
    d = str(Path(directory).resolve())
    if d not in cur:
        cur.append(d)
    f.write_text(json.dumps(cur, indent=1))


def known_projects(extra_root: Optional[Path] = None) -> dict:
    """nome -> pasta, dos projetos registrados + os de <raiz>/projetos/*/autodev.json."""
    dirs = []
    f = home() / "projects.json"
    if f.exists():
        dirs += [Path(x) for x in json.loads(f.read_text())]
    if extra_root:
        dirs += sorted((Path(extra_root) / "projetos").glob("*/" + CONFIG_NAME))
        dirs = [d.parent if d.name == CONFIG_NAME else d for d in dirs]
    out = {}
    for d in dirs:
        if (d / CONFIG_NAME).exists():
            out.setdefault(d.name, d)
    return out


class ProjectError(Exception):
    pass


def sh(cmd, cwd: Path, timeout: Optional[int] = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), shell=isinstance(cmd, str), capture_output=True,
                          text=True, timeout=timeout)


MUTATING = {"merge", "worktree", "branch", "add", "commit", "checkout", "reset", "stash", "init", "tag"}
_lock_paths: dict = {}
_lock_guard = threading.Lock()


def _repo_lock_path(repo: Path) -> Optional[Path]:
    key = str(repo)
    with _lock_guard:
        if key not in _lock_paths:
            r = subprocess.run(["git", "-C", key, "rev-parse", "--git-common-dir"], capture_output=True, text=True)
            d = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
            _lock_paths[key] = ((d if d.is_absolute() else Path(key) / d) / "autodev.lock") if d else None
        return _lock_paths[key]


class repo_lock:
    """Trava entre PROCESSOS (flock) para comandos git que mudam o repositório: dois projetos do mesmo repo trabalhando juntos
    nunca colidem em `index.lock`/merge — um espera o outro terminar o comando (curto)."""
    def __init__(self, repo: Path):
        self.path, self.fh = _repo_lock_path(repo), None

    def __enter__(self):
        if self.path:
            self.fh = open(self.path, "a")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()


def worker_is_repo_safe(state_dir: Path, pid: Optional[int]) -> bool:
    """O trabalhador vivo `pid` é de uma versão que serializa o git (selo caps.json com o mesmo pid)? Se não, não dá para
    rodar outro projeto no mesmo repositório junto com ele."""
    try:
        c = json.loads((Path(state_dir) / "caps.json").read_text())
        return bool(pid) and c.get("pid") == pid and bool(c.get("repo_lock"))
    except (OSError, ValueError):
        return False


def git(repo: Path, *args: str, check: bool = True) -> str:
    verbs = [a for a in args if not a.startswith("-") and "=" not in a]
    if verbs and verbs[0] in MUTATING:
        with repo_lock(repo):
            r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    else:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise ProjectError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


JS_SUFFIXES = (".js", ".mjs", ".cjs")


def _python_runner(cfg: dict) -> bool:
    return bool(re.search(r"\b(unittest|pytest)\b", cfg.get("test_file_cmd") or ""))


def file_cmd(cfg: dict, file: str) -> str:
    """Comando de UM arquivo de teste. JavaScript em projeto Python vai para o node: o unittest roda zero casos e sai com sucesso."""
    if Path(file).suffix in JS_SUFFIXES and _python_runner(cfg):
        return f"node --test {shlex.quote(file)}"
    return cfg["test_file_cmd"].format(file=file, name=Path(file).name)


def js_suite_files(cfg: dict, d: Path) -> list:
    """Testes JavaScript que o comando de um projeto Python não enxerga."""
    if not _python_runner(cfg):
        return []
    found = set()
    for tdir in cfg.get("test_dirs") or ["tests"]:
        for f in (d / tdir).rglob("*"):
            rel = f.relative_to(d)
            skip = any(x in ("node_modules", "fixtures") or x.startswith(".") for x in rel.parts)
            if not skip and f.suffix in JS_SUFFIXES and (f.name.startswith("test_") or f.stem.endswith(".test")) and f.is_file():
                found.add(rel.as_posix())
    return sorted(found)


def run_tests(cfg: dict, d: Path) -> verify.Suite:
    """A suíte completa do projeto, com os testes de todas as linguagens dele."""
    res = verify.run_suite(cfg["test_cmd"], d, cfg["test_timeout"])
    files = js_suite_files(cfg, d)
    if not files:
        return res
    return verify.join_suites(res, verify.run_suite("node --test " + " ".join(map(shlex.quote, files)), d, cfg["test_timeout"]))


PY_SERVERS = ("src/server.py", "server.py", "src/app.py", "app.py", "src/main.py", "main.py", "src/servidor.py", "servidor.py")


def _port_env(text: str, default: str = "PORT") -> str:
    """Nome da variável de porta que o servidor lê (PORT, PORTA...)."""
    m = re.search(r"""(?:environ(?:\.get)?\s*[\[(]\s*|getenv\s*\(\s*|process\.env\.)["']?(PORT\w*)""", text)
    return m.group(1) if m else default


def detect_product(d: Path) -> Optional[dict]:
    """Algo para abrir no navegador? Devolve como subir (o botão 'Rodar produto' nasce disso, em todo projeto).

    - servidor node + páginas: `type: web` (a regra imutável de feedback, que é node, passa a valer);
    - servidor python + páginas: `type: web-lite` (só rodar/abrir; o feedback em node não cabe aqui);
    - só páginas .html: servidor estático do python (`web-lite`)."""
    for web in ("public", "static", "www"):
        if (d / web).is_dir() and list((d / web).glob("*.html")):
            for srv in ("src/server.js", "server.js", "src/index.js", "index.js", "src/app.js"):
                if (d / srv).exists():
                    return {"type": "web", "serve_cmd": f"node {srv}", "port_env": "PORT", "web_dir": web,
                            "server_file": srv, "feedback_dir": "feedback", "feedback_exclude": []}
            for srv in PY_SERVERS:
                f = d / srv
                if not f.exists():
                    continue
                text = f.read_text(errors="ignore")
                if "http.server" not in text and "serve_forever" not in text and "uvicorn" not in text and "flask" not in text.lower():
                    continue
                arg = ' "$PORT"' if "sys.argv" in text else ""
                mod = Path(srv).with_suffix("").as_posix().replace("/", ".")
                cmd = f"PYTHONPATH=. python3 -m {mod}{arg}" if "/" in srv else f"python3 {srv}{arg}"
                return {"type": "web-lite", "serve_cmd": cmd, "port_env": _port_env(text), "web_dir": web, "server_file": srv,
                        "runtime": "python"}
            return {"type": "web-lite", "serve_cmd": f'python3 -m http.server "$PORT" --bind 127.0.0.1 --directory {web}',
                    "port_env": "PORT", "web_dir": web, "runtime": "static"}
    if list(d.glob("index.html")):
        return {"type": "web-lite", "serve_cmd": 'python3 -m http.server "$PORT" --bind 127.0.0.1 --directory .',
                "port_env": "PORT", "web_dir": ".", "runtime": "static"}
    return None


def detect_commands(d: Path) -> dict:
    """Descobre os comandos de teste de um projeto existente."""
    if (d / "package.json").exists():
        tdir = "tests" if (d / "tests").is_dir() or not (d / "test").is_dir() else "test"
        return {"test_cmd": f"node --test {tdir}/*.test.js",
                "test_file_cmd": "node --test {file}", "kind": "node", "tdir": tdir}
    return {"test_cmd": 'PYTHONPATH=. python3 -m unittest discover -s tests -p "test_*.py"',
            "test_file_cmd": 'PYTHONPATH=. python3 -m unittest discover -s tests -p "{name}"', "kind": "python", "tdir": "tests"}


class Project:
    def __init__(self, directory: Path):
        self.dir = Path(directory).resolve()
        cfg_path = self.dir / CONFIG_NAME
        if not cfg_path.exists():
            raise ProjectError(f"{self.dir} não tem {CONFIG_NAME}. Rode: autodev init {self.dir}")
        user = json.loads(cfg_path.read_text())
        self.cfg = {**DEFAULTS, **user, "models": {**DEFAULTS["models"], **user.get("models", {})}}
        if "product" not in user:                              # sem escolha do dono: descobre sozinho (projeto velho ou novo), sem escrever no disco
            prod = detect_product(self.dir)
            if prod:
                self.cfg["product"] = {**prod, "auto": True}
        elif not user.get("product"):                          # "product": false = o dono desligou
            self.cfg.pop("product", None)
        self.name = self.cfg["name"] or self.dir.name
        top = subprocess.run(["git", "-C", str(self.dir), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True)
        if top.returncode != 0:
            raise ProjectError(f"{self.dir} não está num repositório git. Rode: autodev init {self.dir}")
        self.repo = Path(top.stdout.strip()).resolve()
        self.rel = self.dir.relative_to(self.repo)
        self.state_dir = self.repo / ".autodev" / self.name
        self.evidence_dir = self.state_dir / "evidence"
        self.worktrees = self.repo / ".worktrees"

    # ---- descoberta ----
    @staticmethod
    def find(start: Optional[Path] = None) -> "Project":
        p = Path(start or Path.cwd()).resolve()
        for cand in [p, *p.parents]:
            if (cand / CONFIG_NAME).exists():
                return Project(cand)
        active = None
        for cand in [p, *p.parents]:
            f = cand / ".autodev" / "active_project"
            if f.exists():
                active = Path(f.read_text().strip())
                break
        if active and (active / CONFIG_NAME).exists():
            return Project(active)
        raise ProjectError("Nenhum projeto AutoDev aqui. Use `autodev init <pasta>`, `-C <pasta>` ou `autodev use <pasta>`.")

    @staticmethod
    def init(directory: Path) -> "Project":
        d = Path(directory).resolve()
        d.mkdir(parents=True, exist_ok=True)
        cfg_path = d / CONFIG_NAME
        top = subprocess.run(["git", "-C", str(d), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode != 0:
            subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
            top = subprocess.run(["git", "-C", str(d), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        repo = Path(top.stdout.strip())
        if not cfg_path.exists():
            det = detect_commands(d)
            tdir = det.pop("tdir"); kind = det.pop("kind")
            cfg = {"name": d.name, **det, "test_dirs": [tdir]}
            prod = detect_product(d)
            if prod:
                cfg["product"] = prod
            cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
            (d / tdir).mkdir(exist_ok=True)
            if not any((d / tdir).iterdir()):  # projeto novo: um teste mínimo para a suíte nunca ser vazia
                if kind == "node":
                    (d / tdir / "00_setup.test.js").write_text(
                        'import test from "node:test";\nimport assert from "node:assert/strict";\n'
                        'test("setup: ambiente de testes funciona", () => assert.equal(1 + 1, 2));\n')
                    if not (d / "package.json").exists():
                        (d / "package.json").write_text('{\n  "name": "%s",\n  "type": "module"\n}\n' % d.name)
                else:
                    (d / tdir / "test_00_setup.py").write_text(
                        "import unittest\n\n\nclass Setup(unittest.TestCase):\n"
                        "    def test_ambiente(self):\n        self.assertEqual(1 + 1, 2)\n")
        brief = d / "CONTEXT.md"
        if not brief.exists():
            brief.write_text(
                "# Resumo do projeto (leia antes de qualquer tarefa)\n\n"
                "## O que é\n(1-3 frases: o que o produto faz e para quem)\n\n"
                "## Prioridade nº 1\n(o que importa mais: ex. leveza, precisão, funcionar no celular)\n\n"
                "## Convenções\n(linguagem, estilo, pastas, o que NÃO usar)\n\n"
                "## O que já funciona de verdade / o que ainda é só esqueleto\n(seja honesto)\n")
        gi = repo / ".gitignore"
        existing = gi.read_text() if gi.exists() else ""
        add = [x for x in (".autodev/", ".worktrees/") if x not in existing.split()]
        if add:
            gi.write_text(existing + ("" if existing.endswith("\n") or not existing else "\n") + "\n".join(add) + "\n")
        if subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True).returncode != 0:
            git(repo, "add", "-A")
            git(repo, "-c", "user.name=AutoDev", "-c", "user.email=autodev@local", "commit", "-q", "-m", "chore: baseline AutoDev")
        register(d)
        return Project(d)

    # ---- git ----
    def branch(self) -> str:
        return git(self.repo, "rev-parse", "--abbrev-ref", "HEAD")

    def head(self) -> str:
        return git(self.repo, "rev-parse", "--short", "HEAD")

    def dirty(self) -> bool:
        return bool(git(self.repo, "status", "--porcelain", "--", str(self.rel) if str(self.rel) != "." else ".").strip())

    def snapshot_if_dirty(self) -> Optional[str]:
        if not self.dirty():
            return None
        git(self.repo, "add", "-A", "--", str(self.rel))
        git(self.repo, "-c", "user.name=AutoDev", "-c", "user.email=autodev@local",
            "commit", "-q", "-m", "chore(autodev): snapshot antes do run")
        return self.head()

    def brief(self) -> str:
        f = self.dir / self.cfg["brief"]
        return f.read_text()[:3500] if f.exists() else ""
