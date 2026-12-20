"""VIDA DO APP: instância única (porta e arquivo app.json), abrir o navegador, e REABRIR (o mesmo processo se relança na mesma porta e raiz)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional, Tuple

from autodev.core.project import home
from autodev.app.common import PKG_PARENT, ROOT
from autodev.app.harness import Harness
from autodev.app.reopen import REOPEN_INTENT, relaunch_argv
from autodev.workflow import resources, supervisor
from autodev.app.routes import make_handler
from autodev.app import terminal


DEFAULT_PORT = 47831          # incomum de propósito: portas como 3000/8000/8765 já são de outros programas


def port_file() -> Path:
    return home() / "app.json"


def _ping(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return bool(json.loads(r.read()).get("autodev"))
    except Exception:
        return False


def running_port() -> Optional[int]:
    """Porta de um app AutoDev que já esteja de pé (confirmada por ping, não só pelo arquivo)."""
    try:
        info = json.loads(port_file().read_text())
        if _ping(info["port"]):
            return info["port"]
    except Exception:
        pass
    return None


def _bind(h: Harness, port: int) -> Tuple[ThreadingHTTPServer, int]:
    """Tenta a porta pedida e, se estiver ocupada por outro programa, a próxima livre (nunca morre por isso)."""
    last: Optional[Exception] = None
    for cand in list(range(port, port + 40)) + [0]:        # 0 = o sistema escolhe
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", cand), make_handler(h))
            return srv, srv.server_address[1]
        except OSError as e:
            last = e
    raise RuntimeError(f"não achei nenhuma porta livre: {last}")


def _open(url: str) -> None:
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    try:
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        print(f"abra no navegador: {url}")


def is_stale(started: float, code_stamp: float) -> bool:
    """O app que está de pé nasceu antes da última mudança no código do AutoDev: ele ainda roda o código velho."""
    return started + 1.0 < code_stamp


def _renew(port: int) -> None:
    """Reinicia o app velho pelo mesmo caminho do botão "Reabrir app" (ele se relança na mesma porta; os projetos em andamento seguem vivos)."""
    try:
        before = json.loads(port_file().read_text()).get("started")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/app/reopen", data=b"{}", method="POST",
                                     headers={"content-type": "application/json", "x-autodev-intent": REOPEN_INTENT})
        urllib.request.urlopen(req, timeout=5).read()
        for _ in range(60):
            time.sleep(0.5)
            try:
                if _ping(port) and json.loads(port_file().read_text()).get("started") != before:
                    return
            except Exception:
                pass
    except Exception as e:
        print(f"(não consegui reiniciar o app velho: {e}; sigo com ele)", flush=True)


def _hangup(stop: threading.Event, handoff: Optional[List[bool]] = None) -> None:
    """Fechar a janela do terminal (SIGHUP) ou encerrar (SIGTERM) pede para parar TUDO. SIGUSR1 é "outro AutoDev vai assumir o meu lugar": sai sem
    parar os projetos, que o novo adota."""
    def bye(*_): stop.set()

    def hand(*_):
        if handoff is not None:
            handoff.append(True)
        stop.set()
    for sig, fn in ((signal.SIGHUP, bye), (signal.SIGTERM, bye), (signal.SIGUSR1, hand)):
        try:
            signal.signal(sig, fn)
        except (ValueError, OSError):
            pass


def _say(msg: str) -> None:
    """Escreve sem quebrar: com a janela já fechada o terminal não existe mais e print levanta erro."""
    try:
        print(msg, flush=True)
    except (OSError, ValueError):
        pass


def _takeover(port: int) -> None:
    """Já existe um AutoDev de pé (um app sem terminal, ou outra janela): este terminal assume o lugar dele. Os projetos em andamento continuam e
    passam a pertencer a esta janela (fechou, parou)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
            pid = int(json.loads(r.read()).get("pid") or 0)
    except Exception:
        return
    if not pid or pid == os.getpid():
        return
    _say(f"AutoDev: já havia um app aberto (pid {pid}); assumindo o lugar dele. Os projetos em andamento continuam e passam a fechar junto com esta janela.")
    for sig, wait in ((signal.SIGUSR1, 10.0), (signal.SIGKILL, 3.0)):
        try:
            os.kill(pid, sig)
        except OSError:
            return
        end = time.time() + wait
        while time.time() < end and _ping(port):
            time.sleep(0.2)
        if not _ping(port):
            return


