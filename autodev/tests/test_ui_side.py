"""Barra lateral: os PROJETOS têm a maior parte da altura (antes cards e rodapé espremiam a lista e o 4º projeto sumia), destinos (Motores,
Diagnóstico) ficam na navegação, nenhum botão azul compete com a lista e cada projeto diz o estado em palavra, não só em ícone."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.app import server as appserver
from autodev.core.project import Project
from autodev.core.store import Store

try:
    from playwright.sync_api import sync_playwright
    _pw = sync_playwright().start(); _b = _pw.firefox.launch(); _b.close(); _pw.stop(); SKIP = ""
except Exception as e:          # noqa
    SKIP = str(e)[:80]

NAMES = ("alfa", "beta", "gama", "delta", "epsilon")


@unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
class BarraLateralTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp()); cls.old = _os.environ.get("AUTODEV_HOME"); _os.environ["AUTODEV_HOME"] = str(cls.tmp / "home")
        root = cls.tmp / "root"; (root / "projetos").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        for n in NAMES:
            Project.init(root / "projetos" / n)
        p = Project(root / "projetos" / "alfa"); st = Store(p.state_dir, p.name)
        for i in range(1, 4):
            tid = f"T-{i:03d}"
            st.add({"id": tid, "title": f"Tarefa {i}", "goal": "g", "kind": "build", "files": ["a.py"], "test_file": "t.py", "spec": ["a"],
                    "status": "done" if i < 3 else "failed", "error": None if i < 3 else "falhou"})
            st.event("agent_turn", task=tid, phase="builder", model="sense:sensenova-6.8-flash", ok=True, seconds=1.0, tokens=1000, error="")
        cls.h = appserver.Harness(root)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(cls.h)); cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        cls.pw = sync_playwright().start(); cls.b = cls.pw.firefox.launch()

    @classmethod
    def tearDownClass(cls):
        cls.b.close(); cls.pw.stop(); cls.srv.shutdown(); cls.srv.server_close()
        if cls.old is None: _os.environ.pop("AUTODEV_HOME", None)
        else: _os.environ["AUTODEV_HOME"] = cls.old

    def page(self, w=1300, h=800):
        pg = self.b.new_page(viewport={"width": w, "height": h}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(self.url); pg.wait_for_selector(".folder", timeout=8000)
        pg.wait_for_function("document.getElementById('usage').hidden===false", timeout=8000)
        self.addCleanup(lambda: self.assertEqual(errs, []))
        return pg

    def test_lista_de_projetos_tem_a_maior_parte_da_altura(self):
        pg = self.page()
        side = pg.evaluate("document.getElementById('side').getBoundingClientRect().height")
        lista = pg.evaluate("document.getElementById('folders').getBoundingClientRect().height")
        self.assertGreaterEqual(lista / side, 0.4, (lista, side))
        visiveis = pg.evaluate("""(() => { const b = document.getElementById('folders').getBoundingClientRect();
            return [...document.querySelectorAll('.folder')].filter(f => { const r = f.getBoundingClientRect(); return r.top >= b.top - 1 && r.bottom <= b.bottom + 1; }).length; })()""")
        self.assertGreaterEqual(visiveis, 4)

    def test_motores_e_diagnostico_sao_itens_da_navegacao(self):
        pg = self.page()
        self.assertEqual(pg.locator("#nav #beng").count(), 1)
        self.assertEqual(pg.locator("#nav #doc").count(), 1)
        self.assertEqual(pg.locator("#side .btn.primary").count(), 0)          # "Abrir pasta" não compete com a lista
        self.assertEqual(pg.locator("#side .sect #addf").count(), 1)            # abre pelo cabeçalho da lista (e pelo Ctrl K)
        self.assertTrue(pg.get_attribute("#addf", "aria-label"))

    def test_cada_projeto_diz_o_estado_em_palavra(self):
        pg = self.page()
        alfa = pg.locator('.folder:has-text("alfa") .c').inner_text()
        self.assertIn("1 com problema", alfa)
        self.assertEqual(pg.locator(".folder .stw").count(), len(NAMES))
        self.assertIn("5", pg.inner_text("#side .sect"))                        # quantos projetos há

    def test_motores_e_consumo_sao_acordeoes_e_nao_cobrem_os_projetos(self):     # pedido do dono (14/12): "esses motores sobrepõem tudo"
        pg = self.page(1366, 768)
        pg.wait_for_selector("#credits .chead", timeout=8000)
        alto = lambda sel: pg.evaluate(f"document.querySelector('{sel}').getBoundingClientRect().height")
        self.assertEqual(pg.get_attribute("#credits .chead", "aria-expanded"), "false")
        self.assertLessEqual(alto("#credits"), 62); self.assertLessEqual(alto("#usage"), 50)
        self.assertTrue(pg.locator("#credits .cr").first.is_hidden()); self.assertTrue(pg.locator("#ubar").is_hidden())
        pg.click("#credits .chead")
        self.assertTrue(pg.locator("#credits .cr").first.is_visible()); self.assertTrue(pg.locator("#credits .cdet").first.is_hidden())
        self.assertRegex(pg.inner_text("#credits .cr >> nth=0"), r"\w+\s+\w+")                 # nome e estado em palavra
        pg.click("#credits .cr .cn >> nth=0")
        self.assertTrue(pg.locator("#credits .cdet").first.is_visible())
        self.assertGreaterEqual(alto("#folders") / alto("#side"), 0.3)
        pg.click("#utoggle"); self.assertTrue(pg.locator("#ubar").is_visible())
        pg.reload(); pg.wait_for_selector("#credits .chead", timeout=8000)                  # a escolha fica guardada
        self.assertEqual(pg.get_attribute("#credits .chead", "aria-expanded"), "true")
        pg.evaluate("localStorage.clear()")

    def test_cabe_no_celular_sem_rolar_para_o_lado(self):
        pg = self.page(390, 844)
        pg.click("#bside") if pg.locator("#bside").count() else None
        self.assertLessEqual(pg.evaluate("document.getElementById('side').scrollWidth"), pg.evaluate("document.getElementById('side').clientWidth") + 1)

    def test_no_celular_o_menu_aberto_nao_fica_atras_da_barra_de_cima(self):     # caso real: a barra cobria a marca e "Projeto atual"
        pg = self.page(390, 844)
        pg.click("#bside"); pg.wait_for_timeout(400)
        topo = pg.evaluate("""(() => { const r = document.getElementById('brand').getBoundingClientRect();
            const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!e && !!e.closest('#brand'); })()""")
        self.assertTrue(topo)
        self.assertTrue(pg.evaluate("(() => { const r = document.getElementById('bside').getBoundingClientRect(); const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!e && !!e.closest('#bside'); })()"))   # o botão que fecha continua alcançável


if __name__ == "__main__":
    unittest.main()
