"""Vagas de trabalho pesado: suíte de testes e navegador não rodam mais de N ao mesmo tempo, mesmo com vários projetos e processos.
Medido em 15/12/2026: 5 projetos em paralelo num PC de 4 núcleos e 8 GB abriam 5+ navegadores e suítes juntos (carga 18, memória no limite)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import heavy, verify
from autodev.paths import REPO_ROOT

HOLD = ("import sys, time\n"
        "from autodev.core import heavy\n"
        "with heavy.slot('teste'):\n"
        "    print('preso', flush=True)\n"
        "    time.sleep(60)\n")


class HeavyBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(_os.environ, {"AUTODEV_HOME": str(Path(self.tmp.name) / "home"), "AUTODEV_HEAVY_SLOTS": "1"})
        self.env.start()
        _os.environ.pop(heavy.ENV_HELD, None)

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def holder(self):
        """Outro PROCESSO segurando a única vaga."""
        env = {**_os.environ, "PYTHONPATH": str(REPO_ROOT)}
        p = subprocess.Popen([sys.executable, "-c", HOLD], stdout=subprocess.PIPE, text=True, env=env)
        self.assertEqual(p.stdout.readline().strip(), "preso")
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p


class QuantasVagasTest(HeavyBase):
    def test_padrao_e_metade_dos_nucleos(self):
        _os.environ.pop("AUTODEV_HEAVY_SLOTS")
        with mock.patch("os.cpu_count", return_value=4):
            self.assertEqual(heavy.slots(), 2)
        with mock.patch("os.cpu_count", return_value=1):
            self.assertEqual(heavy.slots(), 1)
        with mock.patch("os.cpu_count", return_value=16):
            self.assertEqual(heavy.slots(), 8)

    def test_variavel_de_ambiente_e_arquivo_do_dono(self):
        self.assertEqual(heavy.slots(), 1)                                    # AUTODEV_HEAVY_SLOTS=1 do setUp
        _os.environ["AUTODEV_HEAVY_SLOTS"] = "3"
        self.assertEqual(heavy.slots(), 3)
        _os.environ.pop("AUTODEV_HEAVY_SLOTS")
        home = Path(_os.environ["AUTODEV_HOME"]); home.mkdir(parents=True, exist_ok=True)
        (home / "heavy.json").write_text(json.dumps({"slots": 5}))
        self.assertEqual(heavy.slots(), 5)
        (home / "heavy.json").write_text("{lixo")                              # arquivo quebrado: volta ao padrão, nunca levanta
        with mock.patch("os.cpu_count", return_value=4):
            self.assertEqual(heavy.slots(), 2)


class TrancaTest(HeavyBase):
    def test_segunda_pessoa_espera_a_primeira_soltar(self):
        order = []
        got = threading.Event()

        def second():
            with heavy.slot("b", poll=0.02):
                order.append("b")
            got.set()
        with heavy.slot("a"):
            t = threading.Thread(target=second); t.start()
            time.sleep(0.4)
            self.assertEqual(order, [])                                       # com a vaga ocupada, b não entra
            order.append("a solta")
        self.assertTrue(got.wait(5))
        t.join()
        self.assertEqual(order, ["a solta", "b"])

    def test_com_duas_vagas_duas_entram_e_a_terceira_espera(self):
        _os.environ["AUTODEV_HEAVY_SLOTS"] = "2"
        inside, entered = [], threading.Event()

        def third():
            with heavy.slot("c", poll=0.02):
                inside.append("c")
            entered.set()

        def take():
            with heavy.slot("x", poll=0.02):
                time.sleep(0.6)
        ta, tb = threading.Thread(target=take), threading.Thread(target=take)
        ta.start(); tb.start(); time.sleep(0.2)
        tc = threading.Thread(target=third); tc.start()
        time.sleep(0.2)
        self.assertEqual(inside, [])                                          # duas vagas ocupadas: a terceira espera
        self.assertTrue(entered.wait(5))                                      # quando uma solta, ela entra
        for t in (ta, tb, tc):
            t.join()
        self.assertEqual(inside, ["c"])

    def test_pedir_de_novo_na_mesma_thread_nao_trava(self):
        t0 = time.time()
        with heavy.slot("fora"):
            with heavy.slot("dentro"):
                pass
        self.assertLess(time.time() - t0, 1.0)

    def test_filho_de_quem_segura_a_vaga_nao_pede_outra(self):
        _os.environ[heavy.ENV_HELD] = "1"                                     # é o que o comando rodado dentro da vaga herda
        t0 = time.time()
        with heavy.slot("filho", timeout=5):
            pass
        self.assertLess(time.time() - t0, 1.0)

    def test_outro_processo_segura_a_vaga_e_morrer_a_solta(self):
        p = self.holder()
        t0 = time.time()
        with heavy.slot("espera", poll=0.02, timeout=0.6) as waited:          # estourou o prazo: segue sem vaga em vez de travar o laço
            self.assertGreaterEqual(waited, 0.5)
        self.assertGreaterEqual(time.time() - t0, 0.5)
        p.send_signal(signal.SIGKILL); p.wait()                               # morreu sem soltar nada: o sistema operacional solta
        t1 = time.time()
        with heavy.slot("depois", poll=0.02, timeout=5) as waited:
            self.assertLess(waited, 1.0)
        self.assertLess(time.time() - t1, 2.0)

    def test_quem_segura_aparece_no_status(self):
        with heavy.slot("suite de testes"):
            st = heavy.status()
        self.assertEqual(st["slots"], 1)
        self.assertEqual([(h["kind"], h["pid"]) for h in st["held"]], [("suite de testes", _os.getpid())])
        self.assertEqual(heavy.status()["held"], [])

    def test_desligar_com_zero(self):
        _os.environ["AUTODEV_HEAVY_SLOTS"] = "0"
        with heavy.slot("a"), heavy.slot("b"):                                # sem trava nenhuma
            pass


class SuiteUsaVagaTest(HeavyBase):
    def test_comando_de_teste_espera_vaga_e_o_tempo_de_espera_nao_conta(self):
        out = {}

        def run():
            out["s"] = verify.run_cmd("sleep 0.2; echo ok", Path(self.tmp.name), 30)
        with heavy.slot("outro"):
            t = threading.Thread(target=run); t.start()
            time.sleep(1.0)
            self.assertNotIn("s", out)                                        # não rodou enquanto a vaga estava ocupada
        t.join(10)
        self.assertEqual(out["s"].exit_code, 0)
        self.assertLess(out["s"].seconds, 0.9)                                # a espera de 1 s não entra nos segundos da suíte

    def test_comando_roda_dentro_da_vaga_e_o_filho_sabe(self):
        s = verify.run_cmd(f"echo VAGA=${heavy.ENV_HELD}", Path(self.tmp.name), 30)
        self.assertIn("VAGA=1", s.output)
        self.assertEqual(heavy.status()["held"], [])                          # e soltou ao terminar


class ModeloEGuardaTest(HeavyBase):
    def test_comando_de_teste_do_modelo_espera_a_vaga_e_ls_nao(self):
        from autodev.engines.groq import groq_agent
        d = Path(self.tmp.name)
        with heavy.slot("outro"):
            t0 = time.time()
            self.assertIn("[exit 0]", groq_agent._run_command(d, "ls"))
            self.assertLess(time.time() - t0, 1.0)                             # comando comum não espera
            out = {}
            t = threading.Thread(target=lambda: out.update(r=groq_agent._run_command(d, "python3 -m unittest nada_aqui")))
            t.start(); time.sleep(0.8)
            self.assertNotIn("r", out)                                         # teste espera a vaga
        t.join(15)
        self.assertIn("[exit ", out["r"])

    def test_todo_navegador_do_pacote_pega_vaga(self):
        """Quem abrir navegador sem passar pela vaga volta a derrubar a máquina: o guarda confere o código-fonte."""
        raiz = REPO_ROOT / "autodev"
        sem = []
        for f in raiz.rglob("*.py"):
            if "tests" in f.parts or f.name == "playwright_check.py":
                continue
            for n, ln in enumerate(f.read_text().splitlines(), 1):
                if "sync_playwright() as" in ln and "heavy.slot" not in ln:
                    sem.append(f"{f.relative_to(REPO_ROOT)}:{n}")
        self.assertEqual(sem, [])
        self.assertIn("heavy.slot", (raiz / "quality" / "visual.py").read_text())     # o --screenshot do Firefox também


if __name__ == "__main__":
    unittest.main()
