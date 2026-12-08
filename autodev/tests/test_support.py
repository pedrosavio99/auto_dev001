"""Testes do bloqueador de looping e agente de suporte (`autodev/workflow/support.py`)."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from autodev.core.project import Project
from autodev.core.store import FAILED, PENDING, Store


class SupportUnitTest(unittest.TestCase):
    def test_should_intervene_ignores_empty_or_distinct_errors(self):
        from autodev.workflow.support import should_intervene

        self.assertIsNone(should_intervene([]))
        self.assertIsNone(should_intervene(["erro A", "erro B"]))

    def test_should_intervene_triggers_on_base_suite_or_repeated_error(self):
        from autodev.workflow.support import should_intervene

        self.assertIsNotNone(should_intervene(["A suíte base JÁ FALHA antes da tarefa"]))
        self.assertIsNotNone(should_intervene(["sem progresso: 5 ciclos"]))
        self.assertIsNotNone(should_intervene(["laço detectado: pytest"]))
        self.assertIsNotNone(should_intervene(["AssertionError: 1 != 2 (linha 10)", "AssertionError: 1 != 2 (linha 22)"]))

    def test_advise_returns_pause_for_base_suite_and_never_leaks_secrets(self):
        from autodev.workflow.support import advise

        res = advise(
            {"id": "T-001", "title": "Teste"},
            [],
            "A suíte base JÁ FALHA antes da tarefa (freellmapi-1234567890abcdef)",
        )
        self.assertEqual(res["action"], "pause")
        self.assertNotIn("freellmapi-1234567890abcdef", res["message"])
        self.assertTrue(res["message"])

    def test_advise_falls_back_when_ask_fn_raises(self):
        from autodev.workflow.support import advise

        def boom(*_a, **_kw):
            raise RuntimeError("offline")

        res = advise({"id": "T-001", "title": "Teste"}, [], "erro repetido", ask_fn=boom)
        self.assertIn(res["action"], ("hint", "escalate", "pause"))
        self.assertTrue(res["message"])

    def test_make_ask_fn_classifies_error_via_llm_and_redacts_secrets(self):
        from autodev.workflow.support import advise, make_ask_fn

        def fake_ask(_proj, _store, _agent, prompt, label, validator, tries=1):
            self.assertEqual(label, "support")
            data = {"action": "hint", "category": "contrato", "message": "Importar função exata sem freellmapi-abcdef1234567890"}
            self.assertEqual(validator(data), [])
            return data, []

        ask_fn = make_ask_fn(None, None, None, fake_ask)
        res = advise({"id": "T-001", "title": "Teste"}, [], "ImportError: x", ask_fn=ask_fn)
        self.assertEqual(res["action"], "hint")
        self.assertIn("[contrato]", res["message"])
        self.assertNotIn("freellmapi-abcdef1234567890", res["message"])

    def test_runner_fail_does_not_requeue_base_suite_failure_even_with_403_in_output(self):
        from autodev.workflow.runner import Runner

        with TemporaryDirectory() as tmp:
            repo = Path(tmp) / "proj"
            repo.mkdir()
            import subprocess
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            (repo / "README.md").write_text("hi\n")
            (repo / "autodev.json").write_text('{"name": "proj"}\n')
            subprocess.run(["git", "add", "README.md", "autodev.json"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

            p = Project(repo)
            st = Store(p.state_dir, p.name)
            st._save([{"id": "T-001", "kind": "build", "status": "running", "title": "Teste", "replans": 2}])
            r = Runner(p, log=lambda *_a: None)
            r._fail(st.get("T-001"), "A suíte base JÁ FALHA antes da tarefa (583/588).\nHTTPError 403: Forbidden")
            self.assertEqual(st.get("T-001")["status"], FAILED)
            self.assertTrue(getattr(r, "_halt_loop", False))


if __name__ == "__main__":
    unittest.main()
