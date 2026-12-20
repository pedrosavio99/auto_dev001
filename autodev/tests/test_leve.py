"""Painel leve: o app NÃO pode comer a CPU só para redesenhar a tela. Medido em 15/12/2026: /api/state do gamecraft levava 1,7 s (413 KB) e a
tela perguntava a cada 1,5 s; com o painel aberto o processo do app ficava em 100% de um núcleo mesmo sem nenhum projeto rodando."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from autodev.app import terminal, throttle
from autodev.knowledge import memory


class Relogio:
    def __init__(self): self.t = 100.0
    def __call__(self): return self.t


class MemoDeRespostaTest(unittest.TestCase):
    def setUp(self):
        self.clock = Relogio()
        self.m = throttle.Memo(duty=0.1, lo=1.0, hi=6.0, clock=self.clock)
        self.calls = 0

    def fn(self, custo=0.0, valor="v"):
        def f():
            self.calls += 1
            self.clock.t += custo
            return valor
        return f

    def test_repetir_dentro_do_prazo_nao_recalcula(self):
        self.assertEqual(self.m.get("k", self.fn()), "v")
        self.clock.t += 0.5
        self.assertEqual(self.m.get("k", self.fn(valor="outro")), "v")        # ainda vale a resposta de antes
        self.assertEqual(self.calls, 1)
        self.clock.t += 0.6                                                   # passou 1,1 s (prazo mínimo 1 s)
        self.assertEqual(self.m.get("k", self.fn(valor="novo")), "novo")
        self.assertEqual(self.calls, 2)

    def test_prazo_cresce_com_o_custo_para_gastar_no_maximo_10_por_cento(self):
        self.m.get("k", self.fn(custo=0.5))                                   # 0,5 s de conta / 0,10 = 5 s de prazo
        self.clock.t += 4.9
        self.m.get("k", self.fn())
        self.assertEqual(self.calls, 1)
        self.clock.t += 0.2                                                   # 5,1 s depois
        self.m.get("k", self.fn())
        self.assertEqual(self.calls, 2)

    def test_prazo_tem_teto(self):
        self.m.get("k", self.fn(custo=3.0))                                   # 3,0 / 0,10 = 30 s, mas o teto é 6 s
        self.clock.t += 6.1
        self.m.get("k", self.fn())
        self.assertEqual(self.calls, 2)

    def test_chaves_diferentes_nao_se_misturam(self):
        self.assertEqual(self.m.get("a", self.fn(valor=1)), 1)
        self.assertEqual(self.m.get("b", self.fn(valor=2)), 2)
        self.assertEqual(self.calls, 2)

    def test_mudou_o_arquivo_recalcula_mesmo_dentro_do_prazo(self):
        marca = ["a"]
        self.m.get("k", self.fn(), stamp=lambda: marca[0])
        self.m.get("k", self.fn(), stamp=lambda: marca[0])
        self.assertEqual(self.calls, 1)                                       # mesma marca: vale a resposta guardada
        marca[0] = "b"
        self.m.get("k", self.fn(), stamp=lambda: marca[0])
        self.assertEqual(self.calls, 2)                                       # marca nova: não espera o prazo

    def test_limpar_obriga_a_recalcular(self):
        self.m.get("k", self.fn())
        self.m.clear()
        self.m.get("k", self.fn())
        self.assertEqual(self.calls, 2)

    def test_erro_nao_fica_guardado(self):
        def ruim():
            raise ValueError("falhou")
        with self.assertRaises(ValueError):
            self.m.get("k", ruim)
        self.assertEqual(self.m.get("k", self.fn(valor="ok")), "ok")

    def test_varias_abas_ao_mesmo_tempo_calculam_uma_vez(self):
        m = throttle.Memo(duty=0.1, lo=5.0, hi=6.0)                           # relógio de verdade
        calls, out = [], []

        def lento():
            calls.append(1); time.sleep(0.3); return "x"
        ts = [threading.Thread(target=lambda: out.append(m.get("k", lento))) for _ in range(6)]
        [t.start() for t in ts]; [t.join(5) for t in ts]
        self.assertEqual(out, ["x"] * 6)
        self.assertEqual(len(calls), 1)


class MemoriaPorArquivoTest(unittest.TestCase):
    """memory._fold relia e reinterpretava o arquivo inteiro a cada pergunta da tela; agora só quando o arquivo muda."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Path(self.tmp.name) / "memory.jsonl"
        self.f.write_text(json.dumps({"id": "M-001", "kind": "decisao", "text": "usar sqlite no banco", "t": 1}) + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_arquivo_igual_nao_e_interpretado_de_novo(self):
        memory._fold(self.f)
        with mock.patch.object(memory.json, "loads", side_effect=AssertionError("releu o arquivo")):
            itens = memory._fold(self.f)
        self.assertEqual([i["id"] for i in itens], ["M-001"])

    def test_arquivo_que_mudou_e_lido_de_novo(self):
        memory._fold(self.f)
        with self.f.open("a") as fh:
            fh.write(json.dumps({"id": "M-002", "kind": "regra", "text": "nunca apagar teste", "t": 2}) + "\n")
        self.assertEqual([i["id"] for i in memory._fold(self.f)], ["M-001", "M-002"])

    def test_quem_altera_o_resultado_nao_estraga_o_guardado(self):
        a = memory._fold(self.f)
        a[0]["status"] = "substituida"; a[0]["tags"].append("lixo"); a.append({"id": "X"})
        b = memory._fold(self.f)
        self.assertEqual([(i["id"], i["status"], i["tags"]) for i in b], [("M-001", "ativo", [])])

    def test_arquivo_que_nao_existe(self):
        self.assertEqual(memory._fold(Path(self.tmp.name) / "nao-tem.jsonl"), [])


OV = {"max_parallel": 5, "auto": True, "queue": ["b"], "running": 1, "slots": 4, "quota": [], "now": 0, "erro": "", "projects": [
    {"name": "gamecraft", "running": True, "counts": {"done": 120, "pending": 10, "running": 1, "failed": 2}, "failed": 2, "ready": 3, "queued": 0,
     "active": {"task": "T-872", "title": "Consertar a suíte de testes que já falha", "phase": "construir", "model": "deepseek-v4-flash"}},
    {"name": "markting", "running": False, "counts": {"done": 30, "pending": 0, "running": 0, "failed": 0}, "failed": 0, "ready": 0, "queued": 1, "active": {}},
    {"name": "musica", "running": False, "counts": {"done": 5, "pending": 4, "running": 0, "failed": 0}, "failed": 0, "ready": 4, "queued": 0, "active": {}},
    {"name": "quebrado", "running": False, "erro": "autodev.json inválido", "counts": {}, "active": {}, "repo": ""},
]}


class NormalizacaoEmCacheTest(unittest.TestCase):
    """memory.recall normalizava o texto de ~2000 memórias a cada chamada (0,37 s de CPU por tarefa); texto igual vira resposta guardada."""
    def test_resultado_continua_o_mesmo_e_nao_pode_ser_alterado(self):
        t = memory.tokens("Usar SQLite no banco de dados, nunca o arquivo")
        self.assertEqual(set(t), {"usar", "sqlite", "banco", "dados", "nunca", "arquivo"})     # escrito à mão: palavras de 4+ letras, sem as de ligação
        self.assertEqual(memory.norm("  Olá,   MUNDO!! "), "olá mundo")
        with self.assertRaises(AttributeError):
            t.add("x")                                                         # quem recebe não consegue estragar o que ficou guardado

    def test_texto_repetido_nao_e_normalizado_de_novo(self):
        memory.norm.cache_clear()
        memory.norm("frase repetida para o teste"); memory.norm("frase repetida para o teste")
        self.assertEqual(memory.norm.cache_info().hits, 1)


class PainelDeTerminalTest(unittest.TestCase):
    def tela(self, **kw):
        base = dict(url="http://127.0.0.1:47831/", load=(8.8, 8.1, 7.9), cores=4, heavy={"slots": 2, "held": [{"kind": "suíte de testes", "pid": 7}]},
                    mem=(3600, 7800))
        return terminal.render(OV, **{**base, **kw})

    def test_mostra_o_link_fixo_do_navegador(self):
        self.assertIn("http://127.0.0.1:47831/", self.tela())

    def test_mostra_a_maquina_em_palavras(self):
        t = self.tela()
        self.assertIn("carga 8,8 em 4 núcleos", t)
        self.assertIn("vagas pesadas 1 de 2", t)
        self.assertIn("memória 3,5 de 7,6 GB", t)                            # 3600 e 7800 MB em GiB: 3,52 e 7,62

    def test_cada_projeto_diz_o_estado_em_palavra(self):
        linhas = {l.split()[0]: l for l in self.tela().splitlines() if l.split() and l.split()[0] in ("gamecraft", "markting", "musica", "quebrado")}
        self.assertIn("Trabalhando", linhas["gamecraft"])
        self.assertIn("T-872", linhas["gamecraft"])
        self.assertIn("construir", linhas["gamecraft"])
        self.assertIn("120/133", linhas["gamecraft"])                        # feitas / total (120+10+1+2)
        self.assertIn("Na fila", linhas["markting"])
        self.assertIn("Parado", linhas["musica"])
        self.assertIn("Atenção", linhas["quebrado"])
        self.assertIn("autodev.json inválido", linhas["quebrado"])

    def test_linha_nao_passa_da_largura_e_nao_tem_emoji(self):
        for l in self.tela(largura=80).splitlines():
            self.assertLessEqual(len(l), 80)
        self.assertFalse([c for c in self.tela() if ord(c) >= 0x1F000 or 0x2600 <= ord(c) <= 0x27BF])         # emoji nunca; traço de caixa e barra são desenho

    def test_sem_cor_quando_nao_e_terminal(self):
        self.assertNotIn("\x1b[", self.tela(cor=False))
        self.assertIn("\x1b[", self.tela(cor=True))


class PainelBonitoTest(unittest.TestCase):
    def tela(self, **kw):
        base = dict(url="http://127.0.0.1:47831/", load=(3.1, 3.0, 2.0), cores=4, heavy={"slots": 2, "held": []}, mem=(3600, 7800))
        return terminal.render(OV, **{**base, **kw})

    def test_projeto_escolhido_tem_marca_e_barra_de_progresso(self):
        linhas = self.tela(sel=1).splitlines()
        marcada = [l for l in linhas if l.lstrip().startswith("▸")]
        self.assertEqual(len(marcada), 1)
        self.assertIn("markting", marcada[0])                                 # índice 1 da lista
        gc = next(l for l in linhas if "gamecraft" in l)
        self.assertIn("█", gc); self.assertIn("░", gc)                        # 120 de 133: quase cheia
        self.assertEqual(gc.count("█") > gc.count("░"), True)

    def test_barra_vazia_e_cheia(self):
        self.assertEqual(terminal.barra(0, 10, 8), "░" * 8)
        self.assertEqual(terminal.barra(10, 10, 8), "█" * 8)
        self.assertEqual(terminal.barra(5, 10, 8), "████░░░░")
        self.assertEqual(terminal.barra(0, 0, 8), "░" * 8)                    # projeto sem tarefa: barra vazia, nunca divisão por zero

    def test_rodape_mostra_as_teclas_em_palavras(self):
        t = self.tela()
        for w in ("↑↓", "iniciar/parar", "navegador", "sair"):
            self.assertIn(w, t)

    def test_mensagem_de_acao_aparece(self):
        self.assertIn("gamecraft: iniciando", self.tela(aviso="gamecraft: iniciando"))


class TeclasTest(unittest.TestCase):
    def test_leitura_das_teclas(self):
        for raw, k in ((b"\x1b[A", "up"), (b"\x1b[B", "down"), (b"k", "up"), (b"j", "down"), (b"s", "s"), (b"S", "s"), (b"a", "a"),
                       (b"b", "b"), (b"q", "q"), (b"\x03", "q"), (b"x", None), (b"", None), (b"\x1b", None)):
            self.assertEqual(terminal.parse_key(raw), k, raw)

    def test_escolher_projeto_e_dar_a_volta(self):
        c = terminal.Controller()
        self.assertEqual(c.sel, 0)
        c.press("down", OV); c.press("down", OV)
        self.assertEqual(c.sel, 2)
        c.press("down", OV); c.press("down", OV)                              # 4 projetos: 3 -> volta ao 0
        self.assertEqual(c.sel, 0)
        c.press("up", OV)
        self.assertEqual(c.sel, 3)

    def test_s_inicia_quem_esta_parado_e_para_quem_trabalha(self):
        c = terminal.Controller()
        self.assertEqual(c.press("s", OV), ("stop", "gamecraft"))              # o primeiro está rodando
        c.press("down", OV)
        self.assertEqual(c.press("s", OV), ("start", "markting"))
        c.press("down", OV); c.press("down", OV)
        self.assertEqual(c.press("s", OV), (None, "quebrado: com erro, não dá para iniciar"))   # projeto com erro nunca é iniciado

    def test_a_inicia_todos_os_parados_sem_erro(self):
        self.assertEqual(terminal.Controller().press("a", OV), ("start_all", ["markting", "musica"]))

    def test_b_e_q(self):
        c = terminal.Controller()
        self.assertEqual(c.press("b", OV), ("browser", ""))
        self.assertEqual(c.press("q", OV), ("quit", ""))

    def test_lista_vazia_nao_quebra(self):
        c = terminal.Controller()
        self.assertEqual(c.press("down", {"projects": []}), (None, ""))
        self.assertEqual(c.press("s", {"projects": []}), (None, "nenhum projeto"))


class AppVelhoTest(unittest.TestCase):
    def test_app_de_pe_mais_velho_que_o_codigo_e_reiniciado(self):
        from autodev.app import lifecycle
        self.assertTrue(lifecycle.is_stale(started=100.0, code_stamp=200.0))
        self.assertFalse(lifecycle.is_stale(started=300.0, code_stamp=200.0))
        self.assertFalse(lifecycle.is_stale(started=199.5, code_stamp=200.0))   # dentro de 1 s de folga: mesma versão


class PrioridadeBaixaTest(unittest.TestCase):
    def test_projeto_roda_com_prioridade_menor_que_a_do_desktop(self):
        import subprocess, sys
        base = _os.nice(0)
        from autodev.app import runs
        cmd = runs.runner_cmd([sys.executable, "-c", "import os; print(os.nice(0))"])
        self.assertEqual(cmd[:3], ["nice", "-n", "10"])
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(int(r.stdout.strip()), min(19, base + 10), r.stderr)       # o processo de verdade nasce com a prioridade menor


class AtalhoTest(unittest.TestCase):
    def test_icone_abre_terminal_e_o_script_fica_no_primeiro_plano_quando_ha_terminal(self):
        raiz = Path(__file__).resolve().parents[2]
        self.assertIn("-t 1", (raiz / "bin" / "autodev-app").read_text())
        self.assertIn("Terminal=true", (raiz / "autodev" / "templates" / "release" / "launchers" / "instalar-atalho.sh").read_text())


class QuandoUsaOTerminalTest(unittest.TestCase):
    def test_de_um_terminal_mostra_no_terminal_e_nao_abre_o_navegador(self):
        self.assertEqual(terminal.modo(tty=True, browser=False, no_browser=False), ("terminal", False))

    def test_do_icone_sem_terminal_abre_o_navegador_como_antes(self):
        self.assertEqual(terminal.modo(tty=False, browser=False, no_browser=False), ("servidor", True))

    def test_pedido_explicito_vence(self):
        self.assertEqual(terminal.modo(tty=True, browser=True, no_browser=False), ("terminal", True))
        self.assertEqual(terminal.modo(tty=False, browser=False, no_browser=True), ("servidor", False))


class RotasComOrcamentoTest(unittest.TestCase):
    """Servidor de verdade: a tela pergunta o estado de novo e de novo, e o app só calcula uma vez por prazo; qualquer ação (POST) zera."""
    @classmethod
    def setUpClass(cls):
        import subprocess
        from http.server import ThreadingHTTPServer
        from autodev.app import server as appserver
        from autodev.core.project import Project
        cls.tmp = Path(tempfile.mkdtemp())
        env = mock.patch.dict(_os.environ, {"AUTODEV_HOME": str(cls.tmp / "home")})          # só enquanto esta classe roda: não vaza para outros testes
        env.start(); cls.addClassCleanup(env.stop)
        cls.root = cls.tmp / "root"; (cls.root / "projetos").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=cls.root, check=True)
        Project.init(cls.root / "projetos" / "demo")
        cls.h = appserver.Harness(cls.root)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(cls.h)); cls.srv.daemon_threads = True
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def get(self, path):
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as r:
            return json.loads(r.read())

    def post(self, path, body):
        import urllib.request
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(), headers={"content-type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            pass                                                              # o que importa aqui é que houve uma ação

    def test_estado_calculado_uma_vez_e_acao_zera(self):
        self.h.memo.clear()
        real = self.h.state
        with mock.patch.object(type(self.h), "state", side_effect=real) as st:
            self.get("/api/state?p=demo"); self.get("/api/state?p=demo"); self.get("/api/state?p=demo")
            self.assertEqual(st.call_count, 1)
            self.post("/api/retry", {"p": "demo", "id": "T-999"})
            self.get("/api/state?p=demo")
            self.assertEqual(st.call_count, 2)

    def test_tarefa_gravada_por_fora_aparece_na_hora(self):
        from autodev.core.project import Project
        from autodev.core.store import Store
        p = Project(self.root / "projetos" / "demo")
        self.h.memo.clear()
        self.assertEqual(self.get("/api/state?p=demo")["total"], 0)
        Store(p.state_dir, p.name).add({"id": "T-001", "title": "feita por fora"})        # outro processo (terminal, runner) grava no disco
        self.assertEqual(self.get("/api/state?p=demo")["total"], 1)           # sem esperar o prazo do cache

    def test_visao_geral_e_lista_tambem_tem_orcamento(self):
        self.h.memo.clear()
        with mock.patch.object(self.h.orch, "overview", side_effect=self.h.orch.overview) as ov:
            self.get("/api/overview"); self.get("/api/overview")
            self.assertEqual(ov.call_count, 1)


if __name__ == "__main__":
    unittest.main()
