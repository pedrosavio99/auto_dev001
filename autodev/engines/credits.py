"""CRÉDITOS À VISTA: uma linha por motor na barra lateral, com o número que importa de cada um (o do DeepSeek em destaque: é dinheiro de verdade).
Tudo vem de medidas já feitas (saldo conferido de graça, tokens contados, pings); nada é chute e nada chama a rede."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from autodev.engines import pings, runopts
from autodev.engines.claude import claudemotor
from autodev.engines.deepseek import deepseekkeys
from autodev.engines.groq import groqbrain, groqkeys
from autodev.engines.openrouter import orkeys
from autodev.engines.sense import sensekeys


def _row(id: str, nome: str, estado: str, principal: str, detalhe: str = "", pct: Optional[float] = None, destaque: bool = False,
         rotulo: str = "Pronto", resumo: str = "") -> Dict[str, Any]:
    """`estado` dá a cor (ok verde, aviso/pausa âmbar, sem vermelho), `rotulo` a palavra e `resumo` a linha curta do card (cabe inteira)."""
    return {"id": id, "nome": nome, "estado": estado, "principal": principal, "detalhe": detalhe, "pct": pct, "destaque": destaque,
            "rotulo": rotulo, "resumo": resumo or principal}


def _usd(x: float) -> str:
    return "US$ " + (f"{x:.2f}" if x >= 0.1 or x == 0 else f"{x:.4f}").replace(".", ",")


def summary(now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    rows: List[Dict[str, Any]] = []
    d = deepseekkeys.view(now)
    if d["keys"]:
        bad = [k for k in d["keys"] if k["status"] in ("sem_saldo", "invalida")]
        sd = d["saldo"]
        est = "sem" if bad and len(bad) == len(d["keys"]) else "aviso" if (sd is not None and sd < 0.5) else "ok"
        det = f"hoje {_usd(d['gasto_hoje']['usd'])} · cache {str(d['gasto_hoje']['cache_pct']).replace('.', ',')}%" + (f" · dura ~{str(d['dias_restantes']).replace('.', ',')} dia(s)" if d["dias_restantes"] else "")
        tp = max((k["recarga"] for k in d["keys"] if k.get("recarga")), key=lambda x: x["t"], default=None)
        if tp and now - tp["t"] < 86400:
            det = f"recarga de {_usd(tp['usd'])} reconhecida há {_left(max(60, now - tp['t']))} · " + det
        if sd is not None and sd <= 0:
            est = "sem"
        rot = ("Chave inválida" if all(k["status"] == "invalida" for k in d["keys"]) else "Sem saldo") if est == "sem" else "Pouco saldo" if est == "aviso" else "Pronto"
        if not d["enabled"] and est != "sem":                 # desligado pelo dono: nenhum trabalho vai para ele, então não conta como pronto
            est, rot = "pausa", "Desligado"
        rows.append(_row("deepseek", "DeepSeek", est, "saldo " + (_usd(sd) if sd is not None else "?"), det, None, True, rot,
                         f"saldo {_usd(sd) if sd is not None else '?'} · hoje {_usd(d['gasto_hoje']['usd'])}"))
    s = sensekeys.view(now)
    if s["keys"]:
        h5 = sum(p["h5"] for k in s["keys"] for p in k["pools"].values())
        livres = sum(1 for k in s["keys"] if k["status"] == "ok")
        limites = [p["limite_5h"] for k in s["keys"] for p in k["pools"].values() if p["limite_5h"]]
        fora = " e ".join(m.replace("sensenova-6.8-", "") for m in s["fora"])
        rows.append(_row("sense", "SenseNova", "sem" if not livres else "aviso" if fora else "ok", f"{livres} de {len(s['keys'])} chaves livres",
                         f"{_tok(h5)} em 5 h" + (" · a API ainda não recusou nada (limite real desconhecido)" if not limites else f" · limite observado ~{_tok(min(limites))}"), None,
                         rotulo="Sem cota" if not livres else "Só o lite" if fora == "flash" else "Pronto",
                         resumo=f"{fora} fora do ar · {livres}/{len(s['keys'])} chaves" if fora else f"{livres}/{len(s['keys'])} chaves · {_tok(h5)} em 5 h"))
    o = orkeys.view(now)
    if o["keys"]:
        livres = sum(1 for k in o["keys"] if k["status"] == "ok")
        hoje = sum(k["hoje_gratis"] for k in o["keys"])
        est, rot = ("ok", "Pronto") if livres else ("sem", "Sem cota" if any(k["status"] == "espera" for k in o["keys"]) else "Sem crédito")
        if not o["enabled"] and est != "sem":
            est, rot = "pausa", "Desligado"
        rows.append(_row("openrouter", "OpenRouter", est, f"{livres} de {len(o['keys'])} chaves livres", f"{hoje} pedidos grátis hoje · modelo {o['model']}",
                         rotulo=rot, resumo=f"{livres}/{len(o['keys'])} chaves · {hoje} pedidos hoje"))
    g = groqbrain.view(now)
    if g["keys"]:
        ok = sum(1 for k in g["keys"] if k["status"] == "ok")
        rows.append(_row("groq", "Groq", "ok" if ok else "sem", f"{ok} de {len(g['keys'])} chaves prontas", "só trabalho pequeno e reserva (8 mil tokens/min por conta)",
                         rotulo="Pronto" if ok else "Sem cota", resumo=f"{ok}/{len(g['keys'])} chaves · só trabalho pequeno"))
    c = claudemotor.summary(now)
    if c["enabled"]:
        erro = c["conexao"]["erro"]
        semana = (c["conexao"]["plano"]["windows"].get("seven_day") or {}).get("pct")
        txt = "conta recusada" if erro else ("sem cota · volta em " + _left(c["sem_cota_s"])) if c["sem_cota_s"] else f"{_tok(c['usado_24h'])} de {_tok(c['daily_cap'])} hoje"
        det = erro or ((f"semana do plano {semana:g}% · " if semana is not None else "") + c["estado"])
        gasto = f"{_tok(c['usado_24h'])} de {_tok(c['daily_cap'])}"
        if erro:
            est, rot, curto = "sem", "Recusada", "teste a conexão em Motores"
        elif c["sem_cota_s"]:
            est, rot, curto = "sem", "Sem cota", "plano volta em " + _left(c["sem_cota_s"])
        elif not c["ativo"]:                          # teto do dia (ou fase reprovada): não está trabalhando, e o card tem de dizer
            teto = c["restante"] < c["min_call"]
            est, rot, curto = "pausa", "Pausado", f"teto do dia: {gasto}" if teto else c["estado"].replace("fora das cadeias: ", "")
        else:
            est, rot, curto = "ok", "Pronto", f"{gasto} hoje"
        rows.append(_row("claude", "Claude", est, txt, det, 100 * c["usado_24h"] / max(1, c["daily_cap"]), rotulo=rot, resumo=curto))
    gem = [(m, p) for m, p in pings.load().items() if m.startswith("gemini") and isinstance(p, dict)]
    on = runopts.gemini_on()
    if on:                      # assinatura desligada: o Gemini some da tela (nem como "desligado")
        q = [(p.get("reset_s", 0) - (now - p.get("t", now)), m) for m, p in gem if p.get("status") == "quota"]
        det = (f"sem cota · volta em {_left(max(0, min(q)[0]))}" if q and len(q) == len(gem) else "tem cota" if any(p.get("ok") for _, p in gem) else "ainda não conferido")
        rows.append(_row("gemini", "Gemini", "sem" if q else "ok", "ligado", det, rotulo="Sem cota" if q else "Pronto", resumo=det))
    return {"linhas": rows, "now": now}


def _tok(n: int) -> str:
    n = n or 0
    return f"{n / 1e6:.1f}M".replace(".", ",") if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def _left(sec: float) -> str:
    sec = int(sec)
    d, h, m = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    return f"{d}d {h}h" if d else f"{h}h {m:02d}min" if h else f"{m}min"
