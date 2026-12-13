"""Tudo no card, sem avisos saltando: o caminho e o estado ficam no card do Orquestrador, "Iniciar agora" inicia mesmo com a fila automática
desligada, o app não dispara notificação e o Claude entra de reserva quando nenhum motor barato responde (pedido do dono, 13/12/2026)."""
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

from autodev.app import server as appserver
from autodev.engines import agent, runopts
from autodev.engines.claude import claude_agent, claudemotor
from autodev.tests import uisrc
from autodev.tests.test_observe import seed
from autodev.tests.test_orchestrator import FakeHarness
from autodev.tests.test_ui import SKIP
from autodev.workflow.orchestrator import Orchestrator


class IniciarAgoraTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.old = _os.environ.get("AUTODEV_HOME")
        _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.h = FakeHarness(Path(self.tmp.name), ["a", "b"]); self.o = Orchestrator(self.h)

    def tearDown(self):
        _os.environ["AUTODEV_HOME"] = self.old; self.tmp.cleanup()

    def test_com_a_fila_automatica_desligada_o_clique_inicia_na_hora(self):
        self.o.set_auto(False); self.o.enqueue("a")
        self.assertEqual((self.h.started, self.o.load()["queue"]), ([], ["a"]))
        self.assertTrue(self.o.start_now("a")["ok"])
        self.assertEqual((self.h.started, self.o.load()["queue"], self.o.load()["auto"]), (["a"], [], False))

    def test_sem_vaga_o_clique_entra_na_fila(self):
        self.o.set_max(1); self.o.start_now("a"); self.o.start_now("b")
        self.assertEqual((self.h.started, self.o.load()["queue"]), (["a"], ["b"]))

    def test_falha_ao_iniciar_volta_com_o_motivo(self):
        self.h.fail_start["a"] = "nada para fazer: escreva uma ideia"
        r = self.o.start_now("a")
        self.assertEqual((r["ok"], r["erro"]), (False, "nada para fazer: escreva uma ideia"))


class TrilhaTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.root, self.p, self.s = seed(Path(self._t.name))
        self.h = appserver.Harness(self.root)
        self.h.runner = lambda p: {"running": True, "pid": 1, "since": 0, "cmd": "", "lastExit": None}

    def tearDown(self):
        self._t.cleanup()

    def test_o_overview_leva_o_caminho_e_a_espera_de_cada_projeto(self):
        t = self.h.orch.overview()["projects"][0]["trilha"]
        self.assertEqual((t["tarefa"], t["agora"], t["espera"], len(t["nos"])), ("T-001", "construir", 3, 9))
        self.assertEqual([n["estado"] for n in t["nos"]][:5], ["feito", "feito", "feito", "feito", "agora"])
        self.assertEqual(t["motivos"], ["sensenova: 503"])

    def test_sem_mudanca_no_disco_nao_le_tudo_de_novo(self):
        from autodev.workflow import observe
        observe.card(self.p.state_dir, True)
        with mock.patch.object(observe, "snapshot", side_effect=AssertionError("releu")):
            observe.card(self.p.state_dir, True)
        self.s.event("attempt_failed", task="T-001", attempt=2, line="x")
        self.assertEqual(observe.card(self.p.state_dir, True)["nos"][6]["falhas"], 2)

    @unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
    def test_o_card_mostra_o_caminho_sem_nenhum_quadro_de_aviso(self):
        from playwright.sync_api import sync_playwright
        srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(self.h)); srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.h.orch.set_auto(False)
        with sync_playwright() as pw:
            b = pw.firefox.launch(); pg = b.new_page(viewport={"width": 1300, "height": 800}); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(f"http://127.0.0.1:{srv.server_address[1]}/"); pg.wait_for_selector("#navOrch", timeout=8000)
            pg.click("#navOrch"); pg.wait_for_selector(".pcard .trail i", timeout=8000)
            self.assertEqual(pg.locator(".pcard .trail i").count(), 9)
            card = pg.inner_text(".pcard")
            self.assertIn("Construir", card); self.assertIn("3 voltas", card); self.assertIn("sensenova: 503", card)
            self.assertEqual(pg.locator("#viewOrch .banner").count(), 0)
            pg.click(".pcard .trail"); pg.wait_for_selector("#obs[open] .onode", timeout=8000)
            self.assertEqual(pg.locator("#obs .banner").count(), 0)
            self.assertEqual(errs, []); b.close()
        srv.shutdown(); srv.server_close()


class SemNotificacaoTest(unittest.TestCase):
    def test_trabalhador_que_terminou_nao_dispara_aviso_no_desktop(self):
        with tempfile.TemporaryDirectory() as t:
            root, p, _ = seed(Path(t))
            (p.state_dir / "app_run.json").write_text(json.dumps({"pid": 999999999, "started": time.time() - 3600}))
            h = appserver.Harness(root)
            with mock.patch.object(subprocess, "Popen") as popen:
                self.assertFalse(h.runner(p)["running"])
            popen.assert_not_called()

    def test_a_tela_nao_usa_notificacao_do_navegador(self):
        self.assertNotIn("Notification", uisrc.js())


class ClaudeDeReservaTest(unittest.TestCase):
    """Nenhum motor barato responde há 3 voltas: o Claude (se o dono ligou e há teto) assume o código em vez de esperar para sempre."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.old = _os.environ.get("AUTODEV_HOME")
        _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        agent.reset(); self.calls = []; runopts.set_gemini(False)          # como na máquina do dono: Gemini desligado

    def tearDown(self):
        _os.environ["AUTODEV_HOME"] = self.old; agent.clear_context(); agent.reset(); self.tmp.cleanup()

    def run_phase(self, phase, cheap_fails=99):
        def fake(prompt, cwd, model, timeout=0, on_event=None):
            self.calls.append(model)
            if model.startswith("claude") or len(self.calls) > cheap_fails:
                return agent.AgentResult(True, "ok", 0.1)
            return agent.AgentResult(False, "", 0.1, error="503", quota=True, infra="rede", retry_after=30)
        agent.set_context(phase=phase)
        with mock.patch.object(agent, "call_model", fake), mock.patch.object(agent, "quota_wait", lambda *a: 0):
            return agent.call_with_policy("p", Path(self.tmp.name), "or:x/y:free", 30)

    def test_depois_de_tres_voltas_o_claude_assume_o_codigo(self):
        claudemotor.set_options(enabled=True)
        r = self.run_phase("builder")
        self.assertEqual((r.ok, r.model, self.calls.count("or:x/y:free"), len(self.calls)), (True, "claude-sonnet-5-5-medium", 4, 5))

    def test_desligado_nao_entra_nunca(self):
        self.run_phase("builder", cheap_fails=8)
        self.assertFalse([m for m in self.calls if m.startswith("claude")])

    def test_teste_e_pesquisa_continuam_sem_claude(self):
        claudemotor.set_options(enabled=True)
        self.run_phase("tester", cheap_fails=8)
        self.assertFalse([m for m in self.calls if m.startswith("claude")])


if __name__ == "__main__":
    unittest.main()
