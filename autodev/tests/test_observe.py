"""Por dentro do projeto: o mapa (nós e arestas) e os logs de uma tarefa saem do disco por código; o card do Orquestrador abre o modal.
Junto, os três defeitos reais que os logs mostraram (12/12/2026): modelo com "/" no nome, merge recusado por arquivo local e espera sem recuo."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.app import server as appserver
from autodev.core.project import git, Project
from autodev.core.store import Store
from autodev.engines import agent
from autodev.tests.test_flow import TASK, TEST_OK, Fake, writer
from autodev.tests.test_ui import SKIP
from autodev.workflow import observe
from autodev.workflow.runner import Runner

OR = "or:nvidia/nemotron:free"


def seed(tmp: Path):
    """Um projeto com uma execução real em disco: teste vermelho, 1ª construção reprovada, 2ª esperando motor."""
    root = tmp / "root"; (root / "projetos").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    p = Project.init(root / "projetos" / "obs"); s = Store(p.state_dir, p.name)
    s.add({"id": "T-001", "title": "Somar dois números", "goal": "g", "kind": "build", "req": "R-01", "files": [], "status": "running", "attempts": 2})
    s.add({"id": "T-002", "title": "Outra", "goal": "g", "kind": "build", "files": [], "status": "pending"})
    s.event("task_pick", task="T-001", pontos=10, motivos="R-01 é core")
    s.event("task_start", task="T-001", title="Somar dois números", tipo="build")
    s.event("suite_base", task="T-001", line="OK 3/3")
    s.event("agent_turn", task="T-001", phase="tester", model="gemini-flash", model_real=OR, ok=True, seconds=10.0, tokens=1000, error="")
    s.event("test_red", task="T-001", cases=3, line="FALHOU 0/3")
    s.event("agent_turn", task="T-001", phase="builder", model="gemini-flash", model_real=OR, ok=True, seconds=20.0, tokens=5000, error="")
    s.event("portao", task="T-001", phase="builder", ok=False, motivo="o teste ainda falha")
    s.event("attempt_failed", task="T-001", attempt=1, model=OR, line="FALHOU 1/3")
    s.set_active(task="T-001", title="Somar dois números", phase="implementando", attempt=2, model="gemini-flash")
    s.update_active(model_live="sense:flash")
    s.live({"tipo": "ferramenta", "ferramenta": "read_file", "resumo": "src/calc.py", "estado": "feito", "saida": "vazio"})
    for _ in range(3):
        s.live({"tipo": "erro", "resumo": "sensenova: 503"})
        s.live({"tipo": "cota", "resumo": "todos os modelos indisponíveis (cota/rede), retomo sozinho em 0min35s"})
    return root, p, s


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.root, self.p, self.s = seed(Path(self._t.name))

    def tearDown(self):
        self._t.cleanup()

    def node(self, snap, nid):
        return next(n for n in snap["nos"] if n["id"] == nid)

    def test_mapa_mostra_onde_a_tarefa_esta_e_o_que_ja_passou(self):
        d = observe.snapshot(self.p.state_dir, running=True)
        self.assertEqual((d["tarefa"]["id"], d["tarefa"]["req"], d["tarefa"]["attempts"]), ("T-001", "R-01", 2))
        self.assertEqual([n["id"] for n in d["nos"]], ["fila", "worktree", "base", "teste", "construir", "portao", "verificar", "integrar", "triagem"])
        self.assertEqual({n["id"]: n["estado"] for n in d["nos"]},
                         {"fila": "feito", "worktree": "feito", "base": "feito", "teste": "feito", "construir": "agora", "portao": "falhou",
                          "verificar": "falhou", "integrar": "pendente", "triagem": "pendente"})
        self.assertEqual((self.node(d, "construir")["turnos"], self.node(d, "construir")["tokens"], self.node(d, "teste")["tokens"]), (1, 5000, 1000))
        self.assertEqual(self.node(d, "verificar")["falhas"], 1)
        voltas = {(a["de"], a["para"]): a["vezes"] for a in d["arestas"] if a["tipo"] == "volta"}
        self.assertEqual(voltas[("verificar", "construir")], 1)
        self.assertEqual(voltas[("portao", "construir")], 1)
        self.assertEqual(d["totais"], {"turnos": 2, "tokens": 6000, "segundos": 30, "execucoes": 1})

    def test_motores_mostram_quem_respondeu_de_verdade_e_quem_esta_agora(self):
        d = observe.snapshot(self.p.state_dir, running=True)
        m = {x["modelo"]: x for x in d["motores"]}
        self.assertEqual((m[OR]["turnos"], m[OR]["tokens"], m[OR]["agora"], m[OR]["pedido"]), (2, 6000, False, ["gemini-flash"]))
        self.assertEqual((m["sense:flash"]["turnos"], m["sense:flash"]["agora"]), (0, True))

    def test_espera_por_motor_vira_aviso_e_o_laco_vira_uma_linha_com_contagem(self):
        d = observe.snapshot(self.p.state_dir, running=True)
        self.assertEqual((d["espera"]["voltas"], d["espera"]["motivos"]), (3, ["sensenova: 503"]))
        self.assertTrue(any("3 voltas" in a for a in d["alertas"]))
        erro = [x for x in d["logs"] if x["texto"] == "sensenova: 503"]
        self.assertEqual((len(erro), erro[0]["vezes"], erro[0]["nivel"], erro[0]["no"]), (1, 3, "erro", "construir"))
        self.assertTrue(any(x["origem"] == "ferramenta" and x["texto"] == "read_file src/calc.py" and x["detalhe"] == "vazio" for x in d["logs"]))
        self.assertTrue(any(x["origem"] == "sistema" and "FALHOU 1/3" in x["texto"] for x in d["logs"]))

    def test_a_espera_continua_visivel_enquanto_o_motor_tenta_de_novo(self):
        self.s.live({"tipo": "inicio", "resumo": "agente iniciado (sense:flash)"})             # isto apaga `cota` do status.json
        self.assertNotIn("cota", json.loads(self.s.status_file.read_text())["active"])
        self.assertEqual(observe.snapshot(self.p.state_dir, running=True)["espera"]["voltas"], 3)
        self.s.live({"tipo": "ferramenta", "ferramenta": "read_file", "resumo": "a", "estado": "rodando"})   # voltou a trabalhar
        self.assertIsNone(observe.snapshot(self.p.state_dir, running=True)["espera"])

    def test_teste_que_ja_existia_aparece_como_pulado_e_nao_como_pendente(self):
        self.s.event("task_start", task="T-001", title="Somar dois números", tipo="build")
        self.s.event("suite_base", task="T-001", line="OK 4/4")
        self.s.event("agent_turn", task="T-001", phase="builder", model=OR, model_real=OR, ok=True, seconds=1.0, tokens=1, error="")
        d = observe.snapshot(self.p.state_dir, task="T-001", running=True)
        self.assertEqual((self.node(d, "teste")["estado"], self.node(d, "integrar")["estado"]), ("pulado", "pendente"))

    def test_parado_nao_tem_no_ativo_nem_espera(self):
        d = observe.snapshot(self.p.state_dir, running=False)
        self.assertNotIn("agora", [n["estado"] for n in d["nos"]])
        self.assertIsNone(d["espera"])

    def test_nova_execucao_zera_a_contagem_e_lembra_quantas_houve(self):
        self.s.event("task_start", task="T-001", title="Somar dois números", tipo="build")
        d = observe.snapshot(self.p.state_dir, task="T-001", running=False)
        self.assertEqual((d["totais"]["execucoes"], d["totais"]["tokens"], self.node(d, "verificar")["falhas"]), (2, 0, 0))

    def test_tarefa_concluida_e_projeto_sem_historico(self):
        self.s.event("verificacao", task="T-001", attempt=2, ok=True, linha="OK 6/6", seconds=4.0)
        self.s.event("task_done", task="T-001", commit="abc1234", tests="OK 6/6")
        self.s.update("T-001", status="done"); self.s.set_active()
        d = observe.snapshot(self.p.state_dir, task="T-001", running=True)
        self.assertEqual((self.node(d, "verificar")["estado"], self.node(d, "integrar")["estado"]), ("feito", "feito"))
        with tempfile.TemporaryDirectory() as t:
            vazio = observe.snapshot(Path(t), running=False)
        self.assertEqual((vazio["tarefa"], vazio["logs"], vazio["tarefas"]), (None, [], []))


class EndpointTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.root, self.p, self.s = seed(Path(self._t.name))
        self.h = appserver.Harness(self.root)
        self.h.runner = lambda p: {"running": True, "pid": 1, "since": 0, "cmd": "", "lastExit": None}
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(self.h)); self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self._t.cleanup()

    def test_rota_devolve_o_mapa_da_tarefa_pedida(self):
        with urllib.request.urlopen(self.url + "/api/observe?p=obs&task=T-001", timeout=10) as r:
            d = json.loads(r.read())
        self.assertEqual((d["projeto"], d["tarefa"]["id"], d["rodando"]), ("obs", "T-001", True))

    @unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
    def test_clicar_no_card_abre_o_modal_com_grafo_e_logs(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.firefox.launch(); pg = b.new_page(viewport={"width": 1300, "height": 800}); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(self.url); pg.wait_for_selector("#navOrch", timeout=8000)
            pg.click("#navOrch"); pg.wait_for_selector(".pcard", timeout=8000)
            pg.click(".pcard .act"); pg.wait_for_selector("#obs[open] .onode", timeout=8000)
            self.assertEqual(pg.locator("#obs .onode").count(), 9)
            self.assertIn("Construir", pg.locator('#obs .onode[data-no="construir"]').text_content())
            self.assertIn("agora", pg.locator('#obs .onode[data-no="construir"]').text_content())
            self.assertIn("3 voltas", pg.inner_text("#obsalerts"))
            self.assertIn("read_file src/calc.py", pg.inner_text("#obslog"))
            pg.click('#obsseg button[data-f="problema"]')
            self.assertNotIn("read_file src/calc.py", pg.inner_text("#obslog"))
            self.assertIn("sensenova: 503", pg.inner_text("#obslog"))
            pg.click('#obsseg button[data-f="tudo"]'); pg.click('#obs .onode[data-no="teste"]')
            self.assertNotIn("sensenova: 503", pg.inner_text("#obslog"))
            pg.click("#obsnode"); self.assertIn("sensenova: 503", pg.inner_text("#obslog"))
            pg.click("#obsclose"); self.assertTrue(pg.is_hidden("#obs"))
            self.assertEqual(errs, []); b.close()


class TranscriptNameTest(unittest.TestCase):
    def test_modelo_com_barra_no_nome_nao_derruba_a_tarefa(self):
        with tempfile.TemporaryDirectory() as t:
            f = Store(Path(t), "x").transcript("T-001", "builder", OR, "p", agent.AgentResult(True, "r", 0.1))
            self.assertEqual(f.name, "01-builder-or:nvidia_nemotron:free.md")
            self.assertTrue(f.is_file())


class MergeComArquivoLocalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = Path(self.tmp.name) / "proj"
        Project.init(self.dir)
        (self.dir / "src").mkdir(exist_ok=True); (self.dir / "src" / "__init__.py").write_text("")
        self.base = "# topo\n\n\n\n\n\n\ndef add(a, b):\n    pass\n"
        (self.dir / "src" / "calc.py").write_text(self.base)
        git(self.dir, "add", "-A"); git(self.dir, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
        self.p = Project(self.dir); self.orig = agent.run

    def tearDown(self):
        agent.run = self.orig; self.tmp.cleanup()

    def test_mudanca_local_durante_a_tarefa_nao_joga_fora_a_entrega(self):
        def builder(cwd):
            (cwd / "src" / "calc.py").write_text(self.base.replace("    pass", "    return a + b"))
            (self.dir / "src" / "calc.py").write_text(self.base.replace("# topo", "# mexido na pasta do dono"))
            return agent.AgentResult(True, "feito", 0.1, 10)
        agent.run = Fake([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", builder)])
        r = Runner(self.p, log=lambda *_: None, max_turns=30); r.store.add(dict(TASK))
        self.assertEqual(r.run()["done"], ["T-001"])
        final = (self.dir / "src" / "calc.py").read_text()
        self.assertIn("return a + b", final); self.assertIn("# mexido na pasta do dono", final)
        events = [json.loads(l) for l in r.store.events_file.read_text().splitlines()]
        self.assertEqual([e["ok"] for e in events if e["kind"] == "verificacao"], [True])


class EsperaComRecuoTest(unittest.TestCase):
    def test_voltas_sem_nenhum_motor_esperam_cada_vez_mais_ate_10_min(self):
        self.assertEqual([agent.quota_wait([30, 1800], n) for n in (1, 3, 4, 5, 6, 8, 20)], [35, 35, 70, 140, 280, 600, 600])

    def test_reset_informado_maior_que_o_teto_vale_o_informado(self):
        self.assertEqual(agent.quota_wait([3600], 9), 3605)


if __name__ == "__main__":
    unittest.main()
