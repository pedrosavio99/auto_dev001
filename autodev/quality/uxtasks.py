"""ROTINA DE UX: da medição à tarefa, sem depender do gosto do modelo.

1. `plan`   — achado medido (uiquality + uxaudit) vira tarefa de conserto: título e conserto escritos aqui, teste de contrato escrito POR CÓDIGO
              (nasce vermelho, fica verde quando o defeito some), prioridade por gravidade, dedupe e teto (não inunda a fila, não insiste para sempre).
2. `enrich` — TODA tarefa que cria ou muda tela (planejada, de avaliação ou de triagem) recebe o bloco [UX] e os itens de spec de estados,
              espera e transição; a lógica de negócio não é tocada. Vale para projetos atuais e futuros (passa por `planner.enqueue`).
3. `due`/`mark` — a auditoria roda sozinha no começo de um projeto e a cada EVERY tarefas concluídas (o laço chama `Runner._ux_pass`)."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from autodev.core import heavy
from autodev.quality import uiquality, uxaudit

EVERY = 8                  # tarefas concluídas entre uma auditoria e a próxima
MAX_NEW = 3                # tarefas de UX novas por passada
MAX_TRIES = 3              # tarefas por tipo de achado antes de desistir (vai para triagem/dono)
UI_EXT = (".html", ".htm", ".css", ".svelte", ".vue", ".jsx", ".tsx")

# tipo -> (título, conserto, 2 itens de spec, peso: menor passa na frente)
REMEDY: Dict[str, Dict[str, Any]] = {
    "sem_indicador_de_espera": {"title": "dar feedback de espera nas ações lentas", "w": 10,
        "fix": "Toda ação que espera o servidor mostra espera NO CLIQUE: botão ocupado (aria-busy), esqueleto no lugar da lista, texto 'Salvando...'. O `autodev-ui.js` já cobre `fetch` disparado por botão; garanta que ele está carregado em todas as páginas e que o código do produto usa fetch (ou chame `AutodevUI.busy(botao, promessa)`). Ao terminar: confirme com `AutodevUI.toast('Salvo')` e, se falhar, mostre a mensagem real perto do campo.",
        "spec": ["clicar numa ação lenta marca o botão como ocupado (aria-busy) em até 150 ms e impede enviar duas vezes", "ao terminar o botão volta ao normal e o resultado é confirmado ou o erro real aparece"]},
    "troca_abrupta": {"title": "animar a troca de abas/telas/listas", "w": 60,
        "fix": "Troca de conteúdo nunca 'pisca': use transição curta de 150 a 250 ms. Conteúdo novo ganha `ui-enter` (ou o `autodev-ui.js` faz sozinho quando aparece por ação do usuário: confira que o script está carregado e que o painel é escondido por `hidden`/classe, não removido e recriado sem animação). Para troca grande use `AutodevUI.transition(() => trocar())`. Anime só opacity/transform.",
        "spec": ["trocar de aba/tela inicia uma animação ou transição visível (150-250 ms)", "nenhum conteúdo aparece de forma seca; com prefers-reduced-motion não há animação"]},
    "sem_transicao": {"title": "dar transição aos controles", "w": 70,
        "fix": "Todo botão, link e campo muda de estado com transição de 120 ms (cor, borda, sombra). Carregue `autodev-ui.css` ANTES do CSS do produto (já faz isso com especificidade zero) e remova `transition:none`/`all` quebrados do CSS do produto.",
        "spec": ["os controles principais têm transition-duration maior que zero", "hover, pressionado e foco mudam a aparência de forma suave"]},
    "sem_hover": {"title": "dar estado de hover aos controles clicáveis", "w": 70,
        "fix": "Todo elemento clicável muda ao passar o mouse (cor de fundo, borda ou sombra) e tem `cursor:pointer`. A base `autodev-ui.css` já dá hover aos controles sem estilo próprio; para os estilizados pelo produto, adicione `:hover` no CSS dele.",
        "spec": ["botões, abas e links mudam de aparência no hover", "o cursor é pointer em tudo que é clicável"]},
    "sem_foco_visivel": {"title": "mostrar o foco do teclado", "w": 15,
        "fix": "Quem navega com Tab precisa ver onde está: remova `outline:none` sem alternativa e use `:focus-visible` com anel de 2-3 px na cor de destaque. A base `autodev-ui.css` já faz isso; o CSS do produto não pode desfazer.",
        "spec": ["Tab percorre os controles em ordem lógica", "cada controle focado tem contorno ou sombra visível"]},
    "layout_salta": {"title": "estabilizar o layout durante o carregamento", "w": 50,
        "fix": "Nada pode empurrar o conteúdo depois que a página aparece: reserve altura mínima para imagens (width/height ou aspect-ratio), banners, listas e áreas carregadas por fetch (esqueleto `ui-skeleton` com a mesma altura).",
        "spec": ["o deslocamento de layout acumulado fica abaixo de 0,1", "áreas carregadas depois já têm o espaço reservado"]},
    "resposta_lenta": {"title": "responder ao clique em até 100 ms", "w": 55,
        "fix": "A reação visível ao clique (estado pressionado, abrir painel, trocar aba) não pode esperar rede nem trabalho pesado: reaja primeiro (otimista) e confirme depois.",
        "spec": ["a primeira mudança visível acontece em até 100 ms depois do clique", "trabalho pesado sai do caminho do clique"]},
    "tipo_de_campo": {"title": "usar o tipo certo nos campos", "w": 65,
        "fix": "Campo de e-mail usa type=\"email\", senha type=\"password\", telefone type=\"tel\", endereço web type=\"url\" (teclado certo no celular e validação do navegador), com autocomplete adequado.",
        "spec": ["e-mail, senha, telefone e url usam o type correto", "cada campo tem rótulo e autocomplete apropriado"]},
    "form_sem_validacao": {"title": "validar o formulário antes de enviar vazio", "w": 55,
        "fix": "Campos obrigatórios têm `required`; ao tentar enviar incompleto, a mensagem aparece AO LADO do campo (`ui-alert err` ou texto pequeno em vermelho com aria-live) em linguagem humana, o foco vai para o primeiro erro e o que a pessoa digitou é mantido.",
        "spec": ["enviar vazio não dispara requisição e mostra o que falta ao lado de cada campo", "o foco vai para o primeiro campo com erro e o texto digitado é preservado"]},
    "nav_sem_posicao": {"title": "marcar a página atual na navegação", "w": 60,
        "fix": "O item da navegação da página/aba atual tem `aria-current=\"page\"` (ou aria-selected) e estilo de ativo (cor, peso, sublinhado) diferente dos outros.",
        "spec": ["exatamente um item da navegação está marcado como atual", "o item atual tem aparência distinta"]},
    "tela_densa": {"title": "reduzir a densidade da tela", "w": 75,
        "fix": "Mostre primeiro o essencial: agrupe em cartões com título, recolha o secundário em abas ou `details`, deixe uma ação principal clara. Menos de ~25 controles visíveis ao mesmo tempo.",
        "spec": ["a primeira tela tem uma ação principal evidente", "ações secundárias ficam recolhidas ou discretas"]},
    "muitos_botoes_principais": {"title": "criar hierarquia entre os botões", "w": 70,
        "fix": "Um único botão principal por tela (preenchido, `ui-btn primary`); os demais com borda ou só texto (`ui-btn`). Ações destrutivas em vermelho só quando confirmadas.",
        "spec": ["existe no máximo um botão preenchido por tela", "ações secundárias têm aparência discreta"]},
    "identidade_generica": {"title": "dar identidade visual própria ao produto", "w": 80,
        "fix": "Defina no CSS do produto (depois de `autodev-ui.css`) `:root{--ui-accent:...;--ui-font:...;--ui-radius:...}` coerentes com o tema do produto (cor de marca, fonte, raio); títulos com hierarquia clara e um detalhe de marca (ícone SVG/ilustração).",
        "spec": ["--ui-accent, --ui-font e --ui-radius são definidos pelo produto", "a cor de destaque não é o azul padrão da base"]},
    "scroll_travando": {"title": "destravar a rolagem", "w": 75,
        "fix": "Reduza sombras e filtros pesados, imagens sem tamanho e reflow a cada rolagem (use `content-visibility:auto` em listas longas, `will-change` com parcimônia).",
        "spec": ["a rolagem não tem quadros acima de 64 ms", "listas longas usam content-visibility ou paginação"]},
    "titulos_repetidos": {"title": "dar um título próprio a cada página", "w": 85,
        "fix": "Cada página tem `<title>` único no formato 'Página — Produto'.",
        "spec": ["cada página tem um title distinto", "o title descreve a página atual"]},
    "controle_cru": {"title": "estilizar botões e campos crus do navegador", "w": 20,
        "fix": "Nenhum botão/select/input/textarea com o visual padrão do navegador: use `ui-btn`/`ui-field` ou estilize de verdade (borda, raio, espaçamento, cor, hover). A base `autodev-ui.css` estiliza controles crus automaticamente quando carregada antes do CSS do produto.",
        "spec": ["nenhum controle visível tem o estilo padrão do navegador", "botões e campos seguem o mesmo padrão visual"]},
    "overflow_horizontal": {"title": "eliminar a rolagem horizontal no celular", "w": 20,
        "fix": "A página cabe de 390 a 1280 px sem rolagem horizontal: nada com largura fixa maior que a tela; grid/flex com `min-width:0`, `flex-wrap`, `max-width:100%`; menus largos viram rolagem interna ou menu recolhível.",
        "spec": ["em 390 px a largura do documento é igual à da janela", "nenhum elemento ultrapassa a borda direita da tela"]},
    "alvo_pequeno": {"title": "aumentar os alvos de toque", "w": 70,
        "fix": "Botões, abas e links clicáveis com altura mínima de 40 px (padding), com espaço entre eles.",
        "spec": ["alvos clicáveis têm pelo menos 32 px de altura no celular", "há espaço entre alvos vizinhos"]},
    "texto_quebrado": {"title": "corrigir textos quebrados palavra por palavra", "w": 65,
        "fix": "Rótulos de botão/aba ficam em UMA linha (`white-space:nowrap`) ou ganham largura (`flex:1 1 auto`, `min-width`); abas que não cabem rolam na horizontal dentro do próprio contêiner.",
        "spec": ["nenhum rótulo curto quebra em 3 ou mais linhas", "abas e botões mantêm o texto legível no celular"]},
    "carregando_preso": {"title": "tirar o 'Carregando...' que não sai", "w": 40,
        "fix": "O texto de carregamento só existe enquanto carrega: ao chegar o dado ele é removido (ou trocado pelo conteúdo/estado vazio/erro). Prefira `ui-skeleton`.",
        "spec": ["depois de carregar, nenhum 'Carregando...' permanece", "falha de carga mostra erro com opção de tentar de novo"]},
    "contraste_baixo": {"title": "corrigir contraste de texto", "w": 60,
        "fix": "Texto com contraste mínimo 4,5:1 (3:1 se grande) sobre o fundo: escureça o texto ou clareie o fundo; nada de cinza claro sobre branco.",
        "spec": ["todo texto atinge contraste 4,5:1 (3:1 se grande)", "texto secundário continua legível"]},
    "sem_meta_viewport": {"title": "declarar o viewport", "w": 80, "fix": "Adicione `<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">` no <head> de toda página.",
        "spec": ["toda página tem meta viewport", "no celular a página não aparece minúscula"]},
    "sem_titulo": {"title": "dar <title> às páginas", "w": 80, "fix": "Toda página tem `<title>` descritivo.", "spec": ["toda página tem title", "o title descreve a página"]},
    "sem_lang": {"title": "declarar o idioma da página", "w": 85, "fix": "`<html lang=\"pt-BR\">` em toda página.", "spec": ["toda página declara lang", "o idioma corresponde ao texto"]},
    "campo_sem_rotulo": {"title": "rotular os campos", "w": 65, "fix": "Todo input/select/textarea tem `<label for>` ou aria-label.", "spec": ["todo campo tem rótulo associado", "o rótulo diz o que digitar"]},
    "imagem_sem_alt": {"title": "descrever as imagens (alt)", "w": 85, "fix": "Toda `<img>` tem alt descritivo (ou alt=\"\" se decorativa).", "spec": ["toda imagem tem alt", "imagens decorativas têm alt vazio"]},
}

UX_BLOCK = ("\n\n[UX] Esta tarefa mexe em tela. Entregue a tela COMPLETA, não só o caminho feliz: (1) uma ação principal óbvia; (2) estado de espera (botão ocupado/esqueleto), "
            "estado vazio (diz o que fazer) e estado de erro (mensagem real); (3) transição curta (150-250 ms) ao trocar conteúdo; (4) foco e hover visíveis; "
            "(5) texto humano, sem jargão. Use `autodev-ui.css`/`autodev-ui.js` (classes ui-*, AutodevUI.toast/busy/transition).")
UX_SPEC = ["a tela mostra estado vazio (o que fazer), de espera e de erro (mensagem real)", "trocar de conteúdo tem transição de 150 a 250 ms, sem piscar"]


def touches_ui(files) -> bool:
    fl = [str(f).lower().replace("\\", "/") for f in (files or [])]
    return any(f.endswith(UI_EXT) or f.startswith(("public/", "static/", "www/")) or "/public/" in f or "/static/" in f for f in fl)


def enrich(task: Dict[str, Any]) -> Dict[str, Any]:
    """Tarefa de tela ganha o bloco [UX] e itens de spec (idempotente; não mexe em tarefa de lógica nem em tarefa que já é de UX)."""
    if task.get("kind", "build") != "build" or not touches_ui(task.get("files")):
        return task
    if str(task.get("origin", "")).startswith(("ux:", "invariant:")) or "[UX]" in str(task.get("goal", "")):
        return task
    task["goal"] = str(task.get("goal", "")) + UX_BLOCK
    spec = list(task.get("spec") or [])
    low = " ".join(spec).lower()
    if "vazio" not in low:
        spec.append(UX_SPEC[0])
    if "transição" not in low and "transicao" not in low:
        spec.append(UX_SPEC[1])
    task["spec"] = spec
    task["ux"] = True
    return task


# ---------------------------------------------------------------------------------------------------------- geração
def _web(p) -> str:
    return (p.cfg.get("product") or {}).get("web_dir", "public")


def _page_file(p, page: str) -> Optional[str]:
    web = _web(p)
    name = "index.html" if page in ("/", "") else page.lstrip("/")
    for cand in (name, name + ".html"):
        f = p.dir / web / cand
        if f.is_file():
            return (Path(web) / cand).as_posix().lstrip("./")
    return None


def _assets(p, page_file: str) -> List[str]:
    """CSS/JS locais que a página usa (onde o conserto costuma estar)."""
    try:
        txt = (p.dir / page_file).read_text(errors="ignore")
    except OSError:
        return []
    web = _web(p)
    out: List[str] = []
    for m in re.finditer(r"""(?:href|src)=["']([^"'#?]+\.(?:css|js))["']""", txt, re.I):
        ref = m.group(1)
        if ref.startswith(("http", "//")) or "autodev-" in ref:
            continue
        rel = (Path(web) / ref.lstrip("/")).as_posix() if ref.startswith("/") else (Path(page_file).parent / ref).as_posix()
        if (p.dir / rel).is_file() and rel not in out:
            out.append(rel)
    return out[:2]


def _pick_req(reqs: Optional[Dict[str, Any]], pages: List[str]) -> Optional[str]:
    items = [i for i in (reqs or {}).get("items", []) if i.get("status") != "substituido"]
    if not items:
        return None
    words = {w for pg in pages for w in re.findall(r"[a-zà-ú]{4,}", pg.lower())}

    def score(i):
        txt = (str(i.get("titulo", "")) + " " + str(i.get("cenario", ""))).lower()
        hit = sum(1 for w in words if w in txt)
        home = 1 if ("/" in pages and re.search(r"\b(home|inicial|página principal|tela principal|na home)\b", txt)) else 0
        return (hit + home, i.get("prioridade") == "core", i.get("status") != "atendido")
    return max(items, key=score)["id"]


def contract_fixture(p, kinds: List[str], pages: List[str], test_file: str) -> str:
    only, pg = ",".join(kinds), pages[0] if pages else "/"
    if str(p.cfg.get("test_file_cmd", "")).startswith("node"):
        return f"""// Contrato escrito pelo AutoDev (não edite): a experiência de uso medida num navegador real precisa ficar sem achados de {only}.
