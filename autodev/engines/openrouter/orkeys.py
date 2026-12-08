"""CHAVES OPENROUTER: várias chaves em rodízio, limite grátis medido por dia e por minuto, e o lugar do OpenRouter na cadeia de modelos.

Fatos da documentação oficial (openrouter.ai/docs, lida em dez/2026), não suposições:
  - API compatível com a OpenAI em https://openrouter.ai/api/v1 (`/chat/completions` com `tools`/`tool_calls`); `provider.require_parameters`
    faz o roteador usar só provedores que aceitam TODOS os parâmetros pedidos (sem isso, ferramentas são só preferência);
  - modelos grátis (`:free`): 20 pedidos/min e 50/dia se a conta comprou menos de 10 créditos; 1000/dia com 10 ou mais. Pagos: sem teto de pedidos;
  - GET /key é de graça: uso, crédito restante, `is_free_tier` e `free_model_daily_requests` {used, limit, remaining};
  - 401 chave recusada, 402 sem crédito, 429 limite (X-RateLimit-Reset em ms ou Retry-After), 502/503 provedor fora; erro depois de começar
    a gerar chega com HTTP 200 e um campo `error` no corpo;
  - a resposta traz `usage.cost` (em créditos = US$) e o `model` que respondeu.
Um turno de agente faz dezenas de pedidos: sem créditos (50/dia) o OpenRouter é degrau de reserva, não motor principal.
Arquivos: `~/.autodev/openrouter.json` (600, fora do git) e `~/.autodev/openrouter_state.json`. Chave nunca vai para log, evento ou tela."""
from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from autodev.core.project import home
from autodev.engines.groq import groqkeys

DEFAULT_MODELS = ["nvidia/nemotron-3-ultra-550b-a55b:free", "google/gemma-4-31b-it:free"]     # grátis e com ferramentas (GET /models, dez/2026)
USES = ("fallback", "primary")
KEY_RE = re.compile(r"sk-or-v1-[A-Za-z0-9]{20,}")
MODEL_RE = re.compile(r"[\w./:\-]{3,100}")
FREE_PER_MIN, FREE_DAY_LOW, FREE_DAY_HIGH = 20, 50, 1000
COOL_MIN = 60                  # 429 por minuto sem cabeçalho: 1 min


def base_url() -> str:
    return os.environ.get("AUTODEV_OR_BASE", "https://openrouter.ai/api/v1").rstrip("/")


def cfg_file() -> Path:
    return home() / "openrouter.json"


def state_file() -> Path:
    return home() / "openrouter_state.json"


def mask(key: str) -> str:
    return "sk-or-…" + key[-4:]


def key_id(key: str) -> str:
    return "o" + hashlib.sha256(key.encode()).hexdigest()[:8]


def is_free(model: str) -> bool:
    return model.endswith(":free")


def _day(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now))           # o limite diário vira à meia-noite UTC


def _to_midnight(now: float) -> float:
    g = time.gmtime(now)
    return calendar.timegm((g.tm_year, g.tm_mon, g.tm_mday + 1, 0, 0, 0)) - now + 5


# ---------------- configuração ----------------
def load() -> Dict[str, Any]:
    try:
        d = json.loads(cfg_file().read_text())
    except (OSError, ValueError):
        d = {}
    keys = [k for k in d.get("keys", []) if isinstance(k, dict) and isinstance(k.get("key"), str) and KEY_RE.fullmatch(k["key"])]
    raw = d.get("models") if isinstance(d.get("models"), list) else []
    models = [m for m in dict.fromkeys(x for x in raw if isinstance(x, str) and MODEL_RE.fullmatch(x))][:6] or list(DEFAULT_MODELS)
    return {"enabled": bool(d.get("enabled", False)), "use": d.get("use") if d.get("use") in USES else "fallback", "models": models, "model": models[0],
            "keys": [{"id": key_id(k["key"]), "key": k["key"], "label": str(k.get("label") or "")[:40], "added": k.get("added", 0)} for k in keys]}


def save(d: Dict[str, Any]) -> None:
    groqkeys._write_private(cfg_file(), {"enabled": d["enabled"], "use": d["use"], "models": d["models"],
                                         "keys": [{"key": k["key"], "label": k.get("label", ""), "added": k.get("added", 0)} for k in d["keys"]]})


