"""REGISTRO DE RECURSOS: de 5 em 5 s anota quem gasta CPU (por projeto e por tipo de processo: laço, testes, navegador, git, produto) em ~/.autodev/resources.jsonl; `autodev cpu` resume."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from autodev import paths

INTERVAL = 5.0
MAX_BYTES = 3 * 1024 * 1024
HZ = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
BROWSER = ("firefox", "headless_shell", "chromium", "chrome", "playwright")
TESTS = ("unittest", "pytest", "node --test", "vitest", "jest", "mocha", "npm test", "npm run test")


def log_file() -> Path:
    return paths.resources_log()


# ---------------------------------------------------------------- leitura do /proc
def parse_stat(text: str) -> Optional[Dict[str, Any]]:
    """Uma linha de /proc/<pid>/stat (o nome do comando pode ter espaço e parêntese): pai, CPU própria, CPU dos filhos já recolhidos, memória."""
    try:
        rest = text[text.rindex(")") + 2:].split()
        return {"ppid": int(rest[1]), "ticks": int(rest[11]) + int(rest[12]), "ctk": int(rest[13]) + int(rest[14]), "rss": int(rest[21]) * PAGE / 1048576}
    except (ValueError, IndexError):
        return None


def classify(cmd: str) -> str:
    c = cmd.lower()
    if any(w in c for w in BROWSER):
        return "navegador"
    if any(w in c for w in TESTS):
        return "testes"
    if "autodev.cli" in c:
        return "app" if " app" in c else "laço"
    if c.startswith("git ") or "/git " in c:
        return "git"
    if "server" in c or "serve" in c or ".mjs" in c:
        return "produto"
    return "outro"


def scan(uid: Optional[int] = None) -> Dict[int, Dict[str, Any]]:
    uid = os.getuid() if uid is None else uid
    out: Dict[int, Dict[str, Any]] = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return out
    for n in names:
        if not n.isdigit():
            continue
        try:
            if os.stat(f"/proc/{n}").st_uid != uid:
                continue
            d = parse_stat(Path(f"/proc/{n}/stat").read_text(errors="replace"))
            if not d:
                continue
            raw = Path(f"/proc/{n}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            d.update(pid=int(n), cmd=(raw or Path(f"/proc/{n}/comm").read_text().strip())[:200])
            out[int(n)] = d
        except OSError:
            continue
    return out


def descendants(procs: Dict[int, Dict[str, Any]], root: int) -> set:
    """Todos os filhos, netos etc. de `root` (mesmo os que abriram outra sessão, como a suíte de testes)."""
    kids: Dict[int, List[int]] = {}
    for pid, p in procs.items():
        kids.setdefault(p["ppid"], []).append(pid)
    out, todo = set(), [root]
    while todo:
        for k in kids.get(todo.pop(), []):
            if k not in out and k != root:
                out.add(k)
                todo.append(k)
    return out


def attribute(procs: Dict[int, Dict[str, Any]], roots: Dict[int, str]) -> Dict[int, str]:
    """pid -> projeto, para cada raiz e todo descendente dela (segue o pai; ciclo ou pai que sumiu não trava)."""
    out: Dict[int, str] = {}
    for pid in procs:
        cur, seen = pid, set()
        while cur in procs and cur not in seen:
            if cur in roots:
                out[pid] = roots[cur]
                break
            seen.add(cur)
            cur = procs[cur]["ppid"]
    return out


def compute(antes: Dict[int, Dict[str, Any]], agora: Dict[int, Dict[str, Any]], roots: Dict[int, str], dt: float, hz: int = HZ) -> Dict[str, Any]:
    """CPU de cada projeto entre duas olhadas, em % de um núcleo (200 = dois núcleos cheios), por tipo; mais o que morreu entre as olhadas (`encerrados`)."""
    den = max(dt, 0.001) * hz
    owner = attribute(agora, roots)
    old_owner = attribute(antes, roots)
    projs: Dict[str, Dict[str, Any]] = {}
    for pid, name in owner.items():
        p = agora[pid]
        delta = p["ticks"] - antes[pid]["ticks"] if pid in antes else p["ticks"]          # nasceu neste intervalo: tudo o que gastou foi agora
        if delta <= 0:
            continue
        g = projs.setdefault(name, {"cpu": 0.0, "por_tipo": {}, "encerrados": 0.0, "maior": {"cmd": "", "cpu": 0.0}, "rss_mb": 0.0})
        pct = delta / den * 100
        tipo = classify(p["cmd"])
        g["por_tipo"][tipo] = round(g["por_tipo"].get(tipo, 0.0) + pct, 1)
        g["cpu"] += pct
        if pct > g["maior"]["cpu"]:
            g["maior"] = {"cmd": p["cmd"][:120], "cpu": round(pct, 1)}
    for pid, name in owner.items():
        projs.setdefault(name, {"cpu": 0.0, "por_tipo": {}, "encerrados": 0.0, "maior": {"cmd": "", "cpu": 0.0}, "rss_mb": 0.0})["rss_mb"] += agora[pid]["rss"]
    vanished = {pid for pid in old_owner if pid not in agora}
    for pid, name in roots.items():
        if pid in agora and pid in antes:
            extra = agora[pid]["ctk"] - antes[pid]["ctk"]
            seen_before = sum(antes[v]["ticks"] + antes[v]["ctk"] for v in vanished if old_owner.get(v) == name and antes[v]["ppid"] not in vanished and v != pid)
            if extra - seen_before > 0:
                g = projs.setdefault(name, {"cpu": 0.0, "por_tipo": {}, "encerrados": 0.0, "maior": {"cmd": "", "cpu": 0.0}, "rss_mb": 0.0})
                g["encerrados"] = round((extra - seen_before) / den * 100, 1)
    for g in projs.values():
        g["cpu"], g["rss_mb"] = round(g["cpu"], 1), round(g["rss_mb"])
    return {"projetos": projs, "autodev_cpu": round(sum(g["cpu"] + g["encerrados"] for g in projs.values()), 1)}


def _cpu_total() -> Optional[float]:
    try:
        v = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
        return float(sum(v) - v[3] - v[4])                 # tudo que não é ocioso (idle, iowait)
    except (OSError, ValueError, IndexError):
        return None


def _mem() -> tuple:
    try:
        kv = {l.split(":")[0]: int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.split()[1:2] and l.split()[1].isdigit()}
        return (kv["MemTotal"] - kv["MemAvailable"]) // 1024, kv["MemTotal"] // 1024
    except (OSError, KeyError):
        return 0, 0


class Sampler:
    """Uma olhada a cada `interval` s. `roots()` devolve {pid do laço: nome do projeto}. Cada olhada custa ~10 ms e vira uma linha do arquivo."""

    def __init__(self, roots: Callable[[], Dict[int, str]], path: Optional[Path] = None, interval: float = INTERVAL, max_bytes: int = MAX_BYTES):
        self.roots, self.path, self.interval, self.max_bytes = roots, path, interval, max_bytes
        self._prev: Optional[Dict[int, Dict[str, Any]]] = None
        self._t = 0.0
        self._cpu0 = _cpu_total()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def sample(self) -> Dict[str, Any]:
        now, procs = time.time(), scan()
        roots = dict(self.roots())
        roots.setdefault(os.getpid(), "app")
        dt = now - self._t if self._t else self.interval
        r = compute(self._prev, procs, roots, dt) if self._prev is not None else {"projetos": {}, "autodev_cpu": 0.0}
        cpu = _cpu_total()
        total = round((cpu - self._cpu0) / (dt * HZ) * 100, 1) if (cpu is not None and self._cpu0 is not None and self._prev is not None) else 0.0
        used, mem_total = _mem()
        from autodev.core import heavy
        row = {"tipo": "amostra", "t": round(now, 1), "carga": round(os.getloadavg()[0], 2), "cores": os.cpu_count() or 1, "cpu_total": total,
               "autodev_cpu": r["autodev_cpu"], "mem_usada_mb": used, "mem_total_mb": mem_total, "vagas": heavy.status(), **{"projetos": r["projetos"]}}
        self._prev, self._t, self._cpu0 = procs, now, cpu
        append(self.path or log_file(), row, self.max_bytes)
        return row

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.wait(self.interval):
                try:
                    self.sample()
                except Exception:                       # medir nunca derruba o app
                    pass
        self._thread = threading.Thread(target=loop, daemon=True, name="autodev-resources")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def append(path: Path, row: Dict[str, Any], max_bytes: int = MAX_BYTES) -> None:
    """Uma linha JSON. Arquivo grande demais vira `.1` (o antigo some): o registro nunca enche o disco."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > max_bytes:
            path.replace(path.with_suffix(path.suffix + ".1"))
        with path.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


