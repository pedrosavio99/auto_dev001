"""Card da lateral: o estado de cada motor tem de ser lido de relance (palavra + cor), e a barra de consumo mostra TODOS os motores."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import re
import unittest
from pathlib import Path

from autodev.engines import credits
from autodev.engines.claude import claudemotor
from autodev.engines.deepseek import deepseekkeys
from autodev.tests import uisrc

UI = uisrc.source()
KEY = "sk-" + "d" * 32


class CardStateTest(unittest.TestCase):
    def setUp(self):
        self._t = _tf.TemporaryDirectory(); self._env = _os.environ.get("AUTODEV_HOME")
        _os.environ["AUTODEV_HOME"] = self._t.name

    def tearDown(self):
        _os.environ["AUTODEV_HOME"] = self._env; self._t.cleanup()

    def rows(self):
        return {x["id"]: x for x in credits.summary()["linhas"]}

    def test_claude_no_teto_do_dia_aparece_pausado_e_nao_como_pronto(self):       # caso real: "1,1M de 1,2M" parecia normal e ele estava parado
        claudemotor.set_options(enabled=True, daily_cap=1_200_000)
        self.assertEqual((self.rows()["claude"]["estado"], self.rows()["claude"]["rotulo"]), ("ok", "Pronto"))
        claudemotor.note("claude-sonnet-5-5-medium", 1_150_000, "builder", True)
        r = self.rows()["claude"]
        self.assertEqual((r["estado"], r["rotulo"], r["resumo"]), ("pausa", "Pausado", "teto do dia: 1,1M de 1,2M"))

    def test_saldo_zerado_diz_sem_saldo(self):
        deepseekkeys.add_keys(KEY); deepseekkeys.set_balance(deepseekkeys.key_id(KEY), 0.0)
        r = self.rows()["deepseek"]
        self.assertEqual((r["estado"], r["rotulo"]), ("sem", "Sem saldo")); self.assertIn("saldo US$ 0,00", r["resumo"])

    def test_desligado_com_saldo_nao_aparece_como_pronto(self):                   # caso real: desligado e com saldo baixo, o card dizia "Pronto" e "4 de 4 prontos"
        deepseekkeys.add_keys(KEY); deepseekkeys.set_balance(deepseekkeys.key_id(KEY), 0.63); deepseekkeys.set_options(enabled=False)
        r = self.rows()["deepseek"]
        self.assertEqual((r["estado"], r["rotulo"]), ("pausa", "Desligado")); self.assertIn("saldo US$ 0,63", r["resumo"])


class CardColorTest(unittest.TestCase):
    def test_cada_motor_tem_cor_na_barra(self):                                    # DeepSeek e SenseNova (os maiores) não tinham cor: sumiam
        fams = re.search(r"const FAMS = \[(.*?)\];\s", UI).group(1)
        classes = re.findall(r'\["\w+", "(\w)"\]', fams)
        self.assertEqual(classes, ["d", "c", "s", "r", "q", "g", "o"])
        for c in classes:
            self.assertRegex(UI, r"\.ubar i\.%s\b[^{}]*\{background:var\(--e-%s\)|\.ubar i\.%s\b[^{}]*\{background:var\(--e-o\)" % (c, c, c), c)


class ComposerGridTest(unittest.TestCase):
    def test_card_agora_e_campo_de_escrever_tem_a_largura_do_historico(self):     # caso real: o card "Agora:" atravessava a tela inteira
        col = int(re.search(r"\.col\{max-width:(\d+)px;margin:0 auto;padding:0 (\d+)px\}", UI).group(1)) - 2 * 20
        for sel in ("#eng", "#compbox", "#hint"):
            self.assertRegex(UI, r"(?m)^%s\{[^}]*max-width:%dpx;[^}]*margin:[^;}]*auto" % (sel, col), sel)


if __name__ == "__main__":
    unittest.main()