import {{ test }} from "node:test";
import assert from "node:assert/strict";
import {{ spawnSync }} from "node:child_process";
test("UX {only} em {pg}: nenhum achado medido", () => {{
  const eng = process.env.AUTODEV_ENGINE;
  assert.ok(eng, "AUTODEV_ENGINE ausente: rode pelo AutoDev");
  const r = spawnSync("python3", ["-m", "autodev.cli", "-C", ".", "ui", "--only", "{only}", "--page", "{pg}", "--json"],
    {{ encoding: "utf8", env: {{ ...process.env, PYTHONPATH: eng }}, timeout: 170000 }});
  const lines = (r.stdout || "").trim().split("\\n");
  let data; try {{ data = JSON.parse(lines[lines.length - 1]); }} catch (e) {{ assert.fail("sem resposta do autodev ui: " + (r.stderr || r.stdout).slice(-400)); }}
  assert.equal(data.erro || "", "", "não consegui medir: " + data.erro);
  assert.deepEqual(data.achados.map(a => `[${{a.kind}}] ${{a.page}}: ${{a.msg}}`), []);
}});
"""
    return f'''"""Contrato escrito pelo AutoDev (não edite): a experiência de uso medida num navegador real precisa ficar sem achados de {only}."""
import json
import os
import subprocess
import sys
import unittest


class UxContrato(unittest.TestCase):
    def test_nenhum_achado_medido_de_{re.sub(r"[^a-z0-9]+", "_", only.lower())}(self):
        eng = os.environ.get("AUTODEV_ENGINE")
        self.assertTrue(eng, "AUTODEV_ENGINE ausente: rode pelo AutoDev")
        r = subprocess.run([sys.executable, "-m", "autodev.cli", "-C", ".", "ui", "--only", "{only}", "--page", "{pg}", "--json"],
                           capture_output=True, text=True, timeout=170, env={{**os.environ, "PYTHONPATH": eng}})
        lines = (r.stdout or "").strip().splitlines()
        try:
            data = json.loads(lines[-1])
        except (IndexError, ValueError):
            self.fail("sem resposta do autodev ui: " + ((r.stderr or r.stdout)[-400:]))
        self.assertEqual(data.get("erro", ""), "", "não consegui medir: " + str(data.get("erro")))
        self.assertEqual([f"[{{a['kind']}}] {{a['page']}}: {{a['msg']}}" for a in data["achados"]], [])


if __name__ == "__main__":
    unittest.main()
'''


def _live_or_exhausted(store, kind: str) -> Optional[str]:
    mine = [t for t in store.tasks() if str(t.get("origin", "")) == f"ux:{kind}"]
    if any(t["status"] in ("pending", "running", "failed") for t in mine):
        return "na fila"
    if len(mine) >= MAX_TRIES:
        return "persistente"
    return None


def plan(p, findings: List[Dict[str, Any]], store, reqs: Optional[Dict[str, Any]] = None, max_new: int = MAX_NEW) -> List[Dict[str, Any]]:
    """Achados de UX -> especificações de tarefa (ainda não gravadas). Deduplica contra a fila e respeita o teto."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for f in findings or []:
        if f.get("kind") in REMEDY:
            by.setdefault(f["kind"], []).append(f)
    order = sorted(by, key=lambda k: (0 if any(x.get("severity") == "grave" for x in by[k]) else 1, REMEDY[k]["w"]))
    tdir = (p.cfg.get("test_dirs") or ["tests"])[0]
    node = str(p.cfg.get("test_file_cmd", "")).startswith("node")
    out: List[Dict[str, Any]] = []
    for kind in order:
        if len(out) >= max_new:
            break
        why = _live_or_exhausted(store, kind)
        if why == "persistente":
            store.event("ux_persistente", tipo=kind, motivo=f"{MAX_TRIES} tarefas e o achado continua")
            continue
        if why:
            continue
        r = REMEDY[kind]
        grave = any(x.get("severity") == "grave" for x in by[kind])
        pages = sorted({x.get("page", "/") for x in by[kind]})[:2]
        files: List[str] = []
        for pg in pages:
            pf = _page_file(p, pg) or _page_file(p, "/")
            for f in ([pf] if pf else []) + (_assets(p, pf) if pf else []):
                if f and f not in files:
                    files.append(f)
        files = files[:4]
        if not files:
            continue
        msgs = " | ".join(f"{x.get('page', '/')}: {x.get('msg', '')}" for x in by[kind][:3])[:700]
        test_file = f"{tdir}/autodev_ux_{kind}.test.js" if node else f"{tdir}/test_autodev_ux_{kind}.py"
        goal = (f"DEFEITO DE EXPERIÊNCIA MEDIDO (tipo {kind}, páginas {', '.join(pages)}): {msgs}\n\nCONSERTO: {r['fix']}\n\n"
                f"Prove com `autodev ui --only {kind} --page {pages[0]}` (o teste de contrato já foi escrito por código e roda esse comando num navegador real). "
                f"Não afrouxe a medição nem edite o teste: corrija o produto. Leia `autodev-ui.css`/`autodev-ui.js` antes de escrever CSS/JS novo.")
        spec = list(r["spec"]) + [f"`autodev ui --only {kind}` não devolve nenhum achado nas páginas {', '.join(pages)}"]
        out.append({
            "id": None, "kind": "build", "priority": 10 if grave else 60, "origin": f"ux:{kind}", "req": _pick_req(reqs, pages),
            "title": f"UX: {r['title']} ({kind})", "goal": goal, "files": files, "test_file": test_file,
            "contract": f"`autodev ui --only {kind} --page {pages[0]} --json` devolve achados vazios para {kind}", "spec": spec,
            "fixtures": {test_file: contract_fixture(p, [kind], pages, test_file)}, "protect": [test_file], "replans": 0,
        })
    return out


