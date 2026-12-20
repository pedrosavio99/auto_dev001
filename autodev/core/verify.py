"""Verificação física: roda os comandos, lê contagens do próprio runner, grava evidência."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from autodev.core import heavy
from autodev.paths import REPO_ROOT


@dataclass
class Suite:
    ok: bool
    exit_code: int
    total: int
    passed: int
    failed: int
    seconds: float
    output: str
    cmd: str
    slow: bool = False      # estourou o prazo com a máquina sobrecarregada: não dá para julgar ninguém por esta rodada

    def line(self) -> str:
        return f"{'OK' if self.ok else 'FALHOU'} — {self.passed}/{self.total} testes, {self.failed} falhas (exit {self.exit_code}, {self.seconds:.1f}s)"


def _n(rx: str, text: str) -> Optional[int]:
    m = re.search(rx, text, re.M)
    return int(m.group(1)) if m else None


NOTHING_RAN = re.compile(r"^(?:NO TESTS RAN|=+ no tests ran)", re.M)     # unittest e pytest


def parse_counts(out: str, code: int):
    """Entende TAP do node, unittest e pytest."""
    total = _n(r"^(?:#|ℹ) tests (\d+)", out); passed = _n(r"^(?:#|ℹ) pass (\d+)", out); failed = _n(r"^(?:#|ℹ) fail (\d+)", out)      # ℹ: Node 23+
    if total is None:  # unittest
        ran = _n(r"^Ran (\d+) tests?", out)
        if ran is not None:
            total = ran
            bad = (_n(r"failures=(\d+)", out) or 0) + (_n(r"errors=(\d+)", out) or 0)
            failed = bad
            passed = ran - bad
    if total is None:  # pytest
        pp = _n(r"(\d+) passed", out); ff = _n(r"(\d+) failed", out) or 0; ee = _n(r"(\d+) errors?", out) or 0
        if pp is not None or ff or ee:
            passed = pp or 0; failed = ff + ee; total = passed + failed
    total = total or 0
    failed = failed if failed is not None else (0 if code == 0 else 1)
    passed = passed if passed is not None else max(total - failed, 0)
    return total, passed, failed


def test_env() -> Dict[str, str]:
    """Ambiente de teste ÚNICO: o do sistema e o do `run_command` do modelo (sem isso os testes de UX acusavam "AUTODEV_ENGINE ausente" só para o modelo)."""
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "CI": "1",     # sem .pyc velho; saída do servidor de teste na hora
            "AUTODEV_ENGINE": str(REPO_ROOT)}


def env_broken(s: Suite) -> bool:
    """A rodada falhou sem nenhum teste falhar de verdade (nenhum contado, ou exit != 0 com 0 falhas): é ambiente, não culpa de quem escreveu o código."""
    return not s.ok and (s.total == 0 or s.failed == 0)


TERM_GRACE = 3.0


def signal_session(sid: int, sig: int) -> int:
    """Manda `sig` ao grupo e a todo processo da mesma sessão (`timeout` e `setpgid` criam grupo próprio e escapavam do killpg).
    Devolve quantos ainda respondem; com `sig` 0 só confere."""
    found = 0
    try:
        os.killpg(sid, sig)
        found = 1
    except (ProcessLookupError, PermissionError):
        pass
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", errors="replace") as f:
                stat = f.read()
            state, _ppid, group, session = stat[stat.rindex(")") + 2:].split()[:4]
            if int(session) == sid and int(group) != sid and state != "Z":
                os.kill(int(name), sig)
                found += 1
        except (OSError, ValueError):
            pass
    return found


def _end_group(p: subprocess.Popen, grace: float) -> None:
    """Mata o que sobrou do comando (servidor que o teste deixou ligado segura a porta e derruba as próximas rodadas).
    `grace` > 0 pede para sair primeiro: quem tem `finally` fecha o que abriu em outra sessão (o produto da medição de UX)."""
    if grace:
        signal_session(p.pid, signal.SIGTERM)
        end = time.time() + grace
        while time.time() < end:
            p.poll()                                       # recolhe o shell: zumbi ainda conta como vivo no grupo
            if not signal_session(p.pid, 0):
                break
            time.sleep(0.05)
    signal_session(p.pid, signal.SIGKILL)
    p.wait()


def run_cmd(cmd: str, cwd: Path, timeout: int = 300) -> Suite:
    """Roda o comando numa vaga de trabalho pesado: com vários projetos, só poucas suítes rodam juntas (a espera não conta nos segundos nem no prazo)."""
    with heavy.slot("suíte de testes"):
        return _run_cmd(cmd, cwd, timeout)


def _run_cmd(cmd: str, cwd: Path, timeout: int) -> Suite:
    t0 = time.time()
    env = heavy.child_env(test_env())
    # a saída vai para ARQUIVO, não para pipe: o Node que sai com process.exit() perde o que passar de 64 KB num pipe (o resumo e as falhas)
    with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
        def read(f) -> str:
            f.seek(0)
            return f.read().decode("utf-8", errors="replace")
        p = subprocess.Popen(cmd, cwd=str(cwd), shell=True, stdin=subprocess.DEVNULL, stdout=fo, stderr=fe, env=env, start_new_session=True)
        grace = TERM_GRACE
        try:
            code, grace = p.wait(timeout=timeout), 0.0
        except subprocess.TimeoutExpired:
            code = 124
        finally:
            _end_group(p, grace)
        out = f"TIMEOUT após {timeout}s\n{read(fo)}" if code == 124 and grace else read(fo) + read(fe)
    total, passed, failed = parse_counts(out, code)
    if code == 5 and not total and NOTHING_RAN.search(out):     # Python 3.12+ sai com 5 sem caso nenhum: igual às versões antigas (0)
        code = 0
    ok = code == 0 and failed == 0
    return Suite(ok, code, total, passed, failed, time.time() - t0, out, cmd)


SLOW = "MÁQUINA SOBRECARREGADA"
BUSY_LOAD = 1.5          # carga por núcleo a partir da qual o prazo deixa de ser justo
STRETCH = 3


def overloaded() -> bool:
    try:
        return os.getloadavg()[0] > (os.cpu_count() or 1) * BUSY_LOAD
    except (OSError, AttributeError):
        return False


_LONG: set = set()          # comandos que já mostraram precisar de mais que o prazo normal mesmo com a máquina folgada


def run_suite(cmd: str, cwd: Path, timeout: int = 300) -> Suite:
    """A suíte completa. Estourar o prazo normal não a torna vermelha: roda de novo com o triplo (suíte comprida ou carga que subiu), e o
    comando que precisou disso já começa com o triplo na vez seguinte. Estourando o triplo: com a máquina sobrecarregada é `slow`; folgada, trava
    de verdade."""
    busy = overloaded()
    long = busy or cmd in _LONG
    res = run_cmd(cmd, cwd, timeout * STRETCH if long else timeout)
    if res.exit_code == 124 and not long:
        res = run_cmd(cmd, cwd, timeout * STRETCH)
        busy = overloaded()
        if res.exit_code != 124:
            _LONG.add(cmd)
    res.slow = busy and res.exit_code == 124
    return res


def join_suites(a: Suite, b: Suite) -> Suite:
    """Duas rodadas de linguagens diferentes como uma só; a saída da que falhou vem primeiro."""
    first, second = (b, a) if a.ok and not b.ok else (a, b)
    return Suite(a.ok and b.ok, a.exit_code or b.exit_code, a.total + b.total, a.passed + b.passed, a.failed + b.failed,
                 a.seconds + b.seconds, f"{first.output}\n{second.output}", f"{a.cmd} && {b.cmd}", a.slow or b.slow)


def slow_reason(s: Suite) -> str:
    return f"{SLOW}: a suíte estourou o prazo por causa da carga, não por erro da tarefa ({s.line()})"


NOT_OK = re.compile(r"^(\s*)not ok \d+ - (.*)$")
PASSED_LINE = re.compile(r"^\s*(ok \d+\b|# Subtest:)|\.\.\. ok$")
KEEP_DIAG = re.compile(r"^# (?!Subtest:).*(Error|Cannot find|Traceback)")


def tap_failures(out: str):
    """[(nome, diagnóstico)] dos testes que FALHARAM numa saída TAP (node). Pai que só falhou porque um filho falhou fica de fora."""
    lines, found, i = out.splitlines(), [], 0
    while i < len(lines):
        m = NOT_OK.match(lines[i])
        i += 1
        if not m or re.search(r"#\s*(TODO|SKIP)\b", m.group(2)):
            continue
        pad, block = m.group(1) + "  ", []
        if i < len(lines) and lines[i] == pad + "---":
            i += 1
            while i < len(lines) and lines[i] != pad + "...":
                block.append(lines[i][len(pad):])
                i += 1
        diag, key, n = [], "", 0
        for ln in block:
            if ln and not ln.startswith(" "):
                key, n = ln.split(":", 1)[0], 0
            n += 1
            if key == "duration_ms" or (key == "stack" and n > 4):
                continue
            diag.append(ln)
        found.append((m.group(2).strip(), "\n".join(diag), any("subtestsFailed" in x for x in block)))
    leaves = [(n, d) for n, d, parent in found if not parent]
    return leaves or [(n, d) for n, d, _ in found]


def _failure_report(out: str, fails, limit: int) -> str:
    """Primeiro TODOS os nomes (nunca se perdem no corte), depois o diagnóstico de cada um dividindo o que sobra."""
    head = f"TESTES QUE FALHARAM ({len(fails)}):\n" + "\n".join(f"- {n[:160]}" for n, _ in fails[:30])
    notes = [ln for ln in out.splitlines() if KEEP_DIAG.match(ln)][:8]
    if notes:
        head += "\n" + "\n".join(notes)
    room = max(0, limit - len(head))
    each = max(350, room // max(1, len(fails)))
    for name, diag in fails:
        part = f"\n\n### {name[:160]}\n{diag}"[:each]
        if len(head) + len(part) > limit:
            break
        head += part
    return head[:limit]


def trim_failure(out: str, limit: int = 3500) -> str:
    """Só o que interessa para o modelo corrigir: os testes que FALHARAM (com esperado/obtido), nunca os que passaram."""
    fails = tap_failures(out)
    if fails:
        return _failure_report(out, fails, limit)
    pat = re.compile(r"(not ok|Error|error:|AssertionError|expected|actual|Cannot find|ReferenceError|TypeError|SyntaxError|FAIL|Traceback|\bat .*:\d+)", re.I)
    keep = [ln for ln in out.splitlines() if pat.search(ln) and not PASSED_LINE.search(ln)]
    text = "\n".join(keep) if keep else out
    if out.startswith("TIMEOUT") and not text.startswith("TIMEOUT"):
        text = out.splitlines()[0] + "\n" + text
    if len(text) > limit:
        text = text[:limit // 2] + "\n...[cortado]...\n" + text[-limit // 2:]
    return text


def runner_digest(out: str, limit: int) -> Optional[str]:
    """Saída grande de um runner TAP que o próprio agente rodou: falhas + contagens, no lugar de cortar o meio (onde as falhas ficam).
    None quando não é saída de teste (quem chama corta do jeito normal)."""
    counts = re.findall(r"(?m)^# (?:tests|pass|fail|cancelled) \d+$", out)
    if len(out) <= limit or not (counts or out.startswith("TAP version")):
        return None
    tail = "\n".join(counts) or out[-600:]
    fails = tap_failures(out)
    body = _failure_report(out, fails, limit - len(tail) - 100) if fails else "(nenhum teste marcado como falho nesta saída)"
    return f"[saída de teste resumida: {len(out)} caracteres]\n{body}\n\n{tail}"


def write_evidence(dirpath: Path, task_id: str, sha: str, suites: dict, note: str = "") -> Path:
    dirpath.mkdir(parents=True, exist_ok=True)
    f = dirpath / f"{task_id}-{sha}.txt"
    parts = [f"TAREFA: {task_id}\nCOMMIT: {sha}\nQUANDO: {time.strftime('%Y-%m-%d %H:%M:%S')}\n{note}\n"]
    for name, s in suites.items():
        parts.append(f"=== {name} ===\n$ {s.cmd}\n{s.line()}\n--- saída (fim) ---\n{s.output[-4000:]}\n")
    f.write_text("\n".join(parts))
    return f


def count_test_cases(path: Path) -> int:
    """Quantos casos de teste o arquivo declara (heurística para JS/Python)."""
    if not path.exists():
        return 0
    txt = path.read_text(errors="ignore")
    return len(re.findall(r"(?m)^\s*(?:test|it)\s*\(|^\s*(?:async\s+)?def\s+test_|^\s*test\.(?:it|only)\s*\(", txt))
