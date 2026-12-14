"""A equipe no modal: cada papel do sistema de agentes, quem está trabalhando agora e em quê."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import time
import unittest
from pathlib import Path

from autodev.core.store import Store
from autodev.workflow import observe

MODELO = "sense:sensenova-6.8-flash"


class EquipeTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.st = Store(self.dir, "p")
        self.st.add({"id": "T-001", "title": "Checklist", "goal": "g", "kind": "build", "files": ["a.py"], "test_file": "t.py", "spec": ["a"]})
        self.st.event("plan_turn", ok=True, seconds=5.0, tokens=700, model=MODELO)
        self.st.event("task_start", task="T-001", title="Checklist")
        self.st.event("agent_turn", task="T-001", phase="tester", model=MODELO, ok=True, seconds=3.0, tokens=1000, error="")
        self.st.set_active(task="T-001", title="Checklist", phase="builder", attempt=2, model_live=MODELO)

    def live(self, **kw):
        with open(self.st.live_file, "a") as f:
            f.write(json.dumps({"t": time.time(), "task": "T-001", "fase": "builder", "modelo": MODELO, **kw}) + "\n")

    def equipe(self, running=True):
        d = observe.snapshot(self.dir, running=running)
        return d, {p["id"]: p for p in d["equipe"]}

    def test_todos_os_papeis_aparecem_com_o_que_fazem_e_o_que_nunca_fazem(self):
        _, p = self.equipe()
        self.assertEqual(list(p), ["planejador", "testador", "construtor", "conferente", "integrador", "triagem", "reparador", "pesquisador", "avaliador"])
        for papel in p.values():
            self.assertTrue(papel["nome"] and papel["faz"] and papel["nunca"], papel)
        self.assertEqual(p["conferente"]["tipo"], "código")
        self.assertEqual(p["construtor"]["tipo"], "modelo")

    def test_quem_trabalha_agora_e_em_que(self):
        self.live(tipo="ferramenta", ferramenta="edit_file", resumo="src/app.js", estado="feito")
        d, p = self.equipe()
        self.assertEqual(d["agora_equipe"]["papel"], "construtor")
        self.assertIn("app.js", d["agora_equipe"]["fazendo"])
        self.assertEqual((d["agora_equipe"]["tentativa"], d["agora_equipe"]["tarefa"]), (2, "T-001"))
        self.assertEqual(p["construtor"]["estado"], "agora")
        self.assertEqual((p["testador"]["estado"], p["testador"]["turnos"], p["testador"]["tokens"]), ("fez", 1, 1000))
        self.assertEqual((p["planejador"]["estado"], p["planejador"]["turnos"]), ("fez", 1))
        self.assertEqual(p["triagem"]["estado"], "espera")

    def test_comando_aparece_sem_o_cd_da_copia_de_trabalho(self):
        self.live(tipo="ferramenta", ferramenta="run_command", resumo='cd "/x/y z/.worktrees/p-T-001" && npm test', estado="feito")
        d, _ = self.equipe()
        self.assertEqual(d["agora_equipe"]["fazendo"], "rodando um comando: npm test")

    def test_quando_o_codigo_confere_o_papel_ativo_e_o_conferente(self):
        self.live(tipo="pensamento", resumo="sistema conferindo o resultado (testes)…")
        d, p = self.equipe()
        self.assertEqual(d["agora_equipe"]["papel"], "conferente")
        self.assertEqual(p["construtor"]["estado"], "fez" if p["construtor"]["turnos"] else "espera")

    def test_parado_ninguem_esta_trabalhando(self):
        d, p = self.equipe(running=False)
        self.assertIsNone(d["agora_equipe"])
        self.assertFalse([x for x in p.values() if x["estado"] == "agora"])


if __name__ == "__main__":
    unittest.main()
