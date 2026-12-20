"""PAINEL NO TERMINAL (o ícone do AutoDev abre isto): estado dos projetos em texto leve, teclas para iniciar/parar, link fixo do navegador no topo."""
from __future__ import annotations

import json
import os
import select
import shutil
import sys
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from autodev.core import heavy

COLORS = {"Trabalhando": "32", "Na fila": "33", "Atenção": "31", "Concluído": "36", "Parado": "90", "Esperando cota": "33"}
KEYS = "↑↓ escolher   s iniciar/parar   a iniciar todos   b navegador   q sair e parar tudo"
BAR = 12


def modo(tty: bool, browser: bool, no_browser: bool) -> Tuple[str, bool]:
    """(modo, abrir o navegador). Com terminal (o ícone abre um) o app mostra o painel aqui e NÃO abre o navegador (o link fica na tela e a
    tecla `b` abre); sem terminal roda só o servidor e abre o navegador como antes. `--browser` abre também; `--no-browser` nunca abre."""
    return ("terminal" if tty else "servidor"), bool(browser or (not tty and not no_browser))


def estado(p: Dict[str, Any]) -> str:
    c = p.get("counts") or {}
    if p.get("erro"):
        return "Atenção"
    if p.get("running"):
        return "Esperando cota" if (p.get("active") or {}).get("cota") else "Trabalhando"
    if p.get("queued"):
        return "Na fila"
    if (c.get("failed") or 0) and not (c.get("pending") or 0):
        return "Atenção"
    if (c.get("done") or 0) and not (c.get("pending") or 0) and not (c.get("running") or 0):
        return "Concluído"
    return "Parado"


def barra(feitas: int, total: int, largura: int = BAR) -> str:
    cheio = int(largura * feitas / total) if total > 0 else 0
    return "█" * cheio + "░" * (largura - cheio)


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def meminfo() -> Tuple[int, int]:
    """(usada, total) em MB, lido de /proc/meminfo."""
    try:
        kv = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo") if l.split()[1:2] and l.split()[1].isdigit()}
        return (kv["MemTotal"] - kv["MemAvailable"]) // 1024, kv["MemTotal"] // 1024
    except (OSError, KeyError, IndexError, ValueError):
        return 0, 0


def render(ov: Dict[str, Any], url: str, load: Tuple[float, float, float], cores: int, heavy: Dict[str, Any], mem: Tuple[int, int],
           largura: int = 100, cor: bool = False, sel: int = -1, aviso: str = "") -> str:
    def cut(s: str) -> str:
        return s if len(s) <= largura else s[:largura - 1] + "…"

    def paint(s: str, code: str) -> str:
        return f"\x1b[{code}m{s}\x1b[0m" if cor else s
    used, total = mem
    projs = ov.get("projects", [])
    out: List[str] = [cut(" " + paint("AutoDev", "1;36")), paint(cut(" " + "─" * (largura - 2)), "90"),
                      cut(f" Navegador   {paint(url, '4')}   (tecla b abre)"),
                      cut(f" Máquina     carga {_n(load[0])} em {cores} núcleos | vagas pesadas {len(heavy.get('held', []))} de {heavy.get('slots', 0)}"
                          + (f" | memória {_n(used / 1024)} de {_n(total / 1024)} GB" if total else "")),
                      cut(f" Orquestra   {ov.get('running', 0)} rodando de {ov.get('max_parallel', 0)} vagas, {len(ov.get('queue', []))} na fila"
                          + (" | esperando cota" if ov.get("quota") else "")),
                      "", paint(cut(f"   {'PROJETO':<15}{'ESTADO':<15}{'PROGRESSO':<{BAR + 10}}AGORA"), "90")]
    for i, p in enumerate(projs):
        c = p.get("counts") or {}
        total_t = sum(c.get(k, 0) for k in ("pending", "running", "done", "failed"))
        st = estado(p)
        a = p.get("active") or {}
        if p.get("erro"):
            now, prog = p["erro"], "-"
        else:
            prog = f"{barra(c.get('done', 0), total_t)} {c.get('done', 0)}/{total_t}" if c else "-"
            if a.get("task"):
                now = " ".join(x for x in (a.get("task"), a.get("phase"), "-", str(a.get("title") or "")[:60]) if x)
            else:
                now = f"{p.get('ready', 0)} prontas" + (f", {p['failed']} com problema" if p.get("failed") else "") if c else ""
        mark = "▸" if i == sel else " "
        line = cut(f" {mark} {str(p.get('name', ''))[:14]:<15}{st:<15}{prog:<{BAR + 10}}{now}")
        if cor:
            line = line.replace(st, paint(st, COLORS.get(st, "0")), 1)
            if i == sel:
                line = line.replace(mark, paint(mark, "1;36"), 1)
        out.append(line)
    out += ["", paint(cut(" " + "─" * (largura - 2)), "90"), paint(cut(" " + KEYS), "90")]
    if aviso:
        out.append(cut(" " + aviso))
    return "\n".join(out)


# ---------------------------------------------------------------- teclas
def parse_key(raw: bytes) -> Optional[str]:
    if raw == b"\x1b[A":
        return "up"
    if raw == b"\x1b[B":
        return "down"
    if raw == b"\x03":
        return "q"
    return {"k": "up", "j": "down", "s": "s", "a": "a", "b": "b", "q": "q"}.get(raw.decode("utf-8", "ignore").lower()) if len(raw) == 1 else None


