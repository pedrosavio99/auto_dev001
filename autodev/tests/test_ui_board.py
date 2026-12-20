"""Quadro no navegador de verdade: colunas, quem está trabalhando, tempo contra estimativa, equipe, nova ideia, temas e tela estreita."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from autodev.tests.test_ui import SKIP
from autodev.core import heavy
from autodev.core.project import Project
from autodev.core.store import Store
from autodev.app import server as appserver

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def make_root(tmp: Path):
    root = tmp / "root"; (root / "projetos").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    p = Project.init(root / "projetos" / "demo"); s = Store(p.state_dir, p.name)
    for i in range(1, 6):
        s.add({"id": f"T-{i}", "kind": "build", "title": f"entregue numero {i}", "status": "done"})
    s.add({"id": "T-6", "kind": "build", "title": "mapa em grade quando o canvas falhar", "status": "running"})
    s.add({"id": "T-7", "kind": "build", "title": "salvar o jogo sozinho", "status": "pending", "req": "R-3"})
    s.add({"id": "T-8", "kind": "build", "title": "exportar o mapa", "status": "failed", "error": "quebrou a suíte"})
    now = time.time()
    rows = []
    for i, dur in enumerate([60, 120, 180, 240, 300]):
        base = now - 9000 + 1000 * i
        rows += [{"t": base, "kind": "task_start", "task": f"T-{i+1}"}, {"t": base + dur, "kind": "agent_turn", "task": f"T-{i+1}", "phase": "builder", "seconds": dur / 2, "tokens": 1000, "ok": True},
                 {"t": base + dur, "kind": "task_done", "task": f"T-{i+1}", "attempt": 1}]
    rows.append({"t": now - 400, "kind": "task_start", "task": "T-6"})
    s.events_file.write_text("".join(json.dumps(r) + "\n" for r in rows))
    s.status_file.write_text(json.dumps({"active": {"task": "T-6", "phase": "builder", "since": now - 100, "attempt": 1, "pid": _os.getpid()}}))
    return root, p


@unittest.skipIf(SKIP or sync_playwright is None, "sem navegador")
class QuadroNoNavegadorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env = mock.patch.dict(_os.environ, {"AUTODEV_HOME": str(Path(cls.tmp.name) / "home")})
        cls.env.start()
        cls.root, cls.p = make_root(Path(cls.tmp.name))
        cls.h = appserver.Harness(cls.root)
        cls.h.runner = lambda p: {"running": p.name == "demo", "pid": 1, "since": 0, "cmd": "", "lastExit": None}
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(cls.h)); cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        cls.vaga = heavy.slot("navegador"); cls.vaga.__enter__()
        cls.pw = sync_playwright().start(); cls.b = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.b.close(); cls.pw.stop(); cls.vaga.__exit__(None, None, None)
        cls.srv.shutdown(); cls.srv.server_close(); cls.env.stop(); cls.tmp.cleanup()

    def open(self, width=1400, scheme="dark"):
        ctx = self.b.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme)
        self.addCleanup(ctx.close)
        pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(self.url); pg.wait_for_selector("#conn.hide", state="attached", timeout=10000)
        return pg, errs

    def board(self, pg):
        pg.click("#navBoard"); pg.wait_for_selector("#bdcols .bdcard", timeout=8000)

    def test_quadro_mostra_colunas_quem_trabalha_e_o_tempo(self):
        pg, errs = self.open(); self.board(pg)
        col = lambda k: pg.locator(f'#bdcols [data-col="{k}"] .bdcard:not(.ideia)')   # ideias gravadas por outro caso não contam
        self.assertEqual([col(k).count() for k in ("fila", "andamento", "problema", "entregue")], [1, 1, 1, 5])
        run = col("andamento").inner_text()
        self.assertIn("Construtor", run); self.assertIn("mapa em grade", run)
        self.assertRegex(run, r"6min \d+s de ~3min")                             # 400 s passados contra a mediana de 180 s
        self.assertIn("Atrasada", run)
        self.assertIn("quebrou a suíte", col("problema").inner_text())
        self.assertEqual(pg.locator("#bdteam .bdag").count(), 9)
        self.assertIn("5", pg.inner_text("#bdkpis"))
        self.assertEqual(errs, [])

    def test_clicar_no_cartao_abre_o_caminho_da_tarefa(self):
        pg, errs = self.open(); self.board(pg)
        pg.click('#bdcols [data-col="andamento"] .bdcard')
        pg.wait_for_selector("#obs[open]", timeout=5000)
        self.assertEqual(errs, [])

    def test_busca_filtra_os_cartoes(self):
        pg, errs = self.open(); self.board(pg)
        pg.fill("#bdq", "exportar")
        self.assertEqual(pg.locator("#bdcols .bdcard").count(), 1)

    def test_nova_ideia_vai_para_o_mesmo_motor(self):
        pg, errs = self.open(); self.board(pg)
        pg.click("#bdnew"); pg.fill("#bdideatext", "quero um modo noturno"); pg.click("#bdideasend")
        pg.wait_for_selector("#bdidea", state="hidden", timeout=5000)
        pg.wait_for_function("() => document.querySelector('#bdcols [data-col=fila]').innerText.includes('modo noturno')", timeout=12000)

    def test_tema_segue_o_sistema_e_a_escolha_fica(self):
        pg, errs = self.open(scheme="light")
        theme = lambda: pg.evaluate("document.documentElement.dataset.theme")
        self.assertEqual(theme(), "light")                                       # automático
        pg.click('[data-theme-set="dark"]'); self.assertEqual(theme(), "dark")
        pg.reload(); pg.wait_for_selector("#conn.hide", state="attached", timeout=10000)
        self.assertEqual(theme(), "dark")
        pg.click('[data-theme-set="auto"]'); self.assertEqual(theme(), "light")
        self.assertEqual(errs, [])

    def test_tela_estreita_nao_estoura_para_o_lado(self):
        pg, errs = self.open(width=390); pg.evaluate("setView('board')"); pg.wait_for_selector("#bdcols .bdcard", timeout=8000)
        self.assertLessEqual(pg.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
