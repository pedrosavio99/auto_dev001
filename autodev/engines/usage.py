"""USO DO AGY (semanal): o que o AutoDev consumiu e quando cada modelo sem cota volta — tudo lido de dados REAIS.

O que o `agy` NÃO informa: quanto resta da cota (não há comando para isso). Por isso aqui só entra o que é medido:
  - tokens por turno (`agent_turn` em events.jsonl, contados pelo próprio agy) nos últimos 7 dias, somando todos os projetos;
  - modelos sem cota: o erro 429 do agy traz "Resets in 155h25m" e o AutoDev o guarda (`erro` em live.jsonl) com hora e modelo;
    o modelo só deixa de constar como esgotado quando o reset passa ou ele volta a responder de verdade;
  - limite de referência OPCIONAL, definido pelo dono (~/.autodev/usage.json), só para a barra virar porcentagem.
Não cobre o que foi gasto no agy fora do AutoDev. Nunca lê credenciais nem chama API do provedor."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from autodev.core.project import home
from autodev.engines import pings
from autodev.engines.base import classify_infra, retry_after_seconds

WINDOW = 7 * 86400
DAY = 86400


def cfg_file() -> Path:
    return home() / "usage.json"


def get_limit() -> Optional[int]:
    try:
        v = json.loads(cfg_file().read_text()).get("weekly_limit")
        return int(v) if isinstance(v, (int, float)) and v > 0 else None
    except (OSError, ValueError):
        return None


def set_limit(n: Optional[int]) -> Optional[int]:
    n = int(n) if n else None
    if n is not None and not (1_000 <= n <= 10_000_000_000_000):
        raise ValueError("limite fora do razoável (entre 1 mil e 10 trilhões de tokens)")
    cfg_file().parent.mkdir(parents=True, exist_ok=True)
    cfg_file().write_text(json.dumps({"weekly_limit": n}))
    return n


def family(model: str) -> str:
    m = (model or "").lower()
    return "Claude" if m.startswith("claude") else "Gemini" if m.startswith("gemini") else "Groq" if m.startswith("groq") else "SenseNova" if m.startswith("sense") else "OpenRouter" if m.startswith("or:") else "DeepSeek" if m.startswith("deepseek") else "Outros"


def _t(e: Dict[str, Any]) -> Optional[float]:
    if isinstance(e.get("t"), (int, float)):
        return float(e["t"])
    try:
        return time.mktime(time.strptime(e["ts"], "%Y-%m-%d %H:%M:%S"))
    except (KeyError, ValueError, TypeError):
        return None


def _lines(path: Path, needle: str) -> Iterable[Dict[str, Any]]:
    try:
        with path.open(errors="replace") as f:
            for ln in f:
                if needle in ln:
                    try:
                        yield json.loads(ln)
                    except ValueError:
                        pass
    except OSError:
        return


def scan(state_dirs: List[Path], now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    by_model: Dict[str, int] = {}
    daily = [0] * 7
    turns, first = 0, None
    last_ok: Dict[str, float] = {}               # modelo -> última resposta ok (prova de que a cota voltou)
    exhausted: Dict[str, Dict[str, Any]] = {}
    for d in state_dirs:
        for e in _lines(Path(d) / "events.jsonl", '"agent_turn"'):
            if e.get("kind") != "agent_turn":
                continue
            t = _t(e)
            if t is None:
                continue
            first = t if first is None else min(first, t)
            m = e.get("model_real") or e.get("model") or "?"      # quem de fato respondeu; `model` é só o nome do degrau pedido
            if e.get("ok"):
                last_ok[m] = max(last_ok.get(m, 0), t)
            age = now - t
            if 0 <= age < WINDOW:
                tok = int(e.get("tokens") or 0)
                by_model[m] = by_model.get(m, 0) + tok
                daily[6 - int(age // DAY)] += tok
                turns += 1
        for e in _lines(Path(d) / "live.jsonl", "Resets in"):
            txt = str(e.get("resumo") or "")
            t = _t(e)
            secs = retry_after_seconds(txt)
            if e.get("tipo") != "erro" or t is None or not secs or classify_infra(txt) != "quota" or ("Third-party quota" in txt and str(e.get("modelo")).startswith("claude")):   # Claude revendido pelo agy: não usamos mais
                continue
            m = e.get("modelo") or "?"
            if m not in exhausted or t > exhausted[m]["seen_at"]:
                exhausted[m] = {"model": m, "seen_at": t, "resets_at": t + secs}
    for m, pg in pings.load().items():                     # o ping (pergunta real ao provedor) vale mais que um erro velho do log
        if not isinstance(pg, dict):
            continue
        if pg.get("ok"):
            last_ok[m] = max(last_ok.get(m, 0), pg.get("t", 0))
        elif pg.get("status") == "quota" and pg.get("reset_s") and pg.get("t", 0) >= exhausted.get(m, {}).get("seen_at", 0):
            exhausted[m] = {"model": m, "seen_at": pg["t"], "resets_at": pg["t"] + pg["reset_s"]}
    out_ex = []
    from autodev.engines import runopts
    gem_on = runopts.gemini_on()
    for m, x in exhausted.items():
        if not gem_on and family(m) == "Gemini":                  # assinatura cancelada: aviso de cota do Gemini não interessa mais
            continue
        if x["resets_at"] > now and last_ok.get(m, 0) <= x["seen_at"]:
            pg = pings.last(m)
            out_ex.append({**x, "family": family(m), "seconds_left": int(x["resets_at"] - now), "verificado": (pg or {}).get("t") if pg and pg.get("t", 0) >= x["seen_at"] else None})
    fam: Dict[str, int] = {}
    for m, v in by_model.items():
        name = family(m)
        if name == "Gemini" and not gem_on:                       # histórico de um motor desligado: soma, mas sem nome na tela
            name, m = "Outros", m
        fam[name] = fam.get(name, 0) + v
    total = sum(by_model.values())
    lim = get_limit()
    return {"window_days": 7, "total": total, "turns": turns, "by_model": dict(sorted(by_model.items(), key=lambda kv: -kv[1])),
            "by_family": fam, "daily": daily, "since": first, "partial": bool(first and now - first < WINDOW),
            "exhausted": sorted(out_ex, key=lambda x: x["resets_at"]), "limit": lim,
            "percent": round(100 * total / lim, 1) if lim else None, "now": now}


_cache: Dict[str, Any] = {"t": 0.0, "v": None, "key": ""}


def cached(state_dirs: List[Path], ttl: float = 15.0) -> Dict[str, Any]:
    key = "|".join(sorted(str(d) for d in state_dirs)) + str(get_limit())
    if _cache["v"] is not None and _cache["key"] == key and time.time() - _cache["t"] < ttl:
        return {**_cache["v"], "now": time.time()}
    v = scan(state_dirs)
    _cache.update(t=time.time(), v=v, key=key)
    return v


pings.ON_CHANGE.append(lambda: _cache.update(v=None))      # um ping novo invalida o resumo em cache
