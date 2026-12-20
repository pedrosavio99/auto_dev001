"""Verificação VISUAL aterrada em código: roda o produto de verdade, tira capturas de tela num Firefox real e entrega os
arquivos ao avaliador (que os abre e descreve). Também serve o botão "Abrir produto" do app."""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from autodev.core import heavy


def firefox() -> Optional[str]:
    cands = sorted(Path.home().glob(".cache/ms-playwright/firefox-*/firefox/firefox"), reverse=True)
    return str(cands[0]) if cands else shutil.which("firefox")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def start_product(project, timeout: float = 20.0) -> Tuple[Optional[subprocess.Popen], int, str]:
    """Sobe o servidor do produto numa porta livre. Devolve (processo, porta, erro)."""
    prod = project.cfg.get("product") or {}
    cmd = prod.get("serve_cmd")
    if not cmd:
        return None, 0, "o projeto não tem serve_cmd (não é um produto web)"
    port = free_port()
    log = tempfile.NamedTemporaryFile("w+", prefix="autodev-product-", suffix=".log", delete=False)
    proc = subprocess.Popen(cmd, shell=True, cwd=str(project.dir), stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PORT": str(port), prod.get("port_env", "PORT"): str(port)})   # "$PORT" no comando serve para qualquer servidor
    log.close()
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            out = Path(log.name).read_text(errors="ignore")[-600:]
            return None, 0, f"o servidor saiu na hora (código {proc.returncode}): {out}"
        if _listening(port):
            return proc, port, ""
        time.sleep(0.25)
    stop(proc)
    return None, 0, f"o servidor não abriu a porta em {int(timeout)}s: " + Path(log.name).read_text(errors="ignore")[-400:]


def stop(proc: Optional[subprocess.Popen]) -> None:
    if not proc:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.wait(timeout=4)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=3)
        except Exception:
            pass


class _Wrap(BaseHTTPRequestHandler):
    hold = 4.0

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/slow":                                  # segura o evento load: dá tempo de WebGL/JS desenharem
            time.sleep(self.hold)
            data, ct = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;", "image/gif"
        else:
            target = parse_qs(u.query).get("u", [""])[0]
            data = (f'<html><body style="margin:0"><iframe src="{target}" style="width:100vw;height:100vh;border:0"></iframe>'
                    f'<img src="/slow" width="1" height="1" style="position:absolute"></body></html>').encode()
            ct = "text/html"
        self.send_response(200); self.send_header("content-type", ct); self.send_header("content-length", str(len(data))); self.end_headers()
        self.wfile.write(data)


def screenshot(url: str, out: Path, width: int = 1280, height: int = 800, hold: float = 4.0, timeout: int = 70) -> bool:
    ff = firefox()
    if not ff:
        return False
    _Wrap.hold = hold
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Wrap)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = Path(tempfile.mkdtemp(prefix="autodev-ffprof-"))
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        wrap = f"http://127.0.0.1:{srv.server_address[1]}/w?u={urllib.request.quote(url, safe='')}"
        with heavy.slot("navegador"):
            subprocess.run([ff, "--headless", "--no-remote", "--profile", str(prof), "--window-size", f"{width},{height}", "--screenshot", str(out), wrap],
                           capture_output=True, text=True, timeout=timeout)
        return out.exists() and out.stat().st_size > 800
    except Exception:
        return False
    finally:
        srv.shutdown(); srv.server_close()
        shutil.rmtree(prof, ignore_errors=True)


def pages(project, limit: int = 3) -> List[str]:
    prod = project.cfg.get("product") or {}
    web = project.dir / prod.get("web_dir", "public")
    names = [p.name for p in sorted(web.glob("*.html"))] if web.is_dir() else []
    first = ["/"] + [f"/{n}" for n in names if n != "index.html" and "standalone" not in n]
    return first[:limit]


def capture(project, out_dir: Path, limit: int = 3) -> Tuple[List[Path], str]:
    """Sobe o produto, fotografa até `limit` páginas e derruba o servidor. Nunca levanta exceção."""
    try:
        proc, port, err = start_product(project)
        if not proc:
            return [], err
        try:
            stamp = time.strftime("%H%M%S")
            shots = []
            for i, path in enumerate(pages(project, limit)):
                f = out_dir / f"visual-{stamp}-{i + 1}.png"
                if screenshot(f"http://127.0.0.1:{port}{path}", f):
                    shots.append(f)
            return shots, "" if shots else "o Firefox não conseguiu tirar a captura"
        finally:
            stop(proc)
    except Exception as e:
        return [], f"falha na captura: {e}"