def serve(port: int = 0, open_browser: bool = True, auto: bool = True, root: Path = ROOT, show_terminal: bool = False) -> None:
    q = "?auto=1" if auto else ""
    reopen: List[bool] = []
    handoff: List[bool] = []
    stop = threading.Event()                                  # fecha o painel do terminal junto com o servidor
    if show_terminal:
        _hangup(stop, handoff)                                # já na largada: janela fechada logo no começo também para tudo
    up = running_port()
    if up and show_terminal:                     # a janela do terminal é a dona do AutoDev: assume o app que já estava de pé
        _takeover(up)
        up = running_port()
    if up:                                       # instância única: o segundo clique só traz a janela de volta
        try:
            if is_stale(float(json.loads(port_file().read_text()).get("started", 0)), supervisor.code_stamp()):
                print("AutoDev: o app aberto usa código antigo; reiniciando (os projetos em andamento seguem)…", flush=True)
                _renew(up)
                up = running_port() or up
        except (OSError, ValueError):
            pass
        print(f"AutoDev já está rodando em http://127.0.0.1:{up}/")
        if open_browser:
            _open(f"http://127.0.0.1:{up}/{q}")
        if show_terminal:
            terminal.watch(terminal._fetch_http(up), f"http://127.0.0.1:{up}/", stop, act=terminal.http_actions(up, _open, f"http://127.0.0.1:{up}/"))
        return
    h = Harness(root)
    h.orch.start()
    h.pilot.start()
    h.pinger.start()
    sampler = resources.Sampler(resources.discover_roots)
    sampler.start()                               # registro de CPU por projeto em ~/.autodev/resources.jsonl (`autodev cpu` resume)
    srv, real = _bind(h, port or DEFAULT_PORT)
    srv.daemon_threads = True

    def _on_reopen() -> None:
        reopen.append(True)
        threading.Timer(0.4, lambda: (srv.shutdown(), stop.set())).start()   # depois de responder ao clique; shutdown() não pode ser chamado de dentro do laço
    h.on_reopen = _on_reopen
    port_file().parent.mkdir(parents=True, exist_ok=True)
    port_file().write_text(json.dumps({"port": real, "pid": os.getpid(), "started": time.time()}))
    url = f"http://127.0.0.1:{real}/{q}"
    print(f"AutoDev app: {url}", flush=True)           # linha de "pronto" (o lançador espera por ela)
    if real != (port or DEFAULT_PORT):
        print(f"(a porta {port or DEFAULT_PORT} estava ocupada por outro programa; usei {real})", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: _open(url)).start()
    try:
        if show_terminal:                                  # o servidor atende em outra thread e este terminal só mostra o estado
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{real}/"
            terminal.watch(lambda: h.memo.get("overview", lambda: h.orch.overview()), base, stop, act=terminal.http_actions(real, _open, base))
            srv.shutdown()
        else:
            srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        closing = show_terminal and not reopen and not handoff     # janela fechada, q ou Ctrl+C (nunca o "Reabrir app" nem a passagem para outro AutoDev)
        sampler.stop()
        h.orch.stop()
        if closing:
            h.pilot.stop(); h.pinger.stop()                        # o piloto não pode religar o que acabou de ser parado
            _say("AutoDev: parando os projetos e tudo o que eles abriram…")
            n = h.stop_everything()
            _say(f"AutoDev: {n} projeto(s) parado(s). Até a próxima.")
        h.stop_all_products()
        srv.server_close()
        try:
            if json.loads(port_file().read_text()).get("pid") == os.getpid():
                port_file().unlink()
        except Exception:
            pass
    if reopen:                                   # exec: o MESMO processo vira o app novo (quem abriu o app continua dono dele; log e terminal seguem)
        os.chdir(PKG_PARENT)
        os.environ["PYTHONPATH"] = str(PKG_PARENT) + os.pathsep + os.environ.get("PYTHONPATH", "")
        argv = relaunch_argv(real, auto, root)
        print("AutoDev: reabrindo…", flush=True)
        os.execv(argv[0], argv)
