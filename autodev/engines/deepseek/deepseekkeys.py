"""DEEPSEEK: o motor principal (a assinatura do Gemini foi cancelada). Diferente do Gemini/SenseNova, aqui NÃO há cota por janela: é SALDO em dólar,
pago por token. Por isso o código mede dinheiro, não "créditos":

Fatos medidos na API real (api.deepseek.com, nov/2026) e na documentação oficial:
  - compatível com a API OpenAI (`/chat/completions`, chamada de ferramentas funciona, inclusive no modo de raciocínio). `GET /models` lista os
    modelos; `GET /user/balance` devolve o SALDO real (de graça, sem gastar token): é a "cota" verificável (ping sem custo).
  - dois modelos: `deepseek-flash` (V4.1 Flash, barato: US$ 0,30 / 1M de entrada, 1,20 / 1M de saída) e `deepseek-v4-pro` (US$ 1,32 / 3,96).
    Contexto de 1M de tokens. Entrada que acerta o CACHE de prefixo custa ~50x menos (flash 0,006; pro 0,044). Fora do horário de pico (seg-sex
    01-04 e 06-10 UTC) tudo custa metade.
  - o uso vem em `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`; o cache é por PREFIXO automático: por isso o prompt de sistema e a lista
    de ferramentas são fixos, o histórico só cresce no fim e nunca é reescrito (ver `deepseek_agent`).
  - limite = concorrência por CONTA (429 quando passa); saldo zerado = 402 (`Insufficient Balance`); 401 = chave inválida.
  - modo de raciocínio: `reasoning_content` precisa voltar inteiro nas chamadas seguintes quando há ferramentas (senão 400).
Arquivos: `~/.autodev/deepseek.json` (600, fora do git: chaves, liga/desliga, modelos) e `~/.autodev/deepseek_state.json` (saldo, gasto por dia).
Chave nunca vai para log, evento ou tela (só mascarada: sk-…ab12)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from autodev.core.project import home
from autodev.engines.groq import groqkeys

KEY_RE = re.compile(r"sk-[0-9a-f]{32}")                 # o SenseNova usa sk- + letras maiúsculas/minúsculas: a chave hexadecimal minúscula é do DeepSeek
FIND_RE = re.compile(r"(?<![A-Za-z0-9])sk-[0-9a-f]{32}(?![A-Za-z0-9])")
MODEL_RE = re.compile(r"[\w./:\-]{3,80}")
DEFAULT_MODELS = {"flash": "deepseek-flash", "pro": "deepseek-v4-pro"}
PRICES = {  # US$ por 1M de tokens, horário de PICO: (entrada com cache, entrada sem cache, saída). Fora do pico = metade.
    "deepseek-flash": (0.006, 0.30, 1.20),
    "deepseek-v4-pro": (0.044, 1.32, 3.96),
}
MIN_BALANCE = 0.02              # abaixo disso o saldo "não comporta" mais um turno: o motor sai da cadeia até recarregar
BALANCE_EVERY = 55              # confere o saldo (chamada GRÁTIS, sem token) a cada minuto: recarga é reconhecida em até ~1 min
OUT_CAP = 48000                 # tokens de saída por chamada (raciocínio incluído): teto contra uma geração descontrolada
CONCURRENCY_WAIT = (2, 5, 12)   # 429 = concorrência da conta: espera curta e tenta de novo antes de passar a vez
EFFORT = {"researcher": "low"}  # esforço de raciocínio por fase (as demais usam "high"); tentativas tardias com o modelo forte vão a "max"


def base_url() -> str:
    return os.environ.get("AUTODEV_DEEPSEEK_BASE", "https://api.deepseek.com").rstrip("/")


def cfg_file() -> Path:
    return home() / "deepseek.json"


def state_file() -> Path:
    return home() / "deepseek_state.json"


def mask(key: str) -> str:
    return "sk-…" + key[-4:]


def key_id(key: str) -> str:
    return "d" + hashlib.sha256(key.encode()).hexdigest()[:8]


def is_deepseek_key(text: str) -> bool:
    return bool(KEY_RE.fullmatch(text or ""))


# ---------------- configuração ----------------
def load() -> Dict[str, Any]:
    try:
        d = json.loads(cfg_file().read_text())
    except (OSError, ValueError):
        d = {}
    keys = [k for k in d.get("keys", []) if isinstance(k, dict) and isinstance(k.get("key"), str) and KEY_RE.fullmatch(k["key"])]
    raw = d.get("models") if isinstance(d.get("models"), dict) else {}
    models = {t: (raw.get(t) if isinstance(raw.get(t), str) and MODEL_RE.fullmatch(raw.get(t)) else DEFAULT_MODELS[t]) for t in DEFAULT_MODELS}
    return {"enabled": bool(d.get("enabled", False)), "use": d.get("use") if d.get("use") in ("primary", "fallback") else "primary", "models": models,
            "keys": [{"id": key_id(k["key"]), "key": k["key"], "label": str(k.get("label") or "")[:40], "added": k.get("added", 0)} for k in keys]}


def save(d: Dict[str, Any]) -> None:
    groqkeys._write_private(cfg_file(), {"enabled": d["enabled"], "use": d["use"], "models": d["models"],
                                         "keys": [{"key": k["key"], "label": k.get("label", ""), "added": k.get("added", 0)} for k in d["keys"]]})


def add_keys(text: str) -> Dict[str, Any]:
    """Aceita texto colado com várias chaves. Liga o provedor sozinho na primeira chave."""
    found = FIND_RE.findall(text or "")
    d = load()
    have = {k["key"] for k in d["keys"]}
    added = dup = 0
    for k in dict.fromkeys(found):
        if k in have:
            dup += 1
            continue
        d["keys"].append({"id": key_id(k), "key": k, "label": f"deepseek {len(d['keys']) + 1}", "added": time.time()})
        added += 1
    if added:
        if len(d["keys"]) == added:
            d["enabled"] = True
        save(d)
    return {"added": added, "duplicadas": dup, "encontradas": len(found)}


def remove_key(kid: str) -> bool:
    d = load()
    n = len(d["keys"])
    d["keys"] = [k for k in d["keys"] if k["id"] != kid]
    if len(d["keys"]) == n:
        return False
    save(d)
    groqkeys._state_update(lambda s: s.get("keys", {}).pop(kid, None), state_file())
    return True


def set_options(enabled: Optional[bool] = None, use: Optional[str] = None, models: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    d = load()
    if enabled is not None:
        d["enabled"] = bool(enabled)
    if use is not None:
        if use not in ("primary", "fallback"):
            raise ValueError("modo inválido (use 'primary' ou 'fallback')")
        d["use"] = use
    if models is not None:
        for t, m in models.items():
            if t not in DEFAULT_MODELS or not isinstance(m, str) or not MODEL_RE.fullmatch(m.strip()):
                raise ValueError("modelos inválidos (flash e pro, sem espaços)")
            d["models"][t] = m.strip()
    save(d)
    return d


# ---------------- estado: saldo e gasto ----------------
def _upd(fn):
    return groqkeys._state_update(fn, state_file())


def state() -> Dict[str, Any]:
    try:
        s = json.loads(state_file().read_text())
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def _day(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def is_peak(now: Optional[float] = None) -> bool:
    """Horário de pico (preço cheio): segunda a sexta, 01-04 e 06-10 UTC. Feriados chineses não são considerados (o custo mostrado é um teto)."""
    t = datetime.fromtimestamp(now or time.time(), timezone.utc)
    return t.weekday() < 5 and (1 <= t.hour < 4 or 6 <= t.hour < 10)


def cost_of(model: str, usage: Dict[str, Any], now: Optional[float] = None) -> float:
    """US$ de uma resposta, pela tabela oficial (cache acertado, cache perdido, saída; metade fora do pico)."""
    hit_p, miss_p, out_p = PRICES.get(model, PRICES["deepseek-v4-pro" if "pro" in model else "deepseek-flash"])
    hit = int(usage.get("prompt_cache_hit_tokens") or 0)
    miss = usage.get("prompt_cache_miss_tokens")
    miss = int(miss if miss is not None else max(0, int(usage.get("prompt_tokens") or 0) - hit))
    out = int(usage.get("completion_tokens") or 0)
    usd = (hit * hit_p + miss * miss_p + out * out_p) / 1e6
    return usd * (1.0 if is_peak(now) else 0.5)


def note_ok(kid: str, model: str, usage: Dict[str, Any], now: Optional[float] = None, phase: Optional[str] = None) -> float:
    now = now or time.time()
    usd = cost_of(model, usage, now)
    hit = int(usage.get("prompt_cache_hit_tokens") or 0)
    miss = int(usage.get("prompt_cache_miss_tokens") or 0)
    out = int(usage.get("completion_tokens") or 0)

    def f(s: Dict[str, Any]) -> None:
        e = s.setdefault("keys", {}).setdefault(kid, {})
        e["uses"], e["dead"], e["broke"], e["last_error"], e["fails"] = e.get("uses", 0) + 1, False, False, "", 0
        e["cool_until"] = 0
        if isinstance(e.get("balance"), (int, float)):
            e["balance"] = max(0.0, e["balance"] - usd)                    # estimativa até a próxima conferência real
        days = s.setdefault("days", {})
        d = days.setdefault(_day(now), {"usd": 0.0, "hit": 0, "miss": 0, "out": 0, "calls": 0, "models": {}})
        d["usd"] += usd; d["hit"] += hit; d["miss"] += miss; d["out"] += out; d["calls"] += 1
        d["models"][model] = round(d["models"].get(model, 0.0) + usd, 6)
        ph = d.setdefault("phases", {})
        ph[phase or "?"] = round(ph.get(phase or "?", 0.0) + usd, 6)
        for old in sorted(days)[:-21]:
            days.pop(old, None)
    _upd(f)
    return usd


def set_balance(kid: str, usd: float, now: Optional[float] = None) -> None:
    def f(s: Dict[str, Any]) -> None:
        e = s.setdefault("keys", {}).setdefault(kid, {})
        old = e.get("balance")
        if isinstance(old, (int, float)) and usd > old + 0.05:            # o saldo SUBIU além do que o gasto explica: o dono recarregou
            e["topup"] = {"t": now or time.time(), "usd": round(usd - old, 2)}
        e.update(balance=float(usd), balance_at=now or time.time(), broke=usd < MIN_BALANCE, dead=False)
    _upd(f)


def cooldown(kid: str, seconds: float, reason: str) -> None:
    _upd(lambda s: s.setdefault("keys", {}).setdefault(kid, {}).update(cool_until=time.time() + seconds, last_error=groqkeys.redact(reason)[:200]))


def kill(kid: str, reason: str) -> None:
    _upd(lambda s: s.setdefault("keys", {}).setdefault(kid, {}).update(dead=True, last_error=groqkeys.redact(reason)[:200]))


def mark_broke(kid: str, reason: str) -> None:
    _upd(lambda s: s.setdefault("keys", {}).setdefault(kid, {}).update(broke=True, balance=0.0, balance_at=time.time(), last_error=groqkeys.redact(reason)[:200]))


def _usable(e: Dict[str, Any], now: float) -> bool:
    return not e.get("dead") and not e.get("broke") and e.get("cool_until", 0) <= now


def pick(now: Optional[float] = None, exclude: Optional[set] = None) -> Dict[str, Any]:
    """Chave com saldo e fora de espera: a de MAIOR saldo conhecido (esvazia por igual); saldo desconhecido conta como folga."""
    now = now or time.time()
    s = state().get("keys", {})
    exclude = exclude or set()
    ok = [(-(s.get(k["id"], {}).get("balance") if isinstance(s.get(k["id"], {}).get("balance"), (int, float)) else 1e9), k["added"], k)
          for k in load()["keys"] if k["id"] not in exclude and _usable(s.get(k["id"], {}), now)]
    if ok:
        return {"key": min(ok, key=lambda x: x[:2])[2], "wait": 0.0}
    waits = [max(0.0, s.get(k["id"], {}).get("cool_until", 0) - now) for k in load()["keys"]
             if not s.get(k["id"], {}).get("dead") and not s.get(k["id"], {}).get("broke") and k["id"] not in exclude]
    return {"key": None, "wait": min(waits) if waits else 0.0}


def available() -> bool:
    d, s = load(), state().get("keys", {})
    return d["enabled"] and any(not s.get(k["id"], {}).get("dead") and not s.get(k["id"], {}).get("broke") for k in d["keys"])


def soonest(now: Optional[float] = None) -> Optional[float]:
    now = now or time.time()
    s = state().get("keys", {})
    w = [max(0.0, s.get(k["id"], {}).get("cool_until", 0) - now) for k in load()["keys"] if not s.get(k["id"], {}).get("dead") and not s.get(k["id"], {}).get("broke")]
    return min(w) if w else None


# ---------------- tiers, esforço e cadeia ----------------
FLASH_FIRST = ("plan_turn", "assess_turn", "destilar_turn", "requisitos_turn")      # trabalho de leitura/verificação: o Flash (5-7x mais barato) tenta primeiro
BUDGET = {"plan_turn": 0.20, "assess_turn": 0.25, "triage_turn": 0.20, "analise": 0.20, "destilar_turn": 0.05, "requisitos_turn": 0.06,
          "builder": 0.15, "repairer": 0.15, "tester": 0.08, "researcher": 0.10}      # US$ por chamada: aos 80% o modelo é mandado fechar, aos 125% a chamada é cortada
DEFAULT_BUDGET = 0.15


def budget_for(phase: Optional[str]) -> float:
    return BUDGET.get(phase or "", DEFAULT_BUDGET)


def tier_of(model: str, phase: Optional[str], attempt: int = 1) -> str:
    """Flash ou Pro? Executar (teste/código/pesquisa) e LER/VERIFICAR (planejar, avaliar, destilar) começam no Flash; o Pro entra no julgamento (triar),
    nas tentativas seguintes de uma chamada recusada e quando a memória de acertos mostra que o Flash sai mais caro até acertar naquela fase."""
    m = (model or "").lower()
    if phase in FLASH_FIRST and attempt <= 1 and not m.startswith("claude"):
        from autodev.engines import modelmem
        f, p = "deepseek:" + model_for_tier("flash"), "deepseek:" + model_for_tier("pro")
        d = modelmem.load()
        if modelmem.chance(f, phase, None, d)[1] >= modelmem.MIN_SAMPLES and modelmem.chance(p, phase, None, d)[1] >= modelmem.MIN_SAMPLES \
                and modelmem.expected_cost(f, phase, None, d) > modelmem.expected_cost(p, phase, None, d):
            return "pro"
        return "flash"
    if phase is None or m.startswith("claude") or "gemini-4" in m or "neon" in m or "pro" in m:
        return "pro"
    return "flash"


def model_for_tier(tier: str) -> str:
    return load()["models"]["pro" if tier == "pro" else "flash"]


def effort_for(phase: Optional[str], tier: str, attempt: int = 1) -> str:
    if tier == "pro" and phase in ("builder", "repairer", "tester") and attempt >= 3:
        return "max"
    return EFFORT.get(phase or "", "high")


def adjust_chain(chain: List[str]) -> List[str]:
    """Põe o DeepSeek na cadeia. 'primary' (padrão): na frente (o degrau fraco do pedido vira deepseek-flash, o forte vira deepseek-v4-pro); o
    Claude que o dono ligou continua na frente das decisões. O Gemini sai da cadeia quando está desligado (`runopts.gemini_on`)."""
    if not chain:
        return chain
    from autodev.engines import base
    from autodev.engines import runopts
    gem_on = runopts.gemini_on()
    if not available():
        rest = [m for m in chain if gem_on or not m.startswith("gemini")]
        return rest or chain
    if any(m.startswith("deepseek:") for m in chain):
        return chain
    ctx = base.get_context()
    head = chain[0]
    tier = tier_of(head, ctx.get("phase"), int(ctx.get("attempt") or 1))
    ds = "deepseek:" + model_for_tier(tier)
    rest = [m for m in chain if gem_on or not m.startswith("gemini")]
    if load()["use"] == "fallback":
        i = next((j for j, m in enumerate(rest) if m.startswith(("sense:", "groq:"))), len(rest))
        return rest[:i] + [ds] + rest[i:]
    if head.startswith("claude") and rest and rest[0] == head:
        return [head, ds] + rest[1:]
    return [ds] + rest


def identity(model: str, phase: Optional[str]) -> str:
    """Qual modelo de fato responderia a este degrau da escada? (para a memória de acertos; sem efeito colateral)"""
    from autodev.engines import runopts
    if not available() or load()["use"] != "primary" or model.startswith(("deepseek:", "sense:", "groq:", "or:")):
        return model
    if model.startswith("claude"):
        return model
    return "deepseek:" + model_for_tier(tier_of(model, phase))


# ---------------- tela ----------------
def _spend(s: Dict[str, Any], days: int, now: float) -> Dict[str, float]:
    ds = [s.get("days", {}).get(_day(now - i * 86400)) for i in range(days)]
    ds = [d for d in ds if d]
    hit, miss = sum(d["hit"] for d in ds), sum(d["miss"] for d in ds)
    return {"usd": round(sum(d["usd"] for d in ds), 4), "calls": sum(d["calls"] for d in ds), "out": sum(d["out"] for d in ds),
            "cache_pct": round(100 * hit / (hit + miss), 1) if hit + miss else 0.0}


def view(now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    d, s = load(), state()
    keys = []
    for k in d["keys"]:
        e = s.get("keys", {}).get(k["id"], {})
        status = "invalida" if e.get("dead") else "sem_saldo" if e.get("broke") else "espera" if e.get("cool_until", 0) > now else "ok"
        keys.append({"id": k["id"], "label": k["label"], "mask": mask(k["key"]), "status": status, "espera": max(0, int(e.get("cool_until", 0) - now)),
                     "saldo": e.get("balance"), "recarga": e.get("topup"), "saldo_ha_s": int(now - e["balance_at"]) if e.get("balance_at") else None,
                     "erro": e.get("last_error", ""), "usos": e.get("uses", 0)})
    bal = [k["saldo"] for k in keys if isinstance(k["saldo"], (int, float))]
    hoje, sete = _spend(s, 1, now), _spend(s, 7, now)
    active = [s["days"][x]["usd"] for x in sorted(s.get("days", {}))[-3:]] if s.get("days") else []
    per_day = sum(active) / len(active) if active else 0.0
    return {"enabled": d["enabled"], "use": d["use"], "models": d["models"], "keys": keys, "arquivo": str(cfg_file()), "now": now, "pico": is_peak(now),
            "por_fase": {k: round(v, 4) for k, v in sorted((s.get("days", {}).get(_day(now), {}).get("phases") or {}).items(), key=lambda kv: -kv[1])},
            "saldo": round(sum(bal), 4) if bal else None, "gasto_hoje": hoje, "gasto_7d": sete,
            "dias_restantes": round(sum(bal) / per_day, 1) if bal and per_day > 0 else None, "precos": PRICES, "base": base_url()}


# ---------------- HTTP ----------------
def http(method: str, path: str, key: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 60) -> Tuple[int, Dict[str, str], str]:
    return groqkeys.http(method, path, key, payload, timeout, base=base_url())


def fetch_balance(kid: str) -> Dict[str, Any]:
    """GET /user/balance: de graça, sem gastar token. Atualiza saldo, 'sem saldo' e chave inválida. É o ping do DeepSeek."""
    k = next((x for x in load()["keys"] if x["id"] == kid), None)
    if not k:
        return {"ok": False, "erro": "chave não encontrada"}
    st, _, body = http("GET", "/user/balance", k["key"], timeout=20)
    if st == 401:
        kill(kid, "o DeepSeek recusou a chave (401)")
        return {"ok": False, "status": "invalida", "erro": "chave recusada (401)"}
    if st != 200:
        return {"ok": False, "status": "erro", "erro": f"{st or 'sem resposta'}: {groqkeys.error_text(body, st)}"}
    try:
        infos = json.loads(body).get("balance_infos") or []
        usd = sum(float(i.get("total_balance") or 0) for i in infos if i.get("currency", "USD") == "USD")
    except (ValueError, TypeError, AttributeError):
        return {"ok": False, "status": "erro", "erro": "resposta de saldo inválida"}
    set_balance(kid, usd)
    return {"ok": usd >= MIN_BALANCE, "status": "ok" if usd >= MIN_BALANCE else "sem_saldo", "saldo": usd, "t": time.time()}


def refresh_balances(force: bool = False, now: Optional[float] = None) -> Dict[str, Any]:
    """Confere o saldo das chaves (grátis). Sem `force`: só as que passaram de BALANCE_EVERY, estão sem saldo/em espera ou nunca foram vistas."""
    now = now or time.time()
    out: Dict[str, Any] = {}
    s = state().get("keys", {})
    for k in load()["keys"]:
        e = s.get(k["id"], {})
        stale = now - e.get("balance_at", 0) >= BALANCE_EVERY or e.get("broke") or e.get("dead") or e.get("cool_until", 0) > now
        if force or stale:
            out["deepseek:" + k["id"]] = {**fetch_balance(k["id"]), "label": k["label"]}
    return out


def test_key(kid: str) -> Dict[str, Any]:
    """Saldo + uma chamada mínima em cada modelo (alguns centésimos de centavo)."""
    k = next((x for x in load()["keys"] if x["id"] == kid), None)
    if not k:
        return {"ok": False, "erro": "chave não encontrada"}
    b = fetch_balance(kid)
    if b.get("status") == "invalida":
        return {"ok": False, "erro": b["erro"], "saldo": None}
    res: Dict[str, Any] = {}
    spent = 0.0
    for tier, m in load()["models"].items():
        t0 = time.time()
        st, _, body = http("POST", "/chat/completions", k["key"], {"model": m, "messages": [{"role": "user", "content": "Responda apenas: ok"}], "max_tokens": 300,
                                                                    "thinking": {"type": "disabled"}}, timeout=60)
        if st == 200:
            try:
                u = json.loads(body).get("usage") or {}
                spent += note_ok(kid, m, u)
                res[m] = {"ok": True, "ms": int((time.time() - t0) * 1000), "tokens": int(u.get("total_tokens") or 0)}
                continue
            except (ValueError, AttributeError):
                pass
        if st == 402:
            mark_broke(kid, "sem saldo (402)")
        res[m] = {"ok": False, "erro": f"{st or 'sem resposta'}: {groqkeys.error_text(body, st)}"}
    ok = all(v["ok"] for v in res.values())
    return {"ok": ok, "saldo": b.get("saldo"), "modelos": res, "custo_usd": round(spent, 6), "erro": "" if ok else next((v["erro"] for v in res.values() if not v["ok"]), "")}
