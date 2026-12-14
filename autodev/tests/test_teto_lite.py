"""O lite pede no máximo 8000 tokens de saída: ele "pensa em círculos" até o teto e era onde ia o tempo de modelo.
Provado em 13/12/2026 (A/B pareado, 20 tarefas do footbol): mesmo acerto (13/20) com 24% menos tokens."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import time
import unittest
from unittest import mock

from autodev.engines.sense import sense_agent, sensekeys


class TetoDeSaidaTest(unittest.TestCase):
    def pedido(self, model):
        seen = []

        def http(meth, path, key, payload, timeout=0):
            seen.append(payload["max_tokens"])
            return 200, {}, json.dumps({"choices": [{"message": {"content": "ok"}}], "usage": {}})
        pick = lambda *a, **k: {"key": {"id": "x", "key": "k"}, "model": model, "wait": 0}
        with mock.patch.object(sensekeys, "pick", pick), mock.patch.object(sensekeys, "http", http), mock.patch.object(sensekeys, "note_ok", lambda *a: None):
            sense_agent._chat([{"role": "user", "content": "x"}], [model], time.time() + 30, lambda e: None)
        return seen

    def test_o_lite_pede_no_maximo_8000(self):
        self.assertEqual(self.pedido("sensenova-6.8-flash-lite"), [8000])

    def test_o_flash_continua_com_o_teto_grande(self):
        self.assertEqual(self.pedido("sensenova-6.8-flash"), [16000])


if __name__ == "__main__":
    unittest.main()
