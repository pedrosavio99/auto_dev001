"""Registro de recursos: quem gasta a CPU da máquina, por projeto e por tipo de processo, em arquivo que o dono (e o Claude) consegue ler.
Pedido do dono (15/12/2026): "cria ai os logs pra você conseguir ler também"; medido na hora: 5 projetos + 3 Firefox juntos, carga 13 em 4 núcleos."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from autodev.core import heavy
from autodev.workflow import resources

PAGE = _os.sysconf("SC_PAGE_SIZE")
# pid (comando com espaço e parêntese) estado ppid ... utime=50 stime=25 cutime=7 cstime=3 ... rss=2048 páginas
STAT = "123 (fire fox (x)) S 100 123 123 0 -1 4194304 1000 0 0 0 50 25 7 3 20 0 12 0 5000 123456789 2048 18446744073709551615"


def P(pid, ppid, ticks=0, cmd="x", ctk=0, rss=1.0):
    return {"pid": pid, "ppid": ppid, "ticks": ticks, "ctk": ctk, "rss": rss, "cmd": cmd}


class LeituraDoProcTest(unittest.TestCase):
    def test_linha_do_stat_com_nome_estranho(self):
        d = resources.parse_stat(STAT)
        self.assertEqual((d["ppid"], d["ticks"], d["ctk"]), (100, 75, 10))              # utime+stime, cutime+cstime
        self.assertEqual(d["rss"], 2048 * PAGE / 1048576)

    def test_linha_quebrada_nao_levanta(self):
        self.assertIsNone(resources.parse_stat("lixo sem parenteses"))
        self.assertIsNone(resources.parse_stat(""))

    def test_tipos_de_processo(self):
        casos = {
            "/home/dono/.cache/ms-playwright/firefox-1466/firefox/firefox -no-remote -headless": "navegador",
            "/home/dono/.cache/ms-playwright/chromium_headless_shell-1148/chrome-linux/headless_shell --type=renderer": "navegador",
            "node /home/dono/.local/lib/python3.10/site-packages/playwright/driver/package/cli.js run-driver": "navegador",
            "python3 -m unittest discover -s tests -t . -p test_*.py": "testes",
            "node --test tests/": "testes",
            "node (vitest 2)": "testes",
            "/usr/bin/python3 -m pytest -x": "testes",
            "/usr/bin/python3 -m autodev.cli -C /x/gamecraft do --no-plan": "laço",
            "python3 -m autodev.cli app --port 47831": "app",
            "git -C /x status --porcelain": "git",
            "node /x/.worktrees/musica-T-030/src/server.mjs": "produto",
            "bash -c sleep 1": "outro",
        }
        for cmd, tipo in casos.items():
            self.assertEqual(resources.classify(cmd), tipo, cmd)


class QuemEDeQuemTest(unittest.TestCase):
    def test_descendentes_de_cada_projeto(self):
        procs = {1: P(1, 0), 10: P(10, 1), 11: P(11, 10), 12: P(12, 11), 20: P(20, 1), 30: P(30, 1), 31: P(31, 30)}
        got = resources.attribute(procs, {10: "gamecraft", 30: "musica"})
        self.assertEqual(got, {10: "gamecraft", 11: "gamecraft", 12: "gamecraft", 30: "musica", 31: "musica"})     # o 20 não é de ninguém

    def test_ciclo_ou_pai_que_sumiu_nao_trava(self):
        procs = {10: P(10, 99), 11: P(11, 10), 5: P(5, 6), 6: P(6, 5)}
        self.assertEqual(resources.attribute(procs, {10: "a"}), {10: "a", 11: "a"})


class ContaDeCpuTest(unittest.TestCase):
    def test_porcentagem_por_projeto_e_tipo(self):
        antes = {10: P(10, 1, 0, "python3 -m autodev.cli -C /x/gamecraft do"), 11: P(11, 10, 100, "firefox -headless"), 12: P(12, 10, 0, "python3 -m unittest")}
        agora = {10: P(10, 1, 50, "python3 -m autodev.cli -C /x/gamecraft do"), 11: P(11, 10, 300, "firefox -headless"),
                 12: P(12, 10, 100, "python3 -m unittest"), 13: P(13, 10, 100, "firefox -headless")}      # o 13 nasceu neste intervalo
        r = resources.compute(antes, agora, {10: "gamecraft"}, dt=5.0, hz=100)
        g = r["projetos"]["gamecraft"]
        self.assertEqual(g["por_tipo"], {"navegador": 60.0, "testes": 20.0, "laço": 10.0})     # (200+100)/500, 100/500, 50/500 em %
        self.assertEqual(g["cpu"], 90.0)
        self.assertEqual(r["autodev_cpu"], 90.0)
        self.assertEqual(g["maior"]["cmd"], "firefox -headless")                               # o processo que mais gastou: o 11 (200 ticks)

    def test_processo_que_nao_e_de_projeto_fica_fora(self):
        r = resources.compute({1: P(1, 0, 0, "brave")}, {1: P(1, 0, 900, "brave")}, {10: "a"}, dt=5.0, hz=100)
        self.assertEqual(r["projetos"], {})
        self.assertEqual(r["autodev_cpu"], 0.0)

    def test_processo_curto_aparece_no_encerrados(self):
        # a raiz recolheu filhos que gastaram 300 ticks; 100 deles já tinham sido vistos vivos (o git que sumiu): sobram 200 que ninguém viu
        antes = {10: P(10, 1, 0, "python3 -m autodev.cli -C /x/a do", ctk=0), 11: P(11, 10, 100, "git status")}
        agora = {10: P(10, 1, 0, "python3 -m autodev.cli -C /x/a do", ctk=300)}
        g = resources.compute(antes, agora, {10: "a"}, dt=5.0, hz=100)["projetos"]["a"]
        self.assertEqual(g["encerrados"], 40.0)                                               # 200 ticks em 5 s = 40%
        self.assertEqual(g["cpu"], 0.0)

    def test_filho_ainda_vivo_nao_e_descontado(self):
        antes = {10: P(10, 1, 0, "python3 -m autodev.cli -C /x/a do", ctk=0), 11: P(11, 10, 100, "git status")}
        agora = {10: P(10, 1, 0, "python3 -m autodev.cli -C /x/a do", ctk=300), 11: P(11, 10, 150, "git status")}
        g = resources.compute(antes, agora, {10: "a"}, dt=5.0, hz=100)["projetos"]["a"]
        self.assertEqual(g["encerrados"], 60.0)                                               # 300 ticks / 500


class RegistroEmArquivoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Path(self.tmp.name) / "resources.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_processo_real_girando_aparece_no_projeto(self):
        busy = subprocess.Popen([sys.executable, "-c", "while True: pass"])
        try:
            s = resources.Sampler(lambda: {_os.getpid(): "demo"}, self.f, interval=1.0)
            s.sample(); time.sleep(1.2)
            r = s.sample()
        finally:
            busy.kill(); busy.wait()
        self.assertIn("demo", r["projetos"])
        self.assertGreaterEqual(r["projetos"]["demo"]["cpu"], 50.0)                            # um laço infinito usa quase um núcleo inteiro
        linhas = [json.loads(l) for l in self.f.read_text().splitlines()]
        self.assertEqual(linhas[-1]["tipo"], "amostra")
        self.assertIn("carga", linhas[-1]); self.assertIn("cores", linhas[-1]); self.assertIn("mem_usada_mb", linhas[-1])

    def test_arquivo_grande_e_trocado_em_vez_de_crescer_sempre(self):
        self.f.write_text("x" * 50)
        s = resources.Sampler(lambda: {}, self.f, interval=1.0, max_bytes=40)
        s.sample()
        self.assertTrue(self.f.with_suffix(".jsonl.1").exists())
        self.assertLess(self.f.stat().st_size, 40 * 40)

    def test_resumo_dos_ultimos_minutos(self):
        t = time.time()
        rows = [{"tipo": "amostra", "t": t - 30, "carga": 8.0, "cores": 4, "mem_usada_mb": 4000, "mem_total_mb": 8000, "cpu_total": 380.0, "autodev_cpu": 300.0,
                 "projetos": {"gamecraft": {"cpu": 200.0, "por_tipo": {"navegador": 150.0, "testes": 50.0}, "encerrados": 10.0, "maior": {"cmd": "firefox -headless", "cpu": 120.0}},
                              "musica": {"cpu": 100.0, "por_tipo": {"laço": 100.0}, "encerrados": 0.0, "maior": {"cmd": "python3 -m autodev.cli", "cpu": 100.0}}}},
                {"tipo": "amostra", "t": t - 10, "carga": 12.0, "cores": 4, "mem_usada_mb": 5000, "mem_total_mb": 8000, "cpu_total": 400.0, "autodev_cpu": 100.0,
                 "projetos": {"gamecraft": {"cpu": 100.0, "por_tipo": {"navegador": 100.0}, "encerrados": 30.0, "maior": {"cmd": "firefox -headless", "cpu": 90.0}}}},
                {"tipo": "espera_vaga", "t": t - 20, "vaga": "navegador", "esperou_s": 12.5, "pid": 1},
                {"tipo": "amostra", "t": t - 9999, "carga": 99.0, "cores": 4, "mem_usada_mb": 1, "mem_total_mb": 8000, "cpu_total": 1.0, "autodev_cpu": 1.0, "projetos": {}}]
        self.f.write_text("\n".join(json.dumps(r) for r in rows) + "\n{lixo\n")
        r = resources.summary(self.f, minutes=5)
        self.assertEqual(r["amostras"], 2)                                                     # a de 9999 s atrás e a linha quebrada ficam de fora
        self.assertEqual(r["carga_media"], 10.0); self.assertEqual(r["carga_maxima"], 12.0)
        self.assertEqual(r["autodev_cpu_medio"], 200.0)
        self.assertEqual(r["projetos"]["gamecraft"]["cpu_medio"], 150.0)
        self.assertEqual(r["projetos"]["gamecraft"]["por_tipo"], {"navegador": 125.0, "testes": 25.0})   # média das 2 amostras (a ausente conta zero)
        self.assertEqual(r["projetos"]["musica"]["cpu_medio"], 50.0)
        self.assertEqual(r["esperas"], {"navegador": {"vezes": 1, "segundos": 12.5}})
        txt = resources.render_summary(r)
        for w in ("gamecraft", "musica", "navegador", "carga", "esperou"):
            self.assertIn(w, txt)

    def test_arquivo_que_nao_existe_ou_vazio(self):
        self.assertEqual(resources.summary(self.f, minutes=5)["amostras"], 0)
        self.assertIn("sem amostras", resources.render_summary(resources.summary(self.f, minutes=5)))


class EsperaDeVagaTest(unittest.TestCase):
    def test_espera_longa_pela_vaga_vira_linha_no_registro(self):
        import threading
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        with mock.patch.dict(_os.environ, {"AUTODEV_HOME": str(Path(tmp.name) / "home"), "AUTODEV_HEAVY_SLOTS": "1"}), mock.patch.object(heavy, "WAIT_LOG_S", 0.3):
            _os.environ.pop(heavy.ENV_HELD, None)
            got = threading.Event()

            def second():
                with heavy.slot("navegador", poll=0.02):
                    got.set()
            with heavy.slot("suíte de testes"):
                t = threading.Thread(target=second); t.start(); time.sleep(0.6)
            self.assertTrue(got.wait(5)); t.join()
            f = Path(tmp.name) / "home" / "resources.jsonl"
            r = [json.loads(l) for l in f.read_text().splitlines()]
            self.assertEqual([(x["tipo"], x["vaga"]) for x in r], [("espera_vaga", "navegador")])
            self.assertGreaterEqual(r[0]["esperou_s"], 0.5)

    def test_espera_curta_nao_polui(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        with mock.patch.dict(_os.environ, {"AUTODEV_HOME": str(Path(tmp.name) / "home"), "AUTODEV_HEAVY_SLOTS": "1"}):
            _os.environ.pop(heavy.ENV_HELD, None)
            with heavy.slot("x"):
                pass
            self.assertFalse((Path(tmp.name) / "home" / "resources.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
