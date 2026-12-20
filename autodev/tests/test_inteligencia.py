"""Dez melhorias medidas em 7 dias de logs (1,58 bi de tokens, 421 entregas): disjuntor e divisão antes do estouro, escalada ao motor forte,
corte de chamada que não edita, leitura repetida sem custo, fila sem duplicata, teste afetado primeiro, auditoria de UX só quando a tela mudou,
vaga que respeita a carga e degrau sem acerto aposentado. Valores esperados escritos à mão."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autodev.core.project import Project
from autodev.core.store import Store
from autodev.engines import agent, modelmem
from autodev.engines.groq import groq_agent
from autodev.quality import impacted, uxtasks
from autodev.workflow import budget, hygiene, orchestrator
from autodev.workflow.runner import Runner

import test_flow
from test_harness import Laco, reply
from test_progresso import call


def store_with(tmp, failures):
    d = Path(tempfile.mkdtemp(dir=tmp))
    s = Store(d, "x")
    s.add({"id": "T-001", "status": "pending", "title": "t", "kind": "build", "depends_on": []})
    for reason in failures:
        s.event("task_failed", task="T-001", reason=reason)
    return s


class DisjuntorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def verdict(self, failures):
        return budget.verdict(budget.history(store_with(self.tmp.name, failures), "T-001"))

    def test_degraus_do_disjuntor(self):
        self.assertEqual(self.verdict([]), "ok")
        self.assertEqual(self.verdict(["x"]), "ok")
        self.assertEqual(self.verdict(["x", "y"]), "escalar")
        self.assertEqual(self.verdict(["a", "b", "c"]), "dividir")
        self.assertEqual(self.verdict(["x"] * 7), "parar")

    def test_estouro_de_tempo_duas_vezes_pede_para_dividir(self):
        slow = "esgotadas as tentativas do builder. Último erro:\nagente falhou: timeout de 900s"
        self.assertEqual(self.verdict([slow]), "ok")
        self.assertEqual(self.verdict([slow, slow]), "dividir")
        self.assertEqual(budget.history(store_with(self.tmp.name, [slow, "x", slow]), "T-001")["tempo"], 2)

    def test_falha_de_ambiente_nao_conta(self):
        s = store_with(self.tmp.name, [])
        for _ in range(5):
            s.event("task_failed", task="T-001", reason="cota", infra=True)
        s.event("task_failed", task="T-002", reason="x")                  # de outra tarefa
        self.assertEqual(budget.history(s, "T-001")["falhas"], 0)

    def test_escalar_poe_o_motor_forte_na_frente(self):
        self.assertEqual(budget.escalate(["a", "b"], "ok", "claude-x"), ["a", "b"])
        self.assertEqual(budget.escalate(["a", "b"], "escalar", "claude-x"), ["claude-x", "a", "b"])
        self.assertEqual(budget.escalate(["a", "claude-x"], "dividir", "claude-x"), ["claude-x", "a"])
        self.assertEqual(budget.escalate(["a"], "escalar", ""), ["a"])        # sem motor forte liberado, nada muda

    def test_dica_para_a_triagem_diz_quantas_vezes_e_o_que_fazer(self):
        h = {"falhas": 4, "tempo": 2, "bloqueios": 1}
        text = budget.hint(h)
        self.assertIn("4 vezes", text); self.assertIn("2 estouraram o tempo", text); self.assertIn("divida", text.lower())


class DisjuntorNoLacoTest(test_flow.FlowTest):
    def test_setima_falha_encerra_a_tarefa_sem_gastar_triagem(self):
        r = self.runner([])                                       # roteiro vazio: se a triagem for chamada, o teste quebra
        for _ in range(6):
            r.store.event("task_failed", task="T-001", reason="x")
        r.store.update("T-001", status="running")
        r._fail(r.store.get("T-001"), "BLOQUEIO declarado pelo executor: x")
        self.assertEqual(r.store.get("T-001")["status"], "dropped")
        self.assertIn("disjuntor", r.store.get("T-001")["error"])
        self.assertTrue([e for e in r.store.tail_events(10) if e["kind"] == "disjuntor"])

    def test_pre_divisao_roda_a_triagem_antes_de_gastar_tentativas(self):
        slow = "agente falhou: timeout de 900s"
        triage = json.dumps({"analysis": "grande demais", "actions": [
            {"op": "add", "before": True, "task": {"key": "k", "title": "primeira metade", "goal": "primeira metade do trabalho", "spec": ["faz a parte um", "valida a entrada", "devolve o resultado esperado"],
                                                    "test_file": "tests/test_a.py", "files": ["src/a.py"], "contract": "def a(x): devolve x mais um"}}]})
        r = self.runner([("TRIAGISTA", f"```json\n{triage}\n```")])
        for _ in range(2):
            r.store.event("task_failed", task="T-001", reason=slow)
        self.assertTrue(r._presplit(r.store.get("T-001")))
        self.assertTrue(r.store.get("T-001")["dividida"])
        self.assertEqual([c[0] for c in agent.run.calls], ["TRIAGISTA"])
        self.assertFalse(r._presplit(r.store.get("T-001")))        # só uma vez por tarefa

    def test_tarefa_que_ja_falhou_comeca_pelo_motor_forte(self):
        from autodev.engines.claude import claudemotor
        r = self.runner([])
        for _ in range(2):
            r.store.event("task_failed", task="T-001", reason="x")
        with mock.patch.object(claudemotor, "usable", return_value=(True, "")):
            ladder = r._models("build", r.store.get("T-001"))
        self.assertEqual(ladder[0], claudemotor._name("medium"))
        with mock.patch.object(claudemotor, "usable", return_value=(False, "desligado")):
            self.assertNotIn(claudemotor._name("medium"), r._models("build", r.store.get("T-001")))     # desligado = zero Claude

    def test_tarefa_sem_historico_ruim_nao_e_dividida(self):
        r = self.runner([])
        self.assertFalse(r._presplit(r.store.get("T-001")))


class FilaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name), "x")

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, tid, title, origin="feedback", **kw):
        self.s.add({"id": tid, "status": "pending", "title": title, "kind": "build", "depends_on": [], "origin": origin, "files": [], **kw})

    def test_titulos_quase_iguais_viram_uma_tarefa(self):
        self.add("T-001", "Mostrar mensagem clara quando a chave de IA está faltando")
        self.add("T-002", "Mostrar mensagem clara quando a chave de IA estiver faltando")
        self.add("T-003", "Trocar a cor do botão de salvar")
        dropped = hygiene.merge_similar(self.s)
        self.assertEqual(dropped, [("T-002", "T-001")])
        self.assertEqual(self.s.get("T-002")["status"], "dropped")
        self.assertIn("T-001", self.s.get("T-002")["error"])
        self.assertEqual(self.s.get("T-003")["status"], "pending")
        self.assertIn("feedback", self.s.get("T-001")["origin"])

    def test_pedido_do_dono_e_conserto_nunca_somem(self):
        self.add("T-001", "Mostrar mensagem clara quando a chave de IA está faltando", origin="sugestao:S-01")
        self.add("T-002", "Mostrar mensagem clara quando a chave de IA está faltando", origin="sugestao:S-02")
        self.add("T-003", "Mostrar mensagem clara quando a chave de IA está faltando", repair_base=True)
        self.assertEqual(hygiene.merge_similar(self.s), [])
        self.add("T-004", "Mostrar mensagem clara quando a chave de IA está faltando")      # esta sim repete o pedido do dono
        self.assertEqual(hygiene.merge_similar(self.s), [("T-004", "T-001")])

    def test_quem_tem_dependente_fica_e_a_repetida_sai(self):
        self.add("T-001", "Mostrar mensagem clara quando a chave de IA está faltando")
        self.add("T-002", "Mostrar mensagem clara quando a chave de IA está faltando")
        self.add("T-003", "Outra coisa totalmente diferente aqui", depends_on=["T-002"])
        self.assertEqual(hygiene.merge_similar(self.s), [("T-001", "T-002")])      # T-003 espera T-002: ela não pode sair
        self.assertEqual(self.s.get("T-002")["status"], "pending")

    def test_tarefa_em_andamento_ou_pronta_nao_entra(self):
        self.add("T-001", "Mostrar mensagem clara quando a chave de IA está faltando")
        self.add("T-002", "Mostrar mensagem clara quando a chave de IA está faltando")
        self.s.update("T-001", status="done")
        self.assertEqual(hygiene.merge_similar(self.s), [])


class AfetadosTest(unittest.TestCase):
    TESTS = {"tests/boot.test.js": "import { go } from '../src/boot.js';", "tests/own.test.js": "import '../src/boot.js'",
             "tests/outro.test.js": "import '../src/menu.js'", "tests/bootstrap.test.js": "import '../src/bootstrap.js'"}

    def test_escolhe_so_o_teste_que_menciona_o_arquivo_mudado(self):
        got = impacted.select(["src/boot.js"], self.TESTS, own="tests/own.test.js")
        self.assertEqual(got, ["tests/boot.test.js"])                 # `bootstrap` não é `boot`; o teste da própria tarefa já rodou

    def test_arquivo_de_teste_mudado_nao_conta_como_fonte(self):
        self.assertEqual(impacted.select(["tests/boot.test.js"], self.TESTS, own="x"), [])

    def test_limite_de_arquivos(self):
        many = {f"tests/t{i}.test.js": "import '../src/a.js'" for i in range(20)}
        self.assertEqual(len(impacted.select(["src/a.js"], many, own="x")), impacted.MAX_FILES)

    def test_ligado_ao_fluxo(self):
        from autodev.workflow import builder
        src = open(builder.__file__).read()
        self.assertIn("impacted.select", src); self.assertIn("teste_afetado", src)


class LeituraEPrazoTest(Laco):
    def test_ler_de_novo_sem_mudar_nada_nao_repete_o_texto(self):
        (self.d / "a.js").write_text("linha um\nlinha dois\n")
        rs = [reply(calls=call(i, "read_file", {"path": "a.js"})) for i in range(2)] + [reply("fim")]
        r, seen = self.loop(rs, None)
        self.assertTrue(r.ok, r.error)
        outs = [m["content"] for m in seen[-1][0] if m.get("role") == "tool"]
        self.assertIn("linha um", outs[0])
        self.assertIn("sem mudanças", outs[1]); self.assertNotIn("linha um", outs[1])

    def test_depois_de_editar_a_leitura_volta_inteira(self):
        (self.d / "a.js").write_text("linha um\n")
        rs = [reply(calls=call(0, "read_file", {"path": "a.js"})),
              reply(calls=call(1, "write_file", {"path": "a.js", "content": "linha nova\n"})),
              reply(calls=call(2, "read_file", {"path": "a.js"})), reply("fim")]
        r, seen = self.loop(rs, None)
        outs = [m["content"] for m in seen[-1][0] if m.get("role") == "tool"]
        self.assertIn("linha nova", outs[2])

    def test_trecho_diferente_nao_e_repeticao(self):
        (self.d / "a.js").write_text("\n".join(f"l{i}" for i in range(50)))
        rs = [reply(calls=call(0, "read_file", {"path": "a.js", "offset": 0, "limit": 5})),
              reply(calls=call(1, "read_file", {"path": "a.js", "offset": 5, "limit": 5})), reply("fim")]
        r, seen = self.loop(rs, None)
        outs = [m["content"] for m in seen[-1][0] if m.get("role") == "tool"]
        self.assertIn("l7", outs[1])

    def test_construtor_que_nao_edita_nada_e_cortado_cedo(self):
        rs = [reply(calls=call(i, "run_command", {"command": f"echo {i}"})) for i in range(8)] + [reply("fim")]
        with mock.patch.object(groq_agent, "NOEDIT_AT", 0.0):
            r, seen = self.loop(rs, None)
        self.assertFalse(r.ok)
        self.assertTrue(r.error.startswith("sem progresso: nenhuma edição"), r.error)
        self.assertEqual(len(seen), groq_agent.NOEDIT_STEPS)

    def test_quem_ja_editou_nao_e_cortado(self):
        rs = [reply(calls=call(0, "write_file", {"path": "a.js", "content": "x"}))] + [reply(calls=call(i, "run_command", {"command": f"echo {i}"})) for i in range(1, 7)] + [reply("fim")]
        with mock.patch.object(groq_agent, "NOEDIT_AT", 0.0):
            r, _ = self.loop(rs, None)
        self.assertTrue(r.ok, r.error)

    def test_so_o_construtor_e_cortado(self):
        rs = [reply(calls=call(i, "run_command", {"command": f"echo {i}"})) for i in range(8)] + [reply("fim")]
        with mock.patch.object(groq_agent, "NOEDIT_AT", 0.0):
            agent.set_context(phase="researcher", gate=None)
            r = groq_agent.run_loop("faça", self.d, "m", 60, None, prefix="x:", label="x", chat=__import__("test_harness").chat_of(rs, []), pool=["m"])
        self.assertTrue(r.ok, r.error)


class AuditoriaDeTelaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "p"
        self.p = Project.init(self.dir)
        self.git = lambda *a: subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
        (self.dir / "public").mkdir()
        (self.dir / "public" / "app.js").write_text("a")
        self.git("add", "-A"); self.git("commit", "-qm", "web")
        self.p = Project(self.dir)
        self.store = Store(self.p.state_dir, self.p.name)

    def tearDown(self):
        self.tmp.cleanup()

    def due(self, done):
        with mock.patch.object(uxtasks, "_done_count", return_value=done):
            return uxtasks.due(self.p, self.store)

    def test_nunca_auditou_audita(self):
        self.assertTrue(self.due(0))

    def test_tela_igual_nao_audita_de_novo_mesmo_com_muitas_tarefas(self):
        with mock.patch.object(uxtasks, "_done_count", return_value=0):
            uxtasks.mark(self.p, self.store)
        self.assertFalse(self.due(100))                              # 100 tarefas depois, mas nenhum arquivo de tela mudou

    def test_tela_mudou_e_tarefas_suficientes_audita(self):
        with mock.patch.object(uxtasks, "_done_count", return_value=0):
            uxtasks.mark(self.p, self.store)
        (self.dir / "public" / "app.js").write_text("b")
        self.git("add", "-A"); self.git("commit", "-qm", "muda a tela")
        self.assertFalse(self.due(uxtasks.EVERY - 1))
        self.assertTrue(self.due(uxtasks.EVERY))

    def test_mudar_so_teste_nao_conta_como_tela(self):
        with mock.patch.object(uxtasks, "_done_count", return_value=0):
            uxtasks.mark(self.p, self.store)
        (self.dir / "tests").mkdir(exist_ok=True); (self.dir / "tests" / "x.test.js").write_text("t")
        self.git("add", "-A"); self.git("commit", "-qm", "so teste")
        self.assertFalse(self.due(100))


class CargaTest(unittest.TestCase):
    def setUp(self):
        import test_orchestrator as to
        self.t = to.OrchTest("test_padrao_e_limites_do_paralelismo")
        self.t.setUp()
        self.o, self.h = self.t.o, self.t.h
        self.h.gate_load = True

    def tearDown(self):
        self.t.tearDown()

    def tick(self, load, cores=4):
        with mock.patch.object(orchestrator.os, "getloadavg", return_value=(load, load, load)), mock.patch.object(orchestrator.os, "cpu_count", return_value=cores):
            return self.o.tick()

    def test_maquina_sobrecarregada_nao_abre_vaga_nova_com_projeto_rodando(self):
        self.o.set_max(3)
        self.h.start("a")
        self.o.enqueue("b")                                          # entra na fila (o enqueue chama tick com a carga real; limpa abaixo)
        self.h.stop("b")
        d = self.o.load(); d["queue"] = ["b"]; self.o.save(d)
        self.assertEqual(self.tick(load=9.0), [])                      # 9 de carga em 4 núcleos: 2,25 por núcleo, acima de 1,5
        self.assertEqual(self.o.load()["queue"], ["b"])
        self.assertEqual(self.tick(load=3.0), ["b"])                   # 0,75 por núcleo: abre

    def test_sem_nenhum_projeto_rodando_a_carga_nao_segura_ninguem(self):
        d = self.o.load(); d["queue"] = ["a"]; self.o.save(d)
        self.assertEqual(self.tick(load=20.0), ["a"])                  # senão uma máquina ocupada por outra coisa nunca começaria

    def test_sem_o_selo_do_app_a_carga_nao_interfere(self):
        self.h.gate_load = False
        d = self.o.load(); d["queue"] = ["b"]; self.o.save(d); self.h.start("a"); self.o.set_max(3)
        self.assertEqual(self.tick(load=50.0), ["b"])

    def test_o_aviso_explica_a_espera(self):
        self.o.set_max(3); self.h.start("a")
        d = self.o.load(); d["queue"] = ["b"]; self.o.save(d)
        self.tick(load=9.0)
        self.assertIn("carga", self.o.overview()["espera"])


class DegrauSemAcertoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(_os.environ, {"AUTODEV_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def feed(self, model, oks, phase="builder"):
        for ok in oks:
            modelmem.record(model, phase, None, None, ok)

    def test_modelo_que_quase_nunca_acerta_sai_da_escada(self):
        self.feed("ruim", [False] * 22); self.feed("bom", [True] * 10 + [False] * 2)
        ladder, why = modelmem.arrange(["ruim", "bom"], lambda m: m, "builder", "T-1", "builder:.js")
        self.assertEqual(ladder, ["bom"])
        self.assertTrue([w for w in why if "aposentado" in w and "ruim" in w], why)

    def test_amostra_pequena_nao_aposenta(self):
        self.feed("novo", [False] * 12); self.feed("bom", [True] * 10)
        ladder, why = modelmem.arrange(["novo", "bom"], lambda m: m, "builder", "T-1", None)
        self.assertEqual(sorted(ladder), ["bom", "novo"])                          # só reordenado por custo; ninguém sai
        self.assertFalse([w for w in why if "aposentado" in w])

    def test_se_todos_forem_ruins_ninguem_sai(self):
        self.feed("a", [False] * 22); self.feed("b", [False] * 22)
        self.assertEqual(modelmem.arrange(["a", "b"], lambda m: m, "builder", "T-1", None)[0], ["a", "b"])

    def test_fase_diferente_nao_contamina(self):
        self.feed("a", [False] * 22, phase="tester"); self.feed("b", [True] * 10)
        self.assertEqual(modelmem.arrange(["a", "b"], lambda m: m, "builder", "T-1", None)[0], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
