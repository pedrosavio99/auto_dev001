"""Testes da esteira de etapas (`autodev/workflow/pipeline.py`): Planejador -> Testador -> Construtor -> Conferente, com o que está travado e por quê."""
import unittest

from autodev.workflow import pipeline

NOW = 1_000_000.0


def ev(kind, **f):
    return {"kind": kind, **f}


def turn(task, ok, tokens=100, error="", phase="builder"):
    return ev("agent_turn", task=task, phase=phase, ok=ok, tokens=tokens, error=error)


def by_id(state):
    return {s["id"]: s for s in state["stages"]}


class PipelineStagesTest(unittest.TestCase):
    def test_ordem_e_rotulos_da_esteira(self):
        self.assertEqual(
            pipeline.STAGES,
            (("plan", "Planejador"), ("tester", "Testador"), ("builder", "Construtor"), ("assess", "Conferente")),
        )

    def test_sem_nada_ativo_todas_as_etapas_estao_pendentes(self):
        st = pipeline.pipeline_state({}, [], NOW)
        self.assertEqual([s["status"] for s in st["stages"]], ["pending"] * 4)
        self.assertEqual(st["support"], {"active": False, "reason": "", "action": ""})
        self.assertEqual(st["task"], "")
        self.assertEqual(st["tok_task"], 0)

    def test_cada_etapa_traz_as_chaves_pedidas(self):
        st = pipeline.pipeline_state({"phase": "tester", "task": "T-1", "model": "m", "since": NOW - 5}, [], NOW)
        for s in st["stages"]:
            self.assertEqual(set(s), {"id", "label", "status", "model", "elapsed_s", "reason"})

    def test_fase_mapeia_para_etapa_e_marca_as_anteriores_como_feitas(self):
        cases = {
            "plan_turn": "plan", "plan": "plan",
            "tester": "tester",
            "builder": "builder", "repairer": "builder", "researcher": "builder",
            "assess_turn": "assess", "assess": "assess",
        }
        for phase, expected in cases.items():
            with self.subTest(phase=phase):
                st = pipeline.pipeline_state({"phase": phase, "since": NOW - 3, "model": "m"}, [], NOW)
                ids = [s["id"] for s in st["stages"]]
                cur = ids.index(expected)
                statuses = [s["status"] for s in st["stages"]]
                self.assertEqual(statuses[cur], "active")
                self.assertEqual(statuses[:cur], ["done"] * cur)
                self.assertEqual(statuses[cur + 1:], ["pending"] * (3 - cur))

    def test_etapa_ativa_leva_modelo_e_cronometro(self):
        st = pipeline.pipeline_state({"phase": "builder", "model": "deepseek:flash", "since": NOW - 42}, [], NOW)
        cur = by_id(st)["builder"]
        self.assertEqual(cur["model"], "deepseek:flash")
        self.assertEqual(cur["elapsed_s"], 42)
        self.assertEqual(by_id(st)["plan"]["elapsed_s"], 0)

    def test_fase_desconhecida_nao_marca_nada_como_ativo(self):
        st = pipeline.pipeline_state({"phase": "triage_turn", "since": NOW}, [], NOW)
        self.assertEqual([s["status"] for s in st["stages"]], ["pending"] * 4)


class PipelineStallTest(unittest.TestCase):
    def test_cota_marca_travado_com_motivo_em_uma_linha(self):
        st = pipeline.pipeline_state({"phase": "builder", "since": NOW - 9, "cota": {"msg": "Groq sem cota\nvolta em 60s"}}, [], NOW)
        cur = by_id(st)["builder"]
        self.assertEqual(cur["status"], "stalled")
        self.assertNotIn("\n", cur["reason"])
        self.assertIn("Groq sem cota", cur["reason"])
        self.assertEqual(st["support"]["active"], True)
        self.assertEqual(st["support"]["reason"], cur["reason"])
        self.assertTrue(st["support"]["action"])

    def test_silencio_acima_do_limite_marca_travado(self):
        st = pipeline.pipeline_state({"phase": "tester", "since": NOW - 400, "last_live": NOW - 300}, [], NOW, stall_seconds=120)
        self.assertEqual(by_id(st)["tester"]["status"], "stalled")
        self.assertIn("300", by_id(st)["tester"]["reason"])
        self.assertTrue(st["support"]["active"])

    def test_silencio_dentro_do_limite_continua_ativo(self):
        st = pipeline.pipeline_state({"phase": "tester", "since": NOW - 400, "last_live": NOW - 30}, [], NOW, stall_seconds=120)
        self.assertEqual(by_id(st)["tester"]["status"], "active")
        self.assertFalse(st["support"]["active"])
        self.assertEqual(st["support"]["reason"], "")

    def test_dois_turnos_seguidos_com_falha_na_tarefa_marcam_travado(self):
        events = [turn("T-7", True), turn("T-7", False, error="AssertionError: 1 != 2"), turn("T-7", False, error="AssertionError: 1 != 2")]
        st = pipeline.pipeline_state({"phase": "builder", "task": "T-7", "since": NOW}, events, NOW)
        self.assertEqual(by_id(st)["builder"]["status"], "stalled")
        self.assertIn("AssertionError", by_id(st)["builder"]["reason"])
        self.assertTrue(st["support"]["active"])

    def test_so_um_turno_falho_nao_basta(self):
        events = [turn("T-7", False, error="erro"), turn("T-7", True)]
        st = pipeline.pipeline_state({"phase": "builder", "task": "T-7", "since": NOW}, events, NOW)
        self.assertEqual(by_id(st)["builder"]["status"], "active")
        self.assertFalse(st["support"]["active"])

    def test_falhas_de_outra_tarefa_nao_contam(self):
        events = [turn("T-1", False, error="x"), turn("T-1", False, error="x")]
        st = pipeline.pipeline_state({"phase": "builder", "task": "T-7", "since": NOW}, events, NOW)
        self.assertEqual(by_id(st)["builder"]["status"], "active")

    def test_sem_etapa_ativa_nao_ha_travamento(self):
        st = pipeline.pipeline_state({"cota": {"msg": "x"}}, [], NOW)
        self.assertEqual([s["status"] for s in st["stages"]], ["pending"] * 4)
        self.assertFalse(st["support"]["active"])


class PipelineTaskTest(unittest.TestCase):
    def test_tarefa_e_tokens_somados_so_da_tarefa_ativa(self):
        events = [turn("T-7", True, tokens=300), turn("T-7", True, tokens=200), turn("T-9", True, tokens=999), ev("task_done", task="T-7")]
        st = pipeline.pipeline_state({"phase": "builder", "task": "T-7", "since": NOW}, events, NOW)
        self.assertEqual(st["task"], "T-7")
        self.assertEqual(st["tok_task"], 500)


if __name__ == "__main__":
    unittest.main()
