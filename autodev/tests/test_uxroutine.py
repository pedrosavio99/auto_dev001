"""A ROTINA de UX: achado medido vira tarefa (com teste escrito por código, vermelho antes e verde depois), toda tarefa de tela nasce com
estados/transição/feedback no spec, o avaliador julga com régua de designer e o laço audita sozinho de tempos em tempos."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import contextlib
import io
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from autodev import cli
from autodev.core import verify
from autodev.core.project import file_cmd, Project
from autodev.core.store import Store
from autodev.quality import invariants, probe, uiquality, uxaudit, uxtasks
from autodev.workflow import planner, priority

RUIM = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Loja</title></head>
<body><h1>Loja</h1><button>Comprar agora</button><input type="text" id="q"><label for="q">Busca</label></body></html>"""


def mkproject(tmp: Path, html=RUIM, kind="python", name="loja") -> Project:
    d = tmp / name; (d / "public").mkdir(parents=True); (d / "public/index.html").write_text(html)
    (d / "public/estilo.css").write_text("h1{margin:0}")
    cfg = {"name": name, "test_cmd": 'PYTHONPATH=. python3 -m unittest discover -s tests -p "test_*.py"',
           "test_file_cmd": 'PYTHONPATH=. python3 -m unittest discover -s tests -p "{name}"', "test_timeout": 240}
    if kind == "node":
        cfg.update(test_cmd="node --test tests/*.test.js", test_file_cmd="node --test {file}")
    (d / "autodev.json").write_text(json.dumps(cfg)); (d / "tests").mkdir()
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(d), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], check=True)
    return Project(d)


def F(kind, page="/", sev="aviso", msg="problema concreto medido"):
    return {"severity": sev, "kind": kind, "page": page, "msg": msg}


class Geracao(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.p = mkproject(Path(self.tmp.name)); self.store = Store(self.p.state_dir, self.p.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cada_tipo_de_achado_vira_uma_tarefa_valida_com_teste_por_codigo(self):
        fs = [F("sem_indicador_de_espera", sev="grave"), F("troca_abrupta"), F("controle_cru", sev="grave"), F("sem_hover")]
        specs = uxtasks.plan(self.p, fs, self.store)
        self.assertEqual({s["origin"] for s in specs}, {"ux:sem_indicador_de_espera", "ux:troca_abrupta", "ux:controle_cru"})   # teto de 3 por rodada
        for s in specs:
            t = dict(s, key="k")
            self.assertEqual(planner.validate_task(t, ["tests"]), [], s["title"])
            self.assertTrue(s["test_file"].startswith("tests/")); self.assertIn(s["test_file"], s["fixtures"]); self.assertIn(s["test_file"], s["protect"])
            self.assertIn("autodev", s["goal"]); self.assertGreaterEqual(len(s["spec"]), 3)
            self.assertTrue(any(f.endswith("index.html") for f in s["files"])); self.assertLessEqual(len(s["files"]), 4)
        graves = [s for s in specs if s["origin"] in ("ux:sem_indicador_de_espera", "ux:controle_cru")]
        self.assertTrue(all(g["priority"] < next(s for s in specs if s["origin"] == "ux:troca_abrupta")["priority"] for g in graves))   # grave passa na frente

    def test_nao_repete_o_que_ja_esta_na_fila_nem_insiste_alem_de_duas_vezes(self):
        a = uxtasks.plan(self.p, [F("sem_hover")], self.store)[0]; a["id"] = self.store.next_id(); self.store.add(a)
        self.assertEqual(uxtasks.plan(self.p, [F("sem_hover")], self.store), [])                    # já pendente
        for _ in range(2):
            self.store.update(a["id"], status="done")
            b = dict(a, id=self.store.next_id()); self.store.add(b); a = b
        self.store.update(a["id"], status="done")
        self.assertEqual(uxtasks.plan(self.p, [F("sem_hover")], self.store), [])                    # 3 tentativas e o achado ficou: para (vai para triagem/dono)
        self.assertIn("ux_persistente", self.store.events_file.read_text())

    def test_ignora_achado_que_nao_e_de_ux_e_pagina_sem_arquivo(self):
        self.assertEqual(uxtasks.plan(self.p, [F("erro_js"), F("botoes_mortos")], self.store), [])
        s = uxtasks.plan(self.p, [F("sem_hover", page="/nao-existe.html")], self.store)
        self.assertTrue(s and any(f.endswith("index.html") for f in s[0]["files"]))                 # cai na página principal

    def test_tarefa_cita_o_requisito_mais_proximo_da_tela(self):
        from autodev.workflow import requirements
        reqs = {"items": [{"id": "R-01", "titulo": "Cadastro de clientes", "cenario": "abrir /clientes.html e cadastrar", "prioridade": "core", "status": "falhou"},
                          {"id": "R-02", "titulo": "Loja: comprar produto", "cenario": "na home, clicar em Comprar", "prioridade": "core", "status": "parcial"}]}
        s = uxtasks.plan(self.p, [F("sem_hover", page="/")], self.store, reqs=reqs)[0]
        self.assertEqual(s["req"], "R-02")

    def test_contrato_python_e_node_tem_sintaxe_valida(self):
        s = uxtasks.plan(self.p, [F("sem_hover")], self.store)[0]
        src = s["fixtures"][s["test_file"]]
        compile(src, "c.py", "exec"); self.assertIn("AUTODEV_ENGINE", src); self.assertIn("sem_hover", src)
        pn = mkproject(Path(self.tmp.name), kind="node", name="lojanode")
        sn = uxtasks.plan(pn, [F("sem_hover")], Store(pn.state_dir, pn.name))[0]
        self.assertTrue(sn["test_file"].endswith(".test.js"))
        f = Path(self.tmp.name) / "c.test.js"; f.write_text(sn["fixtures"][sn["test_file"]])
        self.assertEqual(subprocess.run(["node", "--check", str(f)], capture_output=True).returncode, 0)


@unittest.skipIf(probe.available(), "precisa de Playwright")
class ContratoDeVerdade(unittest.TestCase):
    def test_contrato_nasce_vermelho_e_fica_verde_quando_o_defeito_e_consertado(self):
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t))
            store = Store(p.state_dir, p.name)
            s = uxtasks.plan(p, [F("controle_cru", sev="grave")], store)[0]
            for rel, c in s["fixtures"].items():
                (p.dir / rel).parent.mkdir(parents=True, exist_ok=True); (p.dir / rel).write_text(c)
            cmd = file_cmd(p.cfg, s["test_file"])
            r1 = verify.run_cmd(cmd, p.dir, 200)
            self.assertFalse(r1.ok, r1.output[-600:]); self.assertIn("controle_cru", r1.output)          # vermelho, e diz qual controle
            invariants.install_ui(p)                                                                       # o conserto (aqui, a base de interface por código)
            r2 = verify.run_cmd(cmd, p.dir, 200)
            self.assertTrue(r2.ok, r2.output[-800:])                                                       # verde