def add_keys(text: str) -> Dict[str, Any]:
    """Texto colado com várias chaves (de qualquer jeito): pega só as `sk-or-v1-`. Liga o provedor sozinho na primeira chave."""
    found = KEY_RE.findall(text or "")
    d = load()
    have = {k["key"] for k in d["keys"]}
    added = dup = 0
    for k in dict.fromkeys(found):
        if k in have:
            dup += 1
            continue
        d["keys"].append({"id": key_id(k), "key": k, "label": f"openrouter {len(d['keys']) + 1}", "added": time.time()})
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
    _upd(lambda s: s.pop(kid, None))
    return True


def set_options(enabled: Optional[bool] = None, use: Optional[str] = None, models: Optional[List[str]] = None) -> Dict[str, Any]:
    d = load()
    if enabled is not None:
        d["enabled"] = bool(enabled)
    if use is not None:
        if use not in USES:
            raise ValueError("modo inválido (use 'fallback' ou 'primary')")
        d["use"] = use
    if models is not None:
        ms = [str(m).strip() for m in models if str(m).strip()]
        if not ms or len(ms) > 6 or not all(MODEL_RE.fullmatch(m) for m in ms):
            raise ValueError("lista de modelos inválida (de 1 a 6 nomes, como nvidia/nemotron-3-ultra-550b-a55b:free)")
        d["models"] = list(dict.fromkeys(ms))
    save(d)
    return d


# ---------------- estado (por chave) ----------------
def _upd(fn) -> None:
    groqkeys._state_update(fn, state_file())


