"""SenseNova: chaves, pools, rodízio, cota, cadeia de modelos (junto e separado do Groq), laço de agente contra um servidor de mentira
com o formato REAL medido (raciocínio em `reasoning`, sem cabeçalhos de limite), rotas do app e transparência de modelo/tokens ao vivo.
Não fala com a internet e não gasta nenhum crédito."""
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

from autodev.core.project import Project
from autodev.engines import agent, runopts
from autodev.engines.agent import AgentResult
from autodev.engines.groq import groqbrain, groqkeys
from autodev.engines.sense import sense_agent, sensekeys
from autodev.workflow.runner import Runner

K1, K2, K3 = ("sk-" + c * 30 for c in "ABC")
G1 = "gsk_" + "G" * 24


class Fake:
    def __init__(self):
        self.modes, self.calls, self.models_seen, self.bad_models = {}, [], [], set()
        self.fora = set()                                    # modelos fora do ar no servidor (503 em qualquer chave), como em 12/2026
        self.models = [{"id": "sensenova-6.8-flash", "output_modalities": ["text"]}, {"id": "sensenova-6.8-flash-lite", "output_modalities": ["text"]},
                       {"id": "sensenova-u1-fast", "output_modalities": ["image"]}]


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
                return self._send(401, {"error": {"code": 16, "message": "Forbidden"}})
            self._send(200, {"data": fake.models})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key, model = self._key(), body.get("model")
            fake.calls.append(key); fake.models_seen.append(model)
            mode = fake.modes.get(key, "ok")
            if model in fake.fora:
                return self._send(503, {"error": {"message": "engine is not available temporarily", "code": "503"}})
            if model in fake.bad_models:
                return self._send(404, {"error": {"message": "model is not found", "type": "not_found_error", "code": "5"}})
            if mode == "401":
                return self._send(401, {"error": {"code": 16, "message": "Forbidden"}})
            if mode == "429" or (mode == "429-geral" and "lite" not in model):
                return self._send(429, {"error": {"message": "credit quota exceeded for this window", "code": "quota"}})
            usage = {"prompt_tokens": 60, "completion_tokens": 40, "total_tokens": 100, "completion_tokens_details": {"reasoning_tokens": 30}}
            if body.get("max_tokens") == 300:                                       # "Testar": 1 chamada mínima
                return self._send(200, {"choices": [{"message": {"role": "assistant", "content": "ok", "reasoning": "x"}, "finish_reason": "stop"}], "usage": usage})
            if mode == "cut" and not fake.__dict__.get("cut_done"):
                fake.cut_done = True                                                # gastou tudo pensando: sem content, finish_reason=length
                return self._send(200, {"choices": [{"message": {"role": "assistant", "reasoning": "pensando..."}, "finish_reason": "length"}], "usage": usage})
            if not any(m["role"] == "tool" for m in body["messages"]):
                call = {"index": 0, "id": "c1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": "out/hello.txt", "content": "oi"})}}
                return self._send(200, {"choices": [{"message": {"role": "assistant", "reasoning": "vou criar", "tool_calls": [call]}, "finish_reason": "tool_calls"}], "usage": usage})
            self._send(200, {"choices": [{"message": {"role": "assistant", "content": "feito", "reasoning": "ok"}, "finish_reason": "stop"}], "usage": usage})
    return H


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.fake = Fake(); self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.fake)); self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        _os.environ["AUTODEV_SENSE_BASE"] = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.cwd = Path(self.tmp.name) / "work"; self.cwd.mkdir(); agent.reset()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); _os.environ.pop("AUTODEV_SENSE_BASE", None); self.tmp.cleanup()

    def kid(self, key): return sensekeys.key_id(key)


