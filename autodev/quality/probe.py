"""SONDA DE USO REAL: um navegador de verdade (Playwright + Firefox) abre o produto rodando e USA como uma pessoa:
abre as páginas, preenche campos, clica em todo botão visível e mede o que aconteceu. Sem LLM: só fatos medidos.
Achados: erro de JS, requisição falha, página em branco, botão morto (clique sem efeito), link quebrado, painel falso
(a 'home' mostra o estado do próprio AutoDev em vez do produto)."""
from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

from autodev.core import heavy
from autodev.quality import uiquality, uxaudit, visual

DEAD_GRAVE = 3                  # a partir de N botões mortos o achado vira grave
STRONG_FAKE = ("autodev", "engine factory", "zero-honor", "pipeline ativo")
WEAK_FAKE = ("pipeline", "commits", "testes no disco", "de aprovação", "motores", "suítes", "suites", "feed de commits",
             "console interno dos agentes", "agentes")
DESTRUCTIVE = re.compile(r"(?i)\b(apagar|excluir|deletar|delete|remover|limpar tudo|resetar|reset|sair|logout|formatar)\b")
INTERACTIVE = ("button, a[href], [role=button], input[type=submit], input[type=button], summary, "
               "input[type=checkbox], input[type=radio], select, input:not([type]), input[type=text], input[type=search], "
               "input[type=number], textarea")
SIG_JS = """() => { const t = document.body ? document.body.innerHTML + '|' + document.body.innerText : '';
  let h = 5381; for (let i = 0; i < t.length; i++) h = ((h << 5) + h + t.charCodeAt(i)) | 0;
  return location.href + '#' + t.length + ':' + h; }"""
PIXELS_JS = """async (b64) => { const im = new Image(); im.src = 'data:image/png;base64,' + b64; await im.decode();
  const c = document.createElement('canvas'); c.width = 160; c.height = 100; const x = c.getContext('2d'); x.drawImage(im, 0, 0, 160, 100);
  const d = x.getImageData(0, 0, 160, 100).data; const m = {}; let top = 0;
  for (let i = 0; i < d.length; i += 4) { const k = (d[i] >> 4) + ',' + (d[i + 1] >> 4) + ',' + (d[i + 2] >> 4); m[k] = (m[k] || 0) + 1; if (m[k] > top) top = m[k]; }
  return { cores: Object.keys(m).length, dominante: top / (d.length / 4) }; }"""
PAGE_INFO_JS = """() => { const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; };
  return { texto: (document.body ? document.body.innerText : '').trim(),
           midia: [...document.querySelectorAll('canvas, img, svg, video')].filter(vis).length,
           links: [...document.querySelectorAll('a[href]')].map(a => a.href) }; }"""


from autodev.quality.playwright_check import available  # noqa: F401,E402  (nome histórico: probe.available)


def fake_dashboard(text: str) -> List[str]:
    low = text.lower()
    strong = [t for t in STRONG_FAKE if t in low]
    weak = [t for t in WEAK_FAKE if t in low]
    return strong + weak if (strong or len(weak) >= 2) else []


def _label(el) -> str:
    try:
        for fn in (lambda: el.inner_text(timeout=500), lambda: el.get_attribute("aria-label", timeout=500),
                   lambda: el.get_attribute("value", timeout=500), lambda: el.get_attribute("placeholder", timeout=500),
                   lambda: el.get_attribute("title", timeout=500), lambda: el.get_attribute("id", timeout=500)):
            v = (fn() or "").strip()
            if v:
                return v.replace("\n", " ")[:50]
    except Exception:
        pass
    return "(sem rótulo)"


