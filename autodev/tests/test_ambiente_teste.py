"""O ambiente dos testes é o mesmo para quem abriu o AutoDev pelo app ou pelo terminal.
Medido em 14/12/2026: só o app definia PYTHONUNBUFFERED; pelo terminal, o teste que espera a URL do servidor estourava 10 s
(a linha ficava presa no buffer) e a suíte base do entregadores aparecia vermelha sem nada quebrado."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import verify

SERVIDOR = "import time\nprint('no ar')\ntime.sleep(30)\n"
LEITOR = ("import select, subprocess, sys\n"
          "p = subprocess.Popen([sys.executable, 'servidor.py'], stdout=subprocess.PIPE, text=True)\n"
          "pronto = select.select([p.stdout], [], [], 8)[0]\n"
          "print('LEU' if pronto else 'NADA')\n"
          "p.kill()\n")


class AmbienteDosTestesTest(unittest.TestCase):
    def test_o_que_um_servidor_imprime_chega_na_hora(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "servidor.py").write_text(SERVIDOR)
        (d / "leitor.py").write_text(LEITOR)
        sem = {k: v for k, v in os.environ.items() if k != "PYTHONUNBUFFERED"}      # como num terminal
        with mock.patch.dict(os.environ, sem, clear=True):
            r = verify.run_cmd("python3 leitor.py", d, 60)
        self.assertIn("LEU", r.output)


if __name__ == "__main__":
    unittest.main()
