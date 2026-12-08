"""Cofre de leitura: ver, copiar e BAIXAR todas as chaves que o dono colou (Claude, DeepSeek, SenseNova, Groq).

Antes a tela só mostrava a máscara (gsk_…abcd): o dono não conseguia ler, copiar nem levar as chaves para outra máquina.
As chaves continuam em `~/.autodev/*.json` (permissão 600, fora do git); este módulo só LÊ e monta o texto que o NAVEGADOR
do dono baixa. Regras por código:
  - só sai pelo pedido explícito `POST /api/keys/export` com o cabeçalho `x-autodev-intent: export-keys` (um site qualquer
    não consegue mandar esse cabeçalho sem passar por uma checagem prévia do navegador que o servidor não responde) e com
    `Host` local (barra DNS rebinding);
  - a resposta vai com `cache-control: no-store` e nada é gravado em log, evento ou relatório;
  - o texto baixado pode ser COLADO INTEIRO na caixa "Adicionar chaves" (outra máquina): as etiquetas ficam em comentário.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from autodev.engines.claude import claude_agent
from autodev.engines.deepseek import deepseekkeys
from autodev.engines.groq import groqkeys
from autodev.engines.openrouter import orkeys
from autodev.engines.sense import sensekeys

INTENT = "export-keys"
NOMES = {"claude": "Claude", "deepseek": "DeepSeek", "sense": "SenseNova", "openrouter": "OpenRouter", "groq": "Groq"}


def collect() -> List[Dict[str, Any]]:
    """Todas as chaves guardadas, inteiras, na ordem da tela (Claude, DeepSeek, SenseNova, OpenRouter, Groq)."""
    out: List[Dict[str, Any]] = []
    a = claude_agent.load_auth()
    if a.get("key"):
        out.append({"provider": "claude", "nome": NOMES["claude"], "id": "claude", "label": "chave de API", "key": a["key"], "added": 0})
    for prov, mod in (("deepseek", deepseekkeys), ("sense", sensekeys), ("openrouter", orkeys), ("groq", groqkeys)):
        for k in mod.load().get("keys", []):
            out.append({"provider": prov, "nome": NOMES[prov], "id": k["id"], "label": k.get("label") or "", "key": k["key"], "added": k.get("added", 0)})
    return out


def _stamp(now: Optional[float]) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now if now is not None else time.time()))


def export_text(items: Optional[List[Dict[str, Any]]] = None, now: Optional[float] = None) -> str:
    items = collect() if items is None else items
    lines = [f"# Chaves do AutoDev — exportado em {_stamp(now)}",
             "# ATENÇÃO: quem tem este arquivo usa as suas contas (e gasta o seu saldo). Guarde num lugar seguro;",
             "# não envie por mensagem, não suba no git. Para restaurar em outra máquina: abra Motores > Adicionar chaves",
             "# e cole este arquivo inteiro (as linhas que começam com # são ignoradas).", ""]
    for prov in NOMES:
        grupo = [i for i in items if i["provider"] == prov]
        if not grupo:
            continue
        lines.append(f"[{NOMES[prov]}]")
        for i in grupo:
            lines.append(f"# {i['label']}" if i["label"] else "#")
            lines.append(i["key"])
        lines.append("")
    if not items:
        lines.append("(nenhuma chave cadastrada)")
    return "\n".join(lines).rstrip() + "\n"


def export_json(items: Optional[List[Dict[str, Any]]] = None, now: Optional[float] = None) -> str:
    items = collect() if items is None else items
    chaves = [{"provider": i["provider"], "label": i["label"], "key": i["key"], "added": i["added"]} for i in items]
    return json.dumps({"exportado_em": _stamp(now), "aviso": "contém segredos: guarde com cuidado, não suba no git", "chaves": chaves}, ensure_ascii=False, indent=1) + "\n"


def payload(now: Optional[float] = None) -> Dict[str, Any]:
    items = collect()
    return {"ok": True, "count": len(items), "chaves": items, "texto": export_text(items, now), "json": export_json(items, now),
            "arquivo": "autodev-chaves-" + time.strftime("%Y%m%d", time.localtime(now if now is not None else time.time()))}


def request_ok(host: str, intent: str, port: int) -> bool:
    """O pedido veio da tela do próprio app? (intenção declarada + Host local na porta do servidor)."""
    return intent == INTENT and (host or "").lower() in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")