def _page_one(browser, ctx, base: str, path: str, budget_s: float, max_clicks: int, allow_terms: List[str], first: bool) -> Dict[str, Any]:
    host = urlparse(base).netloc
    page = ctx.new_page()
    info: Dict[str, Any] = {"pagina": path, "console_erros": [], "erros_js": [], "requisicoes_falhas": [], "requisicoes_pos_clique": [],
                            "controles": 0, "cliques": 0, "mortos": [], "links_quebrados": [], "puladas_destrutivas": []}
    phase = {"loading": True}
    n_req = {"n": 0}
    dialogs = {"n": 0}

    def on_console(m):
        if m.type == "error" and "favicon" not in m.text and "character encoding" not in m.text:      # aviso de charset não é erro do app
            info["console_erros"].append(m.text[:300])

    def on_resp(r):
        n_req["n"] += 1
        u = urlparse(r.url)
        if u.netloc != host or r.status < 400 or u.path.endswith("favicon.ico"):
            return
        entry = f"{r.request.method} {u.path} → {r.status}"
        (info["requisicoes_falhas"] if phase["loading"] or r.status >= 500 else info["requisicoes_pos_clique"]).append(entry)

    def on_failed(r):
        if urlparse(r.url).netloc == host and "favicon" not in r.url:
            info["requisicoes_falhas"].append(f"{r.method} {urlparse(r.url).path} → falha de rede ({r.failure})")

    def on_dialog(d):
        dialogs["n"] += 1
        try:
            d.accept("teste") if d.type == "prompt" else d.accept()
        except Exception:
            pass

    page.on("console", on_console)
    page.on("pageerror", lambda e: info["erros_js"].append(str(e)[:300]))
    page.on("response", on_resp)
    page.on("requestfailed", on_failed)
    page.on("dialog", on_dialog)
    url = urljoin(base, path)
    t0 = time.time()
    try:
        resp = page.goto(url, wait_until="load", timeout=20000)
        info["status"] = resp.status if resp else None
        try:
            page.wait_for_load_state("networkidle", timeout=6000)
        except Exception:
            pass
        page.wait_for_timeout(1200)
    except Exception as e:
        info["erro_navegacao"] = str(e)[:300]
        page.close()
        return info
    phase["loading"] = False

    pg = page.evaluate(PAGE_INFO_JS)
    info["texto_visivel"] = len(pg["texto"])
    info["midia_visivel"] = pg["midia"]
    info["links"] = sorted({l for l in pg["links"] if urlparse(l).netloc == host})[:20]
    info["links_seguir"] = list(info["links"])
    if first:
        info["painel_falso_termos"] = [] if any(a.lower() in pg["texto"].lower() for a in allow_terms) else fake_dashboard(pg["texto"])
    # pixels: tela em branco?
    try:
        png = page.screenshot(type="png")
        info["pixels"] = _pixels(ctx, png)
    except Exception as e:
        info["pixels"] = {"erro": str(e)[:120]}

    # links internos: confere cada um (quebrado = ≥400)
    for href in info["links"]:
        try:
            r = page.request.get(href, timeout=8000)
            if r.status >= 400:
                info["links_quebrados"].append(f"{urlparse(href).path} → {r.status}"); info["links_seguir"].remove(href)
        except Exception as e:
            info["links_quebrados"].append(f"{urlparse(href).path} → {str(e)[:60]}"); info["links_seguir"].remove(href)

    # USO: campos primeiro, depois botões/links locais
    loc = page.locator(INTERACTIVE)
    total = min(loc.count(), 80)
    info["controles"] = total
    canvas = page.locator("canvas:visible").first if page.locator("canvas:visible").count() else None
    noise = _animating(canvas) if canvas else True      # sem canvas, pixel não é sinal (hover/foco mudam a tela sem o clique ter feito nada)
    seen_labels: List[str] = []
    for i in range(total):
        if time.time() - t0 > budget_s or info["cliques"] >= max_clicks:
            break
        el = page.locator(INTERACTIVE).nth(i)
        try:
            if not el.is_visible(timeout=300):
                continue
            tag = (el.evaluate("e => e.tagName.toLowerCase() + ':' + (e.type || '')") or "")
            label = _label(el)
            if tag.startswith("input:text") or tag.startswith("input:search") or tag == "input:" or tag.startswith("textarea"):
                el.fill("teste", timeout=800); info["cliques"] += 1; continue
            if tag.startswith("input:number"):
                el.fill("3", timeout=800); info["cliques"] += 1; continue
            if tag.startswith("select"):
                opts = el.locator("option").count()
                if opts > 1:
                    el.select_option(index=1, timeout=800)
                info["cliques"] += 1; continue
            if not el.is_enabled(timeout=300):
                continue
            if tag.startswith("a:"):
                href = el.get_attribute("href", timeout=300) or ""
                if href and not href.startswith("#") and not href.startswith("javascript:"):
                    continue                       # navegação já conferida na lista de links
            if DESTRUCTIVE.search(label):
                info["puladas_destrutivas"].append(label); continue
            if label in seen_labels and label != "(sem rótulo)":
                continue
            seen_labels.append(label)
            before, url0, nreq0, dlg0 = page.evaluate(SIG_JS), page.url, n_req["n"], dialogs["n"]
            shot0 = canvas.screenshot(type="jpeg", quality=40) if canvas and not noise else b""
            popup = {"n": 0}
            page.once("popup", lambda p_: (popup.__setitem__("n", 1), p_.close()))
            el.click(timeout=1500)
            page.wait_for_timeout(450)
            info["cliques"] += 1
            changed = (page.evaluate(SIG_JS) != before or page.url != url0 or n_req["n"] > nreq0 or dialogs["n"] > dlg0
                       or popup["n"] or (canvas and not noise and canvas.screenshot(type="jpeg", quality=40) != shot0))
            if not changed:
                info["mortos"].append(label)
            if page.url != url0:
                page.goto(url, wait_until="load", timeout=15000); page.wait_for_timeout(500)
        except Exception as e:
            if "closed" in str(e).lower():
                break
            continue
    info["segundos"] = round(time.time() - t0, 1)
    page.close()
    return info


