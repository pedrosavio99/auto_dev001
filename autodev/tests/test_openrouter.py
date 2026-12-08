"""OpenRouter: chaves (sk-or-v1-, na mesma caixa das outras), rodízio, limite grátis (20/min e 50 ou 1000 por dia), 402 sem crédito, 401,
erro que chega com HTTP 200, laço de agente contra um servidor de mentira no formato da documentação (ferramentas OpenAI, `usage.cost`),
entrada na cadeia de modelos e na escada como degrau DIFERENTE do SenseNova. Não fala com a internet e não gasta crédito."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import stat
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from autodev.engines import agent, credits
from autodev.engines.openrouter import or_agent, orkeys
from autodev.engines.sense import sensekeys

K1, K2 = ("sk-or-v1-" + c * 64 for c in "ab")
SENSE = "sk-" + "S" * 30


class Fake:
    def __init__(self):
        self.modes, self.calls, self.bodies = {}, [], []
        self.key_info = {"label": "x", "usage": 0.25, "limit": None, "limit_remaining": None, "is_free_tier": True,
                         "free_model_daily_requests": {"used": 3, "limit": 50, "remaining": 47}}


def handler(fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, code, obj, headers=None):
            raw = json.dumps(obj).encode()
            self.send_response(code)
            for k, v in {"Content-Type": "application/json", "Content-Length": str(len(raw)), **(headers or {})}.items():
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(raw)

        def _key(self): return self.headers.get("Authorization", "").split()[-1]

        def do_GET(self):
            if fake.modes.get(self._key()) == "401":
                return self._send(401, {"error": {"code": 401, "message": "User not found."}})
            if self.path.endswith("/key"):
                return self._send(200, {"data": fake.key_info})
            self._send(404, {"error": {"code": 404, "message": "not found"}})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self._key(); fake.calls.append(key); fake.bodies.append(body)
            mode = fake.modes.get(key, "ok")
            if mode == "401":
                return self._send(401, {"error": {"code": 401, "message": "User not found."}})
            if mode == "402":
                return self._send(402, {"error": {"code": 402, "message": "Insufficient credits"}})
            if mode == "429":
                return self._send(429, {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-min", "metadata": {"error_type": "rate_limit_exceeded"}}},
                                  {"X-RateLimit-Limit": "20", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int((time.time() + 40) * 1000))})
            if mode == "429-dia":
                return self._send(429, {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day"}})
            if mode == "erro200":
                return self._send(200, {"error": {"code": 502, "message": "Provider returned error"}})
            usage = {"prompt_tokens": 60, "completion_tokens": 40, "total_tokens": 100, "cost": 0.0}
            if not any(m["role"] == "tool" for m in body["messages"]):
                call = {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": "out/hello.txt", "content": "oi"})}}
                return self._send(200, {"id": "gen-1", "model": body["model"], "choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [call]}, "finish_reason": "tool_calls"}], "usage": usage})
            self._send(200, {"id": "gen-2", "model": body["model"], "choices": [{"message": {"role": "assistant", "content": "feito"}, "finish_reason": "stop"}], "usage": dict(usage, cost=0.0012)})
    return H


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.old_home = _os.environ.get("AUTODEV_HOME"); _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.fake = Fake(); self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.fake)); self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        _os.environ["AUTODEV_OR_BASE"] = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.cwd = Path(self.tmp.name) / "work"; self.cwd.mkdir(); agent.reset()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); _os.environ.pop("AUTODEV_OR_BASE", None)
        _os.environ["AUTODEV_HOME"] = self.old_home; agent.clear_context(); self.tmp.cleanup()

    def kid(self, key): return orkeys.key_id(key)


class ChavesTest(Base):
    def test_prefixo_sk_or_e_do_openrouter_e_nao_do_sensenova(self):
        r = orkeys.add_keys(f"minhas chaves:\n{K1}\n{K2}, {SENSE}")
        self.assertEqual((r["added"], r["encontradas"]), (2, 2))
        self.assertEqual(sensekeys.add_keys(K1 + "\n" + K2)["encontradas"], 0)        # a caixa única não manda a chave do OpenRouter para o SenseNova
        self.assertTrue(orkeys.load()["enabled"])                                    # liga sozinho na primeira chave
        self.assertEqual(stat.S_IMODE(orkeys.cfg_file().stat().st_mode), 0o600)

    def test_chave_nunca_aparece_inteira_na_tela(self):
        orkeys.add_keys(K1)
        v = json.dumps(orkeys.view())
        self.assertNotIn(K1, v); self.assertIn(K1[-4:], v)

    def test_testar_usa_o_endpoint_gratis_e_mostra_o_limite_do_dia(self):
        orkeys.add_keys(K1)
        r = orkeys.test_key(self.kid(K1))
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["gratis"], r["dia_restante"], r["dia_limite"]), (True, 47, 50))
        self.assertEqual(self.fake.calls, [])                                        # nenhuma chamada de chat (não gastou nada)

    def test_401_no_teste_marca_a_chave_como_recusada(self):
        orkeys.add_keys(K1); self.fake.modes[K1] = "401"
        self.assertFalse(orkeys.test_key(self.kid(K1))["ok"])
        self.assertEqual(orkeys.view()["keys"][0]["status"], "invalida")


class LacoTest(Base):
    def run_agent(self, model="or:nvidia/nemotron-3-ultra-550b-a55b:free"):
        agent.set_context(phase="builder")
        return or_agent.call_openrouter("crie out/hello.txt", self.cwd, model, 60)

    def test_laco_com_ferramentas_e_custo_real(self):
        orkeys.add_keys(K1)
        r = self.run_agent()
        self.assertTrue(r.ok, r.error); self.assertEqual(r.text, "feito")
        self.assertEqual((self.cwd / "out" / "hello.txt").read_text(), "oi")
        self.assertEqual(r.model, "or:nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertAlmostEqual(r.cost, 0.0012)
        self.assertEqual(self.fake.bodies[0]["provider"], {"require_parameters": True})     # só provedor que aceita ferramentas
        self.assertTrue(self.fake.bodies[0]["tools"])

    def test_429_por_minuto_troca_de_chave_na_hora(self):
        orkeys.add_keys(K1 + "\n" + K2); self.fake.modes[K1] = "429"
        r = self.run_agent()
        self.assertTrue(r.ok, r.error)
        self.assertIn(K2, self.fake.calls)
        k1 = next(k for k in orkeys.view()["keys"] if k["id"] == self.kid(K1))
        self.assertEqual(k1["status"], "espera"); self.assertLessEqual(k1["espera"], 60)

    def test_limite_do_dia_espera_ate_a_virada(self):
        orkeys.add_keys(K1); self.fake.modes[K1] = "429-dia"
        r = self.run_agent()
        self.assertFalse(r.ok); self.assertTrue(r.quota); self.assertEqual(r.infra, "quota")
        k1 = orkeys.view()["keys"][0]
        self.assertGreater(k1["espera"], 60)                                       # não volta em 1 min: só no próximo dia (UTC)
        self.assertLessEqual(k1["espera"], 86400)

    def test_402_e_sem_credito(self):
        orkeys.add_keys(K1); self.fake.modes[K1] = "402"
        r = self.run_agent("or:openai/gpt-5-nano")
        self.assertFalse(r.ok); self.assertTrue(r.quota)
        self.assertEqual(orkeys.view()["keys"][0]["status"], "sem_saldo")

    def test_erro_que_chega_com_http_200_nao_e_resposta(self):
        orkeys.add_keys(K1); self.fake.modes[K1] = "erro200"
        r = self.run_agent()
        self.assertFalse(r.ok); self.assertIn("502", r.error)


class CadeiaTest(Base):
    def test_ligado_entra_na_cadeia_e_desligado_nao(self):
        self.assertFalse(any(m.startswith("or:") for m in orkeys.adjust_chain(["sense:sensenova-6.8-flash", "groq:x"])))
        orkeys.add_keys(K1)
        ch = orkeys.adjust_chain(["sense:sensenova-6.8-flash", "groq:x"])
        self.assertEqual(ch, ["sense:sensenova-6.8-flash", "or:" + orkeys.load()["model"], "groq:x"])    # reserva: depois do SenseNova, antes do Groq
        orkeys.set_options(enabled=False)
        self.assertEqual(orkeys.adjust_chain(["sense:a"]), ["sense:a"])

    def test_call_model_manda_or_para_o_openrouter(self):
        orkeys.add_keys(K1)
        agent.set_context(phase="builder")
        r = agent.call_model("crie", self.cwd, "or:google/gemma-4-31b-it:free", 60)
        self.assertTrue(r.ok, r.error); self.assertEqual(self.fake.bodies[0]["model"], "google/gemma-4-31b-it:free")

    def test_e_o_reserva_da_escada_quando_dois_degraus_caem_no_mesmo_modelo(self):
        self.assertIsNone(orkeys.spare())
        orkeys.add_keys(K1)
        self.assertEqual(orkeys.spare(), "or:" + orkeys.load()["model"])
        self.assertEqual(agent.dedupe_ladder(["g1", "g2"], lambda m: m if m.startswith("or:") else "sense:x", orkeys.spare()), ["g1", orkeys.spare()])

    def test_card_da_lateral_mostra_o_openrouter_em_palavra(self):
        orkeys.add_keys(K1)
        r = {x["id"]: x for x in credits.summary()["linhas"]}["openrouter"]
        self.assertEqual((r["estado"], r["rotulo"]), ("ok", "Pronto"))
        orkeys.set_options(enabled=False)
        r = {x["id"]: x for x in credits.summary()["linhas"]}["openrouter"]
        self.assertEqual((r["estado"], r["rotulo"]), ("pausa", "Desligado"))


if __name__ == "__main__":
    unittest.main()
