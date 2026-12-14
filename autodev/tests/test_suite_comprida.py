"""Suíte que só é comprida (máquina folgada) não é suíte vermelha.
Medido em 14/12/2026: a suíte do footbol leva ~690 s e o prazo é 300 s; com pouca carga ela era cortada, contava "0/0, 1 falha" e criava um conserto falso."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import verify


class SuiteCompridaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        getattr(verify, "_LONG", set()).clear()

    tearDown = lambda self: self.tmp.cleanup()

    def rodadas(self):
        return len((self.dir / "r").read_text().split())

    def test_passa_no_prazo_esticado_mesmo_sem_carga(self):
        with mock.patch.object(verify, "overloaded", lambda: False):
            res = verify.run_suite("echo x >> r; sleep 1.5", self.dir, 1)
        self.assertEqual((res.ok, res.slow, self.rodadas()), (True, False, 2))

    def test_na_vez_seguinte_ja_comeca_com_o_prazo_maior(self):
        with mock.patch.object(verify, "overloaded", lambda: False):
            verify.run_suite("echo x >> r; sleep 1.5", self.dir, 1)
            res = verify.run_suite("echo x >> r; sleep 1.5", self.dir, 1)
        self.assertEqual((res.ok, self.rodadas()), (True, 3))

    def test_suite_travada_continua_vermelha_e_nao_vira_lenta(self):
        with mock.patch.object(verify, "overloaded", lambda: False):
            res = verify.run_suite("echo x >> r; sleep 9", self.dir, 1)
        self.assertEqual((res.exit_code, res.slow, self.rodadas()), (124, False, 2))


if __name__ == "__main__":
    unittest.main()
