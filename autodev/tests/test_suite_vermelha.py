"""Suíte base vermelha é UM bloqueio do projeto (conserta primeiro, não queima as outras tarefas) e a suíte não deixa processo vivo para trás.
Medido em 13/12/2026: um servidor de teste órfão segurou uma porta e 23 tarefas seguidas falharam sem nem começar."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from autodev.core import verify
from autodev.engines.agent import AgentResult
from autodev.tests import test_existing
from autodev.workflow import observe, priority, requirements

TEST_MUL = ("import unittest\nfrom src.mul import mul\n\nclass T(unittest.TestCase):\n"
            "    def test_a(self): self.assertEqual(mul(2, 3), 6)\n    def test_b(self): self.assertEqual(mul(-1, 1), -1)\n"
            "    def test_c(self): self.assertEqual(mul(0, 5), 0)\n")
TASK = {"id": "T-001", "kind": "build", "title": "multiplicar", "goal": "multiplicar dois números", "files": ["src/mul.py"],
        "test_file": "tests/test_mul.py", "contract": "src/mul.py exporta mul(a,b)->produto", "spec": ["mul(2,3)=6", "mul(-1,1)=-1", "mul(0,5)=0"],
        "depends_on": [], "status": "pending"}


def writes(name, content):
    def act(cwd):
        (cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (cwd / name).write_text(content)
        return AgentResult(True, "feito", 0.1, 10)
    return act


def alive(pid: int) -> bool:
    end = time.time() + 3
    while time.time() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        time.sleep(0.05)
    os.kill(pid, 9)                       # o teste não deixa sobra nem quando falha
    return True


class SobraDaSuiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def pid(self) -> int:
        return int((self.dir / "pid").read_text())

    def test_servidor_que_a_suite_deixou_ligado_morre_quando_ela_termina(self):
        res = verify.run_cmd("sleep 30 & echo $! > pid", self.dir, 20)
        self.assertTrue(res.ok)
        self.assertFalse(alive(self.pid()), "o processo deixado pela suíte continua vivo")

    def test_prazo_estourado_mata_tambem_os_filhos(self):
        res = verify.run_cmd("sleep 30 & echo $! > pid; sleep 30", self.dir, 1)
        self.assertEqual(res.exit_code, 124)
        self.assertFalse(alive(self.pid()), "o filho sobreviveu ao prazo da suíte")

    def test_no_prazo_estourado_quem_quer_limpar_ganha_a_chance(self):
        verify.run_cmd("trap 'echo ok > limpo; exit 1' TERM; sleep 30 & wait", self.dir, 1)
        self.assertEqual((self.dir / "limpo").read_text().strip(), "ok")


class SuiteVermelhaTest(unittest.TestCase):
    setUp, tearDown = test_existing.ExistingFolderTest.setUp, test_existing.ExistingFolderTest.tearDown
    make, runner = test_existing.ExistingFolderTest.make, test_existing.ExistingFolderTest.runner

    def events(self, r, kind):
        rows = [json.loads(x) for x in r.store.events_file.read_text().splitlines() if x.strip()]
        return [e for e in rows if e.get("kind") == kind]

    def fila(self, script):
        self.make(filled=True)                                   # a suíte já nasce vermelha e ninguém chamou o prepare (é o `do --no-plan`)
        r = self.runner(script)
        r.store.add(dict(TASK))
        return r

    def test_conserta_a_suite_antes_sem_falhar_a_tarefa_que_nao_tem_culpa(self):
        r = self.fila([("REPARADOR", writes("src/calc.py", "def add(a, b):\n    return a + b\n")),
                       ("TESTER", writes("tests/test_mul.py", TEST_MUL)),
                       ("BUILDER", writes("src/mul.py", "def mul(a, b):\n    return a * b\n"))])
        res = r.run()
        self.assertEqual(res["done"], ["T-002", "T-001"])
        self.assertEqual(res["failed"], [])
        self.assertEqual(self.events(r, "task_failed"), [])
        self.assertEqual([e["task"] for e in self.events(r, "tarefa_adiada")], ["T-001"])
        self.assertIsNone(r.store.get("T-001").get("error"))

    def test_conserto_que_nao_fecha_para_o_laco_em_vez_de_queimar_a_fila(self):
        nada = ("REPARADOR", "não consegui")
        r = self.fila([nada] * 12)
        r.store.add({**TASK, "id": "T-003", "title": "outra"})
        res = r.run()
        self.assertTrue(res["suite_vermelha"])
        consertos = [t for t in r.store.tasks() if t.get("repair_base")]
        self.assertEqual([t["status"] for t in consertos], ["failed"])                       # um conserto, não um atrás do outro
        self.assertEqual({t["status"] for t in r.store.tasks() if not t.get("repair_base")}, {"pending"})
        self.assertEqual(len(self.events(r, "tarefa_adiada")), 2)                            # antes e depois do conserto, nunca a fila inteira

    def test_entrega_depois_do_conserto_falho_libera_um_conserto_novo(self):
        r = self.fila([])
        r.store.add({"id": "T-002", "kind": "build", "repair_base": True, "title": "velho", "status": "failed", "depends_on": []})
        r.store.add({**TASK, "id": "T-003", "status": "done"})
        self.assertTrue(r._ensure_repair("FALHOU — 1/2"))

    def test_conserto_que_acha_a_suite_verde_conclui_sem_chamar_modelo(self):
        self.make(filled=True)
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        r = self.runner([])
        r.store.add({"id": "T-001", "kind": "build", "repair_base": True, "priority": 0, "replans": 2, "title": "consertar", "goal": "x",
                     "files": [], "test_file": None, "contract": "", "spec": [], "depends_on": [], "status": "pending"})
        res = r.run()
        self.assertEqual(res["done"], ["T-001"])
        self.assertEqual(r.store.get("T-001")["status"], "done")

    def test_o_conserto_passa_na_frente_de_qualquer_prioridade(self):
        outra = {"id": "T-001", "status": "pending", "priority": 0, "depends_on": []}
        conserto = {"id": "T-002", "status": "pending", "priority": 0, "repair_base": True, "depends_on": []}
        self.assertEqual([t["id"] for t in priority.rank([outra, conserto], None)], ["T-002", "T-001"])

    def test_laco_para_e_pede_o_dono_sem_gastar_avaliacao(self):
        self.make(filled=True)
        r = self.runner([])
        r.run = lambda **_: {"done": [], "failed": [], "blocked": [], "turns": 0, "checkpoint": "", "reload": False, "suite_vermelha": "FALHOU — 1/2"}
        antes, requirements.ensure = requirements.ensure, lambda *a, **k: (True, "")
        try:
            summary = r.goal("somar", replan=False)
        finally:
            requirements.ensure = antes
        self.assertEqual(summary["needs"], "suite_vermelha")
        self.assertIn("FALHOU — 1/2", (self.p.state_dir / "needs.json").read_text())

    def test_tarefa_adiada_aparece_nos_registros(self):
        no, nivel, texto = observe._system_line({"kind": "tarefa_adiada", "reason": "FALHOU — 1/2 testes"})
        self.assertEqual((no, nivel), ("base", "aviso"))
        self.assertIn("FALHOU — 1/2 testes", texto)


if __name__ == "__main__":
    unittest.main()
