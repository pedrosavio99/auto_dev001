"""Só UM navegador por vez no AutoDev inteiro, e ele ainda conta nas vagas pesadas (não soma a elas).
Medido em 15/12/2026: Firefox e Chromium de projetos diferentes abertos juntos passavam de 140% de CPU e 1,5 GB cada, mais as suítes."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import heavy


class NavegadorUmTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(_os.environ, {"AUTODEV_HOME": str(Path(self.tmp.name) / "home"), "AUTODEV_HEAVY_SLOTS": "3"})
        self.env.start()
        _os.environ.pop(heavy.ENV_HELD, None)
        _os.environ.pop(heavy.ENV_BROWSERS, None) if hasattr(heavy, "ENV_BROWSERS") else None

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def test_padrao_e_um_e_o_dono_muda(self):
        self.assertEqual(heavy.browsers(), 1)
        _os.environ["AUTODEV_HEAVY_BROWSERS"] = "2"
        self.assertEqual(heavy.browsers(), 2)
        _os.environ.pop("AUTODEV_HEAVY_BROWSERS")
        (Path(_os.environ["AUTODEV_HOME"])).mkdir(parents=True, exist_ok=True)
        (Path(_os.environ["AUTODEV_HOME"]) / "heavy.json").write_text(json.dumps({"browsers": 3}))
        self.assertEqual(heavy.browsers(), 3)

    def test_dois_navegadores_nunca_juntos_mesmo_com_vagas_sobrando(self):
        ativos, pico, lock = [0], [0], threading.Lock()

        def navega():
            with heavy.slot("navegador"):
                with lock:
                    ativos[0] += 1; pico[0] = max(pico[0], ativos[0])
                time.sleep(0.4)
                with lock:
                    ativos[0] -= 1
        ts = [threading.Thread(target=navega) for _ in range(3)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(pico[0], 1)

    def test_suite_nao_espera_pelo_navegador(self):
        """Com um navegador aberto e vaga sobrando, a suíte entra na hora."""
        with heavy.slot("navegador"):
            saiu = []

            def suite():
                with heavy.slot("suíte de testes") as waited:
                    saiu.append(waited)
            t = threading.Thread(target=suite); t.start(); t.join(3)
            self.assertEqual(len(saiu), 1)
            self.assertLess(saiu[0], 1.0)

    def test_navegador_ocupa_uma_das_vagas_gerais(self):
        _os.environ["AUTODEV_HEAVY_SLOTS"] = "1"
        achou = []

        def suite():
            with heavy.slot("suíte de testes", timeout=0.8) as waited:
                achou.append(waited)
        with heavy.slot("navegador"):
            self.assertEqual(len(heavy.status()["held"]), 1)                 # o navegador está numa vaga geral
            t = threading.Thread(target=suite); t.start(); t.join(5)
        self.assertGreaterEqual(achou[0], 0.8)                                # a suíte esperou a vaga única (e seguiu só pelo teto)

    def test_navegador_dentro_de_suite_nao_trava(self):
        """O teste da tarefa abre navegador: ele já está dentro de uma vaga e não pede outra (senão se trava)."""
        with heavy.slot("suíte de testes"):
            with heavy.slot("navegador") as waited:
                self.assertEqual(waited, 0.0)

    def test_zero_desliga_so_a_trava_do_navegador(self):
        _os.environ["AUTODEV_HEAVY_BROWSERS"] = "0"
        ativos, pico, lock = [0], [0], threading.Lock()

        def navega():
            with heavy.slot("navegador"):
                with lock:
                    ativos[0] += 1; pico[0] = max(pico[0], ativos[0])
                time.sleep(0.4)
                with lock:
                    ativos[0] -= 1
        ts = [threading.Thread(target=navega) for _ in range(2)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(pico[0], 2)                                          # com 3 vagas gerais e a trava desligada, os dois entram juntos


if __name__ == "__main__":
    unittest.main()
