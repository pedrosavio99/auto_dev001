"""AS ROTAS HTTP do app: `make_handler(harness)` devolve o manipulador que liga cada URL a um método do Harness (JSON, estáticos, eventos). Nenhuma regra de negócio aqui."""
from __future__ import annotations

import hashlib
import json
import os
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

from autodev.core.project import Project, ProjectError
from autodev.core.store import Store
from autodev.engines import credits, keyvault, pings, runopts, usage
from autodev.knowledge import memory
from autodev.workflow import blackbox
from autodev.app import common, throttle
from autodev.app.common import UI, UI_DIR, WIDGET
from autodev.app.harness import Harness
from autodev.app.reopen import reopen_allowed, STARTED


def make_handler(h: Harness):
    class H(BaseHTTPRequestHandler):
        server_version = "AutoDevHarness"

        def log_message(self, *a):
            pass

        def _json(self, obj: Any, code: int = 200, etag: str = ""):
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("cache-control", "no-store")
            if etag:
                self.send_header("etag", etag)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json_if_changed(self, obj: Dict[str, Any], volatile: str):
            """A tela pergunta a cada 1,5 s: se nada além do relógio mudou, 304 vazio (nada a baixar nem a interpretar)."""
            rest = json.dumps({k: v for k, v in obj.items() if k != volatile}, ensure_ascii=False).encode()
            tag = '"' + hashlib.sha1(rest).hexdigest() + '"'
            if self.headers.get("if-none-match") == tag:
                self.send_response(304)
                self.send_header("etag", tag)
                self.end_headers()
                return
            self._json(obj, etag=tag)

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("content-length") or 0)
            if n > 3 * 1024 * 1024:
                raise ValueError("corpo grande demais")
            return json.loads(self.rfile.read(n) or b"{}")

        def _local(self) -> bool:
            return self.client_address[0] in ("127.0.0.1", "::1")

        def _handle(self, method: str):
            if not self._local():
                return self._json({"erro": "só localhost"}, 403)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            path = u.path
            try:
                if method == "GET" and path in ("/", "/index.html"):
                    data = UI.read_bytes()
                    self.send_response(200); self.send_header("content-type", "text/html; charset=utf-8")
                    self.send_header("content-length", str(len(data))); self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path.startswith("/ui/"):          # os arquivos da tela (ui.css e js/*.js); nunca fora da pasta da tela
                    f = (UI_DIR / path[len("/ui/"):]).resolve()
                    if UI_DIR.resolve() not in f.parents or f.suffix not in (".css", ".js") or not f.is_file():
                        return self._json({"erro": "arquivo da tela não encontrado"}, 404)
                    data = f.read_bytes()
                    self.send_response(200); self.send_header("content-type", "text/css; charset=utf-8" if f.suffix == ".css" else "text/javascript; charset=utf-8")
                    self.send_header("cache-control", "no-cache"); self.send_header("content-length", str(len(data))); self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/autodev-feedback.js":
                    data = WIDGET.read_bytes()
                    self.send_response(200); self.send_header("content-type", "text/javascript; charset=utf-8")
                    self.send_header("content-length", str(len(data))); self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/api/slow":     # só para capturas de tela: segura o evento load
                    time.sleep(min(float(q.get("s", 1)), 10))
                    data = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
                    self.send_response(200); self.send_header("content-type", "image/gif"); self.send_header("content-length", str(len(data)))
                    self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/api/ping":
                    return self._json({"autodev": True, "pid": os.getpid(), "started": STARTED})
                if method == "GET" and path == "/api/projects":
                    def listing():
                        out = []
                        for name, d in h.projects().items():
                            try:
                                p = Project(d); s = Store(p.state_dir, p.name)
                                out.append({"name": name, "dir": str(d), "counts": s.counts(), "running": h.runner(p)["running"]})
                            except ProjectError as e:
                                out.append({"name": name, "dir": str(d), "erro": str(e)})
                        return out
                    return self._json(h.memo.get("projects", listing))
                if method == "GET" and path == "/api/state":
                    return self._json_if_changed(h.memo.get(("state", q["p"]), lambda: h.state(q["p"]), lambda: throttle.folder_stamp(h.project(q["p"]).state_dir)), volatile="now")
                if method == "GET" and path in ("/api/live", "/api/events", "/api/runlog"):
                    p = h.project(q["p"]); s = Store(p.state_dir, p.name)
                    f = {"/api/live": s.live_file, "/api/events": s.events_file, "/api/runlog": p.state_dir / "runner.log"}[path]
                    text, off = common._read_from(f, int(q.get("offset", -1)))
                    if path == "/api/runlog":
                        return self._json({"text": text, "offset": off})
                    return self._json({"lines": [json.loads(l) for l in text.splitlines() if l.strip().startswith("{")], "offset": off})
                if method == "GET" and path == "/api/timeline":
                    return self._json(h.memo.get(("timeline", q["p"], q.get("since", "0")), lambda: h.timeline(q["p"], float(q.get("since", 0))), lambda: throttle.folder_stamp(h.project(q["p"]).state_dir), lo=0.4))
                if method == "GET" and path == "/api/fs":
                    return self._json(h.fs(q.get("path", "")))
                if method == "POST" and path == "/api/product/start":
                    return self._json(h.product_start(self._body()["p"]))
                if method == "POST" and path == "/api/product/stop":
                    return self._json(h.product_stop(self._body()["p"]))
                if method == "POST" and path == "/api/open-folder":
                    return self._json(h.open_folder(self._body()["p"]))
                if method == "POST" and path == "/api/retry":
                    b = self._body(); return self._json(h.retry(b["p"], b["id"], b.get("note", "")))
                if method == "POST" and path == "/api/add-folder":
                    return self._json(h.add_folder(self._body().get("path", "")))
                if method == "POST" and path == "/api/remove-folder":
                    return self._json(h.remove_folder(self._body()["p"]))
                if method == "GET" and path == "/api/task":
                    return self._json(h.task(q["p"], q["id"]))
                if method == "GET" and path == "/api/transcript":
                    return self._json({"text": h.transcript(q["p"], q["task"], q["file"])})
                if method == "GET" and path == "/api/doctor":
                    return self._json(h.doctor())
                if method == "GET" and path == "/api/blackboxes":
                    return self._json(h.blackboxes(q["p"]))
                if method == "GET" and path == "/api/blackbox/download":
                    p = h.project(q["p"]); f = blackbox.dir_for(p) / Path(q["file"]).name
                    if not f.exists():
                        return self._json({"erro": "não existe"}, 404)
                    data = f.read_bytes()
                    self.send_response(200); self.send_header("content-type", "application/zip")
                    self.send_header("content-disposition", f'attachment; filename="{f.name}"')
                    self.send_header("content-length", str(len(data))); self.end_headers(); self.wfile.write(data); return
                if method == "GET" and path == "/api/product-feedback":
                    from autodev.workflow import feedback as fb
                    p = h.project(q["p"])
                    return self._json([{"id": i["id"], "status": i["status"], "text": i["text"][:200], "page": i.get("page"), "tasks": i.get("tasks", [])} for i in fb.load_all(p)])
                if method == "GET" and path == "/api/feedback":
                    return self._json({"itens": h.feedback_list()})
                if method == "POST" and path == "/api/start":
                    b = self._body(); return self._json(h.start(b["p"], (b.get("idea") or "").strip() or None))
                if method == "POST" and path == "/api/suggest":
                    b = self._body(); return self._json(h.suggest(b["p"], b.get("text") or ""))
                if method == "POST" and path == "/api/app/reopen":      # "Reabrir app": o app se reinicia (veja serve); runners dos projetos seguem vivos
                    if not reopen_allowed(self.headers.get("host", ""), self.headers.get("x-autodev-intent", ""), self.server.server_address[1]):
                        return self._json({"ok": False, "erro": "pedido recusado: só a tela do AutoDev, neste computador, pode reabrir o app"}, 403)
                    if not h.on_reopen:
                        return self._json({"ok": False, "erro": "este app não sabe se reabrir (foi aberto de outro jeito); feche e abra pelo ícone"})
                    h.on_reopen()
                    return self._json({"ok": True})
                if method == "POST" and path == "/api/keys/export":     # as chaves inteiras, só para a tela do próprio app (veja keyvault.py)
                    if not keyvault.request_ok(self.headers.get("host", ""), self.headers.get("x-autodev-intent", ""), self.server.server_address[1]):
                        return self._json({"ok": False, "erro": "pedido recusado: só a tela do AutoDev, neste computador, pode ler as chaves"}, 403)
                    return self._json(keyvault.payload())
                if path.startswith(("/api/groq", "/api/sense", "/api/deepseek", "/api/openrouter", "/api/claude")) or path in ("/api/runopts", "/api/keys/add", "/api/pings", "/api/credits"):
                    return self._json(h.groq_api(method, path, self._body() if method == "POST" else {}))
                if method == "GET" and path == "/api/usage":
                    return self._json(h.usage())
                if method == "POST" and path == "/api/usage/limit":
                    try:
                        usage.set_limit(self._body().get("limit"))
                    except (ValueError, TypeError) as e:
                        return self._json({"ok": False, "erro": str(e)})
                    return self._json({"ok": True, **h.usage()})
                if method == "GET" and path == "/api/flow":
                    return self._json(h.flow(float(q.get("dias", 0) or 0), float(q.get("agora", 0) or 0)))
                if method == "GET" and path == "/api/board":
                    name, days = q.get("p", ""), float(q.get("dias", 7) or 0)
                    return self._json_if_changed(h.memo.get(("board", name, days), lambda: h.board(name, days), lo=2.0), volatile="now")
                if method == "GET" and path == "/api/observe":
                    return self._json_if_changed(h.observe(q["p"], q.get("task", "")), volatile="now")
                if method == "GET" and path == "/api/overview":
                    return self._json(h.memo.get("overview", lambda: h.orch.overview()))
                if method == "POST" and path == "/api/orch/start":
                    return self._json(h.orch.start_now(self._body()["p"]))
                if method == "POST" and path == "/api/orch/enqueue":
                    return self._json(h.orch.enqueue(self._body()["p"]))
                if method == "POST" and path == "/api/orch/dequeue":
                    return self._json(h.orch.dequeue(self._body()["p"]))
                if method == "POST" and path == "/api/orch/max":
                    return self._json(h.orch.set_max(int(self._body().get("n", 2))))
                if method == "POST" and path == "/api/orch/auto":
                    return self._json(h.orch.set_auto(bool(self._body().get("on", True))))
                if method == "POST" and path == "/api/orch/stop-all":
                    stopped = [n for n in h.projects() if h.runner(h.project(n))["running"] and h.stop(n).get("ok")]
                    h.orch.set_auto(False)                      # parar tudo também pausa a abertura automática de vagas
                    return self._json({"ok": True, "parados": stopped, **h.orch.overview()})
                if method == "POST" and path == "/api/resolve":
                    return self._json(h.resolve(self._body()["p"]))
                if method == "POST" and path == "/api/memory-add":
                    b = self._body(); return self._json(h.memory_add(b["p"], b.get("text") or "", b.get("kind") or "decisao"))
                if method == "POST" and path == "/api/memory-revoke":
                    b = self._body(); return self._json(h.memory_revoke(b["p"], b.get("id") or ""))
                if method == "POST" and path == "/api/suggest-retry":
                    b = self._body(); return self._json(h.suggest_retry(b["p"], b.get("id") or ""))
                if method == "POST" and path == "/api/stop":
                    return self._json(h.stop(self._body()["p"]))
                if method == "POST" and path == "/api/restart":
                    return self._json(h.restart(self._body()["p"]))
                if method == "POST" and path == "/api/new-project":
                    b = self._body()
                    if not (b.get("idea") or "").strip():
                        return self._json({"ok": False, "erro": "escreva a ideia"})
                    return self._json(h.new_project(b.get("name") or b["idea"][:30], b["idea"].strip()))
                if method == "POST" and path == "/api/blackbox":
                    b = self._body(); f = blackbox.bundle(h.project(b["p"]), b.get("reason") or "manual")
                    return self._json({"ok": True, "file": f.name})
                if method == "POST" and path == "/api/ui-error":
                    h.ui_error(self._body()); return self._json({"ok": True})
                if method == "POST" and path == "/api/feedback":
                    code, obj = h.feedback_save(self._body(), self.headers.get("x-feedback-key", ""), self.client_address[0])
                    return self._json(obj, code)
                return self._json({"erro": f"rota desconhecida: {method} {path}"}, 404)
            except (KeyError, ProjectError) as e:
                return self._json({"erro": f"{type(e).__name__}: {e}"}, 400)
            except Exception as e:
                h.ui_error({"servidor": f"{method} {path}", "erro": repr(e)})
                return self._json({"erro": repr(e)}, 500)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            h.memo.clear()                 # toda ação do dono vale na hora: a próxima pergunta da tela recalcula
            try:
                self._handle("POST")
            finally:
                h.memo.clear()
    return H
