"""A esteira na tela: barra de progresso, quatro nós ligados, carregando (spinner, modelo, cronômetro), travado com o motivo em uma linha.
Sem `s.pipeline` (estado antigo), a tela continua mostrando os passos de antes."""
import re
import shutil
import subprocess
import unittest

from autodev.tests import uisrc


class PipelineUiTest(unittest.TestCase):
    def setUp(self):
        self.js = uisrc.js()
        self.css = uisrc.css()
        self.hero = self.js[self.js.index("function renderHero"):self.js.index("/* ---------- estado ---------- */")]

    def test_hero_desenha_a_esteira_e_mantem_o_fallback(self):
        self.assertIn("renderPipeline(", self.hero)
        self.assertIn("STEPS", self.js)                       # fallback quando não há s.pipeline
        self.assertIn("s.pipeline", self.js)

    def test_esteira_tem_barra_nos_e_ligacoes(self):
        for cls in (".pbar", ".pnode", ".pnode.done", ".pnode.cur", ".pnode.stalled", ".plink"):
            with self.subTest(cls=cls):
                self.assertIn(cls, self.css)
        self.assertIn("renderPipeline", self.js)
        self.assertIn("pbar", self.js)
        self.assertIn("plink", self.js)

    def test_etapa_em_curso_tem_spinner_modelo_e_cronometro(self):
        fn = self._function("renderPipeline")
        self.assertIn("spin", fn)                             # o spinner já existe no CSS com passos (.spin)
        self.assertIn(".spin{", self.css)
        self.assertIn("model", fn)
        self.assertIn("elapsed_s", fn)
        self.assertIn("secs(", fn)

    def test_etapa_travada_mostra_o_motivo_em_uma_linha(self):
        fn = self._function("renderPipeline")
        self.assertIn("support.reason", fn)
        self.assertIn("stalled", fn)
        block = re.search(r"\.pnode\.stalled[^{]*\{[^}]*\}", self.css)
        self.assertIsNotNone(block)
        reason = re.search(r"\.pnode \.pr\{[^}]*\}", self.css)
        self.assertIsNotNone(reason)
        self.assertIn("nowrap", reason.group(0))
        self.assertIn("ellipsis", reason.group(0))

    def test_js_continua_com_sintaxe_valida(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node indisponível")
        path = uisrc.UI_DIR / "js" / "status.js"
        r = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def _function(self, name):
        start = self.js.index(f"function {name}(")
        nxt = re.search(r"\n(?:function |/\* ----------)", self.js[start + 1:])
        return self.js[start:start + 1 + (nxt.start() if nxt else len(self.js))]


if __name__ == "__main__":
    unittest.main()
