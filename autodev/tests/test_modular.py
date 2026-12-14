"""Arquivo grande no pacote (índice + trechos), catraca de tamanho e regras de estrutura para projeto novo."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import subprocess
import tempfile
import unittest
from pathlib import Path

from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.knowledge import context
from autodev.quality import modular
from autodev.tests import test_existing
from autodev.tests.test_suite_vermelha import writes
from autodev.workflow import planner
from autodev.workflow.runner import Runner


def js_grande() -> str:
    partes = ["// Telas do painel.", "const estado = {};"]
    for i in range(120):
        partes.append(f"function tela{i}() {{\n" + "\n".join(f"  estado.v{j} = {j};" for j in range(8)) + "\n}")
    partes.append("function salvarEntregador(nome) {\n  return estado.MARCA_DO_TRECHO + nome;\n}")
    return "\n".join(partes) + "\n"


class PacoteTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def arquivo(self, nome, texto):
        (self.dir / nome).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / nome).write_text(texto)
        return nome

    def pacote(self, task, budget=20000):
        return context.relevant_files(self.dir, task, budget)

    def test_arquivo_grande_leva_indice_e_o_trecho_citado_sem_estourar(self):
        f = self.arquivo("public/app.js", js_grande())
        out = self.pacote({"files": [f], "title": "salvarEntregador deve limpar o campo"})
        self.assertIn("MARCA_DO_TRECHO", out)                  # o trecho citado está lá, mesmo no fim do arquivo
        self.assertIn(":tela0 ", out)                          # índice com o número da linha
        self.assertIn("read_file", out)
        self.assertLess(len(out), 7800)                        # mesmo orçamento de antes

    def test_arquivo_pequeno_continua_inteiro(self):
        f = self.arquivo("src/a.js", "function um() {\n  return 1;\n}\n")
        out = self.pacote({"files": [f], "title": "x"})
        self.assertIn("return 1;", out)
        self.assertNotIn("índice", out)

    def test_metodos_de_classe_python_entram_no_indice(self):
        corpo = "class Aplicacao:\n" + "".join(
            f"    def rota_{i}(self):\n" + "        valor = 'x' * 40\n" * 6 for i in range(60))
        f = self.arquivo("src/app.py", corpo)
        out = self.pacote({"files": [f], "goal": "corrigir rota_59"})
        self.assertIn("2:rota_0 ", out)
        self.assertIn("def rota_59(self):", out)

    def test_mapa_diz_para_que_serve_cada_arquivo(self):
        self.arquivo("src/pagamento.py", '"""Cobra o pedido e devolve o recibo."""\n\ndef cobrar():\n    return 1\n')
        self.arquivo("src/tela.js", "// Desenha a tela de ofertas.\nexport function desenhar() {}\n")
        mapa = context.repo_map(self.dir, ["src"], [], 4000)
        self.assertIn("Cobra o pedido e devolve o recibo.", mapa)
        self.assertIn("Desenha a tela de ofertas.", mapa)


class CatracaTest(unittest.TestCase):
    def test_arquivo_gigante_que_engorda_recebe_um_aviso(self):
        aviso = modular.nudge([("public/app.js", 900, 980)])
        self.assertIn("public/app.js", aviso)
        self.assertIn("980", aviso)

    def test_mudanca_pequena_ou_arquivo_menor_nao_avisa(self):
        self.assertEqual(modular.nudge([("public/app.js", 900, 930), ("src/a.py", 100, 400)]), "")

    def test_arquivo_novo_grande_avisa_e_gigante_e_recusado(self):
        self.assertIn("src/novo.py", modular.nudge([("src/novo.py", None, 560)]))
        self.assertEqual(modular.refused([("src/novo.py", None, 560)]), "")
        self.assertIn("src/novo.py", modular.refused([("src/novo.py", None, 760)]))
        self.assertEqual(modular.refused([("src/velho.py", 900, 960)]), "")      # o que já existia nunca reprova

    def test_teste_dependencia_e_arquivo_do_autodev_ficam_fora(self):
        fora = [("tests/test_x.py", None, 900), ("public/vendor/three.js", None, 9000),
                ("public/autodev-ui.js", None, 900), ("public/x.min.js", None, 900), ("docs/notas.md", None, 900)]
        self.assertEqual(modular.refused(fora), "")
        self.assertEqual(modular.nudge(fora), "")


class RegrasTest(unittest.TestCase):
    def test_planejador_exige_arquivos_pequenos_e_com_proposito(self):
        self.assertIn("uma responsabilidade", planner.RULES)
        self.assertIn("700", planner.RULES)


class FluxoTest(unittest.TestCase):
    def setUp(self):
        test_existing.ExistingFolderTest.setUp(self)
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        test_existing.ExistingFolderTest.make(self, filled=True)

    tearDown = test_existing.ExistingFolderTest.tearDown

    def test_construtor_que_cria_arquivo_gigante_e_recusado(self):
        teste = ("import unittest\nfrom src.mul import mul\n\nclass T(unittest.TestCase):\n"
                 "    def test_a(self): self.assertEqual(mul(2, 3), 6)\n    def test_b(self): self.assertEqual(mul(0, 3), 0)\n"
                 "    def test_c(self): self.assertEqual(mul(4, 4), 16)\n")
        gigante = "def mul(a, b):\n    return a * b\n" + "".join(f"X{i} = {i}\n" for i in range(800))
        entregas = [gigante, "def mul(a, b):\n    return a * b\n"]
        pedidos = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            if "Você é o TESTER" in prompt:
                return writes("tests/test_mul.py", teste)(Path(cwd))
            if "Você é o BUILDER" in prompt:
                pedidos.append(prompt)
                return writes("src/mul.py", entregas.pop(0) if len(entregas) > 1 else entregas[0])(Path(cwd))
            return AgentResult(True, "nada", 0.1)
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=40)
        r.store.add(dict(id="T-001", kind="build", title="mul", goal="multiplicar", files=["src/mul.py"],
                         test_file="tests/test_mul.py", spec=["mul(2,3)=6"], contract="mul(a,b)", depends_on=[]))
        r.run(max_tasks=1)
        self.assertEqual(len(pedidos), 2)
        self.assertIn("arquivo gigante", pedidos[1])
        entregue = subprocess.run(["git", "-C", str(self.p.repo), "show", "HEAD:" + str(self.p.rel / "src" / "mul.py")],
                                  capture_output=True, text=True).stdout
        self.assertNotIn("X799", entregue)


if __name__ == "__main__":
    unittest.main()
