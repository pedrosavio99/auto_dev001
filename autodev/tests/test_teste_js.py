"""Teste JavaScript num projeto Python: roda com o node, conta na suíte e nunca passa "vazio".
Medido em 14/12/2026: o `unittest discover` rodava zero casos de um `.test.js` e saía com sucesso ("OK — 0/0"), então o teste nascia
sempre "verde", a tarefa estourava o tempo e nunca era entregue (20 tarefas abertas no markting e no footbol)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import unittest
from pathlib import Path

from autodev.core import project
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.tests import test_existing
from autodev.tests.test_suite_vermelha import TASK, writes
from autodev.workflow.runner import Runner

PYTHON = {"test_cmd": 'PYTHONPATH=. python3 -m unittest discover -s tests -p "test_*.py"',
          "test_file_cmd": 'PYTHONPATH=. python3 -m unittest discover -s tests -p "{name}"', "test_dirs": ["tests", "test"]}
NODE = {"test_cmd": "node bin/test.cjs", "test_file_cmd": "node bin/test.cjs {file}", "test_dirs": ["tests"]}
CABECA = "const test = require('node:test');\nconst assert = require('node:assert');\nconst { dobro } = require('../public/dobro.js');\n"
TESTE_JS = CABECA + "".join(f"test('dobro de {n}', () => assert.strictEqual(dobro({n}), {n * 2}));\n" for n in (1, 2, 3))
ANTES = "exports.dobro = function (x) { return x; };\n"
DEPOIS = "exports.dobro = function (x) { return x * 2; };\n"
TAREFA = dict(TASK, title="dobro", goal="dobrar", contract="dobro(x) em public/dobro.js", files=["public/dobro.js"],
              test_file="tests/test_dobro.test.js")


class ComandoTest(unittest.TestCase):
    def test_js_em_projeto_python_roda_com_o_node(self):
        for nome in ("tests/x.test.js", "tests/test_x.js", "tests/x.test.mjs"):
            self.assertEqual(project.file_cmd(PYTHON, nome), f"node --test {nome}")

    def test_o_resto_continua_com_o_comando_do_dono(self):
        self.assertEqual(project.file_cmd(PYTHON, "tests/test_x.py"), 'PYTHONPATH=. python3 -m unittest discover -s tests -p "test_x.py"')
        self.assertEqual(project.file_cmd(NODE, "tests/x.test.js"), "node bin/test.cjs tests/x.test.js")


class ProjetoPythonComTesteJsTest(unittest.TestCase):
    def setUp(self):
        test_existing.ExistingFolderTest.setUp(self)
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (self.dir / "public").mkdir()
        (self.dir / "public" / "dobro.js").write_text(ANTES)
        test_existing.ExistingFolderTest.make(self, filled=True)

    tearDown = test_existing.ExistingFolderTest.tearDown

    def test_teste_js_que_falha_nao_sai_como_ok(self):
        (self.dir / "tests").mkdir(exist_ok=True)
        (self.dir / "tests" / "test_dobro.test.js").write_text(TESTE_JS)
        r = Runner(self.p, log=lambda *_: None)
        um = r._suite(self.dir, "tests/test_dobro.test.js")
        self.assertEqual((um.ok, um.total, um.failed), (False, 3, 3))

    def test_suite_completa_conta_os_testes_js(self):
        r = Runner(self.p, log=lambda *_: None)
        antes = r._suite(self.dir)
        (self.dir / "tests").mkdir(exist_ok=True)
        (self.dir / "tests" / "test_dobro.test.js").write_text(TESTE_JS)
        depois = r._suite(self.dir)
        self.assertTrue(antes.ok, antes.output)
        self.assertFalse(depois.ok)
        self.assertEqual((depois.total, depois.failed), (antes.total + 3, 3))
        self.assertIn("dobro de 2", depois.output)

    def test_tarefa_com_teste_js_e_entregue(self):
        calls = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            if "Você é o TESTER" in prompt:
                calls.append("TESTER")
                return writes("tests/test_dobro.test.js", TESTE_JS)(Path(cwd))
            if "Você é o BUILDER" in prompt:
                calls.append("BUILDER")
                return writes("public/dobro.js", DEPOIS)(Path(cwd))
            return AgentResult(True, "nada", 0.1)
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=40)
        r.store.add(dict(TAREFA))
        r.run(max_tasks=1)
        self.assertEqual(r.store.get("T-001")["status"], "done")
        self.assertEqual(calls, ["TESTER", "BUILDER"])

    def test_arquivo_sem_nenhum_caso_executado_diz_o_motivo(self):
        (self.dir / "tests").mkdir(exist_ok=True)
        (self.dir / "tests" / "test_solto.py").write_text("".join(f"def test_{c}():\n    assert False\n" for c in "abc"))
        r = Runner(self.p, log=lambda *_: None)
        problema, apagar, _ = r._test_problem(dict(TAREFA, test_file="tests/test_solto.py"), self.dir, 3, False)
        self.assertIn("NENHUM caso", problema)
        self.assertTrue(apagar)


if __name__ == "__main__":
    unittest.main()
