"""AGENTE SOBRE O SENSENOVA: mesmo laço de ferramentas do Groq (`groq_agent.run_loop`), com a escolha de chave/pool do SenseNova.

  - cada chamada usa o melhor par chave x modelo (`sensekeys.pick`): modelo mais forte primeiro, chave que menos gastou na janela de 5 h;
  - cota (429/402, ou 400/403 que fala de cota): o POOL daquela chave entra em espera e a chamada troca na hora para outra chave/pool
    (o pool "lite" segue livre quando o "geral" acaba, e vice-versa); todas em espera -> resultado de cota (a política passa ao próximo motor);
  - 401: chave marcada inválida; modelo inexistente na conta: sai da rotação por 1 h;
  - modelo fora do ar no servidor (503 repetido): TODAS as chaves passam ao outro modelo por 5 min, depois o preferido volta a ser tentado;
  - o modelo é de raciocínio: parte do limite de saída vira pensamento, por isso `OUT_CAP` é alto; resposta cortada sem texto é tratada no laço."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from autodev.engines import base
from autodev.engines.groq import groq_agent, groqbrain, groqkeys
from autodev.engines.sense import sensekeys

OUT_CAP = 16000
LITE_OUT_CAP = 8000     # o lite divaga até o teto; medido (A/B, 20 pares): mesmo acerto com 24% menos tokens
BUILD_TIME = 1.5               # implementar com este motor é lento (mediana medida: 765 s de um teto de 900 s) e grátis: ganha mais tempo


def _chat(messages: List[Dict[str, Any]], models: List[str], deadline: float, emit: Callable[[Dict], None]
          ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional["base.AgentResult"]]:
    tried: set = set()
    net_fail = 0
    server_fail: Dict[str, int] = {}
    t0 = time.time()
    est = groqbrain.estimate_tokens(len(json.dumps(messages, ensure_ascii=False)))
    while True:
        if base._STOP.is_set():
            return None, None, base.AgentResult(False, "", 0, error="interrompido pelo usuário")
        pick = sensekeys.pick(models, tried, est=est)
        k = pick["key"]
        if k is None:
            wait = pick["wait"] or sensekeys.soonest() or 3600
            why = "todas as chaves/pools do SenseNova estão em espera" if sensekeys.load()["keys"] else "nenhuma chave SenseNova cadastrada"
            return None, None, groq_agent._quota(f"limite de uso (quota) esgotado: {why} (o primeiro volta em {int(wait)}s)", t0, wait, 0)
        model = pick["model"]
        label = k.get("label") or k["id"]
        payload = {"model": model, "messages": messages, "tools": groq_agent.TOOLS, "tool_choice": "auto", "temperature": 0.2, "max_tokens": LITE_OUT_CAP if sensekeys.pool_of(model) == "lite" else OUT_CAP}
        st, h, body = sensekeys.http("POST", "/chat/completions", k["key"], payload, timeout=max(5.0, min(240.0, deadline - time.time())))
        if st == 200:
            try:
                data = json.loads(body)
                data["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError):
                return None, None, base.AgentResult(False, "", 0, error="resposta inválida do SenseNova: " + groqkeys.redact(body[:200]))
            sensekeys.note_ok(k["id"], model, int((data.get("usage") or {}).get("total_tokens", 0) or 0))
            data["_model"], data["_key"] = model, label
            return data, None, None
        if sensekeys.quota_like(st, body):
            w = sensekeys.cooldown(k["id"], model, groqkeys.wait_seconds(h, body, 0) or None, groqkeys.error_text(body, st))
            tried.update((k["id"], m) for m in models if sensekeys.pool_of(m) == sensekeys.pool_of(model))
            emit({"tipo": "cota", "resumo": f"SenseNova: {label} sem cota no pool {sensekeys.pool_of(model)} (volta em ~{int(w // 60)} min) — trocando para o próximo par chave/modelo"})
            continue
        if st == 401:
            sensekeys.kill(k["id"], "o SenseNova recusou a chave (401)")
            tried.update((k["id"], m) for m in models)
            emit({"tipo": "erro", "resumo": f"SenseNova: {label} foi recusada (401) — marcada como inválida"})
            continue
        if st == 404 or (st == 400 and re.search(r"model.{0,60}(not found|does not exist|not supported)|model_not_found", body, re.I)):
            sensekeys.mark_model_bad(k["id"], model, sensekeys.BAD_MODEL_S, groqkeys.error_text(body, st))
            tried.add((k["id"], model))
            emit({"tipo": "erro", "resumo": f"SenseNova: o modelo {model} não está disponível na chave {label} — usando o próximo"})
            continue
        if st == 400 and re.search(r"tool|function|argument", body, re.I):
            return None, groqkeys.error_text(body, st), None
        if st >= 500:
            server_fail[model] = server_fail.get(model, 0) + 1
            spare = [m for m in models if m != model and m not in sensekeys.down_models()]
            if server_fail[model] >= 2 and spare:           # o modelo está fora no servidor: trocar de chave não adianta, trocar de modelo sim
                sensekeys.mark_down(model, groqkeys.error_text(body, st))
                net_fail = 0
                emit({"tipo": "cota", "resumo": f"SenseNova: {model} fora do ar ({st}) — usando {spare[0]} por {sensekeys.OUTAGE_S // 60} min e depois tento de novo"})
                continue
        if st == 0 or st >= 500 or st == 403:
            net_fail += 1
            if net_fail >= 3:
                msg = f"sensenova: serviço/rede instável ({st or 'sem resposta'}): {groqkeys.error_text(body, st)}"
                return None, None, base.AgentResult(False, "", 0, error=msg, quota=True, infra="rede", retry_after=30)
            groq_agent._sleep(min(2 * net_fail, 5))
            continue
        return None, None, base.AgentResult(False, "", 0, error=f"sensenova: erro {st}: {groqkeys.error_text(body, st)}")


def call_sense(prompt: str, cwd: Path, model: str, timeout: int = 900, on_event: Optional[Callable[[Dict], None]] = None) -> "base.AgentResult":
    name = model.split(":", 1)[1] if model.startswith("sense:") else model
    pool = [name] + [m for m in sensekeys.load()["models"] if m != name]            # o preferido primeiro; os demais, reserva em OUTRO pool
    if base.get_context().get("phase") in ("builder", "repairer"):
        timeout = int(timeout * BUILD_TIME)
    return groq_agent.run_loop(prompt, cwd, name, timeout, on_event, prefix="sense:", label="sensenova", chat=_chat, pool=pool, keep_reasoning="reasoning")
