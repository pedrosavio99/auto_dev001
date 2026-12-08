"""AGENTE SOBRE O OPENROUTER: mesmo laço de ferramentas do Groq (`groq_agent.run_loop`), com o rodízio e os limites do OpenRouter.

  - `provider.require_parameters`: só provedores que aceitam ferramentas (sem isso o roteador pode cair num que ignora `tools`);
  - 429: limite por minuto -> a chave espera o reset do cabeçalho e a chamada troca na hora; limite do DIA (grátis) -> espera até a virada (UTC);
    todas em espera -> resultado de cota (a política passa ao próximo motor);
  - 402 sem crédito e 401 recusada tiram a chave do rodízio; 502/503/408 e rede: tenta de novo e depois desiste como "rede";
  - erro que chega com HTTP 200 (provedor falhou depois de começar) é erro, não resposta; `usage.cost` vira o custo real da chamada."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from autodev.engines import base
from autodev.engines.groq import groq_agent, groqkeys
from autodev.engines.openrouter import orkeys

OUT_CAP = 8192


def _chat(messages: List[Dict[str, Any]], models: List[str], deadline: float, emit: Callable[[Dict], None]
          ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional["base.AgentResult"]]:
    tried: set = set()
    net_fail = 0
    t0 = time.time()
    model = models[0]
    while True:
        if base._STOP.is_set():
            return None, None, base.AgentResult(False, "", 0, error="interrompido pelo usuário")
        pick = orkeys.pick(tried)
        k = pick["key"]
        if k is None:
            wait = pick["wait"] or 3600
            why = "todas as chaves do OpenRouter estão em espera ou sem crédito" if orkeys.load()["keys"] else "nenhuma chave OpenRouter cadastrada"
            return None, None, groq_agent._quota(f"limite de uso (quota) esgotado: {why} (a primeira volta em {int(wait)}s)", t0, wait, 0)
        label = k.get("label") or k["id"]
        payload = {"model": model, "messages": messages, "tools": groq_agent.TOOLS, "tool_choice": "auto", "temperature": 0.2, "max_tokens": OUT_CAP,
                   "provider": {"require_parameters": True}}
        st, h, body = orkeys.http("POST", "/chat/completions", k["key"], payload, timeout=max(5.0, min(240.0, deadline - time.time())))
        data: Any = None
        if st == 200:
            try:
                data = json.loads(body)
            except ValueError:
                data = None
            err = data.get("error") if isinstance(data, dict) else None
            if err:                                            # o provedor falhou depois de começar: chega com 200
                st = int(err.get("code") or 502) if str(err.get("code") or "").isdigit() else 502
            else:
                try:
                    data["choices"][0]["message"]
                except (KeyError, IndexError, TypeError):
                    return None, None, base.AgentResult(False, "", 0, error="resposta inválida do OpenRouter: " + groqkeys.redact(body[:200]))
                u = data.get("usage") or {}
                cost = float(u.get("cost") or 0.0)
                orkeys.note_ok(k["id"], model, int(u.get("total_tokens", 0) or 0), cost)
                data["_model"], data["_key"], data["_cost"] = model, label, cost
                return data, None, None
        etxt = groqkeys.error_text(body, st)
        if st == 429:
            w = orkeys.cooldown(k["id"], orkeys.wait_429(h, body), etxt)
            tried.add(k["id"])
            emit({"tipo": "cota", "resumo": f"OpenRouter: {label} no limite (volta em ~{max(1, int(w // 60))} min) — trocando de chave"})
            continue
        if st == 402:
            orkeys.mark_broke(k["id"], "sem crédito (402)")
            tried.add(k["id"])
            emit({"tipo": "cota", "resumo": f"OpenRouter: {label} sem crédito (402) — tirada do rodízio"})
            continue
        if st == 401:
            orkeys.kill(k["id"], "o OpenRouter recusou a chave (401)")
            tried.add(k["id"])
            emit({"tipo": "erro", "resumo": f"OpenRouter: {label} foi recusada (401) — marcada como inválida"})
            continue
        if st == 400 and "tool" in (body or "").lower():
            return None, etxt, None
        if st == 0 or st >= 500 or st == 408:
            net_fail += 1
            if net_fail >= 3:
                return None, None, base.AgentResult(False, "", 0, error=f"openrouter: serviço/rede instável (erro {st or 'sem resposta'}): {etxt}",
                                                    quota=True, infra="rede", retry_after=30)
            groq_agent._sleep(min(2 * net_fail, 5))
            continue
        return None, None, base.AgentResult(False, "", 0, error=f"openrouter: erro {st}: {etxt}")


def call_openrouter(prompt: str, cwd: Path, model: str, timeout: int = 900, on_event: Optional[Callable[[Dict], None]] = None) -> "base.AgentResult":
    name = model.split(":", 1)[1] if model.startswith("or:") else model
    return groq_agent.run_loop(prompt, cwd, name, timeout, on_event, prefix="or:", label="openrouter", chat=_chat, pool=[name], keep_reasoning="reasoning")