class Comando(unittest.TestCase):
    @unittest.skipIf(probe.available(), "precisa de Playwright")
    def test_ui_json_filtra_por_tipo_e_pagina(self):
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.cmd_ui(p, type("A", (), {"apply": False, "only": "controle_cru", "page": "/", "json": True, "tasks": False})())
            data = json.loads(out.getvalue().strip().splitlines()[-1])
            self.assertEqual({a["kind"] for a in data["achados"]}, {"controle_cru"}); self.assertEqual(rc, 1)

    def test_cada_modulo_declara_os_tipos_que_mede(self):
        self.assertIn("controle_cru", uiquality.KINDS); self.assertIn("sem_indicador_de_espera", uxaudit.KINDS)
        self.assertEqual(uiquality.KINDS & uxaudit.KINDS, set())
        self.assertEqual(set(uxtasks.REMEDY), uiquality.KINDS | uxaudit.KINDS)                           # todo tipo medido tem conserto escrito


class Autoria(unittest.TestCase):
    """Toda tarefa de tela nasce com estados, transição e feedback no spec — para atuais e futuros."""
    def test_tarefa_de_tela_recebe_o_bloco_de_ux_uma_unica_vez(self):
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t)); st = Store(p.state_dir, p.name)
            task = {"key": "a", "title": "Tela de clientes", "goal": "Listar clientes", "files": ["public/clientes.html"], "test_file": "tests/test_c.py",
                    "contract": "GET /clientes.html lista", "spec": ["lista os clientes", "botão novo cliente", "busca por nome"], "kind": "build"}
            uxtasks.enrich(task); uxtasks.enrich(task)
            self.assertEqual(task["goal"].count("[UX]"), 1)
            txt = " ".join(task["spec"]).lower()
            for w in ("vazio", "espera", "erro", "transição"):
                self.assertIn(w, txt, w)
            self.assertEqual(planner.validate_task(dict(task), ["tests"]), [])
            back = {"key": "b", "title": "Cálculo", "goal": "Somar", "files": ["src/calc.py"], "test_file": "tests/test_calc.py", "contract": "soma(a,b) devolve a+b", "spec": ["a", "b", "c"], "kind": "build"}
            before = json.dumps(back); uxtasks.enrich(back); self.assertEqual(json.dumps(back), before)   # lógica de negócio não é tocada

    def test_enqueue_enriquece_tarefa_de_tela(self):
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t)); st = Store(p.state_dir, p.name)
            planner.enqueue(st, [{"key": "a", "title": "Tela de clientes", "goal": "Listar", "files": ["public/clientes.html"], "test_file": "tests/test_c.py",
                                   "contract": "GET /clientes.html lista os clientes", "spec": ["x1", "x2", "x3"]}], "plan")
            self.assertIn("[UX]", st.tasks()[0]["goal"])

    def test_tester_e_construtor_recebem_orientacao_de_tela(self):
        from autodev.workflow.runner import Runner
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t))
            cfg = json.loads((p.dir / "autodev.json").read_text()); cfg["product"] = {"type": "web-lite", "serve_cmd": "x", "web_dir": "public"}
            (p.dir / "autodev.json").write_text(json.dumps(cfg)); p = Project(p.dir); r = Runner(p)
            tela = {"id": "T-1", "title": "t", "goal": "g", "contract": "c" * 30, "spec": ["s"], "test_file": "tests/test_a.py", "files": ["public/index.html"], "reads": []}
            tester, builder = r._prompts(tela, p.dir, p.dir)
            self.assertIn(uiquality.TEST_HINT[:50], tester); self.assertIn(uiquality.GUIDE[:50], builder)
            logica = dict(tela, files=["src/calc.py"])
            tester2, builder2 = r._prompts(logica, p.dir, p.dir)
            self.assertNotIn(uiquality.TEST_HINT[:50], tester2); self.assertNotIn(uiquality.GUIDE[:50], builder2)

    def test_guia_cobre_fluxo_movimento_e_estados(self):
        g = uiquality.GUIDE
        for w in ("transição", "feedback", "estado vazio", "ação principal", "150", "reduced-motion", "autodev-ui.js", "AutodevUI"):
            self.assertIn(w.lower(), g.lower(), w)

    def test_planejador_exige_tela_completa(self):
        pol = planner.POLICY.lower(); self.assertIn("tela", pol); self.assertIn("transição", pol); self.assertIn("identidade", pol)

    def test_avaliador_recebe_a_regua_de_designer(self):
        captured = {}
        orig = planner._ask
        def fake(project, store, agent, prompt, label, validator, tries=3):
            captured["p"] = prompt; return {"summary": "x", "gaps": []}, ["parar"]
        planner._ask = fake
        try:
            with tempfile.TemporaryDirectory() as t:
                p = mkproject(Path(t)); st = Store(p.state_dir, p.name)
                with contextlib.suppress(Exception):
                    planner.assess(p, st, None, "uma loja", "evidência")
        finally:
            planner._ask = orig
        for w in ("fluxo", "hierarquia", "feedback", "movimento", "estado", "quadros"):
            self.assertIn(w, captured.get("p", "").lower(), w)


