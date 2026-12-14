"""PROVA A/B DO HARNESS: refaz tarefas já concluídas, num clone sem remoto, com DUAS versões do AutoDev e o MESMO modelo.

  python3 -m autodev.workflow.bench PROJETO --antes PASTA --depois PASTA --saida PASTA [-n 20] [--modelo sense:sensenova-6.8-flash]
  python3 -m autodev.workflow.bench PROJETO --saida PASTA --relatorio

PASTA de versão é a que contém `autodev/`. Cada tarefa vale UMA tentativa de implementação por versão, partindo do commit anterior ao teste
original (o teste é o mesmo para as duas). Cota esgotada não conta. Nada entra na memória de acertos nem no livro do roteamento."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from math import comb
from pathlib import Path
from typing import Any, Dict, List, Optional

ARMS = ("antes", "depois")
QUOTA_WAIT = 1800


SLOW_MARK = "MÁQUINA SOBRECARREGADA"     # = verify.SLOW; escrito aqui porque o filho importa o AutoDev da versão comparada

def sh(cwd: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True).stdout


def candidates(project_dir: Path, tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Tarefas de código concluídas que têm o commit `test(ID)`, das mais novas para as mais velhas."""
    repo = Path(sh(project_dir, "rev-parse", "--show-toplevel").strip())
    rel = project_dir.resolve().relative_to(repo.resolve())
    shas: Dict[str, str] = {}
    for line in sh(repo, "log", "--format=%H %s").splitlines():
        sha, _, subject = line.partition(" ")
        if subject.startswith("test(") and ")" in subject:
            shas.setdefault(subject[5:subject.index(")")], sha)
    out = []
    for t in tasks:
        sha = shas.get(t.get("id"))
        if t.get("status") != "done" or t.get("kind", "build") != "build" or not sha or not t.get("test_file"):
            continue
        path = (rel / t["test_file"]).as_posix()
        try:
            test = sh(repo, "show", f"{sha}:{path}")
        except subprocess.CalledProcessError:
            continue
        try:
            sh(repo, "cat-file", "-e", f"{sha}^:{path}")
            continue                                       # o teste já existia antes: não dá para reproduzir
        except subprocess.CalledProcessError:
            pass
        out.append({"task": t, "base": f"{sha}^", "sha": sha, "test": test, "repo": str(repo), "rel": rel.as_posix()})
    return sorted(out, key=lambda c: int("".join(x for x in c["task"]["id"] if x.isdigit()) or 0), reverse=True)


def estado(ok: bool, quota: bool, why: str) -> str:
    """'infra' (repete depois), 'base' (a tarefa não serve para comparar) ou 'valido'. Cota e máquina sobrecarregada não são culpa da versão."""
    if not ok and (quota or SLOW_MARK in why):
        return "infra"
    return "base" if why.startswith("A suíte base") else "valido"


def child(spec_file: str) -> None:
    """Roda em processo próprio, importando o AutoDev da VERSÃO pedida."""
    spec = json.loads(Path(spec_file).read_text())
    sys.path[0] = spec["arm"]
    from autodev.engines import agent
    from autodev.engines.groq import groqbrain
    from autodev.engines import modelmem
    from autodev.engines.sense import sense_agent
    from autodev.core.project import Project
    from autodev.workflow.runner import Runner
    from autodev.core.store import PENDING

    modelmem.record = groqbrain.record = lambda *a, **k: None
    seen: Dict[str, Any] = {"quota": False, "tokens": 0}

    def only_model(prompt, cwd, model, timeout=900, on_event=None):          # nunca troca de motor: só o modelo da prova
        r = sense_agent.call_sense(prompt, cwd, spec["model"], timeout, on_event)
        if r.infra == "rede" and r.seconds >= timeout - 5:                   # versão antiga chamava o prazo esgotado de "rede": vale como falha dela
            r.infra, r.quota, r.error = "", False, f"timeout de {timeout}s"
        seen["quota"] = seen["quota"] or bool(r.infra or r.quota)
        seen["tokens"] += r.tokens
        return r

    agent.run = only_model
    p = Project(Path(spec["dir"]))
    p.cfg["attempts_per_model"] = 1
    r = Runner(p, log=lambda m: print(m, flush=True), max_turns=3)
    r._models = lambda key, task=None: [spec["model"]]
    t = dict(spec["task"])
    for k in ("models", "model", "error", "attempts", "replans", "evidence", "commit", "infra_retries", "revives"):
        t.pop(k, None)
    t.update(status=PENDING, depends_on=[], attempts=0, replans=0,
             fixtures={**(t.get("fixtures") or {}), t["test_file"]: spec["test"]})
    r.store.add(t)
    wt, _ = r._worktree(t["id"])
    t0 = time.time()
    ok, info = r._build(r.store.get(t["id"]), wt)
    why = "" if ok else str(info)
    state = estado(bool(ok), seen["quota"], why)
    Path(spec["result"]).write_text(json.dumps({"ok": bool(ok), "estado": state, "motivo": why[:600], "seg": round(time.time() - t0),
                                               "tokens": seen["tokens"]}, ensure_ascii=False))


