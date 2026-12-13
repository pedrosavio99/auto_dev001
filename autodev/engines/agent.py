"""PORTA ÚNICA DOS MOTORES: monta a cadeia de modelos (reservas, cota, Gemini desligado), escolhe quem responde e repete com política; e chama o `agy` em STREAMING (cada ferramenta e mensagem chegam ao vivo).
Um turno = um processo novo, sem memória: o contexto vem do pacote. Quem só precisa do resultado/tipos usa `base.py`; os motores (`groq/`, `deepseek/`, `sense/`, `claude/`) ficam em pastas."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from autodev.engines.base import (  # noqa: F401  (reexportados: `agent` continua sendo a porta pública; o estado vive na base)
    AgentResult,
    _ACTIVE,
    _LOCK,
    LOOP_LIMIT,
    _STOP,
    QUOTA_RE,
    MODEL_RE,
    NET_RE,
    classify_infra,
    retry_after_seconds,
    _DEFAULT_WAIT,
    _quota_result,
    _CTX,
    set_context,
    clear_context,
    get_context,
    COOL_MAX,
    _COOL,
    _COOL_AT,
    cool,
    cooling,
    clear_cooling,
    reset,
    kill_all,
)
from autodev.engines import base, pings
base.recovery_probe = pings.recovered_since        # ping ok solta modelo esfriado (a base não importa o ping: sem ciclo)


def _short(v, n: int) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "…"


def _summarize(ev: Dict) -> Optional[Dict]:
    """Evento cru do agy -> linha curta para o painel ao vivo."""
    kind = ev.get("event")
    if kind == "init":
        i = ev.get("init", {})
        return {"tipo": "inicio", "resumo": f"agente iniciado ({i.get('model')})"}
    if kind != "step_update":
        return None
    s = ev.get("step_update", {})
    st, typ = s.get("state"), s.get("step_type")
    if typ == "tool":
        info = s.get("tool_info", {}) or {}
        name = s.get("tool_name") or info.get("name") or "?"
        params = info.get("parameters", {}) or {}
        alvo = params.get("CommandLine") or params.get("Path") or params.get("AbsolutePath") or params.get("TargetFile") or params.get("Url") or params.get("Query") or params.get("DirectoryPath") or params
        if st == "ACTIVE":
            return {"tipo": "ferramenta", "ferramenta": name, "resumo": _short(alvo, 400), "estado": "rodando"}
        if st == "DONE":
            return {"tipo": "ferramenta", "ferramenta": name, "resumo": _short(alvo, 200), "estado": "feito",
                    "saida": _short(info.get("output", ""), 700), "seg": round(s.get("duration_seconds") or 0, 1)}
    if typ == "agent_response" and st == "DONE":
        u = s.get("usage") or {}
        step = int(u.get("total_tokens") or (u.get("input_tokens", 0) or 0) + (u.get("output_tokens", 0) or 0))
        return {"tipo": "pensamento", "resumo": f"modelo respondeu ({u.get('output_tokens', 0)} tokens, {round(s.get('duration_seconds') or 0, 1)}s)", "tokens": step}
    return None


def call_agy(prompt: str, cwd: Path, model: str, timeout: int = 900,
             on_event: Optional[Callable[[Dict], None]] = None) -> AgentResult:
    cmd = ["agy", "--output-format", "stream-json", "--dangerously-skip-permissions", "--model", model, "-p", prompt]
    t0 = time.time()
    last_err = ""
    for attempt in range(2):  # uma repetição só para falha transitória (rede, cota momentânea)
        if _STOP.is_set():
            return AgentResult(False, "", time.time() - t0, error="interrompido pelo usuário")
        try:
            p = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, start_new_session=True, bufsize=1)
        except FileNotFoundError:
            return AgentResult(False, "", 0, error="comando `agy` não encontrado no PATH")
        with _LOCK:
            _ACTIVE.append(p)
        errbuf: List[str] = []
        threading.Thread(target=lambda: errbuf.append(p.stderr.read()), daemon=True).start()
        timer = threading.Timer(timeout, lambda: os.killpg(p.pid, signal.SIGKILL))
        timer.start()
        result, tools, partial = None, 0, []
        last_sig, repeats, looped = None, 0, ""
        try:
            for line in p.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("event") == "result":
                    result = ev.get("result", {})
                s = ev.get("step_update", {})
                if s.get("text_delta"):
                    partial.append(s["text_delta"])
                if s.get("step_type") == "tool" and s.get("state") == "ACTIVE":
                    tools += 1
                brief = _summarize(ev)
                if brief and brief.get("estado") == "feito":       # VIGIA: mesmo comando, mesma saída, de novo e de novo = laço
                    sig = (brief.get("ferramenta"), brief.get("resumo"), brief.get("saida"))
                    repeats = repeats + 1 if sig == last_sig else 1
                    last_sig = sig
                    if repeats >= LOOP_LIMIT and not looped:
                        looped = f"laço detectado: {repeats}x o mesmo comando com a mesma saída ({_short(brief.get('resumo'), 90)})"
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            pass
                if brief and on_event:
                    try:
                        on_event(brief)
                    except Exception:
                        pass
            p.wait()
        finally:
            timer.cancel()
            for pipe in (p.stdout, p.stderr):
                try:
                    pipe.close()
                except Exception:
                    pass
            with _LOCK:
                if p in _ACTIVE:
                    _ACTIVE.remove(p)
        if _STOP.is_set():
            return AgentResult(False, "".join(partial), time.time() - t0, error="interrompido pelo usuário", tools=tools)
        if looped:
            if on_event:
                on_event({"tipo": "erro", "resumo": looped})
            return AgentResult(False, "".join(partial), time.time() - t0, error=looped, tools=tools)
        err = (errbuf[0] if errbuf else "").strip()
        if time.time() - t0 >= timeout:
            return AgentResult(False, "".join(partial), time.time() - t0, error=f"timeout de {timeout}s", tools=tools)
        if result is not None:
            if result.get("status") == "SUCCESS" or (result.get("status") is None and p.returncode == 0):
                txt = (result.get("response", "") or "").strip()
                if txt and on_event:
                    try:
                        on_event({"tipo": "resposta", "resumo": txt[:1200]})
                    except Exception:
                        pass
                return AgentResult(True, result.get("response", "") or "".join(partial), time.time() - t0,
                                   (result.get("usage") or {}).get("total_tokens", 0), tools=tools)
            last_err = f"status={result.get('status')} {result.get('error', '')}"[:300]
            if classify_infra(last_err):
                if on_event:
                    on_event({"tipo": "erro", "resumo": f"{classify_infra(last_err)} indisponível em {model}: {last_err[:160]}"})
                return _quota_result(last_err, t0, "".join(partial), tools)
        else:
            last_err = (err or f"saiu sem resultado (exit {p.returncode})")[-400:]
            if classify_infra(last_err) and not looped:
                if on_event:
                    on_event({"tipo": "erro", "resumo": f"{classify_infra(last_err)} indisponível em {model}: {last_err[:160]}"})
                return _quota_result(last_err, t0, "".join(partial), tools)
        if on_event:
            on_event({"tipo": "erro", "resumo": f"falha no agente (tentativa {attempt + 1}): {last_err[:200]}"})
        time.sleep(3)
    return AgentResult(False, "", time.time() - t0, error=last_err)


# ---- política de cota: troca de modelo + espera ----
# Quando um modelo fica sem cota, o trabalho NÃO morre: tenta os reservas (Claude -> Gemini e vice-versa) e,
# se todos estiverem sem cota, espera o reset (avisando ao vivo) em vez de desistir em silêncio.
FALLBACKS: Dict[str, List[str]] = {
    "claude": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
    "gemini-4": ["gemini-3.8-flash-high", "claude-sonnet-5-5-high"],
    "gemini-3": ["gemini-4-neon-high", "claude-sonnet-5-5-high"],
    "groq": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
    "sense": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
    "deepseek": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
    "or:": ["gemini-4-neon-high", "gemini-3.8-flash-high"],
}
MAX_QUOTA_WAIT = 3 * 3600
FREE_ROUNDS = 3             # voltas inteiras sem motor em que vale o prazo do provedor; depois a espera dobra
MAX_BACKOFF = 600


def quota_wait(waits: List[int], rounds: int) -> int:
    """Quanto esperar depois da volta `rounds` em que NENHUM motor respondeu. Sem o recuo, um 503 que persiste virava centenas de reenvios a cada 35 s."""
    base_wait = min(waits) + 5
    if rounds <= FREE_ROUNDS:
        return base_wait
    return max(base_wait, min(base_wait * 2 ** (rounds - FREE_ROUNDS), MAX_BACKOFF))


def model_chain(model: str) -> List[str]:
    chain = [model]
    for prefix, alts in FALLBACKS.items():
        if model.startswith(prefix):
            chain = [model] + [m for m in alts if m != model]
            break
    from autodev.engines.claude import claudemotor
    from autodev.engines.deepseek import deepseekkeys
    from autodev.engines.groq import groqkeys
    from autodev.engines.groq import groqbrain
    from autodev.engines.openrouter import orkeys
    from autodev.engines.sense import sensekeys  # DeepSeek (motor principal), SenseNova, OpenRouter e Groq entram na cadeia quando o dono ligou
    chain = claudemotor.shape_chain(chain, get_context().get("phase"))      # Claude de reserva: só se o dono ligou e há teto; senão sai
    live = [m for m in chain if not cooling(m)]
    out = orkeys.adjust_chain(sensekeys.adjust_chain(groqbrain.adjust_chain(deepseekkeys.adjust_chain(live or chain))))     # todos sem cota: mantém a cadeia inteira (a política espera o reset e tenta de novo)
    from autodev.engines import runopts
    return out if runopts.gemini_on() else _without_gemini(out, model, get_context().get("phase"))


def _without_gemini(chain: List[str], asked: str, phase: Optional[str]) -> List[str]:
    """Assinatura cancelada: nenhum `gemini-*` é chamado, nem como pedido nem como reserva. Porta ÚNICA de saída da cadeia: com o DeepSeek sem
    saldo, o atalho "não sobrou ninguém, devolve a cadeia toda" trazia o Gemini de volta antes de cada passo."""
    from autodev.engines.claude import claudemotor
    from autodev.engines.deepseek import deepseekkeys
    from autodev.engines.groq import groqkeys
    from autodev.engines.groq import groqbrain
    from autodev.engines.openrouter import orkeys
    from autodev.engines.sense import sensekeys
    alive = [m for m in chain if not m.startswith("gemini")]
    if not claudemotor.is_claude(asked):
        alive.sort(key=claudemotor.is_claude)                 # o Claude entrou como reserva: continua DEPOIS dos motores baratos
    if alive:
        return alive
    if claudemotor.usable(phase)[0]:
        return [claudemotor._name(claudemotor._effort(phase))]
    out = []                                                  # todos em espera: devolve os motores ligados e a política aguarda
    for mod, prefix in ((deepseekkeys, "deepseek:"), (sensekeys, "sense:"), (orkeys, "or:"), (groqkeys, "groq:")):
        c = mod.load()
        if c.get("enabled") and c.get("keys"):
            out.append(prefix + (c["models"]["flash"] if prefix == "deepseek:" else c["model"]))
    return out


def head(model: str) -> str:
    """Quem responde DE VERDADE quando a escada pede `model` agora (o 1º da cadeia): o degrau `gemini-*` desligado vira outro motor."""
    chain = model_chain(model)
    return chain[0] if chain else model


def dedupe_ladder(ladder: List[str], who: Callable[[str], str], spare: Optional[str]) -> List[str]:
    """Escada sem falso escalonamento: um degrau que cai no MESMO modelo real de um degrau anterior vira `spare` (o reserva forte), se houver e
    ainda não estiver na escada; sem reserva, fica como estava (as tentativas extras ainda levam o erro anterior)."""
    out: List[str] = []
    heads = set()
    for m in ladder:
        h = who(m)
        if h in heads and spare and spare not in ladder and spare not in out:
            m, h = spare, who(spare) or spare
        heads.add(h)
        out.append(m)
    return out


def shown(model: str) -> str:
    """Nome para a tela ANTES da resposta: o degrau `gemini-*` da escada, com a assinatura desligada, não é quem vai responder."""
    from autodev.engines import runopts
    return "" if str(model).startswith("gemini") and not runopts.gemini_on() else model


def call_model(prompt: str, cwd: Path, model: str, timeout: int = 900,
               on_event: Optional[Callable[[Dict], None]] = None) -> AgentResult:
    """`claude-*` roda no Claude Code desta máquina; `deepseek:`/`groq:`/`sense:` no laço próprio sobre a API do provedor; o resto, no `agy`."""
    if model.startswith("claude"):
        from autodev.engines.claude import claude_agent
        return claude_agent.call_claude(prompt, cwd, model, timeout, on_event)
    if model.startswith("deepseek:"):
        from autodev.engines.deepseek import deepseek_agent
        return deepseek_agent.call_deepseek(prompt, cwd, model, timeout, on_event)
    if model.startswith("or:"):
        from autodev.engines.openrouter import or_agent
        return or_agent.call_openrouter(prompt, cwd, model, timeout, on_event)
    if model.startswith("sense:"):
        from autodev.engines.sense import sense_agent
        return sense_agent.call_sense(prompt, cwd, model, timeout, on_event)
    if model.startswith("groq:"):
        from autodev.engines.groq import groq_agent
        return groq_agent.call_groq(prompt, cwd, model, timeout, on_event)
    return call_agy(prompt, cwd, model, timeout, on_event)


def last_resort(chain: List[str]) -> List[str]:
    """Voltas seguidas sem nenhum motor barato: o Claude, se o dono ligou e há teto, assume o código. Teste e pesquisa nunca ficam com ele."""
    from autodev.engines.claude import claudemotor
    phase = get_context().get("phase")
    if phase not in claudemotor.EXECUTORS or any(claudemotor.is_claude(m) for m in chain) or not claudemotor.usable(phase)[0]:
        return chain
    name = claudemotor._name(claudemotor._effort(phase))
    return chain if cooling(name) else chain + [name]


def call_with_policy(prompt: str, cwd: Path, model: str, timeout: int = 900,
                     on_event: Optional[Callable[[Dict], None]] = None) -> AgentResult:
    emit = (lambda e: on_event(e) if on_event else None)
    t0 = time.time()
    _CTX.v = {**get_context(), "chars": len(prompt)}        # tamanho do pedido: trabalho pequeno vai primeiro para os motores gratuitos
    rounds = 0
    while True:
        chain, waits, last = model_chain(model), [], None
        if rounds >= FREE_ROUNDS:
            chain = last_resort(chain)
        if not chain:                                           # nenhum motor configurado/livre: é ambiente (espera), nunca culpa da tarefa
            waits, last = [300], AgentResult(False, "", 0.0, error="nenhum motor disponível agora: confira as chaves em Motores", quota=True, infra="quota")
        for i, m in enumerate(chain):
            def tag(e: Dict, _m: str = m) -> None:            # a tela mostra o modelo que de fato respondeu (não o pedido), inclusive após trocas
                if on_event:
                    on_event({**e, "modelo": e.get("modelo") or _m})
            r = call_model(prompt, cwd, m, timeout, tag if on_event else None)
            r.model = r.model or m                  # o Groq informa o modelo que de fato respondeu
            if r.quota and r.infra == "quota":
                cool(m, r.retry_after or 300)
            if m.startswith("claude"):
                from autodev.engines.claude import claudemotor
                if r.quota and r.infra == "quota":
                    claudemotor.mark_cool(min(r.retry_after or 300, COOL_MAX))
                elif r.ok:
                    claudemotor.clear_cool()
                claudemotor.note(m, r.tokens, get_context().get("phase"), r.ok)     # base do teto diário
            if r.ok or not r.quota:
                if r.ok and i > 0:
                    emit({"tipo": "cota", "resumo": f"respondeu com {m} (cota esgotada em {chain[0]})"})
                return r
            last = r
            waits.append(r.retry_after or 300)
            nxt = chain[i + 1] if i + 1 < len(chain) else None
            why = {"quota": "cota esgotada", "modelo": "modelo indisponível", "rede": "serviço/rede instável"}.get(r.infra, "indisponível")
            emit({"tipo": "cota", "resumo": f"{why} em {m}" + (f" — tentando {nxt}" if nxt else "")})
        rounds += 1
        wait = quota_wait(waits, rounds)
        if _STOP.is_set() or time.time() - t0 + wait > MAX_QUOTA_WAIT:
            return last
        emit({"tipo": "cota", "resumo": f"todos os modelos indisponíveis (cota/rede) — retomo sozinho em {wait // 60}min{wait % 60:02d}s", "espera": wait})
        end = time.time() + wait
        while time.time() < end and not _STOP.is_set():
            time.sleep(min(1.0, max(0.0, end - time.time())))
        if _STOP.is_set():
            return last


# Ponto de troca para testes: o runner chama sempre `agent.run(...)`.
run: Callable[..., AgentResult] = call_with_policy
