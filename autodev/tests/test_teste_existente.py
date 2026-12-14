"""Teste da tarefa que já existe e passa: o testador acrescenta um caso que nasce vermelho.
Medido em 13/12/2026: a suíte tinha de crescer, o testador era pulado, e a T-340 do gamecraft rodou 13 vezes (19,4M tokens) sem poder passar."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import unittest
from pathlib import Path

from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.tests import test_existing
from autodev.tests.test_suite_vermelha import TASK, TEST_MUL, writes
from autodev.workflow.runner import Runner

ANTES = "def mul(a, b=None):\n    return a * (b or 0)\n"
DEPOIS = "def mul(a, b=None):\n    return a * (1 if b is None else b)\n"
CRESCIDO = TEST_MUL + "    def test_d(self): self.assertEqual(mul(7), 7)\n"
TROCADO = ("import unittest\nfrom src.mul import mul\n\nclass T(unittest.TestCase):\n"
           + "".join(f"    def test_{c}(self): self.assertEqual(mul({n}), {n})\n" for c, n in zip("wxyz", (4, 5, 6, 7))))


class TesteExistenteTest(unittest.TestCase):
    def setUp(self):
        test_existing.ExistingFolderTest.setUp(self)
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (self.dir / "src" / "mul.py").write_text(ANTES)
        (self.dir / "tests").mkdir()
        (self.dir / "tests" / "test_mul.py").write_text(TEST_MUL)           # sobra commitada: já existe e passa
        test_existing.ExistingFolderTest.make(self, filled=True)

    tearDown = test_existing.ExistingFolderTest.tearDown

    def roda(self, testers):
        calls, testers = [], list(testers)

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            if "Você é o TESTER" in prompt:
                calls.append(("TESTER", prompt))
                return writes("tests/test_mul.py", testers.pop(0) if len(testers) > 1 else testers[0])(Path(cwd))
            if "Você é o BUILDER" in prompt:
                calls.append(("BUILDER", prompt))
                return writes("src/mul.py", DEPOIS)(Path(cwd))
            return AgentResult(True, "nada", 0.1)
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=40)
        r.store.add(dict(TASK))
        r.run(max_tasks=1)
        return r, calls

    def arquivo(self):
        return (self.dir / "tests" / "test_mul.py").read_text()

    def test_testador_acrescenta_caso_vermelho_e_a_tarefa_entrega(self):
        r, calls = self.roda([CRESCIDO])
        self.assertEqual(r.store.get("T-001")["status"], "done")
        self.assertEqual([c[0] for c in calls], ["TESTER", "BUILDER"])
        self.assertIn("JÁ EXISTE", calls[0][1])
        self.assertEqual(self.arquivo(), CRESCIDO)

    def test_sem_caso_novo_nao_chama_o_construtor_nem_apaga_o_arquivo(self):
        r, calls = self.roda([TEST_MUL])
        self.assertNotIn("BUILDER", [c[0] for c in calls])
        self.assertNotEqual(r.store.get("T-001")["status"], "done")
        self.assertEqual(self.arquivo(), TEST_MUL)

    def test_trocar_os_casos_antigos_e_recusado_e_o_arquivo_volta(self):
        r, calls = self.roda([TROCADO, CRESCIDO])
        self.assertEqual([c[0] for c in calls], ["TESTER", "TESTER", "BUILDER"])
        self.assertIn("apag", calls[1][1])
        self.assertEqual(r.store.get("T-001")["status"], "done")
        self.assertEqual(self.arquivo(), CRESCIDO)


if __name__ == "__main__":
    unittest.main()
