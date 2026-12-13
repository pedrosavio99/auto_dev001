"""CHAVES SENSENOVA: várias chaves em rodízio, como o Groq, mas com a medida certa para um plano de CRÉDITOS (não de tokens/minuto).

Fatos medidos na API real (token.sensenova.ai, jan/2026), não suposições:
  - compatível com a API OpenAI (`/v1/chat/completions`, chamada de ferramentas funciona); `/v1/models` lista os modelos.
  - modelos de RACIOCÍNIO: parte do `max_tokens` vai para o pensamento (campo `reasoning`); por isso a saída máxima é folgada.
  - NÃO manda cabeçalhos de limite (nada de x-ratelimit-*): a cota só se descobre pelo uso e pelo erro. Então o código MEDE: tokens por
    chave, por pool e por hora (janelas de 5 h e 7 dias) e, quando a API recusa, guarda quanto já tinha gasto (limite observado).
  - cada chave tem dois POOLS independentes: "geral" (sensenova-6.8-flash) e "lite" (os *-lite). Esgotar um não trava o outro.
Arquivos: `~/.autodev/sensenova.json` (600, fora do git: chaves, liga/desliga, modo, modelos) e `~/.autodev/sensenova_state.json`.
Chave nunca vai para log, evento ou tela (só mascarada: sk-…ab12). Pegar a PRÓXIMA chave é compartilhado entre processos (flock)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from autodev.core.project import home
from autodev.engines.groq import groqkeys

DEFAULT_MODELS = ["sensenova-6.8-flash", "sensenova-6.8-flash-lite"]          # do mais forte ao mais leve; pools diferentes
USES = ("fallback", "primary")
KEY_RE = re.compile(r"sk-[A-Za-z0-9]{20,}")
MODEL_RE = re.compile(r"[\w./:\-]{3,80}")
WIN_SHORT = 5 * 3600           # janela curta do plano (créditos por 5 h)
WIN_LONG = 7 * 86400           # janela longa (créditos semanais)
COOL_FIRST = 20 * 60           # sem informação do erro: primeira espera; dobra a cada recusa seguida, até a janela curta
COOL_MAX = WIN_SHORT
BAD_MODEL_S = 3600
OUTAGE_S = 5 * 60              # modelo fora do ar no servidor (503): tempo sem insistir nele; depois é tentado de novo sozinho


def base_url() -> str:
    return os.environ.get("AUTODEV_SENSE_BASE", "https://token.sensenova.ai/v1").rstrip("/")


def cfg_file() -> Path:
    return home() / "sensenova.json"


def state_file() -> Path:
    return home() / "sensenova_state.json"


def mask(key: str) -> str:
    return "sk-…" + key[-4:]


def key_id(key: str) -> str:
    return "s" + hashlib.sha256(key.encode()).hexdigest()[:8]


def pool_of(model: str) -> str:
    return "lite" if "lite" in model.lower() else "geral"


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
    """Aceita texto colado com várias chaves (uma por linha, vírgula, ou arquivo inteiro). Liga o provedor sozinho na primeira chave."""
    from autodev.engines.deepseek import deepseekkeys
    found = [k for k in KEY_RE.findall(text or "") if not deepseekkeys.is_deepseek_key(k)]          # sk- + 32 hex minúsculos é do DeepSeek
    d = load()
    have = {k["key"] for k in d["keys"]}
    added = dup = 0
    for k in dict.fromkeys(found):
        if k in have:
            dup += 1
            continue
        d["keys"].append({"id": key_id(k), "key": k, "label": f"sense {len(d['keys']) + 1}", "added": time.time()})
        added += 1
    if added:
        if len(d["keys"]) == added:                      # primeira(s) chave(s): o dono colou para usar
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
    groqkeys._state_update(lambda s: s.pop(kid, None), state_file())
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
            raise ValueError("lista de modelos inválida (de 1 a 6 nomes, sem espaços)")
        d["models"] = list(dict.fromkeys(ms))
    d["model"] = d["models"][0]
    save(d)
    return d


# ---------------- estado por chave ----------------
def _upd(fn):
    return groqkeys._state_update(fn, state_file())


def state() -> Dict[str, Any]:
    try:
        s = json.loads(state_file().read_text())
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def _pool(s: Dict[str, Any], kid: str, pool: str) -> Dict[str, Any]:
    return s.setdefault(kid, {}).setdefault("pools", {}).setdefault(pool, {})


def used_tokens(e: Dict[str, Any], pool: str, window: float, now: Optional[float] = None) -> int:
    """Tokens que ESTA chave gastou neste pool dentro da janela (buckets de 1 h: a janela é aproximada por hora cheia)."""
    now = now or time.time()
    hours = (e.get("pools", {}).get(pool, {}) or {}).get("hours", {})
    lo = int((now - window) // 3600)
    return sum(int(v) for h, v in hours.items() if int(h) >= lo)


def note_ok(kid: str, model: str, tokens: int, now: Optional[float] = None) -> None:
    now = now or time.time()
    pool = pool_of(model)

    def f(s: Dict[str, Any]) -> None:
        e = s.setdefault(kid, {})
        e["uses"] = e.get("uses", 0) + 1
        e["tokens"] = e.get("tokens", 0) + int(tokens or 0)
        e["last_error"], e["dead"] = "", False
        p = _pool(s, kid, pool)
        p["fails"], p["cool_until"] = 0, 0
        hours = p.setdefault("hours", {})
        h = str(int(now // 3600))
        hours[h] = hours.get(h, 0) + int(tokens or 0)
        lo = int((now - WIN_LONG) // 3600)
        for old in [x for x in hours if int(x) < lo]:
            hours.pop(old, None)
        e.setdefault("models", {}).setdefault(model, {})["bad_until"] = 0
        for other in s.values():                                    # respondeu com uma chave: o servidor voltou para todas
            if isinstance(other, dict) and model in (other.get("models") or {}):
                other["models"][model]["down_until"] = 0
    _upd(f)


def cooldown(kid: str, model: str, seconds: Optional[float], reason: str, now: Optional[float] = None) -> float:
    """O pool desta chave recusou por cota. Espera `seconds` (se a API disse) ou um tempo que dobra a cada recusa seguida.
    Guarda quanto a chave já tinha gasto na janela: é o limite OBSERVADO (a API não publica o número)."""
    now = now or time.time()
    pool = pool_of(model)
    out = {"w": 0.0}

    def f(s: Dict[str, Any]) -> None:
        e = s.setdefault(kid, {})
        p = _pool(s, kid, pool)
        p["fails"] = p.get("fails", 0) + 1
        w = float(seconds) if seconds else min(COOL_MAX, COOL_FIRST * 2 ** (p["fails"] - 1))
        p["cool_until"] = now + max(1.0, w)
        p["hit_5h"] = used_tokens(e, pool, WIN_SHORT, now)
        p["hit_7d"] = used_tokens(e, pool, WIN_LONG, now)
        p["hit_at"] = now
        e["last_error"] = groqkeys.redact(reason)[:200]
        out["w"] = w
    _upd(f)
    return out["w"]


def mark_model_bad(kid: str, model: str, seconds: float, reason: str) -> None:
    _upd(lambda s: s.setdefault(kid, {}).setdefault("models", {}).setdefault(model, {}).update(bad_until=time.time() + seconds, last_error=groqkeys.redact(reason)[:200]))


def mark_down(model: str, reason: str, now: Optional[float] = None) -> None:
    """O servidor recusa este modelo para todo mundo (503): nenhuma chave insiste nele por `OUTAGE_S`."""
    until = (now or time.time()) + OUTAGE_S
    ids = [k["id"] for k in load()["keys"]]

    def f(s: Dict[str, Any]) -> None:
        for kid in ids:
            s.setdefault(kid, {}).setdefault("models", {}).setdefault(model, {}).update(down_until=until, last_error=groqkeys.redact(reason)[:200])
    _upd(f)


def down_models(now: Optional[float] = None) -> List[str]:
    """Modelos configurados que estão fora do ar no servidor agora."""
    now = now or time.time()
    s, d = state(), load()
    return [m for m in d["models"] if d["keys"] and all((s.get(k["id"], {}).get("models", {}).get(m, {}) or {}).get("down_until", 0) > now for k in d["keys"])]


def kill(kid: str, reason: str) -> None:
    _upd(lambda s: s.setdefault(kid, {}).update(dead=True, last_error=groqkeys.redact(reason)[:200]))


def _wait(e: Dict[str, Any], model: str, now: float) -> float:
    m = e.get("models", {}).get(model, {}) or {}
    return max(0.0, (e.get("pools", {}).get(pool_of(model), {}) or {}).get("cool_until", 0) - now, m.get("bad_until", 0) - now, m.get("down_until", 0) - now)


def pick(models: List[str], exclude: Optional[set] = None, now: Optional[float] = None, est: int = 0) -> Dict[str, Any]:
    """Melhor par chave x modelo agora. Primeiro os pares que CABEM no limite observado (gasto na janela de 5 h + `est` ainda abaixo do que já
    derrubou o pool), depois o modelo mais forte, depois a chave que MENOS gastou (enche por igual). Já marca como usada.
    Sem par livre: {key: None, wait: segundos até o primeiro voltar}."""
    now = now or time.time()
    keys = load()["keys"]
    exclude = exclude or set()

    def choose(s: Dict[str, Any]) -> Dict[str, Any]:
        ready, waits = [], []
        for rank, m in enumerate(models):
            for k in keys:
                e = s.get(k["id"], {})
                if e.get("dead"):
                    continue
                w = _wait(e, m, now)
                if w > 0:
                    waits.append(w)
                    continue
                if (k["id"], m) in exclude:
                    continue
                used = used_tokens(e, pool_of(m), WIN_SHORT, now)
                lim = (e.get("pools", {}).get(pool_of(m), {}) or {}).get("hit_5h") or 0
                over = 1 if (lim and used + est > lim) else 0              # já derrubou o pool com menos que isto: só se não houver outro
                ready.append((over, rank, used, e.get("last_used", 0), k["added"], k, m))
        if ready:
            *_, k, m = min(ready, key=lambda x: x[:5])
            s.setdefault(k["id"], {})["last_used"] = now
            return {"key": k, "model": m, "wait": 0.0}
        return {"key": None, "model": None, "wait": min(waits) if waits else 0.0}
    return _upd(choose)


def soonest(now: Optional[float] = None) -> Optional[float]:
    now = now or time.time()
    s, d = state(), load()
    waits = []
    for k in d["keys"]:
        e = s.get(k["id"], {})
        if not e.get("dead"):
            waits.append(min(_wait(e, m, now) for m in d["models"]))
    return min(waits) if waits else None


def available() -> bool:
    d = load()
    s = state()
    return d["enabled"] and any(not s.get(k["id"], {}).get("dead") for k in d["keys"])


def adjust_chain(chain: List[str]) -> List[str]:
    """Põe o SenseNova na cadeia. Reserva (padrão): depois dos modelos do Gemini e ANTES do Groq (o SenseNova não tem teto por minuto, o Groq
    gratuito tem). Modo 'primary': na frente nas primeiras tentativas e só nas fases elegíveis, nas condições que o cérebro concede; se o Groq
    também quer a frente, os dois se revezam (quem foi à frente há mais tempo vai primeiro)."""
    if not chain or not available() or any(m.startswith("sense:") for m in chain):
        return chain
    from autodev.engines import base
    from autodev.engines.groq import groqbrain
    sm = "sense:" + load()["model"]
    ctx = base.get_context()
    small = groqbrain.small_front(ctx.get("phase"), ctx.get("attempt", 1), ctx.get("chars"))      # trabalho pequeno: motor gratuito primeiro, o pago só se falhar
    front = (((load()["use"] == "primary" and not chain[0].startswith("deepseek:")) or small) and ctx.get("phase") and not chain[0].startswith(("sense:", "claude"))
             and ctx.get("attempt", 1) <= groqbrain.groq_attempts(ctx["phase"], engine="sense"))
    if front:                                                  # árbitro único (roda por último): quem NÃO foi na frente da vez anterior vai agora
        if chain[0].startswith("groq:") and state().get("_meta", {}).get("last_front") == "sense":
            _upd(lambda s: s.setdefault("_meta", {}).update(last_front="groq"))
            return [chain[0], sm] + chain[1:]                  # o Groq vai na frente desta vez, mas o SenseNova segue de reserva logo depois
        _upd(lambda s: s.setdefault("_meta", {}).update(last_front="sense"))
        return [sm] + chain
    i = next((j for j, m in enumerate(chain) if m.startswith("groq:")), len(chain))
    return chain[:i] + [sm] + chain[i:]


def view(now: Optional[float] = None) -> Dict[str, Any]:
    """O que o app mostra: tudo, menos a chave inteira. Por chave e por pool: tokens gastos em 5 h / 7 d, espera e limite observado."""
    from autodev.engines.groq import groqbrain
    now = now or time.time()
    d, s = load(), state()
    keys = []
    for k in d["keys"]:
        e = s.get(k["id"], {})
        pools = {}
        for pool in dict.fromkeys(pool_of(m) for m in d["models"]):
            p = e.get("pools", {}).get(pool, {}) or {}
            pools[pool] = {"h5": used_tokens(e, pool, WIN_SHORT, now), "d7": used_tokens(e, pool, WIN_LONG, now), "espera": max(0, int(p.get("cool_until", 0) - now)),
                           "limite_5h": p.get("hit_5h") or None, "limite_7d": p.get("hit_7d") or None}
        wait = min((pools[p]["espera"] for p in pools), default=0)
        status = "invalida" if e.get("dead") else "espera" if pools and all(p["espera"] for p in pools.values()) else "ok"
        keys.append({"id": k["id"], "label": k["label"], "mask": mask(k["key"]), "status": status, "espera": wait if status == "espera" else 0, "pools": pools,
                     "erro": e.get("last_error", ""), "usos": e.get("uses", 0), "tokens": e.get("tokens", 0)})
    return {"enabled": d["enabled"], "use": d["use"], "model": d["model"], "models": d["models"], "keys": keys, "arquivo": str(cfg_file()), "now": now,
            "aprendizado": {ph: v for ph, v in groqbrain.stats().items()}, "base": base_url(), "fora": down_models(now)}


# ---------------- HTTP ----------------
def http(method: str, path: str, key: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 60) -> Tuple[int, Dict[str, str], str]:
    return groqkeys.http(method, path, key, payload, timeout, base=base_url())


def quota_like(status: int, body: str) -> bool:
    """A API recusou por cota/crédito? 429 e 402 sempre; 403/400 só se a mensagem fala de cota/crédito/limite."""
    if status in (429, 402):
        return True
    return status in (400, 403) and bool(re.search(r"quota|credit|exceed|insufficient|balance|limit|rate", body or "", re.I))


def test_key(kid: str) -> Dict[str, Any]:
    """'Testar conexão': lista os modelos (prova que a chave vale) e faz 1 chamada mínima por pool, mostrando os tokens reais gastos."""
    d = load()
    k = next((x for x in d["keys"] if x["id"] == kid), None)
    if not k:
        return {"ok": False, "erro": "chave não encontrada"}
    st, h, body = http("GET", "/models", k["key"], timeout=20)
    if st != 200:
        if st in (401, 403):
            kill(kid, f"o SenseNova recusou a chave ({st})")
        return {"ok": False, "status": st, "erro": groqkeys.error_text(body, st) if st else groqkeys.redact(body)}
    try:
        ids = [m.get("id") for m in json.loads(body).get("data", []) if "text" in (m.get("output_modalities") or ["text"])]
    except ValueError:
        ids = []
    res, gasto = {}, 0
    for m in d["models"]:
        if m not in ids:
            res[m] = "indisponível nesta conta"
            continue
        st2, h2, b2 = http("POST", "/chat/completions", k["key"], {"model": m, "messages": [{"role": "user", "content": "Responda apenas: ok"}], "max_tokens": 300}, timeout=40)
        if st2 == 200:
            try:
                t = int((json.loads(b2).get("usage") or {}).get("total_tokens", 0))
            except ValueError:
                t = 0
            note_ok(kid, m, t)
            gasto += t
            res[m] = f"ok ({t} tokens)"
        elif quota_like(st2, b2):
            cooldown(kid, m, groqkeys.wait_seconds(h2, b2, 0) or None, "cota atingida no teste")
            res[m] = "sem cota agora"
        else:
            res[m] = f"erro {st2}: {groqkeys.error_text(b2, st2)[:120]}"
    return {"ok": any(v.startswith("ok") for v in res.values()), "modelos": res, "tokens_gastos": gasto}