def one(c: Dict[str, Any], arm: str, arm_dir: Path, out: Path, model: str) -> Dict[str, Any]:
    tid = c["task"]["id"]
    work = out / "clones" / f"{tid}-{arm}"
    shutil.rmtree(work, ignore_errors=True)
    work.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", c["repo"], str(work)], check=True)
    sh(work, "checkout", "-q", "-B", "bench", c["base"])
    sh(work, "remote", "remove", "origin")                  # o que o modelo fizer fica no clone
    result = out / "clones" / f"{tid}-{arm}.json"
    result.unlink(missing_ok=True)
    spec = out / "clones" / f"{tid}-{arm}.spec.json"
    spec.write_text(json.dumps({"arm": str(arm_dir), "dir": str(work / c["rel"]), "task": c["task"], "test": c["test"],
                                "model": model, "result": str(result)}, ensure_ascii=False))
    log = out / "logs" / f"{tid}-{arm}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w") as f:
        try:
            subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--filho", str(spec)], stdout=f, stderr=subprocess.STDOUT,
                           timeout=3 * 3600, cwd=str(out))
        except subprocess.TimeoutExpired:
            pass
    for f in (work / ".autodev").glob("*/*.jsonl"):          # o histórico (portão, testes recusados) fica para diagnóstico
        if f.name in ("events.jsonl", "live.jsonl"):
            shutil.copy(f, out / "logs" / f"{tid}-{arm}.{f.name}")
    res = json.loads(result.read_text()) if result.exists() else {"ok": False, "estado": "erro", "motivo": log.read_text()[-600:]}
    shutil.rmtree(work, ignore_errors=True)
    return {"task": tid, "versao": arm, **res}


def rows(out: Path) -> List[Dict[str, Any]]:
    f = out / "resultados.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []


def report(data: List[Dict[str, Any]]) -> str:
    """Taxa por versão e comparação PAREADA (só tarefas com resultado válido nas duas), com o teste exato dos sinais."""
    got: Dict[str, Dict[str, bool]] = {}
    for r in data:
        if r["estado"] == "valido":
            got.setdefault(r["task"], {})[r["versao"]] = r["ok"]
    pairs = [v for v in got.values() if all(a in v for a in ARMS)]
    n = len(pairs)
    if not n:
        return "ainda não há tarefa com resultado válido nas duas versões"
    a, d = (sum(v[x] for v in pairs) for x in ARMS)
    win = sum(v["depois"] and not v["antes"] for v in pairs)
    loss = sum(v["antes"] and not v["depois"] for v in pairs)
    m = win + loss
    p = min(1.0, 2 * sum(comb(m, k) for k in range(min(win, loss) + 1)) / 2 ** m) if m else 1.0
    return (f"{n} tarefas com as duas versões\nantes:  {a}/{n} ({100 * a // n}%)\ndepois: {d}/{n} ({100 * d // n}%)\n"
            f"só o depois passou: {win} · só o antes passou: {loss} · chance de ser sorte (p): {p:.3f}")


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(prog="autodev.workflow.bench")
    ap.add_argument("projeto")
    ap.add_argument("--antes")
    ap.add_argument("--depois")
    ap.add_argument("--saida", required=True)
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("--modelo", default="sense:sensenova-6.8-flash")
    ap.add_argument("--relatorio", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.saida).expanduser().resolve()
    if a.relatorio:
        print(report(rows(out)))
        return
    if not (a.antes and a.depois):
        ap.error("--antes e --depois são obrigatórios")
    pdir = Path(a.projeto).resolve()
    repo = Path(sh(pdir, "rev-parse", "--show-toplevel").strip())
    state = json.loads((repo / ".autodev" / pdir.name / "tasks.json").read_text())
    cands = candidates(pdir, state["tasks"] if isinstance(state, dict) else state)
    dirs = {"antes": Path(a.antes).resolve(), "depois": Path(a.depois).resolve()}
    out.mkdir(parents=True, exist_ok=True)
    used = 0
    for c in cands:
        if used >= a.n:
            break
        tid, skip = c["task"]["id"], False
        for arm in ARMS:
            if any(r["task"] == tid and r["versao"] == arm and r["estado"] in ("valido", "base") for r in rows(out)):
                continue
            for _ in range(8):
                r = one(c, arm, dirs[arm], out, a.modelo)
                with open(out / "resultados.jsonl", "a") as f:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                print(f"{tid} {arm}: {r['estado']} {'PASSOU' if r['ok'] else 'falhou'} {r.get('seg', 0)}s", flush=True)
                if r["estado"] != "infra":
                    break
                time.sleep(QUOTA_WAIT)
            if r["estado"] == "base" and "0/0 testes" in r.get("motivo", ""):
                raise SystemExit("a suíte base não contou nenhum teste: é o ambiente (Node/PATH), não a tarefa. Veja " + str(out / "logs"))
            if r["estado"] != "valido":                      # base vermelha naquele commit (ou erro): a tarefa não serve para comparar
                skip = True
                break
        used += 0 if skip else 1
        (out / "relatorio.txt").write_text(report(rows(out)) + "\n")
    print(report(rows(out)))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--filho":
        child(sys.argv[2])
    else:
        main()
