"""Teste antigo que contradiz a tarefa: o testador pode trocar o VALOR esperado daquela linha, e mais nada.
Medido em 14/12/2026: T-812, T-839 (3 vezes) e T-294 pararam com BLOQUEIO porque a linha antiga exigia o valor velho e o caso novo o novo."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import unittest

from autodev.engines.agent import AgentResult
from autodev.quality import oldtest
from autodev.tests import test_existing
from autodev.tests.test_suite_vermelha import writes

ANTIGO = ("import unittest\nfrom src.limite import LIMITE\n\nclass T(unittest.TestCase):\n"
          "    def test_limite(self): self.assertEqual(LIMITE, 6000)\n")
NOVO = ANTIGO + "    def test_limite_novo(self): self.assertEqual(LIMITE, 12000)\n"
ATUALIZADO = NOVO.replace("self.assertEqual(LIMITE, 6000)", "self.assertEqual(LIMITE, 12000)  # atualizado (T-001): o spec pede 12000")
AFROUXADO = NOVO.replace("self.assertEqual(LIMITE, 6000)", "self.assertTrue(True)")
TAREFA = {"id": "T-001", "kind": "build", "title": "prazo maior", "goal": "dobrar o limite", "files": ["src/limite.py"],
          "test_file": "tests/test_limite.py", "contract": "src/limite.py exporta LIMITE", "spec": ["LIMITE vale 12000"],
          "depends_on": [], "status": "pending"}
PARADA = "PRECISA: a linha 5 de `tests/test_limite.py` exige 6000 e o spec pede 12000; nenhum valor atende as duas"


def parou(texto=PARADA):
    def act(cwd):
        (cwd / "src" / "limite.py").write_text("LIMITE = 12000\n")
        return AgentResult(True, texto, 0.1, 10)
    return act


class RegraTest(unittest.TestCase):
    def test_so_o_valor_pode_mudar(self):
        self.assertEqual(oldtest.violation(NOVO, ATUALIZADO, {5}), "")
        self.assertIn("continua a mesma", oldtest.violation(NOVO, AFROUXADO, {5}))
        self.assertIn("não está liberada", oldtest.violation(NOVO, ATUALIZADO, {6}))
        self.assertIn("número de linhas", oldtest.violation(NOVO, ANTIGO, {5}))

    def test_libera_so_verificacao_que_ja_existia_e_foi_citada(self):
        self.assertEqual(oldtest.released(PARADA, "tests/test_limite.py", ANTIGO, NOVO), {5})
        self.assertEqual(oldtest.released("PRECISA: a linha 6 está errada", "tests/test_limite.py", ANTIGO, NOVO), set())    # linha nova da tarefa
        self.assertEqual(oldtest.released("PRECISA: a linha 2 está errada", "tests/test_limite.py", ANTIGO, NOVO), set())    # não é verificação
        self.assertEqual(oldtest.released("PRECISA: falta o módulo de som", "tests/test_limite.py", ANTIGO, NOVO), set())


class LacoTest(unittest.TestCase):
    tearDown = test_existing.ExistingFolderTest.tearDown
    runner = test_existing.ExistingFolderTest.runner

    def setUp(self):
        test_existing.ExistingFolderTest.setUp(self)
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (self.dir / "src" / "limite.py").write_text("LIMITE = 6000\n")
        (self.dir / "tests").mkdir()
        (self.dir / "tests" / "test_limite.py").write_text(ANTIGO)
        test_existing.ExistingFolderTest.make(self, filled=True)

    def rodar(self, script):
        r = self.runner(script)
        r.store.add(dict(TAREFA))
        r.run(max_tasks=1)
        rows = [json.loads(x) for x in r.store.events_file.read_text().splitlines()]
        return r, rows

    def test_testador_atualiza_o_valor_e_a_tarefa_e_entregue(self):
        r, rows = self.rodar([("TESTER", writes("tests/test_limite.py", NOVO)), ("BUILDER", parou()),
                              ("TESTER", writes("tests/test_limite.py", ATUALIZADO))])
        self.assertEqual(r.store.get("T-001")["status"], "done")
        aviso = [e for e in rows if e["kind"] == "teste_antigo_atualizado"]
        self.assertEqual((aviso[0]["linha"], "6000" in aviso[0]["antes"], "12000" in aviso[0]["depois"]), (5, True, True))

    def test_afrouxar_a_verificacao_e_recusado(self):
        r, rows = self.rodar([("TESTER", writes("tests/test_limite.py", NOVO)), ("BUILDER", parou()),
                              ("TESTER", writes("tests/test_limite.py", AFROUXADO))] + [("TRIAGEM", "nada")] * 0)
        self.assertNotEqual(r.store.get("T-001")["status"], "done")
        self.assertEqual([e for e in rows if e["kind"] == "teste_antigo_atualizado"], [])
        self.assertTrue([e for e in rows if e["kind"] == "task_failed" and "BLOQUEIO" in e["reason"]])

    def test_bloqueio_por_outro_motivo_nao_libera_nada(self):
        r, rows = self.rodar([("TESTER", writes("tests/test_limite.py", NOVO)), ("BUILDER", parou("PRECISA: falta o arquivo de som"))])
        self.assertTrue([e for e in rows if e["kind"] == "task_failed" and "falta o arquivo de som" in e["reason"]])


if __name__ == "__main__":
    unittest.main()
