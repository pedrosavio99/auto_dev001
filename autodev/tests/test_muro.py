"""Muro: teste de teto que várias tarefas diferentes quebram (play.js a 18 bytes do limite custou 37 M de tokens em 2 dias) e teste afetado que prioriza o que já quebrou. Valores escritos à mão."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import unittest
from pathlib import Path

from autodev.quality import impacted
from autodev.workflow import wall

import test_flow

TESTS = {"tests/size.test.js": 'test("GET /public/play.js com gzip devolve corpo < 40000 bytes", () => { read("public/play.js"); });',
         "tests/menu.test.js": 'test("menu abre", () => {})'}
NAME = "GET /public/play.js com gzip devolve corpo < 40000 bytes"


class LivroDoMuroTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_uma_tarefa_so_nao_e_muro(self):
        wall.record(self.d, [NAME], "T-1", TESTS)
        wall.record(self.d, [NAME], "T-1", TESTS)                 # a mesma tarefa batendo duas vezes continua sendo UMA tarefa
        self.assertEqual(wall.active(self.d), [])

    def test_duas_tarefas_diferentes_no_mesmo_teste_formam_o_muro(self):
        wall.record(self.d, [NAME], "T-1", TESTS)
        wall.record(self.d, [NAME], "T-2", TESTS)
        got = wall.active(self.d)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["file"], "tests/size.test.js")
        self.assertEqual(got[0]["tasks"], ["T-1", "T-2"])
        self.assertEqual(got[0]["name"], NAME)

    def test_numero_na_frente_do_nome_nao_atrapalha_achar_o_arquivo(self):
        wall.record(self.d, ["1: " + NAME], "T-1", TESTS)
        self.assertEqual(wall.hot(self.d), ["tests/size.test.js"])

    def test_muitas_falhas_de_uma_vez_e_quebra_de_verdade_nao_muro(self):
        wall.record(self.d, [f"caso {i}" for i in range(4)], "T-1", TESTS)
        self.assertEqual(wall.hot(self.d), [])

    def test_teste_sem_arquivo_conhecido_nao_vira_muro(self):
        for t in ("T-1", "T-2"):
            wall.record(self.d, ["um teste que nenhum arquivo cita"], t, TESTS)
        self.assertEqual(wall.active(self.d), [])

    def test_hot_ordena_pelo_numero_de_batidas(self):
        wall.record(self.d, ["menu abre"], "T-1", TESTS)
        wall.record(self.d, [NAME], "T-1", TESTS)
        wall.record(self.d, [NAME], "T-2", TESTS)
        self.assertEqual(wall.hot(self.d), ["tests/size.test.js", "tests/menu.test.js"])

    def test_fechado_some_e_nao_reabre_por_24h(self):
        for t in ("T-1", "T-2"):
            wall.record(self.d, [NAME], t, TESTS)
        wall.close(self.d, NAME, "falhou")
        self.assertEqual(wall.active(self.d), [])
        for t in ("T-3", "T-4", "T-5"):
            wall.record(self.d, [NAME], t, TESTS)
        self.assertEqual(wall.active(self.d), [])

    def test_toca_quando_a_tarefa_mexe_num_arquivo_que_o_teste_cita(self):
        entry = {"file": "tests/size.test.js", "name": NAME}
        self.assertTrue(wall.touching(entry, ["src/ui/history_view.js", "public/play.js"], TESTS))
        self.assertFalse(wall.touching(entry, ["src/ui/history_view.js"], TESTS))
        self.assertFalse(wall.touching(entry, ["public/play.json"], TESTS))      # `play.json` não é `play.js`


class AfetadosPriorizadosTest(unittest.TestCase):
    def test_o_que_ja_quebrou_roda_primeiro(self):
        tests = {"tests/a.test.js": "import '../src/x.js'", "tests/z.test.js": "import '../src/x.js'"}
        self.assertEqual(impacted.select(["src/x.js"], tests, hot=["tests/z.test.js"]), ["tests/z.test.js", "tests/a.test.js"])

    def test_sem_historico_quem_cita_mais_vezes_vem_antes_da_ordem_alfabetica(self):
        tests = {"tests/a.test.js": "x.js", "tests/b.test.js": "x.js x.js x.js", "tests/c.test.js": "x.js x.js"}
        self.assertEqual(impacted.select(["src/x.js"], tests), ["tests/b.test.js", "tests/c.test.js", "tests/a.test.js"])

    def test_teste_quente_que_nao_cita_o_arquivo_tambem_entra(self):
        tests = {"tests/a.test.js": "import '../src/x.js'", "tests/size.test.js": "mede o tamanho do bundle"}
        self.assertEqual(impacted.select(["src/x.js"], tests, hot=["tests/size.test.js"]), ["tests/size.test.js", "tests/a.test.js"])

    def test_limite_continua_valendo_com_quentes(self):
        many = {f"tests/t{i}.test.js": "x.js" for i in range(20)}
        got = impacted.select(["src/x.js"], many, hot=[f"tests/t{i}.test.js" for i in range(10, 20)])
        self.assertEqual(len(got), impacted.MAX_FILES)
        self.assertEqual(got[0], "tests/t10.test.js")


class MuroNoLacoTest(test_flow.FlowTest):
    def _wall(self, r):
        (self.dir / "tests").mkdir(exist_ok=True)
        (self.dir / "tests" / "size.test.js").write_text(TESTS["tests/size.test.js"])
        for t in ("T-8", "T-9"):
            wall.record(r.p.state_dir, [NAME], t, TESTS)

    def _task(self, r, tid, files):
        r.store.add({"id": tid, "status": "pending", "title": f"tarefa {tid}", "kind": "build", "goal": "g", "files": files, "depends_on": [],
                     "spec": ["a", "b", "c"], "test_file": f"tests/{tid}.test.js", "contract": "c" * 40, "origin": "plan:x"})
        return r.store.get(tid)

    def test_tarefa_que_toca_o_arquivo_do_muro_espera_o_conserto_de_folga(self):
        r = self.runner([])
        self._wall(r)
        t = self._task(r, "T-5", ["public/play.js"])
        self.assertTrue(r._wall_guard(t))
        fix = [x for x in r.store.tasks() if str(x.get("origin", "")).startswith("auto:muro")]
        self.assertEqual(len(fix), 1)
        self.assertEqual(fix[0]["files"], ["public/play.js"])
        self.assertTrue(fix[0]["test_file"].startswith("tests/") and fix[0]["test_file"].endswith(".test.js"))
        self.assertGreaterEqual(len(fix[0]["spec"]), 3)
        self.assertEqual(r.store.get("T-5")["depends_on"], [fix[0]["id"]])
        self.assertEqual([c for c in r.store.tail_events(10) if c["kind"] == "muro_adiou"][0]["task"], "T-5")

    def test_segunda_tarefa_reaproveita_o_mesmo_conserto(self):
        r = self.runner([])
        self._wall(r)
        self._task(r, "T-5", ["public/play.js"]); self._task(r, "T-6", ["public/play.js", "src/a.js"])
        r._wall_guard(r.store.get("T-5")); r._wall_guard(r.store.get("T-6"))
        fix = [x for x in r.store.tasks() if str(x.get("origin", "")).startswith("auto:muro")]
        self.assertEqual(len(fix), 1)
        self.assertEqual(r.store.get("T-6")["depends_on"], [fix[0]["id"]])

    def test_tarefa_de_outro_arquivo_segue_livre(self):
        r = self.runner([])
        self._wall(r)
        t = self._task(r, "T-5", ["src/menu.js"])
        self.assertFalse(r._wall_guard(t))
        self.assertEqual(r.store.get("T-5")["depends_on"], [])

    def test_tarefa_que_so_cita_o_arquivo_no_texto_tambem_espera(self):
        r = self.runner([])                                    # T-254 real: declarava só o módulo novo, mas lia e ligava o play.js
        self._wall(r)
        r.store.add({"id": "T-7", "status": "pending", "title": "módulo novo", "kind": "build", "goal": "g", "files": ["public/ai3d_provider_select.js"],
                     "reads": ["public/play.js (função montarSeletor, ~linha 120)"], "depends_on": [], "spec": ["a", "b", "c"],
                     "test_file": "tests/T-7.test.js", "contract": "c" * 40, "origin": "plan:x"})
        self.assertTrue(r._wall_guard(r.store.get("T-7")))
        fix = [x for x in r.store.tasks() if str(x.get("origin", "")).startswith("auto:muro")][0]
        self.assertEqual(fix["files"], ["public/play.js"])
        self.assertEqual(r.store.get("T-7")["depends_on"], [fix["id"]])

    def test_texto_que_cita_so_um_teste_ou_outro_arquivo_nao_segura(self):
        r = self.runner([])
        self._wall(r)
        r.store.add({"id": "T-8", "status": "pending", "title": "menu", "kind": "build", "goal": "ajustar o menu como em tests/size.test.js", "files": ["src/menu.js"],
                     "reads": ["src/menu.css"], "depends_on": [], "spec": ["a", "b", "c"], "test_file": "tests/T-8.test.js", "contract": "c" * 40, "origin": "plan:x"})
        self.assertFalse(r._wall_guard(r.store.get("T-8")))

    def test_so_o_arquivo_do_nome_do_teste_conta_nao_o_que_ele_usa_de_preparo(self):
        r = self.runner([])
        (self.dir / "tests").mkdir(exist_ok=True)
        body = 'import { start } from "../src/server.js";\n' + TESTS["tests/size.test.js"]       # o teste sobe o servidor, mas MEDE o play.js
        (self.dir / "tests" / "size.test.js").write_text(body)
        for t in ("T-8", "T-9"):
            wall.record(r.p.state_dir, [NAME], t, {"tests/size.test.js": body})
        r.store.add({"id": "T-7", "status": "pending", "title": "servidor", "kind": "build", "goal": "ajustar src/server.js", "files": ["src/server.js"], "reads": [],
                     "depends_on": [], "spec": ["a", "b", "c"], "test_file": "tests/T-7.test.js", "contract": "c" * 40, "origin": "plan:x"})
        self.assertFalse(r._wall_guard(r.store.get("T-7")))

    def test_o_proprio_conserto_nunca_espera_por_si(self):
        r = self.runner([])
        self._wall(r)
        self._task(r, "T-5", ["public/play.js"])
        r._wall_guard(r.store.get("T-5"))
        fix = [x for x in r.store.tasks() if str(x.get("origin", "")).startswith("auto:muro")][0]
        self.assertFalse(r._wall_guard(fix))

    def test_conserto_que_falhou_solta_as_tarefas_e_fecha_o_muro(self):
        r = self.runner([])
        self._wall(r)
        self._task(r, "T-5", ["public/play.js"])
        r._wall_guard(r.store.get("T-5"))
        fix = [x for x in r.store.tasks() if str(x.get("origin", "")).startswith("auto:muro")][0]
        r.store.update(fix["id"], status="failed")
        r._wall_release()
        self.assertEqual(r.store.get("T-5")["depends_on"], [])
        self.assertEqual(wall.active(r.p.state_dir), [])
        self.assertFalse(r._wall_guard(r.store.get("T-5")))        # sem criar outro conserto em laço
        self.assertEqual(len([x for x in r.store.tasks() if str(x.get("origin", "")).startswith("auto:muro")]), 1)

    def test_conserto_entregue_fecha_o_muro(self):
        r = self.runner([])
        self._wall(r)
        self._task(r, "T-5", ["public/play.js"])
        r._wall_guard(r.store.get("T-5"))
        fix = [x for x in r.store.tasks() if str(x.get("origin", "")).startswith("auto:muro")][0]
        r.store.update(fix["id"], status="done")
        r._wall_release()
        self.assertEqual(wall.active(r.p.state_dir), [])

    def test_ligado_ao_fluxo(self):
        from autodev.workflow import builder, runner
        b, r = Path(builder.__file__).read_text(), Path(runner.__file__).read_text()
        self.assertIn("wall.record", b); self.assertIn("wall.hot", b)
        self.assertIn("_wall_guard", r); self.assertIn("_wall_release", r)


if __name__ == "__main__":
    unittest.main()