class KeysTest(Base):
    def test_cola_aceita_varias_chaves_liga_sozinho_e_ignora_repetidas(self):
        r = sensekeys.add_keys(f"{K1}\n{K2}, {K2}\nlixo {G1}")                       # a chave do Groq no meio NÃO é do SenseNova
        self.assertEqual((r["added"], r["duplicadas"], r["encontradas"]), (2, 0, 3))
        d = sensekeys.load(); self.assertTrue(d["enabled"]); self.assertEqual([k["label"] for k in d["keys"]], ["sense 1", "sense 2"])
        self.assertEqual(sensekeys.add_keys(K1)["duplicadas"], 1)
        sensekeys.set_options(enabled=False); sensekeys.add_keys(K3); self.assertFalse(sensekeys.load()["enabled"])    # só a 1ª chave liga; depois vale a escolha do dono

    def test_arquivo_privado_e_chave_nunca_aparece_na_tela_nem_em_erro(self):
        sensekeys.add_keys(K1)
        self.assertEqual(stat.S_IMODE(sensekeys.cfg_file().stat().st_mode), 0o600)
        v = json.dumps(sensekeys.view(), ensure_ascii=False); self.assertNotIn(K1, v); self.assertIn("sk-…" + K1[-4:], v)
        self.assertNotIn(K1, groqkeys.redact(f"falhou com {K1} e {G1}")); self.assertNotIn(G1, groqkeys.redact(G1))

    def test_testar_chave_mostra_tokens_reais_e_ignora_modelo_de_imagem(self):
        sensekeys.add_keys(K1); t = sensekeys.test_key(self.kid(K1))
        self.assertTrue(t["ok"]); self.assertEqual(t["tokens_gastos"], 200)           # um por modelo de texto; u1-fast (imagem) fora
        self.assertEqual(self.fake.models_seen, ["sensenova-6.8-flash", "sensenova-6.8-flash-lite"])
        self.fake.modes[K1] = "401"; self.assertFalse(sensekeys.test_key(self.kid(K1))["ok"])
        self.assertEqual(sensekeys.view()["keys"][0]["status"], "invalida")


class PickTest(Base):
    def setUp(self):
        super().setUp(); sensekeys.add_keys(f"{K1} {K2} {K3}")
        self.M = sensekeys.load()["models"]

    def test_modelo_forte_primeiro_e_enche_as_chaves_por_igual(self):
        got = []
        for _ in range(6):
            p = sensekeys.pick(self.M); got.append(p["key"]["key"]); sensekeys.note_ok(p["key"]["id"], p["model"], 1000)
        self.assertEqual(sorted(got), sorted([K1, K2, K3] * 2))                      # cada chave 2 vezes: nenhuma esgota antes das outras
        self.assertEqual(sensekeys.pick(self.M)["model"], "sensenova-6.8-flash")

    def test_pool_esgotado_deixa_o_outro_pool_da_mesma_chave_livre(self):
        for k in (K1, K2, K3):
            sensekeys.cooldown(self.kid(k), "sensenova-6.8-flash", None, "quota")      # pool geral de todas as chaves cai
        p = sensekeys.pick(self.M)
        self.assertEqual(p["model"], "sensenova-6.8-flash-lite")                       # o lite continua
        for k in (K1, K2, K3):
            sensekeys.cooldown(self.kid(k), "sensenova-6.8-flash-lite", None, "quota")
        p = sensekeys.pick(self.M); self.assertIsNone(p["key"]); self.assertGreater(p["wait"], 0)
        self.assertGreater(sensekeys.soonest(), 0)

    def test_espera_dobra_a_cada_recusa_e_zera_com_sucesso(self):
        m, kid = "sensenova-6.8-flash", self.kid(K1)
        w1 = sensekeys.cooldown(kid, m, None, "q"); w2 = sensekeys.cooldown(kid, m, None, "q")
        self.assertEqual((w1, w2), (sensekeys.COOL_FIRST, 2 * sensekeys.COOL_FIRST))
        self.assertEqual(sensekeys.cooldown(kid, m, 90, "q"), 90)                       # se a API disse quanto esperar, vale o que ela disse
        sensekeys.note_ok(kid, m, 10); self.assertEqual(sensekeys.cooldown(kid, m, None, "q"), sensekeys.COOL_FIRST)

    def test_limite_observado_e_preferido_o_par_que_cabe(self):
        m = "sensenova-6.8-flash"
        sensekeys.note_ok(self.kid(K1), m, 50000)
        sensekeys.cooldown(self.kid(K1), m, 1, "q", now=time.time() - 10)              # a API recusou com 50k gastos: limite observado ~50k
        v = sensekeys.view()["keys"][0]["pools"]["geral"]; self.assertEqual(v["limite_5h"], 50000)
        p = sensekeys.pick(self.M, est=20000, now=time.time() + 5)                      # K1 já voltou, mas 50k + 20k passa do limite: outra chave primeiro
        self.assertNotEqual(p["key"]["key"], K1)

    def test_chave_recusada_sai_da_rotacao_e_modelo_inexistente_so_naquela_chave(self):
        sensekeys.kill(self.kid(K1), "401"); sensekeys.mark_model_bad(self.kid(K2), "sensenova-6.8-flash", 3600, "404")
        seen = set()
        for _ in range(6):
            p = sensekeys.pick(self.M); seen.add((p["key"]["key"], p["model"]))
        self.assertNotIn(K1, {k for k, _ in seen}); self.assertNotIn((K2, "sensenova-6.8-flash"), seen)

    def test_janela_de_5h_e_de_7d_somam_so_o_que_esta_dentro(self):
        kid, m, now = self.kid(K1), "sensenova-6.8-flash", time.time()
        sensekeys.note_ok(kid, m, 100, now=now - 6 * 3600); sensekeys.note_ok(kid, m, 7, now=now - 3600); sensekeys.note_ok(kid, m, 5, now=now)
        e = sensekeys.state()[kid]
        self.assertEqual(sensekeys.used_tokens(e, "geral", sensekeys.WIN_SHORT, now), 12); self.assertEqual(sensekeys.used_tokens(e, "geral", sensekeys.WIN_LONG, now), 112)


