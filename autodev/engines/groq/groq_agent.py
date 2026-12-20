"""AGENTE SOBRE O GROQ: o Groq é só uma API de chat (não edita arquivos). Este módulo faz o papel do `agy`: laço de ferramentas
(ler/escrever/editar/listar/buscar/rodar comando) dentro do worktree, com o mesmo contrato (`AgentResult`) e os mesmos eventos ao vivo.

Regras por código:
  - arquivos só dentro do diretório de trabalho (caminho que escapa é recusado, inclusive por link simbólico);
  - cada chamada ao modelo usa a PRÓXIMA chave do rodízio; 429 -> chave em espera (tempo que o Groq informou) e troca na hora;
    401 -> chave marcada inválida; todas em espera -> resultado de cota (a política espera/volta ao Gemini);
  - 413 (pacote maior que o limite de tokens/min do plano) NÃO é cota: devolve falha explicativa e a política passa ao próximo modelo;
  - vigia de laço (mesma chamada, mesma saída, mesmo alternando com outras, sem editar nada no meio: aviso na 3ª vez, corte na 5ª) e histórico enxugado para não estourar a janela de contexto;
  - vigia de PROGRESSO: ciclos de editar e testar que não passam nenhum teste a mais encerram a chamada (o degrau seguinte assume);
  - perto do limite de passos o modelo é mandado entregar o que já apurou (planejar/avaliar não perdem tudo no passo 80)."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from autodev.core import editing, heavy, verify
from autodev.engines import base
from autodev.engines.groq import groqbrain, groqkeys

MAX_STEPS = 80
WRAP_AT = 0.85                 # fração do tempo (ou do orçamento em US$) a partir da qual o modelo é mandado fechar o trabalho
HARD_BUDGET = 1.25             # fração do orçamento em que a chamada é cortada (o modelo ignorou o pedido de fechar)
MAX_CTX_CHARS = 260_000        # ~75k tokens de histórico; acima disso as saídas antigas de ferramenta são resumidas
TOOL_OUT = 8000
READ_LINES = 400               # read_file sem offset/limit devolve no máximo isto
OUT_CAP = 8192                 # tokens de saída por chamada (fatia a saída: arquivos grandes são escritos em partes)
CMD_TIMEOUT = 300
MAX_GATE = 3                   # quantas vezes o "terminei" pode voltar para o modelo com o erro que o sistema mediu
NOEDIT_AT = 0.55               # construtor que passou desta fração do prazo sem editar NENHUM arquivo é cortado (medido: 14 de 67 estouros não tinham edição alguma)
NOEDIT_STEPS = 3               # ...mas só depois de ao menos estes passos (chamadas ao modelo)
STALL_CYCLES = 5               # ciclos seguidos de editar+testar sem passar nenhum teste a mais (depois da 1ª rodada) encerram a chamada
STEP_WRAP = 5                  # faltando estes passos para MAX_STEPS, o modelo é mandado entregar o resultado
CYCLE_WARN = 3                 # a mesma chamada com a mesma saída pela 3ª vez sem editar nada (mesmo alternando A, B, A...): o modelo é avisado

SYSTEM = ("Você é um agente de programação autônomo. Trabalhe SOMENTE no diretório atual, usando as ferramentas. "
          "Seja econômico: cada passo custa dinheiro. Use grep para achar antes de ler, leia só o trecho necessário (offset/limit), não releia arquivos que já leu, "
          "junte comandos num só e pare assim que o objetivo estiver provado. "
          "Não peça confirmação nem faça perguntas: execute. Leia o necessário, faça as alterações, rode os comandos pedidos para provar o resultado. "
          "Ao terminar, responda com o resultado final em texto (sem chamar ferramenta).")


def _fn(name: str, desc: str, props: Dict[str, Any], req: List[str]) -> Dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}}}


S = {"type": "string"}
TOOLS = [
    _fn("read_file", "Lê um arquivo de texto. offset/limit são em linhas (opcionais).", {"path": S, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, ["path"]),
    _fn("write_file", "Cria ou sobrescreve um arquivo com o conteúdo informado.", {"path": S, "content": S}, ["path", "content"]),
    _fn("edit_file", "Troca um trecho (old) por outro (new). old precisa identificar um único lugar do arquivo; copie as linhas como estão.", {"path": S, "old": S, "new": S}, ["path", "old", "new"]),
    _fn("list_dir", "Lista os arquivos de uma pasta (padrão: a pasta atual).", {"path": S}, []),
    _fn("grep", "Procura um texto/regex nos arquivos (recursivo).", {"pattern": S, "path": S}, ["pattern"]),
    _fn("run_command", "Roda um comando de shell na pasta de trabalho e devolve a saída (stdout+stderr).", {"command": S}, ["command"]),
]


class ToolError(Exception):
    pass


def _safe(cwd: Path, p: str) -> Path:
    root = cwd.resolve()
    t = (root / (p or ".")).resolve()
    if t != root and root not in t.parents:
        raise ToolError("caminho fora do diretório de trabalho")
    return t


def _clip(s: str, n: int = TOOL_OUT) -> str:
    return s if len(s) <= n else s[:n // 2] + f"\n…[{len(s) - n} caracteres omitidos]…\n" + s[-n // 2:]


HEAVY_CMD = re.compile(r"\b(pytest|unittest|node\s+--test|npm\s+(run\s+)?test|jest|vitest|mocha|playwright|autodev\s+ui)\b")


def _run_command(cwd: Path, command: str, bg: Optional[List[int]] = None) -> str:
    """Comando de teste ou de navegador espera uma vaga de trabalho pesado (vários projetos rodando não derrubam a máquina); `ls`/`cat` passam direto."""
    if HEAVY_CMD.search(command):
        with heavy.slot("teste do modelo"):
            return _run_command_now(cwd, command, bg, heavy.child_env(verify.test_env()))
    return _run_command_now(cwd, command, bg, verify.test_env())


def _run_command_now(cwd: Path, command: str, bg: Optional[List[int]], env: Dict[str, str]) -> str:
    """A saída vai para ARQUIVO e só o shell é esperado: um servidor posto em segundo plano não segura mais a chamada até o tempo limite.
    `bg` guarda o grupo de processos para matar o que sobrar no fim da chamada do agente (sem `bg`, mata na hora)."""
    with tempfile.TemporaryFile() as f:
        p = subprocess.Popen(["bash", "-c", command], cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
                             env=env)                         # o mesmo ambiente dos testes do sistema: o que passa para ele passa para o modelo
        with base._LOCK:
            base._ACTIVE.append(p)
        late = ""
        try:
            p.wait(timeout=CMD_TIMEOUT)
        except subprocess.TimeoutExpired:
            late = f"\n[cortado: passou de {CMD_TIMEOUT}s]"
            _kill(p)
            p.wait()
        finally:
            with base._LOCK:
                if p in base._ACTIVE:
                    base._ACTIVE.remove(p)
        if bg is None:
            _kill(p)
        else:
            bg.append(p.pid)
        f.seek(0)
        out = f.read().decode("utf-8", errors="replace")
    return (verify.runner_digest(out, TOOL_OUT) or _clip(out)) + late + f"\n[exit {p.returncode}]"


def test_counts(out: str) -> Optional[Tuple[int, int]]:
    """(passaram, falharam) quando a saída é de um runner de testes (TAP do node, pytest, unittest); None se não é."""
    body = out.rsplit("\n[exit ", 1)
    code = int(body[1].split("]")[0]) if len(body) == 2 and body[1].split("]")[0].lstrip("-").isdigit() else 0
    total, passed, failed = verify.parse_counts(body[0], code)
    return (passed, failed) if total > 0 else None


def _kill(p: subprocess.Popen) -> None:
    verify.signal_session(p.pid, signal.SIGKILL)


def _page(lines: List[str], off: int, limit: int) -> str:
    """Trecho CONTÍGUO do arquivo: corta em fim de linha (nunca no meio do arquivo) e diz de onde continuar."""
    want = lines[off:off + (limit or (READ_LINES if len(lines) > READ_LINES else len(lines)))]
    shown, size = [], 0
    for ln in want:
        if shown and size + len(ln) + 1 > TOOL_OUT:
            break
        shown.append(ln)
        size += len(ln) + 1
    text, end = _clip("\n".join(shown)), off + len(shown)
    if len(shown) < len(want) or (not limit and len(lines) > READ_LINES):
        text += f"\n[arquivo com {len(lines)} linhas; mostrei {off + 1}-{end}. Para continuar use offset={end}, ou grep para achar o trecho]"
    return text


REREAD_NOTE = "(sem mudanças desde a sua leitura anterior deste mesmo trecho, que continua acima na conversa: use aquele texto, não leia de novo)"


def _read_stamp(cwd: Path, a: Dict[str, Any]) -> Optional[tuple]:
    """(chave do trecho, carimbo do arquivo) de um read_file, ou None se não der para saber."""
    try:
        f = _safe(cwd, a.get("path", ""))
        st = f.stat()
        return (str(f), int(a.get("offset") or 0), int(a.get("limit") or 0)), (st.st_mtime_ns, st.st_size)
    except Exception:
        return None


def _read_tool(cwd: Path, a: Dict[str, Any], reads: Dict[Any, Any], n: int, bg: List[int]) -> tuple:
    """read_file que não repete o texto: o MESMO trecho de um arquivo que não mudou, ainda visível na conversa (as 10 últimas saídas nunca são
    mascaradas), devolve um aviso curto (cada repetição custava o arquivo inteiro de novo no contexto). Devolve (saída, saída real para o vigia de ciclo):
    para o vigia a leitura repetida é a MESMA chamada com a MESMA saída de antes."""
    k = _read_stamp(cwd, a)
    before = reads.get(k[0]) if k else None
    if before and before[0] == k[1] and n - before[1] < KEEP_OBS:
        return REREAD_NOTE, before[2]
    out = run_tool(cwd, "read_file", a, bg)
    if k:
        reads[k[0]] = (k[1], n, out)
    return out, out


def run_tool(cwd: Path, name: str, a: Dict[str, Any], bg: Optional[List[int]] = None) -> str:
    """Executa uma ferramenta. Erro vira texto para o modelo corrigir sozinho (nunca derruba o laço)."""
    try:
        if name == "read_file":
            f = _safe(cwd, a.get("path", ""))
            lines = f.read_text(errors="replace").splitlines()
            return _page(lines, max(0, int(a.get("offset") or 0)), int(a.get("limit") or 0))
        if name == "write_file":
            f = _safe(cwd, a.get("path", ""))
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(a.get("content", ""))
            bad = editing.syntax_error(f)
            return (f"escrito: {a.get('path')} ({len(a.get('content', ''))} caracteres)"
                    + (f"\nATENÇÃO: o arquivo está com erro de sintaxe (se for escrito em partes, complete; senão, corrija):\n{bad}" if bad else ""))
        if name == "edit_file":
            f = _safe(cwd, a.get("path", ""))
            txt = f.read_bytes().decode("utf-8")                # sem tradução de fim de linha: CRLF fica CRLF
            try:
                out, note = editing.apply_edit(txt, a.get("old", ""), a.get("new", ""))
            except editing.EditError as e:
                raise ToolError(str(e))
            was_ok = editing.syntax_error(f) is None
            f.write_bytes(out.encode("utf-8"))
            bad = editing.syntax_error(f)
            if bad and was_ok:                                   # recusa na hora, como o SWE-agent: o arquivo nunca fica pior do que estava
                f.write_bytes(txt.encode("utf-8"))
                raise ToolError(f"a edição NÃO foi aplicada: deixaria o arquivo com erro de sintaxe:\n{bad}")
            return f"editado: {a.get('path')}{note}"
        if name == "list_dir":
            d = _safe(cwd, a.get("path", "."))
            return "\n".join(sorted(x.name + ("/" if x.is_dir() else "") for x in d.iterdir() if x.name != ".git"))[:TOOL_OUT] or "(vazia)"
        if name == "grep":
            d = _safe(cwd, a.get("path", "."))
            r = subprocess.run(["grep", "-rInE", "--exclude-dir=.git", "--exclude-dir=node_modules", "-m", "50", "--", a.get("pattern", ""), str(d)],
                               capture_output=True, text=True, timeout=60)
            return _clip(r.stdout.replace(str(cwd.resolve()) + "/", "")) or "(nada encontrado)"
        if name == "run_command":
            return _run_command(cwd, a.get("command", ""), bg)
        raise ToolError(f"ferramenta desconhecida: {name}")
    except ToolError as e:
        return f"ERRO: {e}"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"ERRO: {type(e).__name__}: {groqkeys.redact(e)}"


def _target(name: str, a: Dict[str, Any]) -> str:
    return str(a.get("command") or a.get("path") or a.get("pattern") or "")[:400]


KEEP_OBS = 10                  # observações (saídas de ferramenta) mais recentes que NUNCA são mascaradas (janela M=10 do estudo da JetBrains)
MASK_TO = 0.6                  # ao estourar o limite, mascara em LOTE até este nível: editar o meio do histórico invalida o cache de prefixo, então muda-se de uma vez só


def _trim(messages: List[Dict[str, Any]], limit: int) -> bool:
    """MASCARAMENTO DE OBSERVAÇÕES em lote (técnica medida: metade do custo do agente puro, sem perder acertos; a cada passo custaria 2,6x por quebrar o
    cache). Só age quando o histórico passa de `limit` caracteres; então troca as saídas ANTIGAS de ferramenta (todas menos as últimas KEEP_OBS) por uma
    linha que diz o que era, até ficar em 60% do limite. Mantém o pedido, o raciocínio e as chamadas. Devolve True se mascarou."""
    total = sum(len(str(m.get("content") or "")) + len(str(m.get("reasoning") or "")) for m in messages)
    if total <= limit:
        return False
    target, did = int(limit * MASK_TO), False
    for m in [x for x in messages if x.get("reasoning")][:-KEEP_OBS]:          # raciocínio antigo sai primeiro (o `reasoning_content` do DeepSeek fica)
        total -= len(str(m.pop("reasoning")))
        did = True
    obs = [i for i, m in enumerate(messages) if i >= 2 and m.get("role") == "tool"]
    for i in obs[:-KEEP_OBS]:
        if total <= target:
            break
        m = messages[i]
        if len(m["content"]) > 300 and not m["content"].startswith("[saída antiga"):
            note = f"[saída antiga omitida ({len(m['content'])} caracteres) de {m.get('name') or 'ferramenta'}: rode de novo se precisar]"
            total -= len(m["content"]) - len(note)
            m["content"], did = note, True
    return did


def _quota(msg: str, t0: float, wait: float, tools: int, text: str = "") -> "base.AgentResult":
    return base.AgentResult(False, text, time.time() - t0, error=msg, tools=tools, quota=True, infra="quota", retry_after=int(wait) + 1)


def _sleep(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end and not base._STOP.is_set():
        time.sleep(min(0.25, max(0.0, end - time.time())))


def _chat(messages: List[Dict[str, Any]], models: List[str], deadline: float, emit: Callable[[Dict], None]
          ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional["base.AgentResult"]]:
    """Uma chamada, com o cérebro escolhendo o par chave x modelo. Devolve (resposta, aviso_tool_use, falha): exatamente um vem preenchido."""
    tried: set = set()
    net_fail = 0
    t0 = time.time()
    chars = len(json.dumps(messages, ensure_ascii=False))
    est = groqbrain.estimate_tokens(chars)
    last413 = ""
    said_pace = False
    while True:
        if base._STOP.is_set():
            return None, None, base.AgentResult(False, "", 0, error="interrompido pelo usuário")
        pick = groqbrain.pick_pair(est, models, tried)
        k = pick["key"]
        if k is None:
            if last413:
                return None, None, base.AgentResult(False, "", 0, infra="modelo", quota=True, retry_after=3600,
                                                     error="groq: pedido grande demais para o limite de tokens por minuto do plano (413): " + last413)
            if pick["why"] == "nunca_cabe":
                return None, None, base.AgentResult(False, "", 0, infra="modelo", quota=True, retry_after=1800,
                                                     error=f"groq: o pacote (~{est} tokens) não cabe no maior limite medido ({pick['maxfit']} tokens/min); passo para o próximo modelo sem gastar a chamada")
            wait = pick["wait"] or groqkeys.soonest() or 3600
            why = "todas as chaves/modelos Groq estão em espera ou limite" if groqkeys.load()["keys"] else "nenhuma chave Groq cadastrada"
            return None, None, _quota(f"limite de uso (quota) esgotado: {why} (o primeiro volta em {int(wait)}s)", t0, wait, 0)
        if pick["wait"] > 0:                                   # fatia no tempo: a janela de tokens/min ainda não comporta este pedido
            w = pick["wait"]
            if w > groqbrain.MAX_PACE or time.time() + w > deadline:
                return None, None, _quota(f"limite de uso (quota) da janela de tokens/min: o pedido (~{est} tokens) só cabe em {int(w)}s", t0, w, 0)
            if not said_pace:
                emit({"tipo": "cota", "resumo": f"Groq: esperando a janela de tokens/min renovar ({int(w) + 1}s) para caber ~{est} tokens"})
                said_pace = True
            _sleep(w + 0.3)
            continue
        model = pick["model"]
        pair = (k["id"], model)
        label = (k.get("label") or k["id"]) + " · " + model.split("/")[-1]
        payload = {"model": model, "messages": messages, "tools": TOOLS, "tool_choice": "auto", "temperature": 0.2, "max_tokens": OUT_CAP}
        st, h, body = groqkeys.http("POST", "/chat/completions", k["key"], payload, timeout=max(5.0, min(180.0, deadline - time.time())))
        if st == 200:
            try:
                data = json.loads(body)
                data["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError):
                return None, None, base.AgentResult(False, "", 0, error="resposta inválida do Groq: " + groqkeys.redact(body[:200]))
            u = data.get("usage") or {}
            groqkeys.note_ok(k["id"], u.get("total_tokens", 0), h, model)
            groqkeys.update_cpt(chars, int(u.get("prompt_tokens") or 0))
            data["_model"] = model
            return data, None, None
        if st == 429:
            w = groqkeys.wait_seconds(h, body)
            groqkeys.cooldown(k["id"], w, groqkeys.error_text(body, st), model=model)
            tried.add(pair)
            emit({"tipo": "cota", "resumo": f"Groq: {label} em espera por {int(w)}s — trocando para o próximo par chave/modelo"})
            continue
        if st == 401:
            groqkeys.kill(k["id"], "o Groq recusou a chave (401)")
            tried.update((k["id"], m) for m in models)
            emit({"tipo": "erro", "resumo": f"Groq: {(k.get('label') or k['id'])} foi recusada (401) — marcada como inválida"})
            continue
        if st == 413:
            lim = re.search(r"Limit (\d+)", body)
            if lim:
                groqkeys.learn_limit(k["id"], model, int(lim.group(1)))              # aprendeu o limite real deste par
            last413 = groqkeys.error_text(body, st)
            tried.add(pair)
            emit({"tipo": "cota", "resumo": f"Groq: {label} recusou o tamanho do pedido (413); tentando outro modelo"})
            continue
        if st == 404 or (st == 400 and re.search(r"model.{0,60}(not found|does not exist|decommissioned|not supported)|model_not_found", body, re.I)):
            groqkeys.mark_model_bad(k["id"], model, 3600, groqkeys.error_text(body, st))
            tried.add(pair)
            emit({"tipo": "erro", "resumo": f"Groq: o modelo {model} não está disponível nesta chave — usando o próximo"})
            continue
        if st == 400 and "tool_use_failed" in body:
            return None, groqkeys.error_text(body, st), None
        if st == 0 or st >= 500 or st == 403:
            net_fail += 1
            if net_fail >= 3:
                msg = f"groq: serviço/rede instável ({st or 'sem resposta'}): {groqkeys.error_text(body, st)}"
                return None, None, base.AgentResult(False, "", 0, error=msg, quota=True, infra="rede", retry_after=30)
            _sleep(min(2 * net_fail, 5))
            continue
        return None, None, base.AgentResult(False, "", 0, error=f"groq: erro {st}: {groqkeys.error_text(body, st)}")


def run_loop(prompt: str, cwd: Path, name: str, timeout: int, on_event: Optional[Callable[[Dict], None]], **kw: Any) -> "base.AgentResult":
    """Laço de ferramentas + faxina: o que o agente deixou rodando em segundo plano morre quando a chamada termina."""
    bg: List[int] = []
    try:
        return _loop(prompt, cwd, name, timeout, on_event, bg=bg, **kw)
    finally:
        _kill_all(bg)


def _kill_all(bg: List[int]) -> None:
    while bg:
        verify.signal_session(bg.pop(), signal.SIGKILL)


def _loop(prompt: str, cwd: Path, name: str, timeout: int, on_event: Optional[Callable[[Dict], None]], *, bg: List[int], prefix: str, label: str,
             chat: Callable, pool: List[str], limit_chars: int = MAX_CTX_CHARS, keep_reasoning: Any = False, budget: Optional[float] = None) -> "base.AgentResult":
    """Laço de ferramentas independente do provedor: `chat(messages, pool, deadline, emit)` devolve (resposta, aviso, falha) como o `_chat` do Groq.
    Cada resposta emite um evento com `modelo` e `tokens` reais (a tela mostra o que está em uso e quanto gastou)."""
    emit = (lambda e: on_event(e) if on_event else None)
    t0 = time.time()
    deadline = t0 + timeout
    messages: List[Dict[str, Any]] = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    tokens = tools = bad_calls = cuts = 0
    cost = 0.0
    wrapped = False
    seen: Dict[Any, int] = {}                              # vigia de ciclo: chamada+saída -> vezes desde a última edição
    warned = False
    edited_any = False                                     # algum arquivo foi escrito nesta chamada?
    reads: Dict[Any, Any] = {}                             # leitura de arquivo já feita: (arquivo, offset, limit) -> (carimbo do arquivo, nº da chamada)
    phase = base.get_context().get("phase")
    edited, stall, best = False, 0, None                   # vigia de progresso: editou desde o último teste? ciclos sem melhora, melhor (passaram, falharam)
    gate, gated = base.get_context().get("gate"), 0        # o runner confere o "terminei" por código (testes), na mesma conversa
    rfield = "reasoning_content" if keep_reasoning is True else (keep_reasoning or "")
    used = name
    emit({"tipo": "inicio", "resumo": f"agente iniciado ({prefix}{name})", "modelo": prefix + name})

    def done(ok: bool, text: str = "", error: str = "") -> "base.AgentResult":
        r = base.AgentResult(ok, text, time.time() - t0, tokens, error=error, tools=tools, cost=cost)
        r.model = prefix + used
        return r

    for step in range(MAX_STEPS):
        if time.time() > deadline:
            return done(False, error=f"timeout de {timeout}s")
        if phase == "builder" and not edited_any and step >= NOEDIT_STEPS and time.time() > t0 + NOEDIT_AT * timeout:
            err = f"sem progresso: nenhuma edição em {int(time.time() - t0)}s ({int(NOEDIT_AT * 100)}% do prazo): o modelo só investigou; o próximo degrau assume"
            emit({"tipo": "erro", "resumo": err})
            return done(False, error=err)
        if budget and cost >= HARD_BUDGET * budget:
            emit({"tipo": "erro", "resumo": f"orçamento da chamada estourado (US$ {cost:.3f} de US$ {budget:.2f}): cortei para não gastar mais"})
            return done(False, error=f"orçamento da chamada esgotado (US$ {cost:.3f} de US$ {budget:.2f})")
        if not wrapped and (time.time() > t0 + WRAP_AT * timeout or (budget and cost >= WRAP_AT * budget)):
            wrapped = True                                          # tempo quase acabando: entrega agora o que já apurou em vez de estourar e perder tudo
            messages.append({"role": "user", "content": "O tempo está acabando. Pare de investigar AGORA e entregue o resultado final no formato pedido, com o que você já verificou "
                                                        "(o que não deu tempo de verificar, declare como não verificado)."})
            emit({"tipo": "cota", "resumo": f"{'orçamento' if budget and cost >= WRAP_AT * budget else 'tempo'} acabando ({int(WRAP_AT * 100)}%): pedi ao modelo para entregar o resultado agora"})
        if not wrapped and step >= MAX_STEPS - STEP_WRAP:
            wrapped = True                                          # sem isto o passo 80 jogava fora tudo o que planejar/avaliar já tinham apurado
            messages.append({"role": "user", "content": f"Você está no limite de passos (faltam {MAX_STEPS - step}). Pare de investigar AGORA e entregue o resultado final "
                                                        "no formato pedido, com o que você já verificou (o que não deu tempo de verificar, declare como não verificado)."})
            emit({"tipo": "cota", "resumo": f"limite de passos chegando ({step}/{MAX_STEPS}): pedi ao modelo para entregar o resultado agora"})
        ts = time.time()
        data, tool_warn, fail = chat(messages, pool, deadline, emit)
        if fail is not None:
            if fail.infra == "rede" and time.time() >= deadline - 5:     # o último pedido só estourou porque o PRAZO DA CHAMADA acabou: não é rede
                emit({"tipo": "erro", "resumo": f"timeout de {timeout}s"})
                return done(False, error=f"timeout de {timeout}s")       # como "rede", a política recomeçava do zero por até 3 h, sem contar tentativa
            fail.seconds, fail.tools, fail.tokens, fail.cost = time.time() - t0, tools, tokens, cost
            if fail.error and not fail.error.startswith("interrompido"):
                emit({"tipo": "erro", "resumo": fail.error[:200]})
            return fail
        if tool_warn is not None:                                   # o modelo montou uma chamada de ferramenta inválida: peça de novo
            bad_calls += 1
            if bad_calls >= 4:
                return done(False, error=f"{label}: o modelo não conseguiu montar chamadas de ferramenta válidas: " + tool_warn[:160])
            messages.append({"role": "user", "content": "Sua última chamada de ferramenta foi inválida (JSON/argumentos). Tente de novo, com argumentos JSON válidos."})
            continue
        bad_calls = 0
        used = data.get("_model", used)
        choice = data["choices"][0]
        msg = choice["message"]
        cut = choice.get("finish_reason") == "length"
        u = data.get("usage") or {}
        step = int(u.get("total_tokens", 0) or 0)
        tokens += step
        cost += float(data.get("_cost") or 0.0)
        emit({"tipo": "pensamento", "resumo": f"modelo respondeu ({u.get('completion_tokens', 0)} tokens, {round(time.time() - ts, 1)}s, {used.split('/')[-1]}{(' · ' + data['_key']) if data.get('_key') else ''})",
              "modelo": prefix + used, "tokens": step, "chave": data.get("_key", ""),
              **({"custo": float(data["_cost"]), "cache": int(data.get("_hit") or 0)} if data.get("_cost") is not None else {})})
        calls = msg.get("tool_calls") or []
        if not calls:
            text = (msg.get("content") or "").strip()
            if cut and not text and cuts < 2:                       # modelo de raciocínio gastou tudo pensando: pede para ir direto ao ponto
                cuts += 1
                messages.append({"role": "user", "content": "Sua resposta foi cortada pelo limite de saída antes de terminar. Pense menos e execute: use as ferramentas agora."})
                continue
            if text:
                emit({"tipo": "resposta", "resumo": text[:1200]})
            if gate and gated < MAX_GATE and not base._STOP.is_set() and not re.search(r"(?m)^\s*PRECISA:", text):
                _kill_all(bg)                               # servidor que o modelo deixou ligado não atrapalha a suíte
                emit({"tipo": "pensamento", "resumo": "sistema conferindo o resultado (testes)…"})
                tg = time.time()
                try:
                    problem = gate(text)
                except Exception as e:                      # a conferência é um extra: o runner confere de novo depois
                    problem = None
                    emit({"tipo": "erro", "resumo": f"conferência não rodou: {type(e).__name__}: {str(e)[:160]}"})
                spent = time.time() - tg
                t0 += spent                                 # rodar a suíte não gasta o tempo do modelo
                deadline += spent
                if problem:
                    gated += 1
                    emit({"tipo": "pensamento", "resumo": f"conferência {gated}/{MAX_GATE} reprovou, o modelo corrige: {problem[:300]}"})
                    messages.append({"role": "assistant", "content": text or "(terminei)"})
                    messages.append({"role": "user", "content": f"AINDA NÃO ESTÁ PRONTO. O sistema conferiu e achou isto:\n\n{problem}\n\nCorrija agora, com as ferramentas. "
                                                                "Os arquivos que você já escreveu continuam na pasta."})
                    seen.clear()
                    stall, edited = 0, False                # o sistema mostrou o erro medido: a contagem de ciclos recomeça
                    continue
            return done(True, text)
        am = {"role": "assistant", "content": msg.get("content") or "", "tool_calls": [{"id": c.get("id", ""), "type": "function", "function": c.get("function") or {}} for c in calls]}
        if rfield and msg.get(rfield) is not None:          # o raciocínio volta junto das ferramentas (DeepSeek exige; no SenseNova o modelo lembra o porquê)
            am[rfield] = msg[rfield]
        messages.append(am)
        nudge = False
        for c in calls:
            fn = c.get("function") or {}
            tname = fn.get("name", "?")
            try:
                args = json.loads(fn.get("arguments") or "{}")
                if not isinstance(args, dict):
                    raise ValueError("argumentos precisam ser um objeto")
            except ValueError as e:
                out, args = ("ERRO: sua resposta foi CORTADA pelo limite de saída. Divida em partes menores: crie o arquivo com o começo e complete com edit_file."
                             if cut else f"ERRO: argumentos inválidos ({e})"), {}
            else:
                tools += 1
                emit({"tipo": "ferramenta", "ferramenta": tname, "resumo": _target(tname, args), "estado": "rodando"})
                t1 = time.time()
                out, sigout = _read_tool(cwd, args, reads, tools, bg) if tname == "read_file" else (None, None)
                if out is None:
                    out = sigout = run_tool(cwd, tname, args, bg)
                emit({"tipo": "ferramenta", "ferramenta": tname, "resumo": _target(tname, args)[:200], "estado": "feito",
                      "saida": out[:700], "seg": round(time.time() - t1, 1)})
                if tname in ("write_file", "edit_file") and not out.startswith("ERRO"):
                    seen.clear()                            # mudou arquivo: repetir a leitura ou o teste agora é legítimo
                else:
                    sig = (tname, json.dumps(args, sort_keys=True, ensure_ascii=False), sigout)
                    seen[sig] = n = seen.get(sig, 0) + 1
                    if n >= base.LOOP_LIMIT:
                        err = f"laço detectado: {n}x o mesmo comando com a mesma saída, sem editar nada no meio ({_target(tname, args)[:90]})"
                        emit({"tipo": "erro", "resumo": err})
                        return done(False, error=err)
                    if n == CYCLE_WARN and not warned:
                        warned = nudge = True
                        emit({"tipo": "cota", "resumo": f"repetição: {n}x a mesma chamada com a mesma saída ({_target(tname, args)[:90]}); avisei o modelo"})
                if tname in ("write_file", "edit_file") and not out.startswith("ERRO"):
                    edited = edited_any = True
                    reads.clear()
                elif tname == "run_command" and (tc := test_counts(out)):
                    better = best is None or tc[1] < best[1] or tc[0] > best[0]
                    best = (max(tc[0], best[0]), min(tc[1], best[1])) if best else tc
                    if tc[1] == 0 or better:
                        stall = 0
                    elif edited:
                        stall += 1
                    edited = False
                    if stall >= STALL_CYCLES:
                        err = f"sem progresso: {stall} ciclos de editar e testar sem passar nenhum teste a mais (melhor: {best[1]} falhas)"
                        emit({"tipo": "erro", "resumo": err})
                        return done(False, error=err)
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "name": tname, "content": out})
        if nudge:                                           # depois das respostas das ferramentas (a API exige essa ordem)
            messages.append({"role": "user", "content": f"Atenção: você já fez a mesma chamada {CYCLE_WARN} vezes e recebeu a mesma saída, sem mudar nenhum arquivo "
                                                        "no meio. Repetir não traz informação nova. Mude de abordagem agora: edite o código com o que já sabe, "
                                                        "ou entregue o resultado (ou PRECISA: o que falta)."})
        if _trim(messages, limit_chars):
            emit({"tipo": "cota", "resumo": "contexto enxuto: saídas antigas de ferramenta mascaradas em lote (o cache recomeça uma vez)"})
    return done(False, error=f"{label}: passou de {MAX_STEPS} passos sem concluir")


def call_groq(prompt: str, cwd: Path, model: str, timeout: int = 900, on_event: Optional[Callable[[Dict], None]] = None) -> "base.AgentResult":
    name = model.split(":", 1)[1] if model.startswith("groq:") else model
    pool = [name] + [m for m in groqkeys.load()["models"] if m != name]            # o pedido vem com o preferido; os demais são reserva por limite próprio
    budget = groqbrain.prompt_budget_chars(pool)
    return run_loop(prompt, cwd, name, timeout, on_event, prefix="groq:", label="groq", chat=_chat, pool=pool,
                    limit_chars=min(MAX_CTX_CHARS, budget) if budget else MAX_CTX_CHARS)