_RUNFILES: Dict[str, Any] = {"t": 0.0, "files": []}


def discover_roots() -> Dict[int, str]:
    """Quem está rodando agora, lido do disco (sem o app): o pid de cada projeto em `app_run.json`. A lista de arquivos é refeita de minuto em minuto."""
    from autodev.core.project import Project, ProjectError, known_projects
    if time.time() - _RUNFILES["t"] > 60:
        files = []
        for name, d in known_projects(paths.REPO_ROOT).items():
            try:
                files.append((name, Project(d).state_dir / "app_run.json"))
            except ProjectError:
                continue
        _RUNFILES.update(t=time.time(), files=files)
    out: Dict[int, str] = {}
    for name, f in _RUNFILES["files"]:
        try:
            pid = int(json.loads(f.read_text()).get("pid") or 0)
        except (OSError, ValueError):
            continue
        if pid and Path(f"/proc/{pid}").exists():
            out[pid] = name
    return out


# ---------------------------------------------------------------- resumo (o que o dono e o Claude leem)
def _rows(path: Path, minutes: float) -> List[Dict[str, Any]]:
    since, rows = time.time() - minutes * 60, []
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return rows
    for l in lines:
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("t", 0) >= since:
            rows.append(r)
    return rows


def summary(path: Path, minutes: float = 10) -> Dict[str, Any]:
    rows = _rows(path, minutes)
    am = [r for r in rows if r.get("tipo") == "amostra"]
    n = len(am)
    out: Dict[str, Any] = {"minutos": minutes, "amostras": n, "projetos": {}, "esperas": {}}
    for r in rows:
        if r.get("tipo") == "espera_vaga":
            e = out["esperas"].setdefault(r.get("vaga", "?"), {"vezes": 0, "segundos": 0.0})
            e["vezes"] += 1
            e["segundos"] = round(e["segundos"] + float(r.get("esperou_s", 0)), 1)
    if not n:
        return out
    out.update(carga_media=round(sum(r["carga"] for r in am) / n, 1), carga_maxima=max(r["carga"] for r in am), cores=am[-1].get("cores", 0),
               cpu_total_medio=round(sum(r.get("cpu_total", 0) for r in am) / n, 1), autodev_cpu_medio=round(sum(r.get("autodev_cpu", 0) for r in am) / n, 1),
               mem_usada_mb=am[-1].get("mem_usada_mb", 0), mem_total_mb=am[-1].get("mem_total_mb", 0))
    names = {k for r in am for k in r.get("projetos", {})}
    for k in sorted(names):
        gs = [r.get("projetos", {}).get(k) or {} for r in am]
        tipos = {t for g in gs for t in g.get("por_tipo", {})}
        top = max((g.get("maior", {}) for g in gs), key=lambda m: m.get("cpu", 0), default={})
        out["projetos"][k] = {"cpu_medio": round(sum(g.get("cpu", 0) for g in gs) / n, 1), "cpu_maximo": max(g.get("cpu", 0) for g in gs),
                              "encerrados_medio": round(sum(g.get("encerrados", 0) for g in gs) / n, 1),
                              "por_tipo": {t: round(sum(g.get("por_tipo", {}).get(t, 0) for g in gs) / n, 1) for t in sorted(tipos)},
                              "maior_processo": top.get("cmd", ""), "rss_mb": max(g.get("rss_mb", 0) for g in gs)}
    return out


