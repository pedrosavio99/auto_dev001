"""DIAGNÓSTICO EM PORTUGUÊS CLARO, por CÓDIGO: "algo precisa de você" nunca aparece sem dizer O QUE é, POR QUÊ e o que o AutoDev
faz sozinho. Também diz POR QUE o trabalho parou (você pediu / interrompido / orçamento / quebrou / terminou) — parar a pedido não é 'terminei'."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from autodev.core import verify
from autodev.engines.base import classify_infra

# (regex no erro, categoria, título, explicação, o que o AutoDev faz sozinho, precisa de você?)
RULES = [
    (r"sem progresso: \d+ ciclos", "estagnou", "O agente editava e testava sem passar nenhum teste a mais",
     "O vigia de progresso encerrou a chamada: vários ciclos seguidos de editar e testar não diminuíram as falhas.",
     "Passar a tarefa ao próximo modelo da escada, com o que falhou; se nenhum resolver, o triagista divide a tarefa.", False),
    (r"laço detectado", "laco", "O agente travou repetindo o mesmo comando",
     "O modelo executor ficou rodando o mesmo comando com a mesma saída e foi interrompido por segurança.",
     "Reabrir a tarefa com a memória do que já falhou; se repetir, o triagista divide a tarefa.", False),
    (r"placeholder/stub|stub proibido", "stub", "O código entregue tinha trecho falso (TODO/stub)",
     "O modelo deixou um trecho não implementado e a regra anti-stub recusou.",
     "Reabrir: o executor recebe o trecho recusado e reescreve de verdade.", False),
    (r"BLOQUEIO declarado|conflit|contradiz|contrato.*(diverge|conflita)", "conflito", "Conflito entre contratos ou testes de tarefas diferentes",
     "O que esta tarefa precisa contradiz o que outra tarefa/teste já exige, então nenhuma das duas fecha.",
     "O triagista decide qual contrato vale, registra a decisão na memória e ajusta o outro lado.", False),
    (r"pesquisa não produziu|relatório não registra|licença|saídas válidas", "pesquisa", "A pesquisa/download ficou incompleta",
     "Faltou arquivo, licença registrada ou citação de fonte no relatório da pesquisa.",
     "Reabrir dividindo a pesquisa em partes menores (uma fonte por tarefa) com saídas exatas.", False),
    (r"total de testes diminuiu|apagou arquivos de teste", "testes_removidos", "O executor removeu ou apagou testes",
     "A suíte encolheu; isso é proibido (os testes são a catraca de qualidade).",
     "Reabrir: os testes são restaurados e o executor tenta de novo sem tocá-los.", False),
    (r"suíte ainda falha|quebrou outros testes|O teste da tarefa ainda falha|FALHOU —", "teste_falha", "O código não passou nos testes depois de várias tentativas",
     "Mesmo com os modelos reserva, a implementação não satisfez o teste (ou o teste exige algo irreal).",
     "O triagista revisa o contrato/spec ou divide a tarefa; depois tenta de novo.", False),
    (r"não foi possível obter um teste válido|teste.*(vermelho|RED)|nasceu verde", "teste_invalido", "Não saiu um teste válido para a tarefa",
     "O modelo testador não conseguiu escrever um teste que falhe sem a implementação e passe com ela.",
     "Reabrir com o spec reescrito pelo triagista (valores concretos).", False),
    (r"merge falhou|conflitantes", "merge", "Conflito ao integrar no repositório",
     "A integração com a branch principal bateu em arquivos modificados em paralelo.",
     "Reabrir: o worktree é recriado a partir do estado atual.", False),
    (r"decis[ãa]o do dono|escolha de produto|qual das|preciso que você (escolha|decida)", "decisao", "Falta uma decisão sua",
     "A tarefa depende de uma escolha de produto que só o dono pode fazer.", "Aguardar sua orientação.", True),
]
INFRA_TITLES = {"quota": "Cota do modelo esgotada", "modelo": "Modelo indisponível/não reconhecido no momento", "rede": "Rede instável"}


def diagnose(task: Dict[str, Any]) -> Dict[str, Any]:
    """Explica uma tarefa falha. `precisa_de_voce` só é True quando é decisão de produto; o resto o AutoDev resolve."""
    out = _classify(task)
    if re.search(r"suíte base JÁ FALHA", str(task.get("error") or "")):
        # a saída dos testes do produto pode falar em "indisponível"/"rede": o título não pode culpar a internet.
        # Só o texto muda; a categoria (que decide o que o laço faz) fica como estava.
        out.update(titulo="Os testes do produto já falhavam antes da tarefa começar",
                   explicacao="A tarefa não chegou a ser tentada: a suíte do projeto precisa ficar verde antes.")
    return out


# a partir daqui o texto é SAÍDA DOS TESTES do produto: pode citar "503", "rate limit" ou "ECONNREFUSED" sem o ambiente ter culpa
TEST_OUTPUT = re.compile(r"(?:FALHOU|OK) — \d+/\d+ testes|smoke_cmd falhou:|erro de sintaxe:")


def _infra_text(err: str) -> str:
    """Só o que o AutoDev (ou o motor) escreveu serve para dizer que foi o ambiente. Suíte base vermelha segue como antes."""
    if "suíte base JÁ FALHA" in err:
        return err
    m = TEST_OUTPUT.search(err)
    return err[:m.start()] if m else err


def _classify(task: Dict[str, Any]) -> Dict[str, Any]:
    err = str(task.get("error") or "")
    if verify.SLOW in err:
        return {"categoria": "infra_carga", "titulo": "A máquina estava sobrecarregada (problema do ambiente, não da tarefa)",
                "explicacao": "Os testes não terminaram no prazo por falta de processador.", "acao_auto": "Tentar de novo com menos coisas rodando.",
                "precisa_de_voce": False, "detalhe": err.splitlines()[0][:240]}
    infra = classify_infra(_infra_text(err))
    if infra:
        return {"categoria": "infra_" + infra, "titulo": INFRA_TITLES[infra] + " (problema do ambiente, não da tarefa)",
                "explicacao": "A tarefa em si pode estar correta; o modelo não respondeu.", "acao_auto": "Tentar de novo (outro modelo ou esperar a cota renovar).",
                "precisa_de_voce": False, "detalhe": err.splitlines()[0][:240] if err else ""}
    for rx, cat, titulo, expl, auto, need in RULES:
        if re.search(rx, err, re.I):
            return {"categoria": cat, "titulo": titulo, "explicacao": expl, "acao_auto": auto, "precisa_de_voce": need,
                    "detalhe": err.splitlines()[0][:240] if err else ""}
    return {"categoria": "desconhecida", "titulo": "Falhou por um motivo que não sei classificar",
            "explicacao": "O erro real está em 'detalhe'. Não vou chutar a causa.", "acao_auto": "Reabrir uma vez com a memória atual; se repetir, aparece aqui de novo.",
            "precisa_de_voce": False, "detalhe": err.splitlines()[0][:240] if err else "(sem mensagem de erro)"}


def stop_reason(events: List[Dict[str, Any]], running: bool) -> Dict[str, Any]:
    """Por que o trabalho parou, lido dos eventos DEPOIS do último início. Nunca diz 'terminei' quando foi interrompido."""
    if running:
        return {"kind": "rodando", "texto": "trabalhando"}
    start = max((i for i, e in enumerate(events) if e.get("kind") == "app_start"), default=-1)
    after = events[start + 1:]
    kinds = [e.get("kind") for e in after]
    if "crash" in kinds:
        e = next(e for e in reversed(after) if e.get("kind") == "crash")
        return {"kind": "crash", "texto": f"O AutoDev quebrou em {e.get('onde', '?')}: {str(e.get('erro', ''))[:200]}"}
    if "budget_stop" in kinds:
        e = next(e for e in reversed(after) if e.get("kind") == "budget_stop")
        return {"kind": "orcamento", "texto": f"Parei pelo teto de orçamento ({str(e.get('reason', ''))[:120]})."}
    if "reload_codigo" in kinds:
        return {"kind": "recarga", "texto": "Reiniciei sozinho, entre duas tarefas, para carregar o código novo do AutoDev."}
    if "app_restart" in kinds:
        return {"kind": "reinicio", "texto": "Reiniciado (para destravar ou carregar código novo). O estado está salvo."}
    if "app_stop" in kinds:
        return {"kind": "pedido", "texto": "Parada a pedido (botão Parar). O estado está salvo; nada foi perdido."}
    if "interrompido" in kinds:
        return {"kind": "interrompido", "texto": "Interrompido (sinal do sistema). O estado está salvo."}
    if any(k in ("assess_falhou", "plan_falhou", "stalled") for k in kinds):
        return {"kind": "precisa", "texto": "Parei porque a avaliação/planejamento falhou ou não avançou (detalhes abaixo)."}
    return {"kind": "terminou", "texto": "A fila acabou e o avaliador rodou."}


def problems(tasks: List[Dict[str, Any]], needs: Optional[Dict[str, Any]], suggestions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Lista única e explicada de tudo que está pendente de atenção. Cada item diz o que é, por quê e quem resolve."""
    out: List[Dict[str, Any]] = []
    if needs:
        out.append({"origem": "needs", "id": needs.get("kind", ""), "titulo": {"nao_avaliado": "Avaliação final não aconteceu", "nao_planejado": "Planejamento não aconteceu",
                    "sem_avanco": "Sem avanço em 2 rodadas",
                    "suite_vermelha": "Os testes do projeto estão vermelhos"}.get(needs.get("kind"), "Preciso de você"), "explicacao": str(needs.get("reason", ""))[:500],
                    "acao_auto": "Continuar (tenta só a etapa que falhou).", "precisa_de_voce": needs.get("kind") in ("sem_avanco", "suite_vermelha"), "detalhe": ""})
    for t in tasks:
        if t.get("status") == "failed":
            d = diagnose(t)
            out.append({"origem": "tarefa", "id": t["id"], "tarefa": t.get("title", ""), **d, "revives": t.get("revives", 0)})
    for s in suggestions:
        if s.get("status") == "erro":
            out.append({"origem": "sugestao", "id": s["id"], "titulo": "Não consegui planejar uma sugestão sua", "explicacao": str(s.get("erro", ""))[:300],
                        "acao_auto": "Tentar de novo.", "precisa_de_voce": False, "detalhe": s.get("text", "")[:120]})
    return out
