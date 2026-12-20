"""Suíte completa não roda de novo sobre uma árvore que acabou de ser provada verde. Medido em 15/12/2026: em 6 h o AutoDev entregou 5 tarefas e
gastou ~330 min de suíte; a maior parte era `suite_base` (a mesma árvore que a tarefa anterior já tinha provado), com suíte de 6 a 9 min cada."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import verify
from autodev.tests import test_existing
from autodev.tests.test_suite_vermelha import TASK, TEST_MUL, writes
from autodev.workflow import greentree
from autodev.workflow.runner import Runner

TEST_DIV = ("import unittest\nfrom src.div import div\n\nclass T(unittest.TestCase):\n"
            "    def test_a(self): self.assertEqual(div(6, 3), 2)\n    def test_b(self): self.assertEqual(div(-4, 2), -2)\n"
            "    def test_c(self): self.assertEqual(div(0, 5), 0)\n")
TASK2 = {**TASK, "id": "T-002", "title": "dividir", "goal": "dividir dois números", "files": ["src/div.py"], "test_file": "tests/test_div.py",
         "contract": "src/div.py exporta div(a,b)->quociente", "spec": ["div(6,3)=2", "div(-4,2)=-2", "div(0,5)=0"]}


class LivroDeArvoresTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sd = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_arvore_provada_volta_na_consulta(self):
        greentree.record(self.sd, "aaa111", "python -m unittest", total=290, passed=290, task="T-044")
        hit = greentree.lookup(self.sd, "aaa111", "python -m unittest")
        self.assertEqual((hit["total"], hit["passed"], hit["task"]), (290, 290, "T-044"))

    def test_outra_arvore_ou_outro_comando_nao_vale(self):
        greentree.record(self.sd, "aaa111", "python -m unittest", total=3, passed=3, task="T-1")
        self.assertIsNone(greentree.lookup(self.sd, "bbb222", "python -m unittest"))             # código diferente
        self.assertIsNone(greentree.lookup(self.sd, "aaa111", "npm test"))                       # o dono trocou o comando de teste
        self.assertIsNone(greentree.lookup(self.sd, "", "python -m unittest"))                   # sem árvore conhecida nunca acerta

    def test_prova_velha_demais_nao_vale(self):
        greentree.record(self.sd, "aaa111", "x", total=3, passed=3, task="T-1", at=time.time() - 3 * 3600 - 5)
        self.assertIsNone(greentree.lookup(self.sd, "aaa111", "x"))                              # ambiente muda com o tempo: prova de 3 h já expirou
        greentree.record(self.sd, "aaa111", "x", total=3, passed=3, task="T-1", at=time.time() - 3600)
        self.assertIsNotNone(greentree.lookup(self.sd, "aaa111", "x"))

    def test_sobrevive_a_reinicio_e_guarda_so_as_ultimas(self):
        for i in range(30):
            greentree.record(self.sd, f"t{i:02d}", "x", total=1, passed=1, task=f"T-{i}")
        self.assertIsNone(greentree.lookup(self.sd, "t00", "x"))                                 # as mais antigas saem (guarda 20)
        self.assertIsNotNone(greentree.lookup(self.sd, "t29", "x"))                              # e o que ficou está no disco, não só na memória
        self.assertEqual(len(json.loads((self.sd / "green_trees.json").read_text())), 20)

    def test_arquivo_quebrado_nao_levanta(self):
        (self.sd / "green_trees.json").write_text("{lixo")
        self.assertIsNone(greentree.lookup(self.sd, "a", "x"))
        greentree.record(self.sd, "a", "x", total=1, passed=1, task="T-1")
        self.assertIsNotNone(greentree.lookup(self.sd, "a", "x"))

    def test_esquecer_tira_a_prova(self):
        greentree.record(self.sd, "a", "x", total=1, passed=1, task="T-1")
        greentree.forget(self.sd, "a")
        self.assertIsNone(greentree.lookup(self.sd, "a", "x"))


class SuiteBaseReaproveitadaTest(unittest.TestCase):
    setUp, tearDown = test_existing.ExistingFolderTest.setUp, test_existing.ExistingFolderTest.tearDown
    make, runner = test_existing.ExistingFolderTest.make, test_existing.ExistingFolderTest.runner

    def duas_tarefas(self, usar_cache: bool):
        self.make(filled=True)
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")            # suíte já verde: sem conserto no meio
        subprocess_git = __import__("subprocess")
        subprocess_git.run(["git", "-C", str(self.dir), "add", "-A"], capture_output=True)
        subprocess_git.run(test_existing.GIT + ["-C", str(self.dir), "commit", "-qm", "calc ok"], capture_output=True)
        r = self.runner([("TESTER", writes("tests/test_mul.py", TEST_MUL)), ("BUILDER", writes("src/mul.py", "def mul(a, b):\n    return a * b\n")),
                         ("TESTER", writes("tests/test_div.py", TEST_DIV)), ("BUILDER", writes("src/div.py", "def div(a, b):\n    return a // b\n"))])
        r.store.add(dict(TASK)); r.store.add(dict(TASK2))
        full, orig = [], Runner._suite

        def contando(self_, pdir, file=None):
            if file is None:
                full.append(str(pdir))
            return orig(self_, pdir, file)
        with mock.patch.object(Runner, "_suite", contando), mock.patch.object(greentree, "MAX_AGE_S", 3 * 3600 if usar_cache else 0):
            res = r.run()
        return r, res, len(full)

    def events(self, r, kind):
        rows = [json.loads(x) for x in r.store.events_file.read_text().splitlines() if x.strip()]
        return [e for e in rows if e.get("kind") == kind]

    def test_segunda_tarefa_nao_repete_a_suite_que_a_primeira_acabou_de_provar(self):
        r1, res1, sem = self.duas_tarefas(usar_cache=False)
        self.assertEqual(res1["done"], ["T-001", "T-002"], res1)
        self.tearDown(); self.setUp()
        r2, res2, com = self.duas_tarefas(usar_cache=True)
        self.assertEqual(res2["done"], ["T-001", "T-002"], res2)
        self.assertEqual(sem - com, 1)                                                           # só a base da T-002 deixou de rodar
        bases = self.events(r2, "suite_base")
        self.assertEqual([("reaproveitada" in b["line"]) for b in bases], [False, True])         # a T-001 mediu, a T-002 mostra de onde veio a prova
        self.assertIn("T-001", bases[1]["line"])

    def test_a_verificacao_depois_da_implementacao_nunca_e_pulada(self):
        r, res, _ = self.duas_tarefas(usar_cache=True)
        ver = self.events(r, "verificacao")
        self.assertEqual(len(ver), 2)                                                            # cada tarefa foi conferida de verdade com a suíte inteira
        self.assertEqual(r.store.get("T-002")["status"], "done")


if __name__ == "__main__":
    unittest.main()