class ChainTest(Base):
    def setUp(self):
        super().setUp(); self._rs = runopts.__dict__.get("x")
        agent.clear_context()

    def tearDown(self):
        agent.clear_context(); super().tearDown()

    BASE = ["gemini-3.8-flash-high", "gemini-4-neon-high"]

    def test_desligado_ou_sem_chave_nada_muda(self):
        self.assertEqual(sensekeys.adjust_chain(list(self.BASE)), self.BASE)
        sensekeys.add_keys(K1); sensekeys.set_options(enabled=False); self.assertEqual(sensekeys.adjust_chain(list(self.BASE)), self.BASE)

    def test_reserva_entra_depois_do_gemini_e_antes_do_groq(self):
        sensekeys.add_keys(K1); groqkeys.add_keys(G1); groqkeys.set_options(enabled=True)
        c = groqbrain.adjust_chain(list(self.BASE)); c = sensekeys.adjust_chain(c)
        self.assertEqual(c, self.BASE + ["sense:sensenova-6.8-flash", "groq:openai/gpt-oss-120b"])
        self.assertEqual(sensekeys.adjust_chain(c), c)                                # idempotente

    def test_so_o_groq_ou_so_o_sensenova_funcionam_sozinhos(self):
        sensekeys.add_keys(K1)
        self.assertEqual(sensekeys.adjust_chain(list(self.BASE)), self.BASE + ["sense:sensenova-6.8-flash"])
        sensekeys.set_options(enabled=False); groqkeys.add_keys(G1); groqkeys.set_options(enabled=True)
        self.assertEqual(groqbrain.adjust_chain(list(self.BASE)), self.BASE + ["groq:openai/gpt-oss-120b"])

    def test_modo_principal_vai_na_frente_so_nas_primeiras_tentativas_de_fase_elegivel(self):
        sensekeys.add_keys(K1); sensekeys.set_options(use="primary")
        agent.set_context(phase="builder", attempt=1)
        self.assertEqual(sensekeys.adjust_chain(list(self.BASE))[0], "sense:sensenova-6.8-flash")
        agent.set_context(phase="builder", attempt=3)
        self.assertEqual(sensekeys.adjust_chain(list(self.BASE)), self.BASE + ["sense:sensenova-6.8-flash"])        # escalou: Gemini na frente
        agent.set_context(phase="assess_turn", attempt=1)
        self.assertEqual(sensekeys.adjust_chain(list(self.BASE))[0], "gemini-3.8-flash-high")                      # decisão estratégica nunca fica na frente

    def test_os_dois_principais_se_revezam_na_frente(self):
        sensekeys.add_keys(K1); sensekeys.set_options(use="primary")
        groqkeys.add_keys(G1); groqkeys.set_options(enabled=True, use="primary")
        agent.set_context(phase="builder", attempt=1)
        fronts = []
        for _ in range(4):
            c = sensekeys.adjust_chain(groqbrain.adjust_chain(list(self.BASE))); fronts.append(c[0].split(":")[0]); time.sleep(0.01)
        self.assertEqual(set(fronts[:2]), {"sense", "groq"}); self.assertEqual(fronts[0], fronts[2])                  # alternam, sem um monopolizar

    def test_model_chain_inclui_sensenova_e_a_politica_cai_para_ele_quando_a_cota_do_gemini_acaba(self):
        sensekeys.add_keys(K1)
        self.assertIn("sense:sensenova-6.8-flash", agent.model_chain("gemini-3.8-flash-high"))
        seen = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            seen.append(model)
            if model.startswith("gemini"):
                return AgentResult(False, "", 0, error="quota", quota=True, infra="quota", retry_after=600)
            return AgentResult(True, "feito", 1, 77)
        real = agent.call_model
        agent.call_model = fake
        try:
            r = agent.call_with_policy("x", self.cwd, "gemini-3.8-flash-high", 30)
        finally:
            agent.call_model = real
        self.assertTrue(r.ok); self.assertEqual(seen, ["gemini-3.8-flash-high", "gemini-4-neon-high", "sense:sensenova-6.8-flash"])


