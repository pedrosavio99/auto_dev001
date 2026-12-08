"""BLOQUEADOR DE LOOPING E AGENTE DE SUPORTE: detecta travamentos reais (suíte base quebrada, sem progresso, laço ou erro repetido) e decide entre `hint`, `escalate` ou `pause`.

Contrato
  Entrada: histórico curto de erros (`should_intervene`) ou tarefa + eventos + erro (`advise`, com `ask_fn` opcional).
  Saída: motivo em 1 linha (`should_intervene`) ou `{"action": "hint"|"escalate"|"pause", "message": str}` (`advise`).
  Não faz: ler disco, chamar rede sozinho ou vazar tokens/chaves de API.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

_SECRET_RE = re.compile(r"\b(?:freellmapi-|gsk_|sk-|AIzaSy)[A-Za-z0-9_\-]{6,}")
_LINE_NUM_RE = re.compile(r"\(linha\s*\d+\)|:\d+")
_VALID_ACTIONS = ("hint", "escalate", "pause")


def _redact(text: str) -> str:
    return _SECRET_RE.sub("[segredo]", str(text or ""))


def _normalize_error(err: str) -> str:
    first = (_redact(err).splitlines() or [""])[0].strip().lower()
    return _LINE_NUM_RE.sub("", first)


def should_intervene(errors: List[str], *, repeat_threshold: int = 2) -> Optional[str]:
    """Retorna o motivo do travamento quando há suíte base quebrada, estagnação, laço ou erro repetido."""
    if not errors:
        return None
    for err in errors:
        low = (err or "").lower()
        if "suíte base já falha" in low:
            return "suíte base já falha antes da tarefa"
        if "sem progresso" in low:
            return "agente estagnou sem passar testes novos"
        if "laço detectado" in low:
            return "agente repetiu o mesmo comando em loop"
    counts: Dict[str, int] = {}
    for err in errors:
        key = _normalize_error(err)
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        if counts[key] >= max(1, repeat_threshold):
            return f"erro repetido {counts[key]}x: {key[:120]}"
    return None


def _fallback_advice(error: str) -> Dict[str, str]:
    low = (error or "").lower()
    if "suíte base já falha" in low:
        return {
            "action": "pause",
            "message": _redact("Suíte base já falha antes da tarefa; loop interrompido para corrigir a base primeiro."),
        }
    if "sem progresso" in low or "laço detectado" in low:
        return {
            "action": "escalate",
            "message": _redact("Agente estagnou/repetiu comando; subir degrau de modelo ou pausar tarefa."),
        }
    return {
        "action": "hint",
        "message": _redact(f"Erro recorrente: {(error or '').splitlines()[0][:160]}"),
    }


def make_ask_fn(
    project: Any,
    store: Any,
    agent_mod: Any,
    ask_helper: Callable[..., Any],
) -> Callable[[Dict[str, Any], List[Dict[str, Any]], str], Dict[str, str]]:
    """Cria o adaptador que consulta um modelo (via planner._ask) para classificar o erro e sugerir ação."""

    def _ask(task: Dict[str, Any], recent_events: List[Dict[str, Any]], error: str) -> Dict[str, str]:
        tail = [
            {"kind": e.get("kind"), "phase": e.get("phase"), "error": _redact(str(e.get("error") or e.get("reason") or ""))[:120]}
            for e in (recent_events or [])[-6:]
        ]
        prompt = (
            "Você é o Agente de Suporte do AutoDev. Classifique o travamento abaixo e responda SOMENTE JSON "
            '{"action": "hint"|"escalate"|"pause", "category": "<curta>", "message": "<1 linha clara em pt-BR>"}.\n'
            f"Tarefa: {task.get('id')} — {task.get('title')}\n"
            f"Erro atual: {_redact(error)[:600]}\n"
            f"Eventos recentes: {tail}"
        )

        def _validate(data: Dict[str, Any]) -> List[str]:
            errs: List[str] = []
            if data.get("action") not in _VALID_ACTIONS:
                errs.append("action inválida")
            if not str(data.get("message") or "").strip():
                errs.append("message vazia")
            return errs

        data, errs = ask_helper(project, store, agent_mod, prompt, "support", _validate, tries=1)
        if errs or not isinstance(data, dict):
            return _fallback_advice(error)
        cat = str(data.get("category") or "").strip()
        msg = str(data["message"]).strip()
        if cat:
            msg = f"[{cat}] {msg}"
        return {"action": str(data["action"]), "message": _redact(msg)[:240]}

    return _ask


def advise(
    task: Dict[str, Any],
    recent_events: List[Dict[str, Any]],
    error: str,
    *,
    ask_fn: Optional[Callable[[Dict[str, Any], List[Dict[str, Any]], str], Dict[str, str]]] = None,
) -> Dict[str, str]:
    """Decide `hint`, `escalate` ou `pause` para destravar a tarefa sem vazar segredos e sem falhar."""
    if ask_fn is not None:
        try:
            res = ask_fn(task, recent_events, _redact(error))
            if isinstance(res, dict) and res.get("action") in _VALID_ACTIONS and str(res.get("message") or "").strip():
                return {"action": str(res["action"]), "message": _redact(str(res["message"]))[:240]}
        except Exception:
            pass
    return _fallback_advice(error)
