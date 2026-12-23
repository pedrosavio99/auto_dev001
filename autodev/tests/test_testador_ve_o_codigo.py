"""O testador recebia só título, contrato e spec, sem nenhum trecho de código: nos 23 estouros de 900 s do gamecraft ele rodou 856 comandos, 697 só para olhar código (10 inspeções por execução do teste). Agora recebe o mapa e os trechos dos arquivos da tarefa, com teto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import subprocess
import unittest

from autodev.engines import agent
from autodev.engines.base import AgentResult
from autodev.workflow import builder
from autodev.workflow.runner import Runner

import test_flow
from test_flow import TASK, writer

GEOM = "def area_circulo(raio):\n    return 3.14159 * raio * raio\n\n\ndef perimetro_quadrado(lado):\n    return 4 * lado\n"
TEST = "import unittest\nfrom src.geom import area_circulo\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(area_circulo(0), 1)\n\n    def test_b(self):\n        self.assertEqual(area_circulo(1), 0)\n\n    def test_c(self):\n        self.assertEqual(area_circulo(2), 5)\n"
IMPL = GEOM.replace("3.14159 * raio * raio", "0 if raio == 1 else (1 if raio == 0 else 5)")


class Espia(test_flow.Fake):
    def __call__(self, prompt, cwd, model, timeout=0, on_event=None):
        self.prompts = getattr(self, "prompts", {})
        role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
        self.prompts.setdefault(role, []).append(prompt)
        return super().__call__(prompt, cwd, model, timeout, on_event)


class TestadorVeOCodigoTest(test_flow.FlowTest):
    def setUp(self):
        super().setUp()
        (self.dir / "src" / "geom.py").write_text(GEOM)
        subprocess.run(["git", "-C", str(self.dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "geom"], check=True)
        self.p = type(self.p)(self.dir)

    def _run(self):
        spy = Espia([("TESTER", writer({"tests/test_geom.py": TEST})), ("BUILDER", writer({"src/geom.py": IMPL}))])
        agent.run = spy
        r = Runner(self.p, log=lambda *_: None, max_turns=30)
        r.store.add({**TASK, "files": ["src/geom.py"], "test_file": "tests/test_geom.py", "contract": "src/geom.py exporta area_circulo(raio)",
                     "spec": ["area_circulo(0)=1", "area_circulo(1)=0", "area_circulo(2)=5"]})
        r.run()
        return spy

    def test_prompt_do_testador_traz_o_codigo_atual_do_arquivo_da_tarefa(self):
        tester = self._run().prompts["TESTER"][0]
        self.assertIn("MAPA DO CÓDIGO", tester)
        self.assertIn("perimetro_quadrado", tester)                       # nome que o contrato da tarefa NÃO cita: só se vê olhando o arquivo
        self.assertIn("O código atual do projeto está abaixo", tester)

    def test_o_pacote_do_testador_tem_teto(self):
        tester = self._run().prompts["TESTER"][0]
        self.assertLessEqual(len(tester), 2500 + 2 * builder.TESTER_CTX)     # cabeçalho da tarefa + no máximo duas vezes o teto do pacote

    def test_o_pedido_do_construtor_nao_ganha_a_nota_do_testador(self):
        self.assertNotIn("O código atual do projeto está abaixo", self._run().prompts["BUILDER"][0])

    def test_ligado_ao_fluxo(self):
        from pathlib import Path
        src = Path(builder.__file__).read_text()
        self.assertIn("_tester_pack", src); self.assertIn("TESTER_CTX", src)


if __name__ == "__main__":
    unittest.main()