def enqueue(p, store, findings: List[Dict[str, Any]], reqs: Optional[Dict[str, Any]] = None) -> List[str]:
    ids: List[str] = []
    for spec in plan(p, findings, store, reqs):
        spec["id"] = store.next_id()
        store.add(spec)
        store.event("ux_tarefa", task=spec["id"], tipo=spec["origin"], grave=spec["priority"] < 50)
        ids.append(spec["id"])
    return ids


# ---------------------------------------------------------------------------------------------------- periodicidade
def _state_file(p) -> Path:
    return p.state_dir / "ux.json"


def _done_count(store) -> int:
    return sum(1 for t in store.tasks() if t["status"] == "done")


def web_stamp(p) -> str:
    """Impressão digital dos arquivos de TELA (html/css/js fora de pastas de teste) como estão no git: igual = nada visível mudou."""
    try:
        out = subprocess.run(["git", "ls-files", "-s", "--", "*.html", "*.css", "*.js", "*.mjs"], cwd=str(p.dir), capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [x for x in out.splitlines() if "test" not in x.lower()]
    return hashlib.sha1("\n".join(lines).encode()).hexdigest() if lines else ""        # sem arquivo de tela não há o que comparar: vale só a contagem de tarefas


def due(p, store) -> bool:
    """Hora de auditar a experiência? Nunca auditou, ou já foram EVERY tarefas concluídas E algum arquivo de tela mudou desde a última
    (a auditoria sobe um navegador: sem mudança visível ela só gastaria CPU para achar o mesmo)."""
    try:
        st = json.loads(_state_file(p).read_text())
    except (OSError, ValueError):
        return True
    if _done_count(store) - int(st.get("done", 0)) < EVERY:
        return False
    return not st.get("web") or st["web"] != web_stamp(p)


def mark(p, store) -> None:
    try:
        _state_file(p).write_text(json.dumps({"t": time.time(), "done": _done_count(store), "web": web_stamp(p)}))
    except OSError:
        pass


def measure(p, paths: Optional[List[str]] = None, only=None, out_dir: Optional[Path] = None, max_pages: int = 3):
    """Sobe o produto UMA vez e mede interface (pixel/layout) + experiência (comportamento). Devolve (achados, quadros, erro). Nunca levanta exceção."""
    from autodev.quality import playwright_check
    from autodev.quality import visual
    why = playwright_check.available()
    if why:
        return [], [], why
    only = set(only or [])
    want_ui = not only or bool(only & uiquality.KINDS)
    want_ux = not only or bool(only & uxaudit.KINDS)
    proc = None
    try:
        proc, port, err = visual.start_product(p)
        if not proc:
            return [], [], f"o produto não subiu: {err}"
        from playwright.sync_api import sync_playwright
        with heavy.slot("navegador"), sync_playwright() as pw:
            browser = uxaudit.launch(pw)
            try:
                base = f"http://127.0.0.1:{port}"
                pgs = list(paths) if paths else list(visual.pages(p, limit=max_pages))
                res: List[Dict[str, Any]] = []
                if want_ui:
                    res += uiquality.audit(browser, base, pgs)
                if want_ux:
                    res += uxaudit.audit(browser, base, pgs) + uxaudit.titles_check(browser, base, pgs)
                if only:
                    res = [x for x in res if x["kind"] in only]
                frames = uxaudit.filmstrip(browser, base, pgs[0], out_dir) if (out_dir and want_ux and pgs) else []
                return res, frames, ""
            finally:
                browser.close()
    except Exception as e:
        return [], [], f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        if proc:
            visual.stop(proc)