class Commit(unittest.TestCase):
    def test_bytecode_do_python_nunca_entra_no_commit_da_tarefa(self):
        from autodev.workflow.runner import Runner
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t)); r = Runner(p)
            (p.dir / "tests/__pycache__").mkdir(); (p.dir / "tests/__pycache__/x.cpython-310.pyc").write_bytes(b"\0\1")
            (p.dir / "novo.pyc").write_bytes(b"\0"); (p.dir / "ok.txt").write_text("a")
            r._commit(p.dir, "teste")
            tracked = subprocess.run(["git", "-C", str(p.dir), "ls-files"], capture_output=True, text=True).stdout
            self.assertIn("ok.txt", tracked); self.assertNotIn(".pyc", tracked); self.assertNotIn("__pycache__", tracked)
            (p.dir / "so_bytecode.pyc").write_bytes(b"\0")
            head = r._commit(p.dir, "so sobra")                                  # só bytecode novo: não pode estourar "nada a commitar"
            self.assertTrue(head)


class Rotina(unittest.TestCase):
    def test_prioridade_conhece_a_origem_ux(self):
        t = {"id": "T-1", "status": "pending", "origin": "ux:sem_hover", "files": ["a"], "depends_on": []}
        pts, why = priority.score(t, [t], None)
        self.assertTrue(any("experiência" in w for w in why))

    def test_graves_de_ux_rebaixam_o_requisito(self):
        from autodev.workflow import requirements
        for k in ("sem_indicador_de_espera", "sem_foco_visivel"):
            self.assertIn(k, requirements.GRAVE)

    def test_auditoria_periodica_vence_quando_nunca_rodou_e_depois_de_n_tarefas(self):
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t)); st = Store(p.state_dir, p.name)
            self.assertTrue(uxtasks.due(p, st))                                   # nunca auditou
            uxtasks.mark(p, st)
            self.assertFalse(uxtasks.due(p, st))
            for i in range(uxtasks.EVERY):
                st.add({"id": f"T-{i + 1:03d}", "status": "done", "title": "x", "goal": "g"})
            self.assertFalse(uxtasks.due(p, st))                                  # N tarefas, mas nenhuma tela mudou: auditar só gastaria navegador (20/12/2026)
            (p.dir / "public/estilo.css").write_text("h1{margin:8px}")
            subprocess.run(["git", "-C", str(p.dir), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(p.dir), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "muda a tela"], check=True)
            self.assertTrue(uxtasks.due(p, st))                                   # N tarefas feitas desde a última E a tela mudou

    def test_passada_cria_tarefas_registra_evento_e_marca(self):
        from autodev.workflow.runner import Runner
        with tempfile.TemporaryDirectory() as t:
            p = mkproject(Path(t)); r = Runner(p)
            ids = r._ux_pass([F("sem_hover"), F("erro_js")], "teste")
            self.assertEqual(len(ids), 1)
            self.assertEqual(r.store.get(ids[0])["origin"], "ux:sem_hover")
            self.assertFalse(uxtasks.due(p, r.store))
            self.assertEqual(r._ux_pass([F("sem_hover")], "teste"), [])           # sem duplicar


if __name__ == "__main__":
    unittest.main()
