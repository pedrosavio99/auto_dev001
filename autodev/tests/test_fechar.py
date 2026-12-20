"""Fechar a janela do terminal PARA TUDO: o app, os projetos que ele pôs para trabalhar e o que eles abriram (testes, navegadores).
Pedido do dono (15/12/2026): "quando eu fechar o terminal obviamente deve parar tudo; fechei e continuou rodando". Só o "Reabrir app" mantém os projetos vivos."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import fcntl
import json
import pty
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path
from unittest import mock

from autodev.app import server as appserver
from autodev.core.project import Project
from autodev.workflow import resources

REPO = Path(__file__).resolve().parents[2]
# "trabalhador" de mentira: uma sessão própria (como o runner de verdade) que abre um neto em OUTRA sessão (como a suíte de testes) e dorme
FAKE = ("import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], start_new_session=True)\n"
        "time.sleep(120)\n")


def P(pid, ppid):
    return {"pid": pid, "ppid": ppid, "ticks": 0, "ctk": 0, "rss": 1.0, "cmd": "x"}


def alive(pid: int, wait: float = 0.0) -> bool:
    end = time.time() + wait
    while True:
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] != "Z":
                    if time.time() >= end:
                        return True
                    time.sleep(0.1)
                    continue
        except OSError:
            pass
        return False


def gone(pid: int, within: float = 10.0) -> bool:
    end = time.time() + within
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return not alive(pid)


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class ArvoreDeProcessosTest(unittest.TestCase):
    def test_descendentes_em_qualquer_profundidade(self):
        procs = {1: P(1, 0), 10: P(10, 1), 11: P(11, 10), 12: P(12, 11), 13: P(13, 11), 20: P(20, 1)}
        self.assertEqual(resources.descendants(procs, 10), {11, 12, 13})
        self.assertEqual(resources.descendants(procs, 20), set())
        self.assertEqual(resources.descendants(procs, 99), set())

    def test_ciclo_nao_trava(self):
        self.assertEqual(resources.descendants({1: P(1, 2), 2: P(2, 1)}, 1), {2})


class Mundo(unittest.TestCase):
    """Uma raiz com um projeto cujo trabalhador de mentira está 'rodando' (app_run.json aponta para ele)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "root"; (self.root / "projetos").mkdir(parents=True)
        self.home = Path(self.tmp.name) / "home"
        self.env = {**_os.environ, "AUTODEV_HOME": str(self.home), "AUTODEV_HEAVY_SLOTS": "0", "PYTHONPATH": str(REPO)}
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.proj = Project.init(self.root / "projetos" / "demo")
        self.kids = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for p in self.kids:
            try:
                p.kill(); p.wait(2)
            except Exception:
                pass
        for pid in getattr(self, "extra", []):
            try:
                _os.kill(pid, 9)
            except OSError:
                pass
        self.tmp.cleanup()

    def trabalhador(self):
        w = subprocess.Popen([sys.executable, "-c", FAKE], start_new_session=True)
        self.kids.append(w)
        time.sleep(0.8)                                                        # o neto nasce
        (self.proj.state_dir).mkdir(parents=True, exist_ok=True)
        (self.proj.state_dir / "app_run.json").write_text(json.dumps({"pid": w.pid, "started": time.time(), "cmd": "do"}))
        neto = [pid for pid, p in resources.scan().items() if p["ppid"] == w.pid]
        self.assertEqual(len(neto), 1, "o trabalhador de mentira devia ter 1 filho")
        self.extra = neto
        return w, neto[0]


class PararTudoTest(Mundo):
    def test_para_o_trabalhador_e_o_que_ele_abriu_em_outra_sessao(self):
        w, neto = self.trabalhador()
        h = appserver.Harness(self.root)
        self.assertTrue(h.runner(self.proj)["running"])
        n = h.stop_everything(grace=3.0)
        self.assertEqual(n, 1)
        self.assertTrue(gone(w.pid), "o trabalhador continuou vivo")
        self.assertTrue(gone(neto), "o filho (teste/navegador) continuou vivo")
        self.assertFalse(h.runner(self.proj)["running"])

    def test_nao_pausa_o_piloto_para_o_proximo_clique_retomar(self):
        from autodev.workflow import supervisor
        w, _ = self.trabalhador()
        appserver.Harness(self.root).stop_everything(grace=3.0)
        self.assertFalse(supervisor.load(self.proj.state_dir)["paused"])        # fechar a janela não é "parar por decisão": ao abrir de novo, retoma

    def test_sem_nada_rodando_nao_faz_nada(self):
        self.assertEqual(appserver.Harness(self.root).stop_everything(grace=1.0), 0)


