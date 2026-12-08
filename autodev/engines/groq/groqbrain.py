"""CÉREBRO DO GROQ: só age quando o interruptor do Groq está ligado e há chave. Tudo é medido, nada é chute:

1. LIMITES MEDIDOS por par (chave x modelo): o Groq informa, em cada resposta, o limite de tokens/min, quanto resta e quando renova
   (`x-ratelimit-*`). O limite é POR MODELO e POR ORGANIZAÇÃO: um 429 trava só aquele par; os outros modelos da chave seguem livres.
2. FATIAR NO TEMPO: antes de cada chamada estima o custo (caracteres / caracteres-por-token CALIBRADO com a contagem real do Groq).
   Se a janela de tokens/min atual não comporta, espera o reset (curto) ou usa outro par; se o pacote NUNCA caberia em nenhum par, pula o
   Groq sem gastar a chamada e a política segue para o próximo modelo.
3. FATIAR O PACOTE: `route_hint` diz quantos caracteres de contexto cabem no maior limite medido; o runner remonta o pacote da tarefa
   menor para caber (em vez de falhar com 413).
4. ESCADA DE QUALIDADE: no modo "no lugar do Gemini", o Groq pega só as primeiras tentativas de teste/código; as seguintes escalam para
   os modelos fortes configurados. Planejar/avaliar/triar (decisões estratégicas, contexto grande) nunca ficam com o Groq na frente.
5. APRENDE COM RESULTADOS REAIS: cada tentativa vira um veredito (o teste/código passou?) no livro-razão `~/.autodev/routing.json`.
   Se o Groq passa pouco numa fase (ou muito menos que os outros motores), ele sai da frente nela e só volta a ser testado depois de 24 h;
   se vai muito bem, ganha uma tentativa a mais."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from autodev.core.project import home
from autodev.engines.groq import groqkeys

ELIGIBLE = ("tester", "builder", "repairer", "researcher", "destilar_turn", "requisitos_turn")       # fases em que o Groq/SenseNova pode ir na frente
SMALL_PHASES = ("destilar_turn", "requisitos_turn", "tester", "researcher", "builder", "repairer")      # o código/teste é verificado por CÓDIGO (testes): vai primeiro para os motores GRÁTIS, só na 1ª tentativa
SMALL_CHARS = 60000                                                              # prompt até ~17 mil tokens conta como pequeno (Groq só pega o que cabe no limite medido)
BASE_ATTEMPTS = 2            # tentativas por tarefa/fase que o Groq pega antes de escalar para os modelos fortes
MAX_ATTEMPTS = 3
MIN_SAMPLES = 6              # veredito do livro-razão só vale com amostra mínima
WINDOW = 20                  # últimos N vereditos por motor e fase
RETRY_AFTER = 24 * 3600      # motor desligado por desempenho volta a ser testado depois disso
MAX_PACE = 45.0              # espera máxima (s) pela renovação da janela de tokens antes de passar a vez
EXPECT_OUT = 1200            # tokens de saída que se espera por chamada (custo estimado)
SCHEMA_CHARS = 2400          # tamanho aproximado das definições de ferramenta enviadas a cada chamada
DEFAULT_CPT = 3.2            # caracteres por token antes de haver calibração
MIN_FRONT_TPM = 20000        # limite medido (tokens/min por par) abaixo disso NÃO comporta um turno de código: o Groq só serve de reserva


def ledger_file() -> Path:
    return home() / "routing.json"


# ---------------- estimativa de custo ----------------
def cpt() -> float:
    try:
        return float(groqkeys.state().get("_meta", {}).get("cpt") or DEFAULT_CPT)
    except (TypeError, ValueError):
        return DEFAULT_CPT


def estimate_tokens(chars: int) -> int:
    return int((chars + SCHEMA_CHARS) / cpt()) + EXPECT_OUT


# ---------------- escolha do par chave x modelo ----------------
def pick_pair(est: int, models: List[str], exclude: Optional[Set[Tuple[str, str]]] = None, now: Optional[float] = None) -> Dict[str, Any]:
    """Melhor par com folga para `est` tokens agora. Devolve {key, model, wait} ou {key: None, why: 'nunca_cabe'|'espera', wait, maxfit}.
    Ordem: modelo mais forte primeiro, depois a chave usada há mais tempo (rodízio). Par sem folga mas que renova logo -> wait > 0."""
    now = now or time.time()
    keys = groqkeys.load()["keys"]
    exclude = exclude or set()

    def choose(s: Dict[str, Any]) -> Dict[str, Any]:
        ready, pacing, too_big, cooling, maxfit = [], [], 0, [], 0
        for rank, m in enumerate(models):
            for k in keys:
                e = s.get(k["id"], {})
                if e.get("dead"):
                    continue
                p = e.get("models", {}).get(m, {})
                until = max(e.get("cool_until", 0), p.get("cool_until", 0), p.get("bad_until", 0))
                if until > now:
                    cooling.append(until - now)                 # conta para "quando volta", mesmo se já foi tentado nesta chamada
                    continue
                if (k["id"], m) in exclude:
                    continue
                lim = p.get("tpm")
                if lim:
                    maxfit = max(maxfit, lim)
                    if est > lim:
                        too_big += 1
                        continue
                rem, reset = p.get("tpm_rem"), p.get("tpm_reset", 0)
                if lim and rem is not None and reset > now and est > rem:
                    pacing.append((reset - now, rank, k, m))
                    continue
                ready.append((rank, e.get("last_used", 0), k["added"], k, m))
        if ready:
            _, _, _, k, m = min(ready, key=lambda x: x[:3])
            s.setdefault(k["id"], {})["last_used"] = now
            return {"key": k, "model": m, "wait": 0.0}
        if pacing:
            w, _, k, m = min(pacing, key=lambda x: (x[0], x[1]))
            s.setdefault(k["id"], {})["last_used"] = now
            return {"key": k, "model": m, "wait": w}
        if too_big and not cooling:
            return {"key": None, "why": "nunca_cabe", "wait": 0.0, "maxfit": maxfit}
        return {"key": None, "why": "espera", "wait": min(cooling) if cooling else 0.0, "maxfit": maxfit}
    return groqkeys._state_update(choose)


def prompt_budget_chars(models: List[str]) -> Optional[int]:
    """Quantos caracteres de contexto cabem no MAIOR limite de tokens/min medido (None = ainda não medido, sem restrição)."""
    s = groqkeys.state()
    lims = [p.get("tpm") for e in s.values() if isinstance(e, dict) for m, p in e.get("models", {}).items() if m in models and p.get("tpm")]
    if not lims:
        return None
    tokens = int(max(lims) * 0.6) - EXPECT_OUT - int(SCHEMA_CHARS / cpt())
    return max(6000, int(tokens * cpt()))


# ---------------- livro-razão: o Groq está dando resultado nesta fase? ----------------
def _led() -> Dict[str, Any]:
    import json
    try:
        d = json.loads(ledger_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record(phase: str, engine: str, ok: bool) -> None:
    """engine: 'groq' ou 'outros'. Chamado pelo runner a cada tentativa que o código/teste aceitou ou recusou."""
    def f(d: Dict[str, Any]) -> None:
        e = d.setdefault(phase, {}).setdefault(engine, {"last": [], "t": 0})
        e["last"] = (e.get("last", []) + [1 if ok else 0])[-WINDOW:]
        e["t"] = time.time()
    groqkeys._state_update(f, ledger_file())


def forget(engine: str, phase: str) -> None:
    """Zera os vereditos de um motor numa fase (usado quando a medida foi contaminada por defeito do AutoDev)."""
    def f(d: Dict[str, Any]) -> None:
        d.get(phase, {}).pop(engine, None)
    groqkeys._state_update(f, ledger_file())


def _rate(d: Dict[str, Any], phase: str, engine: str) -> Tuple[int, float, float]:
    e = d.get(phase, {}).get(engine) or {}
    last = e.get("last", [])
    return len(last), (sum(last) / len(last) if last else 0.0), e.get("t", 0)


def groq_attempts(phase: str, now: Optional[float] = None, engine: str = "groq") -> int:
    """Quantas tentativas (por tarefa/fase) um provedor gratuito (groq|sense) pega na frente antes de escalar. 0 = fora da frente nesta fase."""
    if phase not in ELIGIBLE:
        return 0
    now = now or time.time()
    d = _led()
    n, rate, t = _rate(d, phase, engine)
    if n < MIN_SAMPLES:
        return BASE_ATTEMPTS
    no, ro, _ = _rate(d, phase, "outros")
    if rate < 0.25 or (no >= MIN_SAMPLES and rate < ro - 0.4):
        return 1 if now - t > RETRY_AFTER else 0
    return MAX_ATTEMPTS if rate >= 0.7 else BASE_ATTEMPTS


def engine_of(model: Optional[str]) -> str:
    """Motor de um modelo, para o livro-razão: groq | sense | openrouter | claude | outros (DeepSeek e agy)."""
    m = model or ""
    return "groq" if m.startswith("groq:") else "sense" if m.startswith("sense:") else "openrouter" if m.startswith("or:") else "claude" if m.startswith("claude") else "outros"


def small_front(phase: Optional[str], attempt: int, chars: Optional[int]) -> bool:
    """Chamada pequena (prompt curto, fase de baixo risco, 1ª tentativa)? Então os motores gratuitos (SenseNova/Groq) vão primeiro e o DeepSeek
    pago só entra se eles não derem conta (cota, falha ou validador recusando: a 2ª tentativa já vai direto ao DeepSeek)."""
    return bool(phase in SMALL_PHASES and attempt == 1 and chars and chars <= SMALL_CHARS)


def stats() -> Dict[str, Any]:
    d = _led()
    out = {}
    for ph in ELIGIBLE:
        ng, rg, _ = _rate(d, ph, "groq")
        no, ro, _ = _rate(d, ph, "outros")
        ns, rs, _ = _rate(d, ph, "sense")
        out[ph] = {"groq": [round(rg * ng), ng], "sense": [round(rs * ns), ns], "outros": [round(ro * no), no], "tentativas_groq": groq_attempts(ph), "tentativas_sense": groq_attempts(ph, engine="sense")}
    return out


def front_capacity() -> Optional[int]:
    """Maior limite de tokens/min MEDIDO entre as chaves vivas e os modelos escolhidos (None = ainda não medido)."""
    s = groqkeys.state()
    models = groqkeys.load()["models"]
    lims = [p.get("tpm") for e in s.values() if isinstance(e, dict) and not e.get("dead") for m, p in e.get("models", {}).items() if m in models and p.get("tpm")]
    return max(lims) if lims else None


def front_capable() -> bool:
    """Os limites medidos comportam um turno de código? Caso real: 3 chaves de 8.000 tokens/min -> cada passo do agente (6-7 mil tokens e
    crescendo) espera a janela inteira (~30 s), um turno levava minutos e o Groq acertou 0 de 6. Sem medida ainda, dá o benefício da dúvida."""
    cap = front_capacity()
    return cap is None or cap >= MIN_FRONT_TPM


def groq_first(phase: Optional[str], attempt: int) -> bool:
    """O Groq vai na frente nesta chamada? (modo 'no lugar do Gemini', fase elegível, limites que comportam o turno, dentro das tentativas dele)"""
    if not phase or not groqkeys.available() or not front_capable():
        return False
    return groqkeys.load()["use"] == "primary" and attempt <= groq_attempts(phase)


def route_hint(phase: Optional[str], attempt: int) -> Dict[str, Any]:
    """Para o runner: se o Groq vai na frente, quantos caracteres de contexto cabem (None = sem restrição)."""
    if not groq_first(phase, attempt):
        return {"groq_first": False, "budget_chars": None}
    return {"groq_first": True, "budget_chars": prompt_budget_chars(groqkeys.load()["models"])}


# ---------------- na cadeia de modelos e na tela (moved from groqkeys: dependem da política) ----------------
def adjust_chain(chain: List[str]) -> List[str]:
    """Põe o Groq na cadeia de modelos. Modo 'primary': na FRENTE só em fase elegível e dentro das tentativas que o cérebro concede
    (groq_first); nas demais chamadas (planejar/avaliar/triar, tentativas tardias) entra só no FIM, como reserva."""
    if not chain or not groqkeys.available() or any(m.startswith("groq:") for m in chain):
        return chain
    from autodev.engines import base
    gm = "groq:" + groqkeys.load()["model"]
    ctx = base.get_context()
    phase, att = ctx.get("phase"), ctx.get("attempt", 1)
    if chain[0].startswith("gemini") and groq_first(phase, att):
        return [gm] + chain
    if small_front(phase, att, ctx.get("chars")) and not chain[0].startswith(("groq:", "claude")) and groq_attempts(phase) >= 1:
        cap = front_capacity()                                # trabalho pequeno: o Groq grátis vai primeiro SE o pacote cabe no limite medido
        if cap is None or estimate_tokens(ctx["chars"]) <= 0.6 * cap:
            return [gm] + chain
    return chain + [gm]


def view(now: Optional[float] = None) -> Dict[str, Any]:
    """O que o app mostra: tudo, menos a chave inteira."""
    now = now or time.time()
    d, s = groqkeys.load(), groqkeys.state()
    keys = []
    for k in d["keys"]:
        e = s.get(k["id"], {})
        pm = e.get("models", {})
        mods = {m: {"tpm": pm.get(m, {}).get("tpm"), "rem": pm.get(m, {}).get("tpm_rem"), "espera": max(0, int(max(pm.get(m, {}).get("cool_until", 0), pm.get(m, {}).get("bad_until", 0)) - now))} for m in d["models"]}
        wait = max(0, int(e.get("cool_until", 0) - now))
        if not wait and d["models"] and all(mods[m]["espera"] for m in d["models"]):
            wait = min(mods[m]["espera"] for m in d["models"])
        status = "invalida" if e.get("dead") else "espera" if wait else "ok"
        keys.append({"id": k["id"], "label": k["label"], "groqkeys.mask": groqkeys.mask(k["key"]), "status": status, "espera": wait, "modelos": mods,
                     "erro": e.get("last_error", ""), "usos": e.get("uses", 0), "tokens": e.get("tokens", 0), "tpm": e.get("tpm"), "rpd": e.get("rpd")})
    return {"enabled": d["enabled"], "use": d["use"], "model": d["model"], "models": d["models"], "keys": keys, "arquivo": str(groqkeys.cfg_file()), "now": now,
            "aprendizado": stats(), "chars_por_token": cpt(),
            "tpm_max": front_capacity(), "na_frente": front_capable(), "tpm_minimo_na_frente": MIN_FRONT_TPM}