class Controller:
    """Qual projeto está escolhido e o que cada tecla pede. Não faz nada sozinho: devolve (ação, argumento) para quem chamou executar."""

    def __init__(self) -> None:
        self.sel = 0

    def press(self, key: str, ov: Dict[str, Any]) -> Tuple[Optional[str], Any]:
        projs = ov.get("projects", [])
        if key in ("up", "down"):
            if projs:
                self.sel = (self.sel + (1 if key == "down" else -1)) % len(projs)
            return None, ""
        if key == "q":
            return "quit", ""
        if key == "b":
            return "browser", ""
        if not projs:
            return None, "nenhum projeto"
        if key == "a":
            names = [p["name"] for p in projs if not p.get("running") and not p.get("erro")]
            return ("start_all", names) if names else (None, "todos já estão rodando")
        if key == "s":
            p = projs[self.sel % len(projs)]
            if p.get("erro"):
                return None, f"{p['name']}: com erro, não dá para iniciar"
            return ("stop" if p.get("running") else "start"), p["name"]
        return None, ""


# ---------------------------------------------------------------- vida do painel
def _post(port: int, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def http_actions(port: int, open_url: Callable[[str], None], url: str) -> Callable[[str, Any], str]:
    """O que cada ação faz: chama o app (o mesmo caminho dos botões da tela) e devolve uma frase para o rodapé."""
    def act(kind: str, arg: Any) -> str:
        try:
            if kind == "browser":
                open_url(url)
                return "abrindo no navegador"
            if kind == "start":
                r = _post(port, "/api/orch/start", {"p": arg})
                return f"{arg}: " + ("iniciando" if r.get("ok") else str(r.get("erro", "não iniciou")))
            if kind == "stop":
                r = _post(port, "/api/stop", {"p": arg})
                return f"{arg}: " + ("parando" if r.get("ok") else str(r.get("erro", "não parou")))
            if kind == "start_all":
                res = [_post(port, "/api/orch/start", {"p": n}).get("ok") for n in arg]
                return f"iniciando {sum(1 for x in res if x)} de {len(arg)} projetos"
        except Exception as e:
            return f"não deu certo: {e}"
        return ""
    return act


def _fetch_http(port: int) -> Callable[[], Dict[str, Any]]:
    def f() -> Dict[str, Any]:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview", timeout=10) as r:
            return json.loads(r.read())
    return f


def snapshot(ov: Optional[Dict[str, Any]], url: str, cor: bool, sel: int = -1, aviso: str = "", erro: str = "") -> str:
    size = shutil.get_terminal_size((100, 30)).columns
    size = size if size >= 40 else 100                          # terminal sem tamanho informado (ou minúsculo): linha inteira
    if ov is None:
        return f"AutoDev - painel no navegador: {url}\nnão consegui ler o estado agora: {erro}"
    return render(ov, url, os.getloadavg(), os.cpu_count() or 1, heavy.status(), meminfo(), largura=size - 1, cor=cor, sel=sel, aviso=aviso)


def watch(fetch: Callable[[], Dict[str, Any]], url: str, stop: Optional[threading.Event] = None, interval: float = 2.5, out=None,
          act: Optional[Callable[[str, Any], str]] = None, stdin=None) -> None:
    """Desenha o painel e atende as teclas até `q`/Ctrl+C. Dorme em `select` (zero CPU entre uma coisa e outra); só redesenha quando o texto muda."""
    out, stdin = out or sys.stdout, stdin or sys.stdin
    tty_in, tty_out = bool(getattr(stdin, "isatty", lambda: False)()), bool(getattr(out, "isatty", lambda: False)())
    stop = stop or threading.Event()
    ctl, aviso, aviso_ate, last_draw, ov, erro = Controller(), "", 0.0, "", None, ""
    old = None
    if tty_in:
        import termios
        import tty
        old = termios.tcgetattr(stdin.fileno())
        tty.setcbreak(stdin.fileno())
    if tty_out:
        out.write("\x1b[?1049h\x1b[?25l")                         # tela própria (ao sair, o terminal volta como estava) e cursor escondido
    next_fetch = 0.0
    try:
        while not stop.is_set():
            now = time.monotonic()
            if now >= next_fetch:
                try:
                    ov, erro = fetch(), ""
                except Exception as e:
                    erro = str(e)
                next_fetch = now + interval
            text = snapshot(ov, url, tty_out, ctl.sel, aviso if now < aviso_ate else "", erro)
            if text != last_draw:
                try:
                    out.write("\x1b[H\x1b[2J" + text + "\n")
                    out.flush()
                except (OSError, ValueError):                 # a janela fechou: sair, não insistir
                    break
                last_draw = text
            if not tty_in:
                stop.wait(interval)
                continue
            if select.select([stdin], [], [], 0.5)[0]:
                key = parse_key(os.read(stdin.fileno(), 8))
                if key:
                    kind, arg = ctl.press(key, ov or {})
                    if kind == "quit":
                        break
                    if kind and act:
                        aviso, aviso_ate, next_fetch = act(kind, arg), time.monotonic() + 6, 0.0
                    elif arg:
                        aviso, aviso_ate = str(arg), time.monotonic() + 6
    except KeyboardInterrupt:
        pass
    finally:
        if old is not None:
            import termios
            termios.tcsetattr(stdin.fileno(), termios.TCSADRAIN, old)
        if tty_out:
            try:
                out.write("\x1b[?25h\x1b[?1049l")
                out.flush()
            except (OSError, ValueError):
                pass
