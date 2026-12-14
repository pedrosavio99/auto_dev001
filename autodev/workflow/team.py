"""A equipe de agentes vista de fora: o papel de cada um, o que nunca faz, quem está trabalhando agora e em quê (montado por código)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from autodev.workflow import obstext

# (id, nome, quem executa, o que faz, o que nunca faz): o laço do AutoDev, na ordem do trabalho
ROLES = [
    ("planejador", "Planejador", "modelo", "Transforma o objetivo em requisitos e tarefas pequenas.", "Não escreve código."),
    ("testador", "Testador", "modelo", "Escreve o teste da tarefa, que tem de nascer falhando.", "Não escreve a implementação."),
    ("construtor", "Construtor", "modelo", "Escreve o código até o teste passar.", "Não altera teste."),
    ("conferente", "Conferente", "código", "Roda o teste e a suíte inteira e recusa o que não passa.", "Não aceita \"pronto\" sem prova."),
    ("integrador", "Integrador", "código", "Isola a tarefa numa cópia e junta o que foi aprovado.", "Não junta nada reprovado."),
    ("triagem", "Triagem", "modelo", "Quando falha, acha a causa e muda o plano.", "Não repete a mesma tentativa."),
    ("reparador", "Reparador", "modelo", "Conserta a suíte que já estava quebrada.", "Não apaga teste."),
    ("pesquisador", "Pesquisador", "modelo", "Estuda o que falta e escreve um relatório.", "Não inventa fonte."),
    ("avaliador", "Avaliador", "modelo", "Usa o produto e confere os requisitos.", "Não marca atendido sem executar."),
]
NAMES = {r[0]: r[1] for r in ROLES}
# etapa ativa (status.json) ou fase de um turno -> papel
PHASE = {"plan_turn": "planejador", "destilar_turn": "planejador", "requisitos_turn": "planejador", "lendo sugestões do dono": "planejador",
         "feedback/regras": "planejador", "assess_turn": "avaliador", "tester": "testador", "escrevendo teste": "testador",
         "builder": "construtor", "implementando": "construtor", "repairer": "reparador", "consertando a suíte": "reparador",
         "researcher": "pesquisador", "pesquisando": "pesquisador", "triagem": "triagem", "triage_turn": "triagem",
         "suíte base": "conferente", "verificando": "conferente", "conferindo a suíte de testes": "conferente",
         "preparando": "integrador", "integrando": "integrador"}
CHECKING = "sistema conferindo"          # aviso que o código grava enquanto roda os testes dentro da conversa do modelo
DAY = 86400


def _doing(live: List[Dict[str, Any]], role: str) -> str:
    """A última coisa que se viu, em frase de gente."""
    for j in reversed(live):
        kind, text = j.get("tipo"), str(j.get("resumo", ""))
        if kind == "ferramenta":
            name = str(j.get("ferramenta", "?"))
            if name == "run_command":                       # o `cd` da cópia de trabalho é ruído: fica o comando
                return "rodando um comando: " + re.sub(r"""^cd\s+("[^"]*"|'[^']*'|\S+)\s*(&&|;)\s*""", "", text)[:70]
            return obstext.tool(name, text.split("/.worktrees/")[-1])
        if kind == "cota":
            return "esperando um motor responder"
        if kind == "pensamento":
            return "rodando os testes" if text.startswith(CHECKING) else "pensando na próxima mudança"
        if kind in ("inicio", "resposta"):
            break
    return {"conferente": "rodando os testes", "integrador": "preparando a cópia da tarefa", "triagem": "analisando a falha"}.get(role, "começando")


def current(active: Dict[str, Any], live: List[Dict[str, Any]], running: bool) -> Optional[Dict[str, Any]]:
    """Quem trabalha agora; None = ninguém (parado ou entre uma tarefa e outra)."""
    phase = str(active.get("phase") or "")
    role = PHASE.get(phase)
    if not running or not role:
        return None
    last = live[-1] if live else {}
    if last.get("tipo") == "pensamento" and str(last.get("resumo", "")).startswith(CHECKING):
        role = "conferente"
    model = active.get("model_live") or active.get("model") or ""
    return {"papel": role, "nome": NAMES[role], "tarefa": active.get("task") or "", "titulo": str(active.get("title") or "")[:120],
            "modelo": "" if role in ("conferente", "integrador") else model, "tentativa": active.get("attempt") or 0,
            "desde": active.get("since") or 0, "fazendo": _doing(live, role)}


def roster(window: List[Dict[str, Any]], events: List[Dict[str, Any]], now: Optional[Dict[str, Any]], clock: float) -> List[Dict[str, Any]]:
    """Um cartão por papel: estado (agora, fez, falhou, espera), chamadas, tokens e modelo. Planejar e avaliar são do projeto (24 h);
    o resto é da tarefa mostrada."""
    cards = {r[0]: {"id": r[0], "nome": r[1], "tipo": r[2], "faz": r[3], "nunca": r[4], "estado": "espera", "turnos": 0, "tokens": 0,
                    "modelo": "", "escopo": "nas últimas 24 h" if r[0] in ("planejador", "avaliador") else "nesta tarefa"} for r in ROLES}
    project = [e for e in events if PHASE.get(e.get("kind")) in ("planejador", "avaliador") and clock - (e.get("t") or 0) < DAY]
    for e in project + [e for e in window if e.get("kind") in ("agent_turn", "triage_turn")]:
        role = PHASE.get(e.get("phase") if e.get("kind") == "agent_turn" else e.get("kind"))
        if not role:
            continue
        c = cards[role]
        c["turnos"] += 1; c["tokens"] += int(e.get("tokens") or 0); c["modelo"] = e.get("model_real") or e.get("model") or c["modelo"]
        c["estado"] = "fez" if e.get("ok") else "falhou"
    for e in window:                                           # o que o código fez não gasta turno de modelo
        kind = e.get("kind")
        if kind in ("suite_base", "verificacao", "attempt_failed", "test_red", "portao"):
            cards["conferente"]["estado"] = "falhou" if kind == "attempt_failed" else "fez"
        elif kind in ("task_start", "task_done"):
            cards["integrador"]["estado"] = "fez"
    if now:
        cards[now["papel"]].update(estado="agora", modelo=now["modelo"] or cards[now["papel"]]["modelo"])
    return list(cards.values())
