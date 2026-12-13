"""MAPA DO FLUXO DE TOKENS: por projeto, quanto cada etapa (planejar, teste, construir, avaliar, triagem) gastou, quanto virou entrega, quanto foi desperdício e por quê; lido de events.jsonl por código, sem modelo."""
from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from autodev.engines.base import classify_infra

# Ordem do fluxo: o caminho principal de uma tarefa e depois o que roda em volta dele.
STAGES = [("plan", "Planejar"), ("requisitos", "Extrair requisitos"), ("researcher", "Pesquisar"), ("tester", "Teste primeiro"),
          ("builder", "Construir"), ("repairer", "Consertar"), ("assess", "Avaliar"), ("triage", "Triagem"), ("destilar", "Destilar memória")]
LABEL = dict(STAGES)
ORDER = {k: i for i, (k, _) in enumerate(STAGES)}

CAUSES = {"estagnou": "Parou sem progresso (vigia)", "laco": "Agente repetiu o mesmo comando", "passos": "Estourou o limite de passos", "timeout": "Estourou o tempo",
          "infra": "Cota, rede ou modelo fora do ar", "sem_resultado": "Terminou sem resultado válido", "outro": "Outro erro"}
DESTINOS = ("entregue", "desperdicio", "em_aberto", "coordenacao")
WASTE_ALERT = 30            # % do gasto em tarefas que nunca entregaram: daqui para cima vira alerta
DAYS_SHOWN = 14


def cause_of(error: str) -> str:
    e = (error or "").lower()
    if not e.strip():
        return "sem_resultado"
    if "sem progresso" in e:
        return "estagnou"
    if "laço detectado" in e:
        return "laco"
    if "passos" in e:
        return "passos"
    if "timeout" in e or "prazo" in e:
        return "timeout"
    if classify_infra(error):
        return "infra"
    return "outro"


def _when(e: Dict[str, Any]) -> Optional[float]:
    if isinstance(e.get("t"), (int, float)):
        return float(e["t"])
    try:
        return time.mktime(time.strptime(e["ts"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, ValueError, TypeError):
        return None


def read_events(state_dir: Path) -> Iterable[Dict[str, Any]]:
    try:
        with (Path(state_dir) / "events.jsonl").open(errors="replace") as f:
            for line in f:
                if '"kind"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    yield e
    except OSError:
        return


def _pct(part: float, whole: float) -> int:
    return round(100 * part / whole) if whole else 0


def project_flow(state_dir: Path, since: Optional[float] = None) -> Dict[str, Any]:
    """O fluxo de um projeto. `since` limita o gasto contado; se a tarefa entregou ou não, isso vem da história inteira."""
    turns: List[Dict[str, Any]] = []
    delivered, failed = set(), set()
    done_in_window = 0
    done_by_day: Dict[str, int] = defaultdict(int)
    for e in read_events(state_dir):
        k = e.get("kind") or ""
        if k == "task_done":
            delivered.add(e.get("task"))
            t = _when(e)
            if since is None or (t is not None and t >= since):
                done_in_window += 1
                done_by_day[(e.get("ts") or "")[:10]] += 1
        elif k == "task_failed":
            failed.add(e.get("task"))
        elif k.endswith("_turn"):
            t = _when(e)
            if since is None or (t is not None and t >= since):
                turns.append(e)

    total = sum(int(e.get("tokens") or 0) for e in turns)
    usd = sum(float(e.get("usd") or 0) for e in turns)
    dest = dict.fromkeys(DESTINOS, 0)
    stages: Dict[str, Dict[str, Any]] = {}
    models: Dict[str, Dict[str, Any]] = {}
    causes: Dict[str, Dict[str, Any]] = {}
    days: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"tokens": 0, "usd": 0.0, "desperdicio": 0})
    for e in turns:
        tok, ok, task = int(e.get("tokens") or 0), bool(e.get("ok")), e.get("task")
        sid = e.get("phase") if e.get("kind") == "agent_turn" else e["kind"][:-len("_turn")]
        sid = sid or "?"
        where = "coordenacao" if not task else "entregue" if task in delivered else "desperdicio" if task in failed else "em_aberto"
        dest[where] += tok
        s = stages.setdefault(sid, {"id": sid, "rotulo": LABEL.get(sid, sid), "turns": 0, "tokens": 0, "ok": 0, "usd": 0.0, "segundos": 0.0, "desperdicio": 0})
        s["turns"] += 1; s["tokens"] += tok; s["ok"] += ok; s["usd"] += float(e.get("usd") or 0); s["segundos"] += float(e.get("seconds") or 0)
        s["desperdicio"] += tok if where == "desperdicio" else 0
        mname = e.get("model_real") or e.get("model") or "?"
        m = models.setdefault(mname, {"modelo": mname, "turns": 0, "tokens": 0, "ok": 0, "usd": 0.0})
        m["turns"] += 1; m["tokens"] += tok; m["ok"] += ok; m["usd"] += float(e.get("usd") or 0)
        if not ok:
            cid = cause_of(e.get("error") or "")
            c = causes.setdefault(cid, {"id": cid, "rotulo": CAUSES[cid], "turns": 0, "tokens": 0, "etapas": defaultdict(int)})
            c["turns"] += 1; c["tokens"] += tok; c["etapas"][LABEL.get(sid, sid)] += 1
        d = days[(e.get("ts") or "")[:10]]
        d["tokens"] += tok; d["usd"] += float(e.get("usd") or 0); d["desperdicio"] += tok if where == "desperdicio" else 0

    etapas = sorted(stages.values(), key=lambda s: (ORDER.get(s["id"], 99), s["id"]))
    for s in etapas:
        s.update(ok_pct=_pct(s["ok"], s["turns"]), pct=_pct(s["tokens"], total), media=round(s["tokens"] / s["turns"]) if s["turns"] else 0,
                 usd=round(s["usd"], 4), horas=round(s["segundos"] / 3600, 1))
        del s["segundos"]
    modelos = sorted(models.values(), key=lambda m: -m["tokens"])
    for m in modelos:
        m.update(ok_pct=_pct(m["ok"], m["turns"]), pct=_pct(m["tokens"], total), usd=round(m["usd"], 4))
    causas = sorted(causes.values(), key=lambda c: -c["tokens"])
    for c in causas:
        c["etapas"] = dict(sorted(c["etapas"].items(), key=lambda kv: -kv[1]))
        c["pct"] = _pct(c["tokens"], total)
    dias = [{"dia": k, "tokens": v["tokens"], "usd": round(v["usd"], 4), "entregas": done_by_day.get(k, 0),
             "desperdicio_pct": _pct(v["desperdicio"], v["tokens"]),
             "tokens_por_entrega": round(v["tokens"] / done_by_day[k]) if done_by_day.get(k) else None}
            for k, v in sorted(days.items()) if k][-DAYS_SHOWN:]
    out = {"tokens": total, "usd": round(usd, 4), "turns": len(turns), "entregas": done_in_window,
           "tokens_por_entrega": round(total / done_in_window) if done_in_window else None,
           "usd_por_entrega": round(usd / done_in_window, 4) if done_in_window else None,
           "destino": dest, "desperdicio_pct": _pct(dest["desperdicio"], total),
           "etapas": etapas, "modelos": modelos, "causas": causas, "dias": dias}
    out["alertas"] = alerts(out)
    return out


