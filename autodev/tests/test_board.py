"""Quadro (kanban): tempo real de cada tarefa, estimativa pelo histórico, previsão em faixa e eficiência da equipe, tudo por código a partir dos eventos.
Valores escritos à mão sobre um registro inventado pequeno."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import unittest
from pathlib import Path

from autodev.core.store import Store
from autodev.workflow import board, timing


def E(t, kind, task=None, **f):
    e = {"t": float(t), "kind": kind, **f}
    if task:
        e["task"] = task
    return e


def T(tid, status, **f):
    return {"id": tid, "status": status, "title": "tarefa " + tid, "kind": "build", "depends_on": [], **f}


class TempoTest(unittest.TestCase):
    def test_uma_tarefa_entregue(self):
        ev = [E(100, "task_start", "T-1"), E(110, "suite_base", "T-1"), E(160, "agent_turn", "T-1", phase="builder", seconds=40, tokens=900, ok=True), E(400, "task_done", "T-1", attempt=1)]
        r = timing.spans(ev)["T-1"]
        self.assertEqual((r["ativo_s"], r["inicio"], r["fim"], r["execucoes"]), (300, 100, 400, 1))

    def test_duas_execucoes_somam_e_o_intervalo_entre_elas_nao_conta(self):
        ev = [E(0, "task_start", "T-1"), E(50, "task_failed", "T-1"), E(1000, "task_start", "T-1"), E(1070, "task_done", "T-1")]
        r = timing.spans(ev)["T-1"]
        self.assertEqual((r["ativo_s"], r["execucoes"]), (120, 2))

    def test_laco_que_morreu_no_meio_conta_so_ate_o_ultimo_sinal(self):
        ev = [E(0, "task_start", "T-1"), E(30, "suite_base", "T-1"), E(90000, "app_start"), E(90001, "task_start", "T-2"), E(90011, "task_done", "T-2")]
        s = timing.spans(ev)
        self.assertEqual(s["T-1"]["ativo_s"], 30)                       # a noite parada não vira "tempo de tarefa"
        self.assertEqual(s["T-2"]["ativo_s"], 10)

    def test_tarefa_rodando_agora_conta_ate_agora(self):
        ev = [E(100, "task_start", "T-1"), E(130, "suite_base", "T-1")]
        self.assertEqual(timing.spans(ev, live="T-1", now=250)["T-1"]["ativo_s"], 150)
        self.assertEqual(timing.spans(ev, live="", now=250)["T-1"]["ativo_s"], 30)

    def test_estimativa_pelo_historico(self):
        amostras = [60, 120, 180, 240, 300, 360, 420, 480, 540, 600]
        self.assertEqual(timing.estimate(amostras), {"p50": 300, "p85": 540, "n": 10})
        self.assertIsNone(timing.estimate([60, 120]))                    # duas amostras não estimam nada

    def test_previsao_da_fila_conta_o_retrabalho(self):
        sem = timing.forecast(10, [100] * 8, waste=1.0)
        com = timing.forecast(10, [100] * 8, waste=1.5)
        self.assertEqual((sem["p50"], sem["p85"]), (1000, 1000))
        self.assertEqual((com["p50"], com["p85"]), (1500, 1500))
        self.assertIsNone(timing.forecast(10, [100] * 3, waste=1.0))      # histórico curto: não inventa data
        self.assertEqual(timing.forecast(0, [100] * 8, waste=1.0)["p50"], 0)

    def test_previsao_e_uma_faixa_e_nao_muda_a_cada_consulta(self):
        amostras = [30, 40, 50, 60, 70, 80, 900, 1000]
        a, b = timing.forecast(20, amostras, 1.0), timing.forecast(20, amostras, 1.0)
        self.assertEqual(a, b)
        self.assertGreater(a["p85"], a["p50"])


HIST = []
for i, dur in enumerate([60, 120, 180, 240, 300]):               # 5 tarefas entregues: mediana 180 s
    base = 1000 * (i + 1)
    HIST += [E(base, "task_start", f"T-{i+1}"), E(base + dur // 2, "agent_turn", f"T-{i+1}", phase="builder", seconds=dur / 3, tokens=1000, ok=True, model_real="sense:flash"),
             E(base + dur, "task_done", f"T-{i+1}", attempt=1 if i < 4 else 2)]
HIST += [E(7000, "agent_turn", "T-6", phase="tester", seconds=30, tokens=500, ok=False), E(7010, "triage_turn", "T-6", seconds=20, tokens=200, ok=True),
         E(7020, "portao", "T-6", phase="builder", ok=False), E(7030, "verificacao", "T-6", ok=True, seconds=100),
         E(8000, "task_start", "T-6"), E(8100, "suite_base", "T-6")]
TASKS = [T(f"T-{i}", "done") for i in range(1, 6)] + [T("T-6", "running"), T("T-7", "pending"), T("T-8", "failed", error="quebrou a suíte\ndetalhe"), T("T-9", "dropped")]
ACTIVE = {"task": "T-6", "phase": "builder", "since": 8000, "attempt": 2, "model_live": "sense:flash"}


class QuadroTest(unittest.TestCase):
    def setUp(self):
        self.d = board.build([{"nome": "demo", "tarefas": TASKS, "eventos": HIST, "ativo": ACTIVE, "rodando": True,
                               "ideias": [{"id": "S-01", "text": "quero um modo escuro", "status": "nova", "tasks": []}]}], now=8500, dias=0)

    def ids(self, col):
        return [c["id"] for c in self.d["colunas"][col]]

    def test_cada_tarefa_na_sua_coluna(self):
        self.assertEqual(self.ids("andamento"), ["T-6"])
        self.assertEqual(self.ids("fila"), ["S-01", "T-7"])                       # a ideia ainda sem tarefa aparece na frente
        self.assertEqual(self.ids("problema"), ["T-8"])
        self.assertEqual(self.ids("entregue"), ["T-5", "T-4", "T-3", "T-2", "T-1"])   # a mais recente primeiro
        self.assertNotIn("T-9", sum((self.ids(c) for c in self.d["colunas"]), []))

    def test_cartao_em_andamento_diz_quem_o_passo_e_o_tempo(self):
        c = self.d["colunas"]["andamento"][0]
        self.assertEqual((c["papel"], c["quem"], c["passo"], c["tentativa"]), ("construtor", "Construtor", 2, 2))
        self.assertEqual(c["ativo_s"], 500)
        self.assertEqual(c["estimativa"], {"p50": 180, "p85": 300, "n": 5})
        self.assertEqual(c["situacao"], "atrasada")                               # passou do que 85% das tarefas levam

    def test_problema_mostra_o_motivo_em_uma_linha(self):
        self.assertEqual(self.d["colunas"]["problema"][0]["motivo"], "quebrou a suíte")

    def test_resumo(self):
        r = self.d["resumo"]
        self.assertEqual((r["entregues"], r["mediana_s"], r["primeira_pct"], r["andamento"], r["fila"], r["problema"]), (5, 180, 80, 1, 1, 1))

    def test_equipe_dos_nove_papeis(self):
        e = {x["id"]: x for x in self.d["equipe"]}
        self.assertEqual(len(e), 9)
        self.assertEqual((e["construtor"]["turnos"], e["construtor"]["ok_pct"], e["construtor"]["media_s"]), (5, 100, 60))
        self.assertEqual((e["testador"]["turnos"], e["testador"]["ok_pct"]), (1, 0))
        self.assertEqual((e["triagem"]["turnos"], e["triagem"]["ok_pct"]), (1, 100))
        self.assertEqual((e["conferente"]["turnos"], e["conferente"]["ok_pct"]), (2, 50))
        self.assertEqual(e["integrador"]["turnos"], 5)
        self.assertIsNone(e["pesquisador"]["ok_pct"])                             # sem trabalho não há nota
        self.assertTrue(e["construtor"]["agora"])
        self.assertFalse(e["testador"]["agora"])

    def test_para_onde_vai_o_tempo(self):
        tempo = {x["id"]: x["s"] for x in self.d["resumo"]["tempo"]}
        self.assertEqual(tempo["construtor"], 300)                                # 20+40+60+80+100
        self.assertEqual(tempo["testes"], 900 + 500 - 300)                        # o resto do tempo de tarefa é suíte e preparo

    def test_projeto_parado_nao_tem_ninguem_trabalhando(self):
        d = board.build([{"nome": "demo", "tarefas": TASKS, "eventos": HIST, "ativo": ACTIVE, "rodando": False, "ideias": []}], now=8500, dias=0)
        self.assertEqual(d["colunas"]["andamento"], [])
        self.assertEqual([c["id"] for c in d["colunas"]["fila"]][:1], ["T-6"])    # a que ficou pela metade volta para a frente da fila
        self.assertFalse(any(x["agora"] for x in d["equipe"]))

    def test_tarefa_pela_metade_na_fila_nao_se_apresenta_como_rodando(self):     # derrubava a tela: cartão "rodando" sem papel
        d = board.build([{"nome": "demo", "tarefas": TASKS, "eventos": HIST, "ativo": {}, "rodando": False, "ideias": []}], now=8500, dias=0)
        self.assertEqual([c["status"] for c in d["colunas"]["fila"]], ["pending", "pending"])

    def test_status_reescrito_pelo_app_nao_apaga_quem_esta_trabalhando(self):    # guardar uma ideia regrava o status.json sem o "active"
        d = board.build([{"nome": "demo", "tarefas": TASKS, "eventos": HIST, "ativo": {}, "rodando": True, "ideias": []}], now=8500, dias=0)
        c = d["colunas"]["andamento"][0]
        self.assertEqual((c["id"], c["papel"]), ("T-6", "testador"))              # último sinal foi a suíte base: agora é a vez do teste
        self.assertEqual(c["ativo_s"], 500)

    def test_status_antigo_apontando_para_tarefa_ja_entregue_e_ignorado(self):
        velho = {"task": "T-5", "phase": "builder"}
        d = board.build([{"nome": "demo", "tarefas": TASKS, "eventos": HIST, "ativo": velho, "rodando": True, "ideias": []}], now=8500, dias=0)
        self.assertEqual([c["id"] for c in d["colunas"]["andamento"]], ["T-6"])    # a que está marcada como rodando, não a já entregue
        self.assertIn("T-5", [c["id"] for c in d["colunas"]["entregue"]])

    def test_varios_projetos_juntos(self):
        um = {"nome": "a", "tarefas": TASKS, "eventos": HIST, "ativo": ACTIVE, "rodando": True, "ideias": []}
        d = board.build([um, {**um, "nome": "b"}], now=8500, dias=0)
        self.assertEqual([c["p"] for c in d["colunas"]["andamento"]], ["a", "b"])
        self.assertEqual(d["resumo"]["entregues"], 10)
        self.assertEqual([x["nome"] for x in d["projetos"]], ["a", "b"])

    def test_periodo_recorta_o_que_ja_acabou_mas_nao_o_que_esta_aberto(self):
        d = board.build([{"nome": "demo", "tarefas": TASKS, "eventos": HIST, "ativo": ACTIVE, "rodando": True, "ideias": []}], now=2000 + 86400 + 100, dias=1)
        self.assertEqual([c["id"] for c in d["colunas"]["entregue"]], ["T-5", "T-4", "T-3", "T-2"])   # a T-1 acabou há mais de 24 h
        self.assertEqual(d["totais"]["fila"], 1)


class StatusDeQuemTrabalhaTest(unittest.TestCase):
    def test_evento_gravado_por_outro_processo_nao_apaga_quem_esta_trabalhando(self):   # o app guarda uma ideia e a tela perdia o "agora"
        with _tf.TemporaryDirectory() as d:
            laco, app = Store(Path(d), "demo"), Store(Path(d), "demo")
            laco.set_active(task="T-1", phase="builder")
            app.event("sugestao_nova", id="S-01")
            self.assertEqual(json.loads(app.status_file.read_text())["active"]["phase"], "builder")

    def test_quem_morreu_nao_deixa_fantasma_trabalhando(self):
        with _tf.TemporaryDirectory() as d:
            app = Store(Path(d), "demo")
            app.status_file.write_text(json.dumps({"active": {"task": "T-1", "phase": "builder", "pid": 999999999}}))
            app.event("app_stop")
            self.assertEqual(json.loads(app.status_file.read_text())["active"], {})

    def test_o_laco_continua_podendo_limpar(self):
        with _tf.TemporaryDirectory() as d:
            laco = Store(Path(d), "demo")
            laco.set_active(task="T-1", phase="builder"); laco.set_active()
            self.assertEqual(json.loads(laco.status_file.read_text())["active"], {})


if __name__ == "__main__":
    unittest.main()