def render_summary(s: Dict[str, Any]) -> str:
    if not s.get("amostras"):
        return f"sem amostras nos últimos {s.get('minutos', 0):g} min (o app precisa estar aberto, ou rode `autodev cpu --watch 60`)"
    L = [f"Últimos {s['minutos']:g} min, {s['amostras']} amostras. Máquina: carga média {s['carga_media']} (máx {s['carga_maxima']}) em {s['cores']} núcleos | "
         f"CPU usada {s['cpu_total_medio']}% de {s['cores'] * 100}% | memória {s['mem_usada_mb']} de {s['mem_total_mb']} MB",
         f"AutoDev inteiro: {s['autodev_cpu_medio']}% de um núcleo em média (100% = 1 núcleo cheio). O resto da máquina (navegador do dono, docker, etc.): ~{max(0, round(s['cpu_total_medio'] - s['autodev_cpu_medio'], 1))}%.", ""]
    for k, g in sorted(s["projetos"].items(), key=lambda kv: -(kv[1]["cpu_medio"] + kv[1]["encerrados_medio"])):
        tipos = ", ".join(f"{t} {v}%" for t, v in sorted(g["por_tipo"].items(), key=lambda kv: -kv[1]))
        L.append(f"{k:<14} {g['cpu_medio']:>6}% (pico {g['cpu_maximo']}%) | {tipos or 'parado'} | curtos já encerrados {g['encerrados_medio']}% | memória {g['rss_mb']} MB")
        if g["maior_processo"]:
            L.append(f"{'':<14} maior: {g['maior_processo'][:100]}")
    if s["esperas"]:
        L.append("")
        L.append("Fila de vagas pesadas: " + "; ".join(f"{k}: {v['vezes']}x, esperou {v['segundos']} s no total" for k, v in s["esperas"].items()))
    return "\n".join(L)