class FecharAJanelaTest(Mundo):
    def abre(self, painel: bool = False):
        port = free_port()
        pid, fd = pty.fork()
        if pid == 0:
            _os.chdir(str(REPO))
            _os.execvpe(sys.executable, [sys.executable, "-m", "autodev.cli", "app", "--port", str(port), "--root", str(self.root)], self.env)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        self.extra = getattr(self, "extra", []) + [pid]
        end, buf = time.time() + 25, b""
        want = b"PROJETO" if painel else b"AutoDev app:"                     # com `painel`, espera as teclas estarem ligadas (antes disso o terminal descarta o que se digita)
        while time.time() < end and want not in buf:
            if select.select([fd], [], [], 0.3)[0]:
                try:
                    buf += _os.read(fd, 65536)
                except OSError:
                    break
        self.assertIn(want, buf, buf[-500:])
        return pid, fd, port

    def test_fechar_a_janela_para_o_app_e_os_projetos(self):
        w, neto = self.trabalhador()
        pid, fd, port = self.abre()
        self.assertTrue(alive(w.pid) and alive(neto))                           # o app subiu e não mexeu no que já estava de pé
        _os.close(fd)                                                           # o terminal fechou: o kernel manda SIGHUP
        self.assertTrue(gone(pid, 20), "o app continuou vivo depois de fechar a janela")
        self.assertTrue(gone(w.pid, 5), "o projeto continuou rodando depois de fechar a janela")
        self.assertTrue(gone(neto, 5), "o que o projeto abriu continuou rodando")

    def test_fechar_a_janela_pelo_script_do_icone(self):
        """O caminho real: o ícone roda o bin/autodev-app (bash), que roda o Python. A janela fecha e o SIGHUP chega nos dois."""
        w, neto = self.trabalhador()
        port = free_port()
        env = {**self.env, "HOME": str(Path(self.tmp.name) / "casa")}
        _os.makedirs(env["HOME"], exist_ok=True)
        pid, fd = pty.fork()
        if pid == 0:
            _os.chdir("/")
            _os.execvpe("bash", ["bash", str(REPO / "bin" / "autodev-app"), "--port", str(port), "--root", str(self.root)], env)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        self.extra = getattr(self, "extra", []) + [pid]
        end, buf = time.time() + 25, b""
        while time.time() < end and b"PROJETO" not in buf:
            if select.select([fd], [], [], 0.3)[0]:
                try:
                    buf += _os.read(fd, 65536)
                except OSError:
                    break
        self.assertIn(b"PROJETO", buf, buf[-600:])
        donos = [p for p, d in resources.scan().items() if "autodev.cli" in d["cmd"] and str(port) in d["cmd"]]
        self.assertEqual(len(donos), 1, "devia haver um Python do AutoDev nesta porta")
        self.extra += donos
        _os.close(fd)
        self.assertTrue(gone(donos[0], 20), "o Python do app continuou vivo")
        self.assertTrue(gone(w.pid, 5), "o projeto continuou rodando")
        self.assertTrue(gone(neto, 5))

    def test_q_tambem_para_tudo(self):
        w, neto = self.trabalhador()
        pid, fd, port = self.abre(painel=True)
        _os.write(fd, b"q")
        self.assertTrue(gone(pid, 20))
        self.assertTrue(gone(w.pid, 5)); self.assertTrue(gone(neto, 5))
        _os.close(fd)

    def test_segundo_clique_assume_o_app_aberto_sem_derrubar_os_projetos(self):
        w, neto = self.trabalhador()
        pid1, fd1, port = self.abre()                                           # terminal 1
        # terminal 2 (mesma casa, mesma porta): assume. O 1 sai SEM parar os projetos; quem manda agora é o 2
        pid2, fd2 = pty.fork()
        if pid2 == 0:
            _os.chdir(str(REPO))
            _os.execvpe(sys.executable, [sys.executable, "-m", "autodev.cli", "app", "--port", str(port), "--root", str(self.root)], self.env)
        self.extra.append(pid2)
        self.assertTrue(gone(pid1, 25), "o app antigo não saiu quando o novo assumiu")
        time.sleep(2)
        self.assertTrue(alive(w.pid) and alive(neto), "assumir o app não pode derrubar os projetos")
        _os.close(fd2)                                                          # agora fecha a janela do 2: aí sim para tudo
        self.assertTrue(gone(pid2, 20))
        self.assertTrue(gone(w.pid, 5)); self.assertTrue(gone(neto, 5))
        _os.close(fd1)

    def test_app_sem_terminal_nao_mexe_nos_projetos(self):
        """O modo servidor (relançado pelo "Reabrir app", ou sem terminal) continua deixando os projetos vivos: é o que o reinício precisa."""
        w, neto = self.trabalhador()
        port = free_port()
        p = subprocess.Popen([sys.executable, "-m", "autodev.cli", "app", "--port", str(port), "--root", str(self.root), "--no-browser"], cwd=str(REPO),
                             env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.kids.append(p)
        end = time.time() + 20
        while time.time() < end:
            try:
                socket.create_connection(("127.0.0.1", port), 0.3).close(); break
            except OSError:
                time.sleep(0.2)
        p.send_signal(signal.SIGINT); p.wait(15)
        self.assertTrue(alive(w.pid) and alive(neto))


if __name__ == "__main__":
    unittest.main()
