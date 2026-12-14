"""Suíte que estoura o prazo com a máquina sobrecarregada é problema do ambiente: ganha mais prazo e, se não der, a tarefa não paga por isso.
Medido em 13/12/2026: carga 26 em 4 núcleos; o conserto da suíte do gamecraft perdeu 2 de 3 tentativas por estourar 300 s sem contar nenhum teste."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import verify
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.knowledge import learning
from autodev.tests import test_existing
from autodev.tests.test_suite_vermelha import TASK, TEST_MUL, writes
from autodev.workflow import bench

IMPL = "def mul(a, b):\n    return a * b\n"


class PrazoDaSuiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_maquina_sobrecarregada_da_mais_prazo_para_a_suite(self):
        with mock.patch.object(verify, "overloaded", lambda: True):
            res = verify.run_suite("sleep 1.5", self.dir, 1)
        self.assertEqual((res.ok, res.slow), (True, False))

    def test_maquina_folgada_mantem_o_prazo_e_a_culpa(self):
        with mock.patch.object(verify, "overloaded", lambda: False):
            res = verify.run_suite("sleep 5", self.dir, 1)
        self.assertEqual((res.exit_code, res.slow), (124, False))

    def test_estourou_ate_o_prazo_esticado_e_marcada_como_lenta(self):
        with mock.patch.object(verify, "overloaded", lambda: True):
            res = verify.run_suite("sleep 9", self.dir, 1)
        self.assertEqual((res.exit_code, res.slow), (124, True))

    def test_carga_que_sobe_no_meio_da_rodada_ganha_uma_segunda(self):
        answers = iter([False, True])
        with mock.patch.object(verify, "overloaded", lambda: next(answers, True)):
            res = verify.run_suite("echo x >> rodadas; sleep 1.5", self.dir, 1)
        self.assertTrue(res.ok)
        self.assertEqual((self.dir / "rodadas").read_text().split(), ["x", "x"])

    def test_sobrecarga_e_medida_contra_os_nucleos(self):
        with mock.patch("os.cpu_count", lambda: 4):
            for load, expected in ((2.0, False), (6.0, False), (9.0, True)):
                with mock.patch("os.getloadavg", lambda load=load: (load, 0.0, 0.0)):
                    self.assertEqual(verify.overloaded(), expected, load)


class TarefaNaoPagaPelaCargaTest(unittest.TestCase):
    setUp = test_existing.ExistingFolderTest.setUp
    tearDown = test_existing.ExistingFolderTest.tearDown
    make, runner = test_existing.ExistingFolderTest.make, test_existing.ExistingFolderTest.runner

    def events(self, r, kind):
        rows = [json.loads(x) for x in r.store.events_file.read_text().splitlines() if x.strip()]
        return [e for e in rows if e.get("kind") == kind]

    def fila(self, script):
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")      # a suíte nasce verde
        self.make(filled=True)
        r = self.runner(script)
        r.store.add(dict(TASK))
        return r

    def lenta_a_partir_da(self, n):
        """A suíte completa roda de verdade até a chamada n-1; da n em diante estoura o prazo com a máquina sobrecarregada."""
        calls, real = [], verify.run_cmd

        def fake(cmd, cwd, timeout=300):
            calls.append(cmd)
            if len(calls) < n:
                return real(cmd, cwd, timeout)
            s = verify.Suite(False, 124, 0, 0, 1, 900.0, "TIMEOUT após 900s\n", cmd)
            s.slow = True
            return s
        return mock.patch.object(verify, "run_suite", fake)

    def assert_voltou_sem_pagar(self, r):
        t = r.store.get("T-001")
        self.assertEqual((t["status"], t.get("infra_retries")), ("pending", 1))
        self.assertEqual(r.store.lessons(), "")
        self.assertEqual(self.events(r, "attempt_failed"), [])
        self.assertEqual([x for x in r.store.tasks() if x.get("repair_base")], [])

    def test_suite_base_lenta_nao_vira_conserto_nem_falha_da_tarefa(self):
        r = self.fila([])                                        # nenhum modelo é chamado
        with self.lenta_a_partir_da(1):
            r.run(max_tasks=1)
        self.assert_voltou_sem_pagar(r)

    def test_suite_lenta_depois_do_codigo_nao_cobra_o_modelo(self):
        said = []

        def builder(cwd):
            res = writes("src/mul.py", IMPL)(cwd)
            said.append(agent.get_context()["gate"]("pronto"))   # o portão não manda o modelo consertar a lentidão da máquina
            return res
        r = self.fila([("TESTER", writes("tests/test_mul.py", TEST_MUL)), ("BUILDER", builder)])
        with self.lenta_a_partir_da(2):
            r.run(max_tasks=1)
        self.assertEqual(said, [None])
        self.assert_voltou_sem_pagar(r)

    def test_nao_gira_para_sempre(self):
        r = self.fila([])
        with self.lenta_a_partir_da(1):
            r.run()
        t = r.store.get("T-001")
        self.assertEqual((t["status"], t["infra_retries"]), ("failed", learning.MAX_INFRA_RETRIES))

    def test_conserto_com_suite_lenta_nao_chama_o_reparador(self):
        r = self.fila([])
        r.store.update("T-001", repair_base=True, test_file=None, files=[], spec=[])
        with self.lenta_a_partir_da(1):
            r.run(max_tasks=1)
        t = r.store.get("T-001")
        self.assertEqual((t["status"], t.get("infra_retries")), ("pending", 1))

    def test_o_teste_da_propria_tarefa_mantem_o_prazo_normal(self):
        r = self.fila([])
        with mock.patch.object(verify, "run_suite", lambda *a, **k: self.fail("arquivo único não ganha prazo esticado")):
            res = r._suite(self.p.dir, "tests/test_calc.py")
        self.assertTrue(res.ok)



class ComparativoTest(unittest.TestCase):
    def test_rodada_lenta_nao_conta_como_falha_da_versao(self):
        self.assertEqual(bench.estado(False, False, verify.SLOW + ": a suíte estourou o prazo"), "infra")

    def test_os_outros_resultados_continuam_iguais(self):
        self.assertEqual(bench.estado(False, True, "x"), "infra")
        self.assertEqual(bench.estado(False, False, "A suíte base JÁ FALHA antes da tarefa"), "base")
        self.assertEqual(bench.estado(False, False, "o teste ainda falha"), "valido")
        self.assertEqual(bench.estado(True, True, ""), "valido")

if __name__ == "__main__":
    unittest.main()
