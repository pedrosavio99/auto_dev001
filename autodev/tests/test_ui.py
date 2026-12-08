"""Interface: sem emojis (ícones SVG), todo ícone/elemento usado existe, JS válido, widgets imutáveis presentes e,
quando há Playwright, a tela carrega sem erro e o orquestrador responde de verdade."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.core.project import Project
from autodev.app import server as appserver
from autodev.tests import uisrc

HTML = uisrc.source()
JS = uisrc.js()
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿←-⇿⏩-⏿＋⬆]")


class UiStaticTest(unittest.TestCase):
    def test_sem_emojis_nem_setas_de_texto(self):
        self.assertEqual(sorted(set(EMOJI.findall(HTML))), [])          # tudo é ícone SVG

    def test_todo_icone_usado_existe_no_sprite(self):
        sprite = set(re.findall(r'<symbol id="i-([\w-]+)"', HTML))
        self.assertTrue(sprite)
        used = {}
        def add(rx, src, grp=1):
            for m in re.finditer(rx, src):
                used[m.group(grp)] = rx
        add(r'\bic\("([\w-]+)"', JS); add(r'href="#i-([\w-]+)"', HTML)
        for fn in ("setSend", "chipEl", "emptyBox", "h2"):
            add(fn + r'\("([\w-]+)"', JS)
        add(r'iconRow\("[\w ]+",\s*"([\w-]+)"', JS); add(r'btn\("[^"]*",\s*"([\w-]+)"', JS)
        add(r'icn = "([\w-]+)"', JS); add(r'\[\["([a-z][\w-]*)"', JS);
        missing = sorted(k for k in used if k not in sprite)
        self.assertEqual(missing, [])

    def test_todo_id_buscado_no_js_existe_no_html(self):
        ids = set(re.findall(r'id="([\w-]+)"', HTML))
        wanted = set(re.findall(r'\$\("([\w-]+)"\)', JS))
        dynamic = {"fslist", "foldrow"}                                           # criado em tempo de execução
        self.assertEqual(sorted(wanted - ids - dynamic), [])

    def test_widgets_imutaveis_e_ganchos_preservados(self):
        self.assertIn('<script src="/autodev-feedback.js" data-autodev-feedback></script>', HTML)
        for hook in ("/api/ui-error", "window.AUTODEV_STATE", "?shot", "/api/slow"):
            self.assertTrue(hook.lstrip("?") in HTML or hook in HTML, hook)

    @unittest.skipUnless(shutil.which("node"), "node indisponível")
    def test_js_sintaxe_valida(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "ui.js"; f.write_text(JS)
            r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


try:
    from playwright.sync_api import sync_playwright
    _pw = sync_playwright().start(); _b = _pw.firefox.launch(); _b.close(); _pw.stop(); SKIP = ""
except Exception as e:          # noqa
    SKIP = str(e)[:80]


@unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
class UiBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp()); cls.old = _os.environ.get("AUTODEV_HOME"); _os.environ["AUTODEV_HOME"] = str(cls.tmp / "home")
        root = cls.tmp / "root"; (root / "projetos").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        for n in ("um", "dois"):
            Project.init(root / "projetos" / n)
        from autodev.core.store import Store                                # "um": 9 tarefas concluídas + 1 falha, com eventos reais
        pu = Project(root / "projetos" / "um"); st = Store(pu.state_dir, pu.name)
        for i in range(1, 11):
            tid = f"T-{i:03d}"; ok = i < 10
            st.add({"id": tid, "title": f"Tarefa {i} do editor", "goal": "g", "kind": "build", "files": ["src/x.py"], "test_file": "tests/t.py", "spec": ["a"], "status": "done" if ok else "failed", "error": None if ok else "suíte ainda falha"})
            st.event("task_start", task=tid, title=f"Tarefa {i} do editor"); st.event("suite_base", line="12 testes")
            st.event("agent_turn", task=tid, phase="builder", model="gemini-3.8-flash-high", ok=True, seconds=1.0, tokens=1_000_000, error="")
            st.event("task_done", task=tid, commit="abc1234", tests="12 verdes") if ok else st.event("task_failed", task=tid, reason="suíte ainda falha depois de 3 tentativas")
        cls.h = appserver.Harness(root)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(cls.h)); cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        cls.pw = sync_playwright().start(); cls.b = cls.pw.firefox.launch()

    @classmethod
    def tearDownClass(cls):
        cls.b.close(); cls.pw.stop(); cls.srv.shutdown(); cls.srv.server_close()
        if cls.old is None: _os.environ.pop("AUTODEV_HOME", None)
        else: _os.environ["AUTODEV_HOME"] = cls.old

    def test_carrega_sem_erros_e_orquestrador_mostra_os_projetos(self):
        pg = self.b.new_page(viewport={"width": 1300, "height": 800}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(self.url); pg.wait_for_selector(".folder", timeout=8000)
        self.assertEqual(pg.locator(".folder").count(), 2)
        self.assertGreater(pg.locator("svg.i").count(), 10)             # ícones renderizados
        pg.click("#navOrch"); pg.wait_for_selector(".pcard", timeout=8000)
        self.assertEqual(pg.locator(".pcard").count(), 2)
        self.assertEqual(pg.inner_text("#omax"), "2")
        pg.click("#oplus"); pg.wait_for_function("document.getElementById('omax').textContent==='3'", timeout=5000)
        self.assertEqual(json.loads((Path(_os.environ["AUTODEV_HOME"]) / "orchestrator.json").read_text())["max_parallel"], 3)
        pg.click("#omin"); pg.click("#navProj"); pg.wait_for_selector("#live", state="visible")
        self.assertTrue(pg.is_visible("#live")); self.assertTrue(pg.is_visible("#side"))
        pg.wait_for_selector(".trow .teng .chipm", state="attached", timeout=8000)                    # cada tarefa mostra o modelo e os tokens que gastou
        chip = pg.locator(".trow .teng .chipm").first.inner_text(); self.assertIn("Gemini 3.8 Flash (High)", chip); self.assertIn("1M tokens", chip)
        pg.click('.folder:has-text("um")'); pg.wait_for_selector(".trow:not(.fold)", timeout=8000)
        pg.wait_for_function("document.querySelectorAll('.trow').length>=10", timeout=8000)
        self.assertIn("Tarefas", pg.inner_text("#lprog")); self.assertIn("9", pg.inner_text("#lprog"))
        self.assertEqual(pg.locator(".trow.fold").count(), 3)                                    # só as 6 concluídas mais recentes aparecem
        self.assertTrue(pg.is_visible("#foldrow")); self.assertIn("suíte ainda falha", pg.inner_text(".trow[data-s=fail] .tfail"))
        self.assertGreater(pg.locator(".chip.minor").count(), 0)
        self.assertFalse(pg.locator(".chip.minor").first.is_visible())                           # eventos menores escondidos no Resumo
        pg.click("#segT"); self.assertTrue(pg.locator(".chip.minor").first.is_visible())         # ...e visíveis no Detalhado
        self.assertTrue(pg.evaluate("document.body.classList.contains('techon')"))
        pg.click("#segS"); self.assertFalse(pg.evaluate("document.body.classList.contains('techon')"))
        pg.click("#foldrow"); self.assertEqual(pg.locator(".trow.fold").count(), 0)             # mostrar todas
        self.assertTrue(pg.is_hidden("#lmore")); pg.click("#lmin"); self.assertTrue(pg.is_visible("#lmore"));
        self.assertTrue(pg.is_visible("#alng")); pg.keyboard.press("Escape"); self.assertTrue(pg.is_hidden("#lmore"))              # detalhes em popover
        self.assertLess(pg.evaluate("document.getElementById('top').getBoundingClientRect().height"), 70)                         # painel cabe na barra
        pg.click("#bhelp"); self.assertIn("Como ler esta tela", pg.inner_text("#dlgbody")); pg.keyboard.press("Escape")
        pg.wait_for_function("document.getElementById('usage').hidden===false", timeout=8000)
        self.assertEqual(pg.inner_text("#uval"), "10M"); self.assertIn("Gemini 10M", pg.inner_text("#ulab"))        # barra sutil do uso semanal
        pg.click("#usage"); self.assertIn("por modelo", pg.inner_text("#dlgbody").lower()); self.assertIn("3.8 Flash (High)", pg.inner_text("#dlgbody"))
        pg.click("#dlgbody summary"); pg.fill("#dlgbody input", "40000000"); pg.click("#dlgbody button:has-text('Salvar')")
        pg.wait_for_function("document.getElementById('ulab').textContent.includes('25%')", timeout=8000)         # com limite vira porcentagem
        pg.wait_for_selector("#credits .chead", timeout=8000); self.assertRegex(pg.inner_text("#credits .chead"), r"\d+ de \d+ prontos?") if pg.is_visible("#credits") else None
        home = Path(_os.environ["AUTODEV_HOME"])
        cfg = lambda f: json.loads((home / f).read_text())
        body = lambda: pg.inner_text("#pbody")
        go = lambda p: pg.click(f'.pnav[data-p="{p}"]')
        sw = lambda txt: pg.locator("#pbody .srow", has_text=txt).locator(".switch")
        on = lambda txt: "[...document.querySelectorAll('#pbody .srow')].find(r => r.textContent.includes('%s')).querySelector('.switch').classList.contains('on')" % txt
        def add(text, pane_keys=None):
            go("geral"); pg.fill("#pbody textarea", text); pg.click("#pbody button:has-text('Adicionar chaves')")
            pg.wait_for_function("document.querySelector('#pbody textarea').value === ''", timeout=8000)
        pg.click("#beng"); pg.wait_for_selector("#pbody .ecard")                                          # janela de ajustes: visão geral
        self.assertEqual(pg.locator("#pbody .ecard").count(), 5); self.assertEqual(pg.locator(".pnav").count(), 7)        # Claude, DeepSeek, SenseNova, OpenRouter, Groq
        pg.wait_for_selector("#pbody .pingbox"); self.assertIn("verificação de cota", body().lower()); self.assertTrue(pg.locator("#pbody button:has-text('Verificar agora')").is_visible())
        add("gsk_" + "Z" * 24 + " gsk_" + "Y" * 24)
        go("groq"); pg.wait_for_selector("#pbody .krow"); self.assertEqual(pg.locator("#pbody .krow").count(), 2); self.assertNotIn("Z" * 24, body())   # só o final da chave
        add("sk-" + "Q" * 30 + "\nsk-" + "R" * 30)                                                        # a MESMA caixa aceita o SenseNova
        self.assertIn("Gemini, depois SenseNova (2 chaves).", body())
        go("sense"); self.assertEqual(pg.locator("#pbody .prov.sense").count(), 2); self.assertEqual(pg.locator("#pbody .pool").count(), 4)
        self.assertNotIn("Q" * 30, body()); self.assertTrue(pg.evaluate(on("Usar o SenseNova")))          # ligou sozinho ao colar a primeira chave
        sw("Na frente").click(); pg.wait_for_function(on("Na frente"), timeout=8000)
        sn = cfg("sensenova.json"); self.assertEqual((sn["enabled"], sn["use"], len(sn["keys"])), (True, "primary", 2))
        add("sk-" + "0123456789abcdef" * 2)                                                               # sk- + 32 hex minúsculos = DeepSeek
        self.assertIn("DeepSeek (principal), depois Gemini, depois SenseNova (2 chaves).", body())
        go("deepseek"); self.assertEqual(pg.locator("#pbody .prov.deepseek").count(), 1); self.assertNotIn("0123456789abcdef" * 2, body())
        self.assertIn("saldo", body().lower()); self.assertTrue(pg.evaluate(on("Usar o DeepSeek")))
        self.assertNotIn("Usar o Gemini", body())                                                          # não há mais interruptor do Gemini
        go("geral"); pg.click("#pbody button:has-text('Desligar')")                                        # só aparece enquanto a opção antiga está ligada
        pg.wait_for_function("!document.querySelector('#pbody').innerText.includes('Gemini')", timeout=8000); self.assertIn("DeepSeek (principal), depois SenseNova", body())
        go("claude"); self.assertFalse(pg.evaluate(on("Usar o Claude")))                                   # desligado por padrão: zero Claude
        self.assertIn("minha assinatura", body().lower())
        sw("Usar o Claude").click(); pg.wait_for_function(on("Usar o Claude"), timeout=8000)
        pg.wait_for_selector("#pbody .cbar"); self.assertIn("mil tokens por dia", body())
        pg.click("#pbody .seg button:has-text('Forte')"); pg.wait_for_function("document.querySelector('#pbody .seg button.on').textContent === 'Forte'", timeout=8000)
        self.assertEqual(cfg("claude.json"), {"enabled": True, "mode": "forte", "daily_cap": 1200000})
        pg.click("#pbody .seg button:has-text('Chave de API')"); pg.wait_for_selector("#pbody input[type=password]")  # campo para colar a chave
        key = "sk-ant-api03-" + "k9" * 30
        pg.fill("#pbody input[type=password]", key); pg.click("#pbody button:has-text('Salvar chave')")
        pg.wait_for_selector("#pbody button:has-text('Remover')", timeout=8000)
        self.assertEqual(cfg("anthropic.json"), {"auth": "api", "key": key}); self.assertNotIn(key, pg.content())
        go("groq"); sw("Usar o Groq").click(); pg.wait_for_function(on("Usar o Groq"), timeout=8000)
        go("exec"); sw("sem parar").click(); pg.wait_for_function(on("sem parar"), timeout=8000)
        self.assertEqual(cfg("run.json"), {"unlimited": True, "gemini": False})
        self.assertTrue(cfg("groq.json")["enabled"])
        self.assertEqual(pg.locator("#eng").count(), 1)                                                   # barra "motor ao vivo" existe (aparece só trabalhando)
        pg.keyboard.press("Escape"); self.assertTrue(pg.is_hidden("#prefs"))
        self.assertIn("pendência", pg.inner_text("#attn")); pg.click("#bmore"); self.assertTrue(pg.is_visible("#menu"))
        self.assertEqual(errs, [])
        pg.close()


if __name__ == "__main__":
    unittest.main()