class AgentLoopTest(Base):
    def setUp(self):
        super().setUp(); sensekeys.add_keys(f"{K1} {K2} {K3}")

    def run_agent(self, model="sense:sensenova-6.8-flash"):
        evs = []
        return sense_agent.call_sense("crie out/hello.txt", self.cwd, model, 60, evs.append), evs

    def test_laco_completo_cria_arquivo_conta_tokens_e_informa_modelo_e_chave(self):
        r, evs = self.run_agent()
        self.assertTrue(r.ok, r.error); self.assertEqual((self.cwd / "out/hello.txt").read_text(), "oi")
        self.assertEqual((r.model, r.tokens, r.tools), ("sense:sensenova-6.8-flash", 200, 1))
        th = [e for e in evs if e["tipo"] == "pensamento"]
        self.assertEqual([e["tokens"] for e in th], [100, 100]); self.assertTrue(all(e["modelo"] == "sense:sensenova-6.8-flash" and e["chave"] for e in th))
        self.assertEqual(len(set(self.fake.calls)), 2)                               # passos seguidos usaram chaves diferentes (a que menos gastou)

    def test_chave_sem_cota_troca_na_hora_e_registra_a_espera_so_do_pool(self):
        self.fake.modes[K1] = self.fake.modes[K2] = "429-geral"
        r, evs = self.run_agent()
        self.assertTrue(r.ok, r.error); self.assertEqual(set(self.fake.calls[-2:]), {K3})                             # K3 ainda tinha o pool geral
        v = {k["mask"][-4:]: k for k in sensekeys.view()["keys"]}
        self.assertGreater(v[K1[-4:]]["pools"]["geral"]["espera"], 0); self.assertEqual(v[K1[-4:]]["pools"]["lite"]["espera"], 0)
        self.assertTrue(any(e["tipo"] == "cota" and "SenseNova" in e["resumo"] for e in evs))

    def test_geral_esgotado_em_todas_desce_para_o_lite_e_diz_qual_modelo_respondeu(self):
        self.fake.modes.update({K1: "429-geral", K2: "429-geral", K3: "429-geral"})
        r, _ = self.run_agent()
        self.assertTrue(r.ok, r.error); self.assertEqual(r.model, "sense:sensenova-6.8-flash-lite")

    def test_tudo_sem_cota_vira_resultado_de_cota_para_a_politica_trocar_de_motor(self):
        self.fake.modes.update({K1: "429", K2: "429", K3: "429"})
        r, _ = self.run_agent()
        self.assertFalse(r.ok); self.assertTrue(r.quota); self.assertEqual(r.infra, "quota"); self.assertGreater(r.retry_after, 0)
        self.assertNotIn("Traceback", r.error)

    def test_chave_recusada_vira_invalida_e_o_resto_segue(self):
        self.fake.modes[K1] = "401"
        r, _ = self.run_agent(); self.assertTrue(r.ok, r.error)
        self.assertEqual({k["mask"][-4:]: k["status"] for k in sensekeys.view()["keys"]}[K1[-4:]], "invalida")

    def test_modelo_inexistente_na_conta_usa_o_proximo(self):
        self.fake.bad_models.add("sensenova-6.8-flash")
        r, _ = self.run_agent(); self.assertTrue(r.ok, r.error); self.assertEqual(r.model, "sense:sensenova-6.8-flash-lite")

    def test_resposta_cortada_pelo_raciocinio_sem_texto_pede_para_agir(self):
        self.fake.modes = {K1: "cut", K2: "cut", K3: "cut"}
        r, _ = self.run_agent(); self.assertTrue(r.ok, r.error); self.assertEqual((self.cwd / "out/hello.txt").read_text(), "oi")


