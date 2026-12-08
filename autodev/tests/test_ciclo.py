"""Harness para modelo fraco, parte 3: ciclo de chamadas alternadas (A, B, A, B) sem editar nada é laço; o modelo roda os testes no MESMO
ambiente do sistema; falha de ambiente não conta contra o modelo no livro de acertos; a escada não repete o mesmo modelo real em dois degraus."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import unittest

from autodev.core import verify
from autodev.engines import agent
from autodev.engines.groq import groq_agent, groqbrain
from autodev.paths import REPO_ROOT

import test_flow
from test_flow import IMPL_OK, TEST_OK, writer
from test_harness import Laco, reply


def call(i, name, args):
    return [{"id": str(i), "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]


def users(messages):
    return [m["content"] for m in messages if m.get("role") == "user"]


class CicloTest(Laco):
    def setUp(self):
        super().setUp()
        (self.d / "a.txt").write_text("conteúdo A")
        (self.d / "b.txt").write_text("conteúdo B")

    def alternando(self, n, edit_between=False):
        rs, i = [], 0
        for k in range(n):
            rs.append(reply(calls=call(i, "read_file", {"path": "a.txt" if k % 2 == 0 else "b.txt"}))); i += 1
            if edit_between:
                rs.append(reply(calls=call(i, "write_file", {"path": "c.txt", "content": f"v{k}"}))); i += 1
        return rs + [reply("fim")]

    def test_alternar_duas_chamadas_com_a_mesma_saida_e_laco(self):
        r, seen = self.loop(self.alternando(14), None)
        self.assertFalse(r.ok)
        self.assertIn("laço detectado", r.error)
        self.assertEqual(len(seen), 9)                       # A,B,A,B,A,B,A,B,A: a 5ª vez de A (sem edição no meio) encerra, não o passo 80

    def test_na_terceira_vez_o_modelo_e_avisado_na_mesma_conversa(self):
        r, seen = self.loop(self.alternando(14), None)
        aviso = [u for u in users(seen[-1][0]) if "mesma saída" in u]
        self.assertEqual(len(aviso), 1, users(seen[-1][0]))   # um aviso só (não um por chamada repetida)
        self.assertNotIn("mesma saída", " ".join(users(seen[4][0])))   # até a 2ª vez de A ninguém foi avisado

    def test_editar_entre_as_chamadas_zera_a_contagem(self):
        r, _ = self.loop(self.alternando(10, edit_between=True), None)
        self.assertTrue(r.ok, r.error)

    def test_saida_diferente_nao_e_repeticao(self):
        rs = [reply(calls=call(k, "run_command", {"command": "date +%N"})) for k in range(8)]
        r, _ = self.loop(rs + [reply("fim")], None)
        self.assertTrue(r.ok, r.error)


class AmbienteDoModeloTest(unittest.TestCase):
    def test_run_command_do_modelo_tem_o_ambiente_dos_testes_do_sistema(self):
        out = groq_agent.run_tool(REPO_ROOT, "run_command", {"command": 'echo "[$AUTODEV_ENGINE|$PYTHONDONTWRITEBYTECODE]"'})
        self.assertIn(f"[{REPO_ROOT}|1]", out)


class AmbienteQuebradoTest(unittest.TestCase):
    def suite(self, ok, code, total, passed, failed):
        return verify.Suite(ok, code, total, passed, failed, 1.0, "", "cmd")

    def test_nenhum_teste_contado_e_ambiente(self):
        self.assertTrue(verify.env_broken(self.suite(False, 1, 0, 0, 1)))          # "0/0 testes, 1 falhas"

    def test_exit_diferente_de_zero_sem_falha_e_ambiente(self):
        self.assertTrue(verify.env_broken(self.suite(False, 1, 1723, 1716, 0)))    # "1716/1723, 0 falhas (exit 1)"

    def test_falha_de_verdade_nao_e_ambiente(self):
        self.assertFalse(verify.env_broken(self.suite(False, 1, 899, 895, 4)))
        self.assertFalse(verify.env_broken(self.suite(True, 0, 10, 10, 0)))


ATEXIT = "import atexit, os\natexit.register(lambda: os._exit(1))\n" + IMPL_OK      # passa nos testes, mas o processo sai com 1


class LivroJustoTest(unittest.TestCase):
    setUp, tearDown, runner = test_flow.FlowTest.setUp, test_flow.FlowTest.tearDown, test_flow.FlowTest.runner

    def test_falha_de_ambiente_nao_conta_contra_o_modelo(self):
        before = list(groqbrain._led().get("builder", {}).get("outros", {}).get("last", []))
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", writer({"src/calc.py": ATEXIT})),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        after = groqbrain._led().get("builder", {}).get("outros", {}).get("last", [])
        self.assertEqual(after[len(before):] if len(after) > len(before) else after[-1:], [1])   # só o acerto; o "exit 1 sem falha" não virou 0


class LacoPulaDegrauTest(unittest.TestCase):
    setUp, tearDown, runner = test_flow.FlowTest.setUp, test_flow.FlowTest.tearDown, test_flow.FlowTest.runner

    def test_degrau_em_laco_nao_ganha_segunda_tentativa(self):
        from autodev.engines.agent import AgentResult
        laco = lambda cwd: AgentResult(False, "", 50.0, 900, error="laço detectado: 5x o mesmo comando com a mesma saída, sem editar nada no meio (git show)")
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", laco), ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        builders = [m for role, m in agent.run.calls if role == "BUILDER"]
        self.assertEqual(builders, ["gemini-3.8-flash-high", "gemini-4-neon-high"])


class EscadaSemRepetirTest(unittest.TestCase):
    def test_degrau_que_cai_no_mesmo_modelo_vira_o_reserva(self):
        head = lambda m: "sense:flash"
        self.assertEqual(agent.dedupe_ladder(["g1", "g2"], head, "claude-m"), ["g1", "claude-m"])

    def test_sem_reserva_a_escada_fica_como_estava(self):
        self.assertEqual(agent.dedupe_ladder(["g1", "g2"], lambda m: "sense:flash", None), ["g1", "g2"])

    def test_modelos_diferentes_nao_mudam(self):
        self.assertEqual(agent.dedupe_ladder(["g1", "claude-m", "g2"], {"g1": "sense:a", "claude-m": "claude-m", "g2": "deepseek:b"}.get, "claude-m"),
                         ["g1", "claude-m", "g2"])

    def test_reserva_que_ja_esta_na_escada_nao_entra_duas_vezes(self):
        self.assertEqual(agent.dedupe_ladder(["g1", "claude-m", "g2"], {"g1": "sense:a", "claude-m": "claude-m", "g2": "sense:a"}.get, "claude-m"),
                         ["g1", "claude-m", "g2"])


if __name__ == "__main__":
    unittest.main()