def _fmt(n: Optional[float]) -> str:
    """Como a tela escreve (`fmtTok`): 116M, 72,5M, 8,63M, 124k."""
    if n is None:
        return "—"
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= div:
            v = n / div
            txt = str(round(v)) if v >= 100 else f"{v:.1f}" if v >= 10 else f"{v:.2f}"
            if "." in txt:
                txt = txt.rstrip("0").rstrip(".")
            return txt.replace(".", ",") + unit
    return str(int(n))


def alerts(f: Dict[str, Any]) -> List[str]:
    """O que o dono precisa ver primeiro, em frases curtas escritas por código."""
    if not f["tokens"]:
        return []
    out = []
    if f["desperdicio_pct"] >= WASTE_ALERT:
        out.append(f"{f['desperdicio_pct']}% dos tokens foram para tarefas que nunca entregaram.")
    for c in f["causas"][:2]:
        if c["pct"] >= 5:
            onde = ", ".join(list(c["etapas"])[:2])
            out.append(f"{c['rotulo']} em {c['turns']} turno(s) ({onde}): {_fmt(c['tokens'])} tokens, {c['pct']}% do total.")
    worst = [s for s in f["etapas"] if s["turns"] >= 5 and s["ok_pct"] < 60 and s["pct"] >= 10]
    for s in worst[:1]:
        out.append(f"{s['rotulo']} acerta só {s['ok_pct']}% das vezes e leva {s['pct']}% dos tokens.")
    if f["tokens"] and not f["entregas"]:
        out.append("Gastou tokens no período sem nenhuma entrega.")
    return out


def overview(projects: Dict[str, Path], since: Optional[float] = None) -> Dict[str, Any]:
    """Todos os projetos lado a lado (quem gastou mais primeiro) e o total."""
    ps = []
    for name, sd in projects.items():
        f = project_flow(sd, since)
        f["nome"] = name
        ps.append(f)
    ps.sort(key=lambda p: (-p["tokens"], p["nome"]))
    tot = {"tokens": sum(p["tokens"] for p in ps), "usd": round(sum(p["usd"] for p in ps), 4), "entregas": sum(p["entregas"] for p in ps),
           "turns": sum(p["turns"] for p in ps), "destino": {k: sum(p["destino"][k] for p in ps) for k in DESTINOS}}
    tot["tokens_por_entrega"] = round(tot["tokens"] / tot["entregas"]) if tot["entregas"] else None
    tot["desperdicio_pct"] = _pct(tot["destino"]["desperdicio"], tot["tokens"])
    return {"projetos": ps, "total": tot, "since": since}


def print_overview(o: Dict[str, Any]) -> None:
    """`autodev flow`: o mesmo mapa da tela, em texto."""
    t = o["total"]
    print(f"TOTAL: {_fmt(t['tokens'])} tokens · US$ {t['usd']:.2f} · {t['entregas']} entregas · {_fmt(t['tokens_por_entrega'])} tokens por entrega · "
          f"{t['desperdicio_pct']}% desperdício")
    for p in o["projetos"]:
        if not p["tokens"]:
            continue
        print(f"\n== {p['nome']}: {_fmt(p['tokens'])} tokens · US$ {p['usd']:.2f} · {p['entregas']} entregas · {_fmt(p['tokens_por_entrega'])} por entrega")
        d = p["destino"]
        print("   destino: " + " · ".join(f"{k.replace('_', ' ')} {_pct(d[k], p['tokens'])}%" for k in DESTINOS))
        print("   fluxo:   " + "  >  ".join(f"{s['rotulo']} {_fmt(s['tokens'])} ({s['pct']}%, acerta {s['ok_pct']}%)" for s in p["etapas"]))
        for c in p["causas"][:4]:
            print(f"   perda:   {c['rotulo']}: {c['turns']} turnos, {_fmt(c['tokens'])} tokens ({c['pct']}%)")
        for a in p["alertas"]:
            print(f"   ATENÇÃO: {a}")