class ModeloForaDoArTest(Base):
    """O flash responde 503 em todas as chaves: a chamada segue no lite, as próximas nem tentam o flash, e ele volta sozinho depois."""
    FLASH, LITE = "sensenova-6.8-flash", "sensenova-6.8-flash-lite"

    def call(self):
        evs = []
        return sense_agent.call_sense("crie out/hello.txt", self.cwd, "sense:" + self.FLASH, 60, evs.append), evs

    def setUp(self):
        super().setUp(); sensekeys.add_keys(f"{K1}\n{K2}")

    def test_flash_fora_do_ar_entrega_pelo_lite_e_avisa(self):
        self.fake.fora = {self.FLASH}
        r, evs = self.call()
        self.assertEqual((r.ok, r.model, (self.cwd / "out/hello.txt").read_text()), (True, "sense:" + self.LITE, "oi"))
        self.assertEqual(self.fake.models_seen, [self.FLASH, self.FLASH, self.LITE, self.LITE])
        self.assertEqual(len([e for e in evs if "fora do ar" in e["resumo"]]), 1)
        self.assertEqual(sensekeys.view()["fora"], [self.FLASH])

    def test_durante_a_queda_nao_insiste_no_flash_e_depois_volta_sozinho(self):
        self.fake.fora = {self.FLASH}; self.call(); self.fake.models_seen.clear()
        self.call()
        self.assertEqual(set(self.fake.models_seen), {self.LITE})
        self.fake.fora = set(); self.fake.models_seen.clear()
        later = time.time() + 301
        self.assertEqual(sensekeys.pick([self.FLASH, self.LITE], now=later)["model"], self.FLASH)
        self.assertEqual(sensekeys.view(later)["fora"], [])

    def test_os_dois_fora_do_ar_continua_sendo_falha_de_rede(self):
        self.fake.fora = {self.FLASH, self.LITE}
        r, _ = self.call()
        self.assertEqual((r.ok, r.infra), (False, "rede"))

    def test_o_card_de_motores_diz_que_so_o_lite_responde(self):
        from autodev.engines import credits
        self.fake.fora = {self.FLASH}; self.call()
        row = next(x for x in credits.summary()["linhas"] if x["id"] == "sense")
        self.assertEqual((row["estado"], row["rotulo"], row["resumo"].split(" · ")[0]), ("aviso", "Só o lite", "flash fora do ar"))


