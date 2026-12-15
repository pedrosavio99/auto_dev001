"""O que só aparecia no GitHub: Python 3.12 sai com 5 quando não roda caso nenhum, e o horário arredondado do evento invertia a ordem.
Medido em 15/12/2026 na esteira do repositório (Python 3.12)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import verify
from autodev.core.store import Store

VAZIO = "printf 'Ran 0 tests in 0.000s\\n\\nNO TESTS RAN\\n'; exit 5"


class SemCasoTest(unittest.TestCase):
    def test_nenhum_caso_no_312_vale_o_mesmo_que_no_310(self):
        res = verify.run_cmd(VAZIO, Path(tempfile.gettempdir()), 20)
        self.assertEqual((res.ok, res.total, res.failed), (True, 0, 0))

    def test_erro_de_verdade_sem_contagem_continua_vermelho(self):
        res = verify.run_cmd("echo quebrou; exit 5", Path(tempfile.gettempdir()), 20)
        self.assertEqual((res.ok, res.total), (False, 0))


class RelogioTest(unittest.TestCase):
    def test_o_evento_nunca_fica_depois_do_que_aconteceu_depois_dele(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(Path(d), "demo")
            with mock.patch("time.time", side_effect=[100.0006, 100.0007, 100.0008, 100.0009, 100.001, 100.0011]):
                s.event("task_start", task="T-1")
                s.live({"tipo": "ferramenta", "resumo": "x"})
            ev = json.loads(s.events_file.read_text().splitlines()[-1])
            vivo = json.loads(s.live_file.read_text().splitlines()[-1])
        self.assertLess(ev["t"], vivo["t"])


if __name__ == "__main__":
    unittest.main()
