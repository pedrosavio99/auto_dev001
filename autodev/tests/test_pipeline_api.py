"""A esteira chega à tela pelo estado do projeto (`/api/state`, chave `pipeline`) e pela rota `GET /api/pipeline?p=<nome>`."""
import json
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import unittest

from autodev.tests.test_ui_light import Served


class PipelineApiTest(Served):
    def test_estado_do_projeto_traz_a_esteira(self):
        self.s.set_active(phase="builder", task="T-001", model="deepseek:flash")
        st = self.h.state(self.p.name)
        self.assertIn("pipeline", st)
        self.assertEqual([s["id"] for s in st["pipeline"]["stages"]], ["plan", "tester", "builder", "assess"])
        cur = [s for s in st["pipeline"]["stages"] if s["status"] == "active"]
        self.assertEqual([s["id"] for s in cur], ["builder"])
        self.assertEqual(cur[0]["model"], "deepseek:flash")

    def test_rota_devolve_projeto_e_esteira(self):
        self.s.set_active(phase="tester", task="T-002", model="m")
        status, body, _ = self.get(f"/api/pipeline?p={self.p.name}")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["project"], self.p.name)
        self.assertEqual(data["pipeline"]["task"], "T-002")
        self.assertEqual([s["status"] for s in data["pipeline"]["stages"]], ["done", "active", "pending", "pending"])

    def test_rota_sem_nada_ativo_mostra_tudo_pendente(self):
        status, body, _ = self.get(f"/api/pipeline?p={self.p.name}")
        self.assertEqual(status, 200)
        self.assertEqual({s["status"] for s in json.loads(body)["pipeline"]["stages"]}, {"pending"})

    def test_projeto_inexistente_responde_404(self):
        status, body, _ = self.get("/api/pipeline?p=nao-existe")
        self.assertEqual(status, 404)
        self.assertIn("erro", json.loads(body))


if __name__ == "__main__":
    unittest.main()