def state() -> Dict[str, Any]:
    try:
        d = json.loads(state_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def note_ok(kid: str, model: str, tokens: int, cost: float, now: Optional[float] = None) -> None:
    now = now or time.time()

    def f(s: Dict[str, Any]) -> None:
        e = s.setdefault(kid, {})
        e.update(uses=e.get("uses", 0) + 1, tokens=e.get("tokens", 0) + tokens, cost=round(e.get("cost", 0.0) + cost, 6), dead=False, last_error="")
        if is_free(model):
            day = e.setdefault("free_day", {})
            if day.get("d") != _day(now):
                day.clear(); day["d"] = _day(now)
            day["n"] = day.get("n", 0) + 1
    _upd(f)


def cooldown(kid: str, seconds: float, reason: str) -> float:
    _upd(lambda s: s.setdefault(kid, {}).update(cool_until=time.time() + seconds, last_error=groqkeys.redact(reason)[:200]))
    return seconds


def kill(kid: str, reason: str) -> None:
    _upd(lambda s: s.setdefault(kid, {}).update(dead=True, last_error=groqkeys.redact(reason)[:200]))


def mark_broke(kid: str, reason: str) -> None:
    _upd(lambda s: s.setdefault(kid, {}).update(broke=True, last_error=groqkeys.redact(reason)[:200]))


def wait_429(headers: Dict[str, str], body: str, now: Optional[float] = None) -> float:
    """Quanto esperar depois de um 429: limite do DIA vai até a virada (UTC); senão o reset em ms do cabeçalho, o Retry-After ou 1 min."""
    now = now or time.time()
    if re.search(r"per[- ]day|daily|free-models-per-day", body or "", re.I):
        return _to_midnight(now)
    try:
        return max(1.0, float(headers.get("x-ratelimit-reset", "")) / 1000 - now)
    except ValueError:
        return groqkeys.wait_seconds(headers, body, COOL_MIN)


def _usable(e: Dict[str, Any], now: float) -> bool:
    return not e.get("dead") and not e.get("broke") and e.get("cool_until", 0) <= now


def pick(exclude: Optional[set] = None, now: Optional[float] = None) -> Dict[str, Any]:
    """A chave que menos pediu hoje entre as livres; nenhuma livre -> {key: None, wait: segundos até a primeira voltar}."""
    now = now or time.time()
    s, keys = state(), [k for k in load()["keys"] if k["id"] not in (exclude or set())]
    free = [k for k in keys if _usable(s.get(k["id"], {}), now)]
    if free:
        today = lambda k: (s.get(k["id"], {}).get("free_day") or {}).get("n", 0) if (s.get(k["id"], {}).get("free_day") or {}).get("d") == _day(now) else 0
        return {"key": min(free, key=today), "wait": 0}
    waits = [s.get(k["id"], {}).get("cool_until", 0) - now for k in keys if not s.get(k["id"], {}).get("dead") and not s.get(k["id"], {}).get("broke")]
    return {"key": None, "wait": max(1.0, min(waits)) if waits else None}


def available(now: Optional[float] = None) -> bool:
    d = load()
    return d["enabled"] and bool(d["keys"]) and pick(now=now)["key"] is not None


def spare() -> Optional[str]:
    """Degrau de reserva da escada: um modelo de VERDADE diferente do SenseNova (que ocupa os degraus `gemini-*` com a assinatura desligada)."""
    return "or:" + load()["model"] if available() else None


def adjust_chain(chain: List[str]) -> List[str]:
    """Põe o OpenRouter na cadeia. Reserva (padrão): depois do SenseNova e ANTES do Groq. 'primary': na frente."""
    if not chain or not available() or any(m.startswith("or:") for m in chain):
        return chain
    om = "or:" + load()["model"]
    if load()["use"] == "primary" and not chain[0].startswith("claude"):
        return [om] + chain
    i = next((j for j, m in enumerate(chain) if m.startswith("groq:")), len(chain))
    return chain[:i] + [om] + chain[i:]


# ---------------- HTTP ----------------
def http(method: str, path: str, key: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 60) -> Tuple[int, Dict[str, str], str]:
    return groqkeys.http(method, path, key, payload, timeout, base=base_url())


def test_key(kid: str) -> Dict[str, Any]:
    """GET /key: de graça, não gasta pedido grátis nem crédito. Guarda o que a conta informa (limite do dia, crédito)."""
    k = next((x for x in load()["keys"] if x["id"] == kid), None)
    if not k:
        return {"ok": False, "erro": "chave não encontrada"}
    st, _, body = http("GET", "/key", k["key"], timeout=20)
    if st == 401:
        kill(kid, "o OpenRouter recusou a chave (401)")
        return {"ok": False, "erro": "chave recusada (401)"}
    if st != 200:
        return {"ok": False, "erro": f"erro {st or 'de rede'}: {groqkeys.error_text(body, st)}"}
    try:
        info = json.loads(body).get("data") or {}
    except ValueError:
        return {"ok": False, "erro": "resposta inválida do OpenRouter"}
    fd = info.get("free_model_daily_requests") or {}
    keep = {"usage": info.get("usage"), "limit_remaining": info.get("limit_remaining"), "is_free_tier": info.get("is_free_tier"),
            "day_limit": fd.get("limit"), "day_remaining": fd.get("remaining"), "at": time.time()}
    sem_credito = keep["limit_remaining"] is not None and keep["limit_remaining"] <= 0 and not keep["is_free_tier"]
    _upd(lambda s: s.setdefault(kid, {}).update(info=keep, dead=False, broke=sem_credito))
    return {"ok": True, "gratis": keep["is_free_tier"], "dia_limite": keep["day_limit"], "dia_restante": keep["day_remaining"],
            "credito": keep["limit_remaining"], "uso_usd": keep["usage"]}


# ---------------- tela ----------------
def view(now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    d, s = load(), state()
    keys = []
    for k in d["keys"]:
        e = s.get(k["id"], {})
        status = "invalida" if e.get("dead") else "sem_saldo" if e.get("broke") else "espera" if e.get("cool_until", 0) > now else "ok"
        fd = e.get("free_day") or {}
        keys.append({"id": k["id"], "label": k["label"], "mask": mask(k["key"]), "status": status, "espera": max(0, int(e.get("cool_until", 0) - now)),
                     "usos": e.get("uses", 0), "tokens": e.get("tokens", 0), "custo": e.get("cost", 0.0), "erro": e.get("last_error", ""),
                     "hoje_gratis": fd.get("n", 0) if fd.get("d") == _day(now) else 0, "info": e.get("info")})
    return {"enabled": d["enabled"], "use": d["use"], "models": d["models"], "model": d["model"], "keys": keys, "arquivo": str(cfg_file()),
            "limites": {"por_minuto": FREE_PER_MIN, "dia_sem_credito": FREE_DAY_LOW, "dia_com_credito": FREE_DAY_HIGH}}
