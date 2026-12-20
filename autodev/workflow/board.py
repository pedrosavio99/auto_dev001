"""O QUADRO (kanban): cartões por coluna, resumo de fluxo, previsão e a eficiência de cada papel da equipe. Só código, sem modelo."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from autodev.workflow import priority, team, timing

DAY = 86400
LIMIT = {"fila": 60, "andamento": 20, "problema": 30, "entregue": 40}     # o que vai para a tela; os totais dizem quantos existem
STEPS = ["Preparar", "Teste", "Construir", "Conferir", "Integrar"]
STEP_OF = {"testador": 1, "construtor": 2, "reparador": 2, "pesquisador": 2, "triagem": 3, "conferente": 3}
SAMPLES = 60                                                              # o histórico recente vale mais que o de um mês atrás
TURN_EVENTS = ("agent_turn", "triage_turn", "plan_turn", "destilar_turn", "requisitos_turn", "assess_turn")


def _line(text: Any, n: int = 160) -> str:
    return str(text or "").strip().split("\n")[0][:n]


def _samples(tasks: List[Dict[str, Any]], spans: Dict[str, Dict[str, Any]]) -> Dict[str, List[float]]:
    """Tempo das entregas recentes, por tipo de tarefa ("" = todas)."""
    done = [t for t in tasks if t.get("status") == "done" and spans.get(t["id"], {}).get("ativo_s")]
    done.sort(key=lambda t: spans[t["id"]].get("fim") or 0)
    out: Dict[str, List[float]] = {"": [spans[t["id"]]["ativo_s"] for t in done[-SAMPLES:]]}
    for kind in {t.get("kind") for t in done}:
        out[kind or "?"] = [spans[t["id"]]["ativo_s"] for t in done if t.get("kind") == kind][-SAMPLES:]
    return out


def _card(proj: str, t: Dict[str, Any], sp: Dict[str, Any], est: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {"p": proj, "id": t["id"], "titulo": _line(t.get("title"), 140), "tipo": t.get("kind") or "", "req": t.get("req") or "", "origem": t.get("origin") or "",
            "status": t.get("status"), "tentativas": t.get("attempts") or 0, "execucoes": sp.get("execucoes", 0), "ativo_s": sp.get("ativo_s", 0),
            "tokens": sp.get("tokens", 0), "inicio": sp.get("inicio"), "fim": sp.get("fim"), "estimativa": est, "situacao": None}


def _running(tasks: List[Dict[str, Any]], events: List[Dict[str, Any]], status: Dict[str, Any], rodando: bool) -> Dict[str, Any]:
    """Quem está sendo feito agora. O `status.json` perde o "active" quando outro processo (o app) registra um evento; aí vale a tarefa marcada
    como rodando, e o passo sai do último sinal dela."""
    if not rodando:
        return {}
    if status.get("task") and any(t["id"] == status["task"] and t.get("status") == "running" for t in tasks):
        return status
    tid = next((t["id"] for t in tasks if t.get("status") == "running"), "")
    if not tid:
        return {}
    for e in reversed(events):
        if e.get("task") == tid:
            phase = {"suite_base": "tester", "test_red": "builder", "portao": "verificando", "verificacao": "integrando"}.get(e.get("kind"))
            if e.get("kind") == "agent_turn":
                phase = "builder" if e.get("phase") == "tester" else "verificando"
            return {"task": tid, "phase": phase or "preparando"}
    return {"task": tid, "phase": "preparando"}


def _judge(card: Dict[str, Any]) -> None:
    est = card["estimativa"]
    if est:
        card["situacao"] = "atrasada" if card["ativo_s"] > est["p85"] else "acima" if card["ativo_s"] > est["p50"] else "no_prazo"


def _project(d: Dict[str, Any], now: float, since: float) -> Dict[str, Any]:
    """Um projeto: colunas completas, amostras e a previsão da fila dele."""
    name, tasks, events = d["nome"], d.get("tarefas") or [], d.get("eventos") or []
    active = _running(tasks, events, d.get("ativo") or {}, bool(d.get("rodando")))
    running = active.get("task") or ""
    spans = timing.spans(events, live=running, now=now)
    samples = _samples(tasks, spans)

    def est(t: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        own = samples.get(t.get("kind") or "?", [])
        return timing.estimate(own if len(own) >= 8 else samples[""])

    cols: Dict[str, List[Dict[str, Any]]] = {k: [] for k in LIMIT}
    ranked = [t["id"] for t in priority.rank([dict(t) for t in tasks], None)]
    order = {tid: i for i, tid in enumerate(ranked)}
    stale = []
    for t in tasks:
        status, tid = t.get("status"), t.get("id")
        if status == "dropped":
            continue
        card = _card(name, t, spans.get(tid, {}), est(t))
        if tid == running:
            role = team.PHASE.get(str(active.get("phase") or ""), "integrador")
            card.update(status="running", papel=role, quem=team.NAMES[role], passo=STEP_OF.get(role, 0), tentativa=active.get("attempt") or 0,
                        modelo="" if role in ("conferente", "integrador") else (active.get("model_live") or active.get("model") or ""))
            if str(active.get("phase")) in ("integrando",):
                card["passo"] = 4
            _judge(card)
            cols["andamento"].append(card)
        elif status == "done":
            if (card["fim"] or 0) >= since:
                _judge(card)
                cols["entregue"].append(card)
        elif status == "failed":
            card["motivo"] = _line(t.get("error"))
            cols["problema"].append(card)
        elif status == "running":                                        # ficou pela metade (projeto parado): é a próxima
            card["status"] = "pending"
            stale.append(card)
        else:
            cols["fila"].append(card)
    cols["fila"].sort(key=lambda c: (order.get(c["id"], len(order)), c["id"]))
    ideas = [{"p": name, "id": i["id"], "titulo": _line(i.get("text"), 140), "tipo": "ideia", "status": "ideia", "erro": i.get("status") == "erro",
              "ativo_s": 0, "tokens": 0, "estimativa": None, "situacao": None, "req": "", "origem": ""}
             for i in d.get("ideias") or [] if i.get("status") in ("nova", "erro") and not i.get("tasks")]
    pending = len(cols["fila"]) + len(stale)
    cols["fila"] = ideas + stale + cols["fila"]
    cols["entregue"].sort(key=lambda c: -(c["fim"] or 0))

    delivered = [t for t in tasks if t.get("status") == "done" and spans.get(t["id"])]
    spent, useful = sum(s["ativo_s"] for s in spans.values()), sum(spans[t["id"]]["ativo_s"] for t in delivered)
    waste = min(3.0, max(1.0, spent / useful)) if useful else 1.0
    return {"nome": name, "rodando": bool(d.get("rodando")), "colunas": cols, "fila": pending, "spans": spans, "eventos": events,
            "previsao": timing.forecast(pending + len(cols["andamento"]), samples[""], waste), "retrabalho": round(waste, 2), "ativo": active}


def _team(projects: List[Dict[str, Any]], now: float, since: float) -> List[Dict[str, Any]]:
    """Um registro por papel, no período: turnos, quantos terminaram bem, tempo médio, tokens. Quem é código conta o que o código fez."""
    rows = {r[0]: {"id": r[0], "nome": r[1], "tipo": r[2], "faz": r[3], "nunca": r[4], "turnos": 0, "ok": 0, "total_s": 0.0, "tokens": 0,
                   "agora": False, "onde": ""} for r in team.ROLES}

    def add(role: str, ok: bool, seconds: float = 0.0, tokens: int = 0) -> None:
        c = rows[role]
        c["turnos"] += 1
        c["ok"] += 1 if ok else 0
        c["total_s"] += seconds
        c["tokens"] += tokens

    for p in projects:
        for e in p["eventos"]:
            if (e.get("t") or 0) < since:
                continue
            kind = e.get("kind")
            if kind in TURN_EVENTS:
                role = team.PHASE.get(e.get("phase") if kind == "agent_turn" else kind)
                if role:
                    add(role, bool(e.get("ok")), float(e.get("seconds") or 0), int(e.get("tokens") or 0))
            elif kind in ("portao", "verificacao"):
                add("conferente", bool(e.get("ok")), float(e.get("seconds") or 0))
            elif kind == "task_done":
                add("integrador", True)
        for card in p["colunas"]["andamento"]:
            rows[card["papel"]].update(agora=True, onde=f"{p['nome']} · {card['id']}")
    out = []
    for r in rows.values():
        n, ok, total = r["turnos"], r.pop("ok"), r["total_s"]
        out.append({**r, "total_s": round(total), "media_s": round(total / n) if n else 0, "ok_pct": round(100 * ok / n) if n else None})
    return out


def build(projects: List[Dict[str, Any]], now: Optional[float] = None, dias: float = 7) -> Dict[str, Any]:
    """`projects`: [{nome, tarefas, eventos, ativo (status.json), rodando, ideias}]. `dias` = período do resumo e da equipe (0 = tudo)."""
    now = time.time() if now is None else now
    since = now - dias * DAY if dias else 0.0
    done = [_project(d, now, since) for d in projects]
    cols = {k: [c for p in done for c in p["colunas"][k]] for k in LIMIT}
    cols["entregue"].sort(key=lambda c: -(c["fim"] or 0))
    delivered = cols["entregue"]
    times = [c["ativo_s"] for c in delivered if c["ativo_s"]]
    measured = [s["tentativa"] for p in done for s in p["spans"].values() if s["tentativa"] and (s["entregue_em"] or 0) >= since]

    spent: Dict[str, float] = {}
    for p in done:
        for s in p["spans"].values():
            if (s["fim"] or 0) < since:
                continue
            model = 0.0
            for phase, sec in s["fases"].items():
                role = team.PHASE.get(phase)
                if role:
                    spent[role] = spent.get(role, 0.0) + sec
                    model += sec
            spent["testes"] = spent.get("testes", 0.0) + max(0.0, s["ativo_s"] - model)
    labels = {**team.NAMES, "testes": "Suíte de testes e preparo"}
    tempo = [{"id": k, "nome": labels[k], "s": round(v)} for k, v in sorted(spent.items(), key=lambda kv: -kv[1]) if v >= 1]

    days: Dict[str, int] = {time.strftime("%Y-%m-%d", time.localtime(now - i * DAY)): 0 for i in range(13, -1, -1)}
    for p in done:
        for s in p["spans"].values():
            key = time.strftime("%Y-%m-%d", time.localtime(s["entregue_em"])) if s["entregue_em"] else ""
            if key in days:
                days[key] += 1

    totals = {"fila": sum(p["fila"] for p in done), "andamento": len(cols["andamento"]), "problema": len(cols["problema"]), "entregue": len(delivered)}
    return {"now": now, "dias": dias, "passos": STEPS,
            "colunas": {k: v[:LIMIT[k]] for k, v in cols.items()}, "totais": totals,
            "resumo": {"entregues": totals["entregue"], "mediana_s": round(timing.percentile(times, 50)) if times else 0,
                       "primeira_pct": round(100 * sum(1 for a in measured if a == 1) / len(measured)) if measured else None,
                       "andamento": totals["andamento"], "fila": totals["fila"], "problema": totals["problema"],
                       "tempo": tempo, "por_dia": [{"dia": k, "entregas": v} for k, v in days.items()]},
            "projetos": [{"nome": p["nome"], "rodando": p["rodando"], "fila": p["fila"], "previsao": p["previsao"], "retrabalho": p["retrabalho"]} for p in done],
            "equipe": _team(done, now, since)}
