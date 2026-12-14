"""Comando que cria grupo próprio (`timeout`, `setpgid`) não escapa da limpeza da sessão.
Medido em 13/12/2026: um `node src/server.js` de um worktree do markting ficou ligado 6 horas depois da tarefa."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import tempfile
import unittest
from pathlib import Path

from autodev.core import verify
from autodev.engines.groq import groq_agent
from autodev.tests.test_suite_vermelha import alive

SOLTO = "timeout 40 sh -c 'echo $$ > pid; exec sleep 30' & while [ ! -s pid ]; do sleep 0.05; done"


class ProcessoSoltoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def assert_morreu(self):
        self.assertFalse(alive(int((self.dir / "pid").read_text())), "o processo em grupo próprio continua vivo")

    def test_suite_que_deixa_servidor_sob_timeout(self):
        self.assertTrue(verify.run_cmd(SOLTO, self.dir, 20).ok)
        self.assert_morreu()

    def test_prazo_da_suite_estourado(self):
        self.assertEqual(verify.run_cmd(SOLTO + "; sleep 30", self.dir, 1).exit_code, 124)
        self.assert_morreu()

    def test_comando_do_modelo(self):
        groq_agent._run_command(self.dir, SOLTO)
        self.assert_morreu()

    def test_fim_da_chamada_do_agente(self):
        bg = []
        groq_agent._run_command(self.dir, SOLTO, bg)
        groq_agent._kill_all(bg)
        self.assert_morreu()


if __name__ == "__main__":
    unittest.main()
