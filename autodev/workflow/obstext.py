"""FRASES PARA GENTE: traduz as mensagens técnicas do laço e monta o resumo e o relatório do "Por dentro" (tela, botão Copiar e `autodev observe`)."""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List

NAMES = {"sensenova": "SenseNova", "groq": "Groq", "openrouter": "OpenRouter", "deepseek": "DeepSeek"}
VERBS = {"read_file": "Leu", "Read": "Leu", "write_file": "Escreveu", "Write": "Escreveu", "edit_file": "Editou", "Edit": "Editou",
         "list_dir": "Listou", "Glob": "Listou", "grep": "Procurou", "Grep": "Procurou", "run_command": "Rodou", "Bash": "Rodou"}
FAILURES = {"serviço/rede instável": "não respondeu", "modelo indisponível": "indisponível", "cota esgotada": "sem cota", "indisponível": "indisponível"}
REPORT_LINES = 40


def model(name: str) -> str:
    """`groq:openai/gpt-oss-120b` -> `gpt-oss-120b (Groq)`; o prefixo do motor é ruído para quem lê."""
    prefix, sep, rest = str(name).partition(":")
    if not sep or prefix not in ("sense", "groq", "or", "deepseek"):
        return str(name)
    via = {"groq": " (Groq)", "or": " (OpenRouter)"}.get(prefix, "")
    return rest.split("/")[-1] + via


def _thousands(n: str) -> str:
    return f"{round(int(n) / 1000)} mil"


def _wait(m: int, s: int) -> str:
    return f"{m} min" if m else f"{s} s"


def _back(seconds: int) -> str:
    return f"{round(seconds / 3600)} h" if seconds >= 5400 else f"{max(1, round(seconds / 60))} min"


def _failure(m: "re.Match") -> str:
    nxt = f"; tentando {model(m.group(3))}" if m.group(3) else ""
    return f"{model(m.group(2))} {FAILURES[m.group(1)]}{nxt}"


RULES = [
    (r"^(\w+): serviço/rede instável \((\d+)\).*", lambda m: f"{NAMES.get(m.group(1), m.group(1))} fora do ar (erro {m.group(2)})"),
    (r"^(\w+): serviço/rede instável \(sem resposta\).*", lambda m: f"{NAMES.get(m.group(1), m.group(1))} não respondeu"),
    (r"^groq: o pacote \(~(\d+) tokens\) não cabe no maior limite medido \((\d+) tokens/min\).*",
     lambda m: f"Groq não aceita: pedido grande demais para o plano gratuito ({_thousands(m.group(1))} tokens, cabem {_thousands(m.group(2))})"),
    (r"^(serviço/rede instável|modelo indisponível|cota esgotada|indisponível) em (\S+)(?: — tentando (\S+))?$", _failure),
    (r"^todos os modelos indisponíveis.*retomo sozinho em (\d+)min(\d+)s", lambda m: f"Nenhum motor respondeu; nova tentativa em {_wait(int(m.group(1)), int(m.group(2)))}"),
    (r"^limite de uso \(quota\) esgotado: todas as chaves(?:/pools)? do (\w+) .*volta em (\d+)s\)", lambda m: f"{m.group(1)} sem cota (volta em cerca de {_back(int(m.group(2)))})"),
    (r"^respondeu com (\S+) \(cota esgotada em (\S+)\)$", lambda m: f"Quem respondeu foi {model(m.group(1))}, porque {model(m.group(2))} estava sem cota"),
    (r"^agente iniciado \((.+)\)$", lambda m: f"Chamou {model(m.group(1))}"),
]


def human(text: str) -> str:
    """A mensagem em português de gente; o que ninguém previu passa como está."""
    for pattern, build in RULES:
        m = re.match(pattern, str(text), re.S)
        if m:
            return build(m)
    return str(text)