class AppTest(Base):
    def test_rota_unica_separa_as_chaves_por_provedor_e_o_resumo_traz_os_dois(self):
        from autodev.app import server as appserver
        h = appserver.Harness(Path(self.tmp.name))
        r = h.groq_api("POST", "/api/keys/add", {"text": f"{K1}\n{G1}\n{K2}"})
        self.assertTrue(r["ok"]); self.assertEqual((r["sense_novas"], r["groq_novas"], r["added"]), (2, 1, 3))
        self.assertEqual(len(r["sense"]["keys"]), 2); self.assertEqual(len(r["keys"]), 1)
        self.assertNotIn(K1, json.dumps(r)); self.assertNotIn(G1, json.dumps(r))
        self.assertFalse(h.groq_api("POST", "/api/keys/add", {"text": "nada aqui"})["ok"])
        g = h.groq_api("GET", "/api/groq", {}); self.assertTrue(g["sense"]["enabled"])
        o = h.groq_api("POST", "/api/sense/options", {"use": "primary", "models": ["sensenova-6.8-flash"]}); self.assertEqual(o["sense"]["use"], "primary")
        t = h.groq_api("POST", "/api/sense/test", {"id": self.kid(K1)}); self.assertTrue(t["testes"][self.kid(K1)]["ok"])
        self.assertTrue(h.groq_api("POST", "/api/sense/remove", {"id": self.kid(K1)})["ok"])
        self.assertFalse(h.groq_api("POST", "/api/sense/options", {"use": "x"})["ok"])


class LiveMeterTest(unittest.TestCase):
    """Transparência: o estado ativo (status.json) mostra o modelo que responde e os tokens da tarefa AO VIVO."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.p = Project.init(Path(self.tmp.name) / "proj"); agent.reset()

    def tearDown(self):
        self.tmp.cleanup()

    def test_modelo_ao_vivo_e_tokens_da_tarefa_acumulam_entre_tentativas(self):
        r = Runner(self.p, log=lambda *_: None, max_turns=50)
        r.store.set_active(task="T-001", phase="builder", model="gemini-3.8-flash-high", attempt=1)
        snaps = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            on_event({"tipo": "pensamento", "resumo": "x", "modelo": "sense:sensenova-6.8-flash", "tokens": 700, "chave": "sense 2"})
            snaps.append(dict(r.store.active))
            on_event({"tipo": "pensamento", "resumo": "y", "modelo": "sense:sensenova-6.8-flash", "tokens": 300})
            res = AgentResult(True, "ok", 1, 1000); res.model = "sense:sensenova-6.8-flash"
            return res
        agent.run = fake
        r._turn("p", Path(self.tmp.name), "gemini-3.8-flash-high", "builder")
        a = snaps[0]; self.assertEqual((a["model_live"], a["tok_task"], a["tok_turn"], a["chave"]), ("sense:sensenova-6.8-flash", 700, 700, "sense 2"))
        self.assertEqual((r.store.active["tok_task"], r.store.active["tok_turn"]), (1000, 0))          # fim do turno: vale a contagem oficial
        r._turn("p", Path(self.tmp.name), "gemini-3.8-flash-high", "builder")
        self.assertEqual(r.store.active["tok_task"], 2000)                                              # 2ª tentativa soma na mesma tarefa
        ev = [e for e in r.store.tail_events(10) if e["kind"] == "agent_turn"][-1]
        self.assertEqual((ev["model_real"], ev["tokens"]), ("sense:sensenova-6.8-flash", 1000))


if __name__ == "__main__":
    unittest.main()
