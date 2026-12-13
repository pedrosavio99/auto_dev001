"""Os logs do "Por dentro" falam português de gente, repetição vira uma linha só com "desde quando", há um resumo do que está acontecendo e o mesmo
texto sai por `autodev observe` e pelo botão Copiar (pedido do dono, 13/12/2026: fácil para nós e para quem for diagnosticar)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from autodev.paths import REPO_ROOT
from autodev.tests.test_observe import seed
from autodev.workflow import obstext, observe


class FrasesTest(unittest.TestCase):
    def test_mensagens_tecnicas_viram_frases(self):
        casos = {
            "sensenova: serviço/rede instável (503): engine is not available temporarily (503)": "SenseNova fora do ar (erro 503)",
            "groq: o pacote (~12236 tokens) não cabe no maior limite medido (8000 tokens/min); passo para o próximo modelo sem gastar a chamada":
                "Groq não aceita: pedido grande demais para o plano gratuito (12 mil tokens, cabem 8 mil)",
            "serviço/rede instável em sense:sensenova-6.8-flash — tentando groq:openai/gpt-oss-120b": "sensenova-6.8-flash não respondeu; tentando gpt-oss-120b (Groq)",
            "modelo indisponível em groq:openai/gpt-oss-120b": "gpt-oss-120b (Groq) indisponível",
            "todos os modelos indisponíveis (cota/rede) — retomo sozinho em 0min35s": "Nenhum motor respondeu; nova tentativa em 35 s",
            "todos os modelos indisponíveis (cota/rede) — retomo sozinho em 10min00s": "Nenhum motor respondeu; nova tentativa em 10 min",
            "agente iniciado (sense:sensenova-6.8-flash)": "Chamou sensenova-6.8-flash",
            "limite de uso (quota) esgotado: todas as chaves do OpenRouter estão em espera ou sem crédito (a primeira volta em 74274s)": "OpenRouter sem cota (volta em cerca de 21 h)",
            "limite de uso (quota) esgotado: todas as chaves/pools do SenseNova estão em espera (o primeiro volta em 600s)": "SenseNova sem cota (volta em cerca de 10 min)",
            "mensagem que ninguém previu": "mensagem que ninguém previu"}
        self.assertEqual({k: obstext.human(k) for k in casos}, casos)

    def test_ferramentas_viram_verbo(self):
        self.assertEqual([obstext.tool("read_file", "a.py"), obstext.tool("edit_file", "a.py"), obstext.tool("Bash", "npm test"), obstext.tool("outra", "x")],
                         ["Leu a.py", "Editou a.py", "Rodou npm test", "outra x"])

    def test_chamada_encerrada_e_reserva_viram_frases(self):
        self.assertEqual((obstext.call("or:nvidia/nemotron", 849.2, 1173156), obstext.call("groq:openai/gpt-oss-120b", 0, 0),
                          obstext.human("respondeu com or:nvidia/nemotron (cota esgotada em sense:sensenova-6.8-flash)")),
                         ("nemotron (OpenRouter) trabalhou 849 s e 1,2 milhões de tokens.", "gpt-oss-120b (Groq) trabalhou 0 s.",
                          "Quem respondeu foi nemotron (OpenRouter), porque sensenova-6.8-flash estava sem cota"))


class ResumoTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.root, self.p, self.s = seed(Path(self._t.name))
        for _ in range(2):
            self.s.live({"tipo": "inicio", "resumo": "agente iniciado (sense:flash)"})

    def tearDown(self):
        self._t.cleanup()

    def test_resumo_diz_onde_parou_e_por_que(self):
        r = observe.snapshot(self.p.state_dir, running=True)["resumo"]
        self.assertTrue(r[0].startswith("Esperando motor na etapa Construir há 3 voltas (desde "), r[0])
        self.assertIn("sensenova: 503", r[0])
        self.assertEqual(r[1], "Até aqui: 1 reprovação na verificação e 1 no portão; 6 mil tokens em 1 execução.")

    def test_trabalhando_fora_da_tarefa_nunca_aparece_como_parada(self):
        self.s.set_active(phase="plan_turn", model="gemini-flash")
        d = observe.snapshot(self.p.state_dir, running=True)
        self.assertEqual((d["fazendo"], d["resumo"][0]), ("planejando ou avaliando", "Agora: planejando ou avaliando, fora desta tarefa."))
        self.assertEqual(observe.card(self.p.state_dir, True)["fazendo"], "planejando ou avaliando")
        self.assertEqual(observe.snapshot(self.p.state_dir, running=False)["fazendo"], "")

    def test_repeticao_vira_uma_linha_com_a_hora_em_que_comecou(self):
        logs = observe.snapshot(self.p.state_dir, running=True)["logs"]
        chamou = [x for x in logs if x["texto"] == "Chamou flash"]
        self.assertEqual((len(chamou), chamou[0]["vezes"], chamou[0]["etapa"], chamou[0]["bruto"]), (1, 2, "Construir", "agente iniciado (sense:flash)"))
        self.assertLessEqual(chamou[0]["desde"], chamou[0]["t"])

    def test_relatorio_em_texto_tem_caminho_e_logs(self):
        text = obstext.report("obs", observe.snapshot(self.p.state_dir, running=True))
        for parte in ("AutoDev · obs · T-001 Somar dois números", "Construir: agora", "Verificação física: falhou (1)", "[Construir] Leu src/calc.py"):
            self.assertIn(parte, text)

    def test_linha_de_comando_imprime_o_mesmo_relatorio(self):
        r = subprocess.run([sys.executable, "-m", "autodev.cli", "-C", str(self.p.dir), "observe"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Somar dois números", r.stdout)
        self.assertIn("Construir", r.stdout)


if __name__ == "__main__":
    unittest.main()
