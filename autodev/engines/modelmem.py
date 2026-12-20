"""MEMÓRIA DE ACERTOS: o AutoDev lembra QUAL modelo acertou QUAL tarefa e escolhe por dinheiro, não por palpite.

Três níveis, todos alimentados pelo veredito do código (o teste/código passou?), nunca pela opinião do modelo:
  1. por TAREFA: o modelo que já passou esta tarefa volta na frente (reinício, tarefa reenfileirada); o que falhou 2x sem nunca passar vai para o
     fim da escada (não adianta pagar a terceira tentativa com quem já provou que não resolve).
  2. por CLASSE de tarefa (fase + tipo de arquivo, ex.: `builder:.js`): taxa de acerto do modelo nessa classe, puxada para a taxa da fase
     enquanto há pouca amostra (média bayesiana).
  3. por FASE (tester, builder...): taxa de acerto, tokens e dólares por tentativa dos últimos 30 vereditos.
Com amostra suficiente (MIN_SAMPLES na fase) a escada é reordenada pelo CUSTO ESPERADO ATÉ ACERTAR = dólares por tentativa / chance de acerto:
se o modelo barato acerta pouco, o caro sai na frente porque no fim custa menos. Sem amostra, vale a ordem configurada (explora).
Tudo em `~/.autodev/modelmem.json`; cada decisão que mudou a ordem é registrada com o motivo (a tela mostra)."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from autodev.core.project import home
from autodev.engines.groq import groqkeys

WINDOW = 30                      # últimos vereditos por modelo e fase
MIN_SAMPLES = 6                  # amostra mínima na fase para reordenar por custo esperado
K = 4                            # força do prior (equivale a K tentativas imaginárias)
TASK_FAILS = 2                   # falhas sem nenhum acerto na tarefa: o modelo vai para o fim da escada
PRIOR = {"flash": (0.55, 0.04), "pro": (0.75, 0.15)}       # (chance de acerto, US$ por tentativa) antes de haver medida
RETIRE_MIN = 20                  # vereditos na fase (janela de 30) para poder aposentar um degrau...
RETIRE_RATE = 0.15               # ...que acerta menos que isto (medido em 7 dias: nemotron e gpt-oss ficaram em 0 a 12%)
TASKS_KEPT = 400
DECISIONS_KEPT = 25


def file() -> Path:
    return home() / "modelmem.json"


def _tier(model: str) -> str:
    m = (model or "").lower()
    return "pro" if any(x in m for x in ("pro", "claude", "neon", "gemini-4")) else "flash"


def _prior(model: str) -> Tuple[float, float]:
    return PRIOR[_tier(model)]


def task_class(phase: str, task: Optional[Dict[str, Any]]) -> str:
    """Fase + extensão do primeiro arquivo de implementação (js/html/py/css/glb...): tarefas parecidas aprendem juntas."""
    files = (task or {}).get("files") or []
    ext = os.path.splitext(str(files[0]))[1].lower() if files else ""
    return f"{phase}:{ext or '-'}"


def _load() -> Dict[str, Any]:
    import json
    try:
        d = json.loads(file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def load() -> Dict[str, Any]:
    return _load()


def record(model: str, phase: str, task: Optional[str], cls: Optional[str], ok: bool, tokens: int = 0, usd: float = 0.0, secs: float = 0.0,
           now: Optional[float] = None) -> None:
    """Um veredito: `model` (o que de fato respondeu) passou (ok) ou não na `phase` da `task`. Falha de infraestrutura nunca chega aqui."""
    if not model:
        return
    now = now or time.time()

    def f(d: Dict[str, Any]) -> None:
        e = d.setdefault("m", {}).setdefault(model, {}).setdefault(phase, {"last": [], "usd": [], "tok": [], "sec": []})
        for k, v in (("last", 1 if ok else 0), ("usd", round(float(usd or 0), 6)), ("tok", int(tokens or 0)), ("sec", round(float(secs or 0), 1))):
            e[k] = (e.get(k, []) + [v])[-WINDOW:]
        e["t"] = now
        if cls:
            c = d.setdefault("c", {}).setdefault(model, {}).setdefault(cls, {"n": 0, "ok": 0})
            c["n"] += 1; c["ok"] += 1 if ok else 0
            if c["n"] > 60:                                   # esquece o passado distante: halves
                c["n"], c["ok"] = c["n"] // 2, c["ok"] // 2
        if task:
            t = d.setdefault("t", {}).setdefault(task, {})
            tm = t.setdefault(model, {"n": 0, "ok": 0})
            tm["n"] += 1; tm["ok"] += 1 if ok else 0
            t["_t"] = now
            if len(d["t"]) > TASKS_KEPT:
                for old in sorted(d["t"], key=lambda x: d["t"][x].get("_t", 0))[:len(d["t"]) - TASKS_KEPT]:
                    d["t"].pop(old, None)
    groqkeys._state_update(f, file())


def forget(prefix: str, phase: str) -> int:
    """Apaga o histórico de uma FASE dos modelos que começam com `prefix` (medida feita com o AutoDev defeituoso). Devolve quantos modelos."""
    n = [0]

    def f(d: Dict[str, Any]) -> None:
        for model, phases in (d.get("m") or {}).items():
            if model.startswith(prefix) and phases.pop(phase, None) is not None:
                n[0] += 1
        for model, classes in (d.get("c") or {}).items():
            if model.startswith(prefix):
                for c in [c for c in classes if c.split(":", 1)[0] == phase]:
                    del classes[c]
        for t in (d.get("t") or {}).values():                 # memória por tarefa não separa fase: sai o que nunca passou
            for model in [m for m, v in t.items() if m.startswith(prefix) and not v.get("ok")]:
                del t[model]
    groqkeys._state_update(f, file())
    return n[0]


def _phase(d: Dict[str, Any], model: str, phase: str) -> Dict[str, Any]:
    return (d.get("m", {}).get(model, {}) or {}).get(phase) or {}


def chance(model: str, phase: str, cls: Optional[str] = None, d: Optional[Dict[str, Any]] = None) -> Tuple[float, int]:
    """(chance de acerto, amostra) deste modelo nesta fase/classe: média bayesiana puxada para o prior do degrau (fase) e depois da fase (classe)."""
    d = d if d is not None else _load()
    p0, _ = _prior(model)
    last = _phase(d, model, phase).get("last", [])
    p = (sum(last) + K * p0) / (len(last) + K)
    n = len(last)
    if cls:
        c = (d.get("c", {}).get(model, {}) or {}).get(cls)
        if c and c.get("n"):
            p = (c["ok"] + K * p) / (c["n"] + K)
    return p, n


def usd_per_attempt(model: str, phase: str, d: Optional[Dict[str, Any]] = None) -> float:
    d = d if d is not None else _load()
    xs = [x for x in _phase(d, model, phase).get("usd", []) if x > 0]
    if len(xs) >= 2:
        return sum(xs) / len(xs)
    return _prior(model)[1]


def expected_cost(model: str, phase: str, cls: Optional[str] = None, d: Optional[Dict[str, Any]] = None) -> float:
    p, _ = chance(model, phase, cls, d)
    return usd_per_attempt(model, phase, d) / max(p, 0.05)


def _decide(d: Dict[str, Any], text: str, now: float) -> None:
    if (d.get("dec") or [{}])[-1].get("texto") == text:
        return
    d.setdefault("dec", []).append({"t": now, "texto": text})
    d["dec"] = d["dec"][-DECISIONS_KEPT:]


def arrange(ladder: List[str], ident: Callable[[str], str], phase: str, task: Optional[str], cls: Optional[str],
            now: Optional[float] = None) -> Tuple[List[str], List[str]]:
    """Reordena os degraus da escada. `ident(degrau)` = o modelo que de fato responderia. Devolve (nova escada, motivos).
    Degraus que resolvem para o MESMO modelo viram um só (quem já testou não repete o mesmo modelo como se fosse outro)."""
    now = now or time.time()
    d = _load()
    seen: Dict[str, str] = {}
    for m in ladder:
        seen.setdefault(ident(m), m)
    items = list(seen.items())                                  # [(identidade, degrau configurado)], na ordem original
    retired = []
    for idm, _ in items:
        last = _phase(d, idm, phase).get("last", [])
        if len(last) >= RETIRE_MIN and sum(last) / len(last) < RETIRE_RATE:
            retired.append((idm, sum(last), len(last)))
    gone = {r[0] for r in retired}
    reasons: List[str] = []
    if retired and len(retired) < len(items):                   # se TODOS vão mal, a escada fica como está (não há de onde tirar acerto)
        items = [im for im in items if im[0] not in gone]
        reasons += [f"{idm} aposentado em {phase}: {ok}/{n} acertos nos últimos vereditos" for idm, ok, n in retired]
    if len(items) < 2:
        if reasons:
            groqkeys._state_update(lambda dd: [_decide(dd, f"{task or '?'} · {r}", now) for r in reasons], file())
        return [m for _, m in items], reasons
    tdata = (d.get("t", {}).get(task or "", {}) or {})

    def rank(idm: str) -> int:
        t = tdata.get(idm) or {}
        if t.get("ok"):
            return 0
        if t.get("n", 0) >= TASK_FAILS:
            return 2
        return 1
    ranks = {idm: rank(idm) for idm, _ in items}
    mid = [(idm, m) for idm, m in items if ranks[idm] == 1]
    if len(mid) > 1 and all(chance(idm, phase, cls, d)[1] >= MIN_SAMPLES for idm, _ in mid):
        by_cost = sorted(mid, key=lambda im: expected_cost(im[0], phase, cls, d))
        if [i for i, _ in by_cost] != [i for i, _ in mid]:
            a, b = by_cost[0][0], mid[0][0]
            reasons.append(f"{a} na frente de {b} em {cls or phase}: custo esperado até acertar US$ {expected_cost(a, phase, cls, d):.3f} contra US$ {expected_cost(b, phase, cls, d):.3f}")
        mid = by_cost
    out = [im for im in items if ranks[im[0]] == 0] + mid + [im for im in items if ranks[im[0]] == 2]
    for idm, _ in items:
        t = tdata.get(idm) or {}
        if ranks[idm] == 0:
            reasons.append(f"{idm} já passou esta tarefa antes ({t['ok']}/{t['n']}): volta na frente")
        elif ranks[idm] == 2:
            reasons.append(f"{idm} falhou {t['n']}x nesta tarefa sem passar: vai para o fim da escada")
    if [i for i, _ in out] != [i for i, _ in items] or reasons:
        def f(dd: Dict[str, Any]) -> None:
            for r in reasons:
                _decide(dd, f"{task or '?'} · {r}", now)
        if reasons:
            groqkeys._state_update(f, file())
    return [m for _, m in out], reasons


def summary(now: Optional[float] = None) -> Dict[str, Any]:
    """Para a tela: por modelo e fase [acertos, tentativas], tokens e dólares por tentativa; tarefas com memória; últimas decisões."""
    d = _load()
    rows = []
    for model, phases in (d.get("m") or {}).items():
        for ph, e in phases.items():
            last = e.get("last", [])
            usd = [x for x in e.get("usd", []) if x > 0]
            rows.append({"modelo": model, "fase": ph, "acertos": sum(last), "n": len(last), "taxa": round(sum(last) / len(last), 2) if last else None,
                         "usd_tentativa": round(sum(usd) / len(usd), 4) if usd else None,
                         "tokens_tentativa": int(sum(e.get("tok", [])) / len(e["tok"])) if e.get("tok") else None,
                         "seg_tentativa": round(sum(e.get("sec", [])) / len(e["sec"]), 1) if e.get("sec") else None})
    rows.sort(key=lambda r: (r["fase"], r["modelo"]))
    return {"linhas": rows, "tarefas": len(d.get("t", {})), "decisoes": [{"t": x["t"], "texto": x["texto"]} for x in (d.get("dec") or [])[-8:]][::-1]}