def _pixels(ctx, png: bytes) -> Dict[str, Any]:
    p = ctx.new_page()
    try:
        p.set_content("<html><body></body></html>")
        return p.evaluate(PIXELS_JS, base64.b64encode(png).decode())
    finally:
        p.close()


def _animating(canvas) -> bool:
    """Se duas capturas seguidas do canvas já diferem (WebGL/animação), o pixel não serve de sinal de 'efeito do clique'."""
    try:
        a = canvas.screenshot(type="jpeg", quality=40); canvas.page.wait_for_timeout(250); b = canvas.screenshot(type="jpeg", quality=40)
        return a != b
    except Exception:
        return True


def analyze(pages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Transforma medições em achados (a decisão é do código, não de modelo)."""
    f: List[Dict[str, Any]] = []
    add = lambda sev, kind, page, msg: f.append({"severity": sev, "kind": kind, "page": page, "msg": msg})
    for pg in pages:
        path = pg["pagina"]
        if pg.get("erro_navegacao"):
            add("grave", "pagina_vazia", path, f"não abriu: {pg['erro_navegacao']}"); continue
        if pg.get("status") and pg["status"] >= 400:
            add("grave", "pagina_vazia", path, f"a página respondeu HTTP {pg['status']}")
        errs = pg["erros_js"] + pg["console_erros"]
        if errs:
            add("grave", "erro_js", path, f"{len(errs)} erro(s) de JavaScript: " + " | ".join(errs[:3]))
        if pg["requisicoes_falhas"]:
            add("grave", "erro_js", path, "requisições que falharam ao abrir a página (arquivo/rota ausente?): " + " | ".join(pg["requisicoes_falhas"][:4]))
        if pg["requisicoes_pos_clique"]:
            add("aviso", "requisicao_apos_clique", path, "respostas de erro após cliques: " + " | ".join(pg["requisicoes_pos_clique"][:4]))
        px = pg.get("pixels", {})
        blank = (px.get("dominante", 0) >= 0.995) or (pg.get("texto_visivel", 0) < 5 and not pg.get("midia_visivel"))
        if blank:
            add("grave", "pagina_vazia", path, f"a tela está em branco (texto visível {pg.get('texto_visivel')} caracteres, cor dominante {round(px.get('dominante', 0) * 100)}%)")
        if pg.get("painel_falso_termos"):
            add("grave", "painel_falso", path, "a página principal parece um PAINEL DO PRÓPRIO AUTODEV/engenharia em vez do produto "
                f"(termos: {', '.join(pg['painel_falso_termos'][:6])})")
        if pg["links_quebrados"]:
            add("grave", "link_quebrado", path, "links internos quebrados: " + " | ".join(pg["links_quebrados"][:5]))
        if pg["mortos"]:
            sev = "grave" if len(pg["mortos"]) >= DEAD_GRAVE else "aviso"
            add(sev, "botoes_mortos", path, f"{len(pg['mortos'])} controle(s) sem efeito ao clicar: " + ", ".join(pg["mortos"][:8]))
    return f


def run(project, out_dir: Path, max_pages: int = 5, max_clicks: int = 30, budget_s: float = 40.0, total_s: float = 150.0) -> Dict[str, Any]:
    """Sobe o produto, usa de verdade, derruba. Nunca levanta exceção. Devolve o relatório (e grava evidence/probe-*.json)."""
    why = available()
    if why:
        return {"disponivel": False, "motivo": why, "achados": [], "paginas": []}
    t0 = time.time()
    try:
        proc, port, err = visual.start_product(project)
        if not proc:
            return {"disponivel": True, "ok": False, "motivo": err, "achados": [], "paginas": []}
    except Exception as e:
        return {"disponivel": True, "ok": False, "motivo": f"falha ao subir o produto: {e}", "achados": [], "paginas": []}
    pages: List[Dict[str, Any]] = []
    try:
        from playwright.sync_api import sync_playwright
        base = f"http://127.0.0.1:{port}"
        allow = [str(x) for x in ((project.cfg.get("product") or {}).get("allow_terms") or [])]
        with heavy.slot("navegador") as waited, sync_playwright() as pw:
            t0 += waited                                   # a espera pela vaga não gasta o orçamento de tempo da sonda
            browser = pw.firefox.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            todo = list(visual.pages(project, limit=max_pages))
            done: List[str] = []
            while todo and len(done) < max_pages and time.time() - t0 < total_s:
                path = todo.pop(0)
                if path in done:
                    continue
                done.append(path)
                info = _page_one(browser, ctx, base, path, budget_s, max_clicks, allow, first=(not pages))
                pages.append(info)
                for l in info.get("links_seguir", []):                 # segue links internos descobertos (páginas de verdade)
                    lp = urlparse(l).path or "/"
                    if lp not in done and lp not in todo and not re.search(r"\.(js|css|png|jpe?g|gif|svg|ico|glb|json|zip)$", lp, re.I) \
                            and not lp.startswith("/api"):
                        todo.append(lp)
            ui_achados: List[Dict[str, Any]] = []
            try:                                              # qualidade de interface: celular/tablet/desktop, nas mesmas páginas
                ui_achados = uiquality.audit(browser, base, [pg["pagina"] for pg in pages if not pg.get("erro_navegacao")][:3])
            except Exception:
                pass
            browser.close()
            ux_quadros: List[str] = []
            try:                                              # experiência de uso por COMPORTAMENTO (Chromium): espera, transição, hover, foco, formulário, navegação
                paths_ok = [pg["pagina"] for pg in pages if not pg.get("erro_navegacao")]
                b2 = uxaudit.launch(pw)
                try:
                    ui_achados += uxaudit.audit(b2, base, paths_ok[:2]) + uxaudit.titles_check(b2, base, paths_ok[:3])
                    if paths_ok:
                        ux_quadros = [str(x) for x in uxaudit.filmstrip(b2, base, paths_ok[0], out_dir)]
                finally:
                    b2.close()
            except Exception:
                pass
    except Exception as e:
        return {"disponivel": True, "ok": False, "motivo": f"a sonda quebrou: {str(e)[:300]}", "achados": [], "paginas": pages}
    finally:
        visual.stop(proc)
    findings = analyze(pages) + ui_achados
    rep = {"disponivel": True, "ok": True, "quando": time.strftime("%Y-%m-%dT%H:%M:%S"), "segundos": round(time.time() - t0, 1),
           "paginas": pages, "achados": findings, "ux_quadros": ux_quadros}
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        f = out_dir / f"probe-{time.strftime('%H%M%S')}.json"
        f.write_text(json.dumps(rep, indent=2, ensure_ascii=False))
        rep["arquivo"] = str(f)
    except OSError:
        pass
    return rep


def render(rep: Dict[str, Any]) -> str:
    """Texto de EVIDÊNCIA OBRIGATÓRIA para o avaliador."""
    if not rep.get("disponivel"):
        return f"SONDA DE USO REAL: indisponível — {rep.get('motivo')}"
    if not rep.get("ok"):
        return f"SONDA DE USO REAL: não conseguiu rodar — {rep.get('motivo')}"
    lines = [f"SONDA DE USO REAL (navegador de verdade abriu {len(rep['paginas'])} página(s), preencheu campos e clicou nos botões; {rep['segundos']}s):"]
    for pg in rep["paginas"]:
        lines.append(f"- {pg['pagina']}: {pg.get('texto_visivel', 0)} caracteres visíveis, {pg.get('controles', 0)} controles, "
                     f"{pg.get('cliques', 0)} interações, {len(pg.get('mortos', []))} sem efeito")
    graves = [a for a in rep["achados"] if a["severity"] == "grave"]
    avisos = [a for a in rep["achados"] if a["severity"] != "grave"]
    if graves:
        lines.append("ACHADOS GRAVES (você NÃO PODE marcar 'atendido' um requisito afetado por eles):")
        lines += [f"  ✗ [{a['kind']}] {a['page']}: {a['msg']}" for a in graves]
    if avisos:
        lines.append("avisos:")
        lines += [f"  ! [{a['kind']}] {a['page']}: {a['msg']}" for a in avisos]
    if not rep["achados"]:
        lines.append("nenhum erro de JS, tela em branco, botão morto ou link quebrado encontrado.")
    if rep.get("arquivo"):
        lines.append(f"detalhes: {rep['arquivo']}")
    return "\n".join(lines)