def call(name: str, seconds: float, tokens: int) -> str:
    spent = f" e {_tokens(tokens)} tokens" if tokens else ""
    return f"{model(name)} trabalhou {round(seconds)} s{spent}."


def tool(name: str, target: str) -> str:
    return f"{VERBS.get(name, name)} {target}".strip()


def _hour(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def _tokens(n: int) -> str:
    return f"{n / 1e6:.1f}".replace(".", ",") + " milhões de" if n >= 1e6 else _thousands(str(n)) if n >= 1000 else str(n)


def _times(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def summary(d: Dict[str, Any]) -> List[str]:
    """O que está acontecendo, em até duas frases: onde está (e por quê) e o que já custou."""
    task = d.get("tarefa")
    if not task:
        return []
    nodes = {n["id"]: n for n in d["nos"]}
    now, wait = d.get("agora") or {}, d.get("espera")
    where = nodes.get(now.get("no", ""), {}).get("rotulo", "")
    if wait:
        since = f" (desde {_hour(wait['desde'])})" if wait.get("desde") else ""
        why = ": " + "; ".join(wait["motivos"][:3]) if wait.get("motivos") else ""
        first = f"Esperando motor na etapa {where or 'atual'} há {_times(wait['voltas'], 'volta', 'voltas')}{since}{why}."
    elif where:
        attempt = f", tentativa {now['tentativa']}" if now.get("tentativa") else ""
        first = f"Trabalhando agora em {where}{attempt}" + (f", com {model(now['modelo'])}." if now.get("modelo") else ".")
    elif d.get("fazendo"):
        first = f"Agora: {d['fazendo']}, fora desta tarefa."
    else:
        failed = [n["rotulo"] for n in d["nos"] if n["estado"] == "falhou"]
        done = [n["rotulo"] for n in d["nos"] if n["estado"] == "feito"]
        first = ("Tarefa entregue." if task.get("status") == "done" else f"Tarefa falhou em {failed[-1]}." if task.get("status") == "failed" and failed
                 else f"Parada; a última etapa concluída foi {done[-1]}." if done else "Parada.")
    fails = [_times(nodes[i]["falhas"], "reprovação", "reprovações") + " " + word if i == "verificar" else f"{nodes[i]['falhas']} {word}"
             for i, word in (("verificar", "na verificação"), ("portao", "no portão"), ("teste", "no teste"), ("construir", "na construção"))
             if nodes.get(i, {}).get("falhas")]
    total = d.get("totais") or {}
    cost = f"{_tokens(total['tokens'])} tokens em {_times(total['execucoes'], 'execução', 'execuções')}" if total.get("tokens") else ""
    listed = ", ".join(fails[:-1]) + " e " + fails[-1] if len(fails) > 1 else "".join(fails)
    second = "; ".join(x for x in (listed, cost) if x)
    return [first] + ([f"Até aqui: {second}."] if second else [])


def report(name: str, d: Dict[str, Any]) -> str:
    """O mesmo modal em texto puro, para copiar numa conversa ou ler no terminal."""
    task = d.get("tarefa")
    if not task:
        return f"AutoDev · {name}: nenhuma tarefa rodou ainda."
    lines = [f"AutoDev · {name} · {task['id']} {task['title']}", *summary(d), "",
             "Caminho: " + " | ".join(f"{n['rotulo']}: {n['estado']}" + (f" ({n['falhas']})" if n["falhas"] else "") for n in d["nos"]), "", "Logs (mais novo por último):"]
    for x in d["logs"][-REPORT_LINES:]:
        mark = {"erro": "ERRO ", "aviso": "AVISO "}.get(x["nivel"], "")
        many = f" ({x['vezes']} vezes desde {_hour(x['desde'])})" if x["vezes"] > 1 else ""
        raw = f"\n      original: {x['bruto'][:300]}" if mark and x.get("bruto") else ""
        lines.append(f"{_hour(x['t'])} [{x['etapa']}] {mark}{x['texto']}{many}{raw}")
    return "\n".join(lines)
