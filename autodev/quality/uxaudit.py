"""AUDITORIA DE EXPERIÊNCIA DE USO (UX), por COMPORTAMENTO, num navegador de verdade (Chromium; Firefox como reserva).

Não mede pixel: usa o produto como uma pessoa e mede o que ela SENTE —
  - resposta: depois de cada clique, algo muda? em quanto tempo? a troca é animada ou é um "piscar" seco?
  - espera: ação lenta (o servidor responde em ~0,9 s) deixa claro que está trabalhando, ou o botão fica mudo?
  - estados: hover, foco do teclado e transição existem nos controles?
  - estabilidade: o layout salta depois de carregado (CLS)? a rolagem trava?
  - formulário: tipo certo de campo (e-mail, senha), validação antes de enviar vazio;
  - orientação: navegação existe e mostra onde a pessoa está; títulos distintos;
  - foco/hierarquia: tela densa demais, botões "principais" demais, identidade própria.

SEGURANÇA DOS DADOS: toda requisição que escreve (POST/PUT/PATCH/DELETE) é interceptada e respondida com um `{}` falso depois de 0,9 s;
nada chega ao produto de verdade (o banco do dono não é sujo) e a lentidão é simulada de propósito.
Os achados usam o formato da sonda (`severity/kind/page/msg`) e entram na mesma lista."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from autodev.core import heavy

SLOW_MS = 900                    # atraso simulado das requisições que escrevem
FEEDBACK_MS = 250                # a resposta visível a um clique deve vir antes disso
CLS_MAX = 0.1
MAX_CLICKS = 8
DESTRUCTIVE = re.compile(r"(?i)\b(apagar|excluir|deletar|delete|remover|limpar tudo|resetar|reset|sair|logout|formatar|cancelar conta)\b")
WRITE = ("POST", "PUT", "PATCH", "DELETE")
UI_DEFAULT_ACCENT = "#2f6fe0"
KINDS = {"layout_salta", "sem_transicao", "sem_hover", "sem_foco_visivel", "sem_indicador_de_espera", "troca_abrupta", "resposta_lenta", "tipo_de_campo",
         "form_sem_validacao", "nav_sem_posicao", "tela_densa", "muitos_botoes_principais", "identidade_generica", "scroll_travando", "titulos_repetidos"}

# instalado ANTES dos scripts da página: observa mutações, animações, requisições e deslocamento de layout
INIT_JS = r"""(() => {
  const U = window.__ux = { mut: 0, firstMut: null, t0: performance.now(), anim: 0, cls: 0, fetches: [], indicator: false, frames: [] };
  U.reset = () => { U.mut = 0; U.firstMut = null; U.t0 = performance.now(); U.anim = 0; U.fetches = []; U.indicator = false; };
  const IND = '[aria-busy="true"],.ui-busy,.ui-loading,.ui-progress,.ui-skeleton,progress,[role=progressbar],[class*=spinner],[class*=loading],[class*=skeleton]';
  const TXT = /(carregando|enviando|salvando|aguarde|processando|gerando|buscando|loading|saving|sending)/i;
  const scan = () => { try { if (document.querySelector(IND)) return true;
      return TXT.test(document.body ? document.body.innerText.slice(0, 6000) : ''); } catch (e) { return false; } };
  U.scan = scan;
  addEventListener('transitionrun', () => { U.anim++; }, true);
  addEventListener('animationstart', () => { U.anim++; }, true);
  const rf = window.fetch;
  if (rf) window.fetch = function (input, init) {
    const rec = { url: String((input && input.url) || input), method: ((init && init.method) || (input && input.method) || 'GET').toUpperCase(), t0: performance.now(), t1: null };
    U.fetches.push(rec); const p = rf.apply(this, arguments);
    p.then(() => { rec.t1 = performance.now(); }, () => { rec.t1 = performance.now(); }); return p;
  };
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) U.cls += e.value; }).observe({ type: 'layout-shift', buffered: true }); } catch (e) {}
  const start = () => new MutationObserver(ms => {
    const real = ms.filter(m => !(m.type === 'attributes' && /^(data-|aria-busy)/.test(m.attributeName || '') && false));
    if (!real.length) return; U.mut += real.length; if (U.firstMut === null) U.firstMut = performance.now() - U.t0;
    if (!U.indicator && scan()) U.indicator = true;
  }).observe(document.documentElement, { childList: true, subtree: true, attributes: true, characterData: true, attributeFilter: ['class', 'style', 'hidden', 'aria-selected', 'aria-hidden', 'aria-busy', 'open'] });
  if (document.documentElement) start(); else document.addEventListener('DOMContentLoaded', start);
})();"""

CONTROLS_JS = r"""() => {
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 4 && r.height > 4 && s.visibility !== 'hidden' && s.display !== 'none' && r.bottom > 0 && r.top < innerHeight * 3; };
  const name = (e) => ((e.innerText || e.value || e.getAttribute('aria-label') || e.title || e.id || e.tagName) + '').trim().replace(/\s+/g, ' ').slice(0, 40);
  const sel = 'button, [role=button], [role=tab], a[href], summary, input:not([type=hidden]), select, textarea';
  const all = [...document.querySelectorAll(sel)].filter(vis);
  const sig = (e) => { const c = getComputedStyle(e); return [c.backgroundColor, c.color, c.borderTopColor, c.boxShadow, c.transform, c.filter, c.opacity, c.textDecorationLine, c.outlineStyle + c.outlineWidth].join('|'); };
  const tdur = (e) => getComputedStyle(e).transitionDuration.split(',').some(x => parseFloat(x) > 0);
  const inView = all.filter(e => { const r = e.getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0; });
  const filled = inView.filter(e => /^(BUTTON|A)$/.test(e.tagName) || e.getAttribute('role') === 'button').filter(e => {
    const m = getComputedStyle(e).backgroundColor.match(/rgba?\(([^)]+)\)/); if (!m) return false; const p = m[1].split(/[ ,\/]+/).map(Number); if (p.length > 3 && p[3] < .9) return false;
    const mx = Math.max(p[0], p[1], p[2]), mn = Math.min(p[0], p[1], p[2]); const sat = mx === 0 ? 0 : (mx - mn) / mx; const l = (mx + mn) / 510; return sat > .45 && l > .15 && l < .8; });
  const acc = getComputedStyle(document.documentElement).getPropertyValue('--ui-accent').trim().toLowerCase();
  const nav = document.querySelector('nav, [role=navigation]');
  const navLinks = nav ? [...nav.querySelectorAll('a[href], [role=tab], button')].filter(vis) : [];
  const cur = navLinks.some(a => a.getAttribute('aria-current') || a.getAttribute('aria-selected') === 'true' || /(^|[-_ ])(active|current|selected|ativo|atual)($|[-_ ])/i.test(a.className));
  let distinct = false; if (navLinks.length >= 2) { const sigs = navLinks.map(a => { const c = getComputedStyle(a); return c.fontWeight + c.color + c.backgroundColor + c.borderBottomWidth; }); distinct = new Set(sigs).size > 1; }
  const fields = [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=checkbox]):not([type=radio]), textarea')].filter(vis).map(e => {
    const lab = ((e.id && document.querySelector('label[for="' + CSS.escape(e.id) + '"]')) || e.closest('label') || {}).innerText || '';
    return { type: e.type || 'text', hint: (lab + ' ' + (e.name || '') + ' ' + (e.id || '') + ' ' + (e.placeholder || '')).toLowerCase(), name: name(e) }; });
  const forms = [...document.querySelectorAll('form')].filter(vis).slice(0, 2).map((f, i) => ({ i, required: !!f.querySelector('[required],[pattern]'), inputs: f.querySelectorAll('input:not([type=hidden]):not([type=submit]),textarea,select').length,
      submit: (() => { const b = f.querySelector('[type=submit], button:not([type=button])'); return b ? name(b) : ''; })() }));
  return { n: all.length, inView: inView.length, withTransition: all.slice(0, 40).filter(tdur).length, sampled: Math.min(all.length, 40), filled: filled.length, filledNames: filled.slice(0, 5).map(name),
           accent: acc, uiClasses: document.querySelectorAll('[class*="ui-"]').length, navCount: navLinks.length, hasNav: !!nav, navCurrent: cur, navDistinct: distinct,
           fields, forms, title: document.title || '', hasCanvas: !!document.querySelector('canvas'), scrollH: document.documentElement.scrollHeight, innerH: innerHeight };
}"""


def launch(pw):
    """Chromium (mede deslocamento de layout e transição de página); se não houver, Firefox."""
    try:
        return pw.chromium.launch(headless=True)
    except Exception:
        return pw.firefox.launch(headless=True)


def _candidates(page, limit: int) -> List[Dict[str, Any]]:
    """Controles que mudam algo na própria página (não navegam, não escrevem, não destroem)."""
    return page.evaluate("""(limit) => {
      const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 4 && r.height > 4 && s.visibility !== 'hidden' && s.display !== 'none'; };
      const out = []; let i = 0;
      for (const e of document.querySelectorAll('button, [role=tab], [role=button], summary, a[href^="#"]')) {
        if (!vis(e) || e.disabled || e.closest('[hidden]')) continue;
        if (e.tagName === 'BUTTON' && e.closest('form') && e.type !== 'button') continue;       // enviar formulário é auditado à parte
        const label = ((e.innerText || e.value || e.getAttribute('aria-label') || e.id || '') + '').trim().replace(/\\s+/g, ' ').slice(0, 40);
        e.setAttribute('data-ux-i', String(i)); out.push({ i, label }); i++; if (out.length >= limit) break;
      } return out; }""", limit)


def _drain(pending: list, page, older_ms: float = 0.0) -> None:
    """Responde (falso) as requisições que escrevem, depois do atraso simulado."""
    now = time.time()
    for item in list(pending):
        route, t = item
        if (now - t) * 1000 >= older_ms:
            pending.remove(item)
            try:
                route.fulfill(status=200, content_type="application/json", body="{}")
            except Exception:
                pass


def _wait(page, pending: list, ms: int, step: int = 100) -> bool:
    """Espera `ms` respondendo as escritas falsas no tempo certo. Devolve True se algum indicador de espera apareceu."""
    seen, waited = False, 0
    while waited < ms:
        page.wait_for_timeout(step); waited += step
        _drain(pending, page, SLOW_MS)
        try:
            seen = seen or bool(page.evaluate("window.__ux && window.__ux.scan()"))
        except Exception:
            pass
    return seen


def audit_page(browser, base: str, path: str) -> List[Dict[str, Any]]:
    f: List[Dict[str, Any]] = []
    add = lambda sev, kind, msg: f.append({"severity": sev, "kind": kind, "page": path, "msg": msg})
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pending: list = []
    try:
        ctx.add_init_script(INIT_JS)

        def guard(route):
            if route.request.method in WRITE:
                pending.append((route, time.time()))        # nunca chega ao produto de verdade
            else:
                route.continue_()
        ctx.route("**/*", guard)
        page = ctx.new_page()
        page.on("dialog", lambda d: d.dismiss())
        try:
            page.goto(base + path, wait_until="load", timeout=20000)
        except Exception:
            return []
        try:
            page.wait_for_load_state("networkidle", timeout=4000)
        except Exception:
            pass
        page.wait_for_timeout(1200)
        info = page.evaluate(CONTROLS_JS)
        cls_load = page.evaluate("window.__ux.cls")

        # --- estabilidade: o layout salta depois de carregar? ---
        if cls_load > CLS_MAX:
            add("aviso", "layout_salta", f"o layout salta durante o carregamento (deslocamento acumulado {cls_load:.2f}; o aceitável é até {CLS_MAX}): "
                "reserve o espaço de imagens, banners e listas (altura mínima/skeleton) em vez de empurrar o conteúdo.")

        # --- estados: transição, hover, foco ---
        if info["sampled"] >= 4 and info["withTransition"] / info["sampled"] < 0.3:
            add("aviso", "sem_transicao", f"só {info['withTransition']} de {info['sampled']} controles têm transição: botões e links mudam de estado de forma seca. "
                "Use autodev-ui.css (transition de 120 ms em hover/foco/pressionado) ou declare `transition` nos controles.")
        sample = page.evaluate("""() => [...document.querySelectorAll('button, [role=button], [role=tab], a[href], input:not([type=hidden]), select')]
            .filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 4 && r.height > 4 && s.display !== 'none' && s.visibility !== 'hidden' && r.top >= 0 && r.bottom <= innerHeight; })
            .slice(0, 6).map((e, i) => { e.setAttribute('data-ux-s', String(i)); return i; })""")
        sigjs = """(i) => { const e = document.querySelector('[data-ux-s="' + i + '"]'); const c = getComputedStyle(e);
            return [c.backgroundColor, c.color, c.borderTopColor, c.boxShadow, c.transform, c.filter, c.opacity, c.textDecorationLine, c.outlineStyle + c.outlineWidth].join('|'); }"""
        no_hover = 0
        for i in sample:
            try:
                page.mouse.move(2, 2); page.wait_for_timeout(40)
                before = page.evaluate(sigjs, i)
                page.hover(f'[data-ux-s="{i}"]', timeout=1500); page.wait_for_timeout(260)
                if page.evaluate(sigjs, i) == before:
                    no_hover += 1
            except Exception:
                continue
        page.mouse.move(2, 2)
        if len(sample) >= 4 and no_hover / len(sample) >= 0.5:
            add("aviso", "sem_hover", f"{no_hover} de {len(sample)} controles não mudam de aparência ao passar o mouse: a pessoa não sabe o que é clicável. Dê estado de hover.")
        no_focus = 0
        focused = 0
        page.evaluate("document.activeElement && document.activeElement.blur()")
        for _ in range(min(len(sample), 5)):
            try:
                page.keyboard.press("Tab"); page.wait_for_timeout(60)
                ok = page.evaluate("""() => { const e = document.activeElement; if (!e || e === document.body) return null; const c = getComputedStyle(e);
                    return (c.outlineStyle !== 'none' && parseFloat(c.outlineWidth) > 0) || (c.boxShadow && c.boxShadow !== 'none'); }""")
                if ok is None:
                    continue
                focused += 1
                if not ok:
                    no_focus += 1
            except Exception:
                continue
        if focused >= 3 and no_focus == focused:
            add("grave", "sem_foco_visivel", f"nenhum dos {focused} controles testados mostra foco ao navegar com Tab: quem usa teclado fica perdido. Não use `outline:none` sem alternativa (use :focus-visible).")

        # --- resposta, animação e espera depois de cada clique ---
        cands = _candidates(page, MAX_CLICKS)
        abrupt: List[str] = []
        mudos: List[str] = []
        lentos: List[str] = []
        tested_changes = 0
        for c in cands:
            if DESTRUCTIVE.search(c["label"] or ""):
                continue
            url0 = page.url
            try:
                page.evaluate("window.__ux.reset()")
                page.click(f'[data-ux-i="{c["i"]}"]', timeout=2000, no_wait_after=True)
            except Exception:
                continue
            seen_indicator = _wait(page, pending, 1300)
            st = page.evaluate("({mut: __ux.mut, first: __ux.firstMut, anim: __ux.anim, ind: __ux.indicator, f: __ux.fetches.map(x => [x.method, x.t0 - __ux.t0, x.t1 === null ? null : x.t1 - __ux.t0])})") \
                if page.url == url0 else None
            if page.url != url0:
                try:
                    page.goto(base + path, wait_until="load", timeout=15000); page.wait_for_timeout(500); _candidates(page, MAX_CLICKS)
                except Exception:
                    break
                continue
            if not st:
                continue
            label = c["label"] or "(sem texto)"
            writes = [x for x in st["f"] if x[0] in WRITE]
            if writes and not (seen_indicator or st["ind"]):
                mudos.append(label)
            if st["mut"] and not writes:
                tested_changes += 1
                if st["anim"] == 0:
                    abrupt.append(label)
                if st["first"] is not None and st["first"] > FEEDBACK_MS and not st["f"]:
                    lentos.append(label)
        if mudos:
            add("grave", "sem_indicador_de_espera", f"{len(mudos)} ação(ões) levam ~{SLOW_MS} ms para responder e NADA na tela diz que está trabalhando (sem spinner, botão ocupado, "
                f"barra ou texto de espera): {', '.join(mudos[:4])}. Mostre o estado de espera já no clique (autodev-ui.js faz isso sozinho para fetch disparado por botão; "
                "se usar XMLHttpRequest ou outro caminho, chame AutodevUI.busy(botao, promessa)).")
        if tested_changes >= 2 and len(abrupt) / tested_changes >= 0.5:
            add("aviso", "troca_abrupta", f"{len(abrupt)} de {tested_changes} cliques trocam o conteúdo de forma seca, sem nenhuma animação ou transição: {', '.join(abrupt[:4])}. "
                "A troca precisa de movimento curto (150-250 ms: fade/slide), p.ex. a classe ui-enter ou AutodevUI.transition().")
        if lentos:
            add("aviso", "resposta_lenta", f"a tela só reage a {', '.join(lentos[:3])} depois de mais de {FEEDBACK_MS} ms: a resposta visível ao clique deve vir em até 100 ms.")

        # --- formulários: tipo certo de campo e validação antes de enviar vazio ---
        wrong = []
        for fd in info["fields"]:
            h, t = fd["hint"], fd["type"]
            for rx, want in ((r"e-?mail", "email"), (r"senha|password", "password"), (r"telefone|celular|whatsapp|\btel\b", "tel"), (r"\burl\b|\bsite\b", "url")):
                if re.search(rx, h) and t in ("text", "") and want:
                    wrong.append(f"{fd['name'] or h.strip()[:20]} deveria ser type=\"{want}\""); break
        if wrong:
            add("aviso", "tipo_de_campo", "campos com o tipo errado (o celular mostra o teclado errado e o navegador não valida): " + "; ".join(wrong[:4]) + ".")
        for fm in info["forms"]:
            if not fm["inputs"] or fm["required"] or not fm["submit"] or DESTRUCTIVE.search(fm["submit"]):
                continue
            try:
                page.evaluate("window.__ux.reset()")
                before = page.evaluate("document.body.innerText.length")
                page.evaluate("(i) => { const f = document.querySelectorAll('form')[i]; const b = f.querySelector('[type=submit], button:not([type=button])'); if (b) b.setAttribute('data-ux-sub', '1'); }", fm["i"])
                page.click('[data-ux-sub="1"]', timeout=2000, no_wait_after=True)
                _wait(page, pending, 700)
                st = page.evaluate("({f: __ux.fetches.filter(x => x.method !== 'GET').length, txt: document.body.innerText.length})")
                if st["f"] and abs(st["txt"] - before) < 12:
                    add("aviso", "form_sem_validacao", f"o formulário \"{fm['submit']}\" é enviado VAZIO e nada avisa o que falta: marque os campos obrigatórios (required) e mostre a mensagem ao lado de cada campo, em linguagem humana.")
                    break
            except Exception:
                continue

        # --- orientação: navegação e identidade ---
        if info["hasNav"] and info["navCount"] >= 2 and not info["navCurrent"] and not info["navDistinct"]:
            add("aviso", "nav_sem_posicao", "a navegação não mostra em que página/aba a pessoa está (use aria-current=\"page\" ou aria-selected e um estilo de ativo).")
        elif info["hasNav"] and info["navCount"] >= 2 and not info["navCurrent"]:
            add("aviso", "nav_sem_posicao", "a navegação mostra diferença visual mas não marca a página atual para leitores de tela (aria-current=\"page\").")
        if info["inView"] > 28:
            add("aviso", "tela_densa", f"{info['inView']} controles visíveis ao mesmo tempo: carga cognitiva alta. Agrupe, recolha o secundário (details/abas) e deixe uma ação principal clara.")
        if info["filled"] > 3:
            add("aviso", "muitos_botoes_principais", f"{info['filled']} botões com cara de 'principal' na mesma tela ({', '.join(info['filledNames'][:4])}): sem hierarquia, tudo grita. "
                "Um botão principal (preenchido); o resto discreto (borda ou texto).")
        if info["uiClasses"] >= 3 and info["accent"].replace(" ", "") == UI_DEFAULT_ACCENT:
            add("aviso", "identidade_generica", "a tela usa a base do AutoDev com a cor padrão (azul) e a fonte padrão: sem identidade própria. Defina --ui-accent, --ui-font e --ui-radius no CSS do produto, coerentes com o tema dele.")

        # --- fluidez da rolagem (só onde dá para medir de forma justa: sem canvas/WebGL) ---
        if info["scrollH"] > info["innerH"] * 1.8 and not info["hasCanvas"]:
            page.evaluate("""() => { window.__fr = []; let last = performance.now(); const tick = (t) => { window.__fr.push(t - last); last = t; if (window.__fr.length < 80) requestAnimationFrame(tick); }; requestAnimationFrame(tick); }""")
            for _ in range(8):
                page.mouse.wheel(0, 260); page.wait_for_timeout(60)
            fr = page.evaluate("window.__fr.slice(2)")
            if len(fr) >= 12 and sum(1 for x in fr if x > 64) / len(fr) > 0.35:
                add("aviso", "scroll_travando", "a rolagem trava (muitos quadros acima de 64 ms): reduza sombras/filtros pesados, imagens grandes e reflow em cada rolagem.")
    finally:
        for route, _t in pending:
            try:
                route.abort()
            except Exception:
                pass
        ctx.close()
    return f


def audit(browser, base: str, paths: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    titles: Dict[str, str] = {}
    for p in paths:
        out += audit_page(browser, base, p)
    return out


def titles_check(browser, base: str, paths: List[str]) -> List[Dict[str, Any]]:
    """Páginas diferentes com o MESMO título (aba do navegador e histórico viram uma sopa)."""
    if len(paths) < 2:
        return []
    seen: Dict[str, List[str]] = {}
    ctx = browser.new_context()
    try:
        pg = ctx.new_page()
        for p in paths:
            try:
                pg.goto(base + p, wait_until="domcontentloaded", timeout=10000)
                seen.setdefault((pg.title() or "").strip(), []).append(p)
            except Exception:
                continue
    finally:
        ctx.close()
    return [{"severity": "aviso", "kind": "titulos_repetidos", "page": ps[0], "msg": f"{len(ps)} páginas têm o mesmo título \"{t}\" ({', '.join(ps[:4])}): cada página precisa do seu próprio <title>."}
            for t, ps in seen.items() if t and len(ps) >= 2 and len(paths) >= 2 and len(ps) == len(paths)]


def filmstrip(browser, base: str, path: str, out_dir: Path, frames_ms=(0, 90, 220, 600)) -> List[Path]:
    """Quadros da TRANSIÇÃO depois de um clique (para o avaliador VER o movimento, não só a tela parada).
    Clica no controle que mais muda a página; o nome do arquivo diz o instante (ms) em que cada quadro foi tirado."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    pending: list = []
    try:
        ctx.add_init_script(INIT_JS)
        ctx.route("**/*", lambda r: pending.append((r, time.time())) if r.request.method in WRITE else r.continue_())
        pg = ctx.new_page()
        pg.on("dialog", lambda d: d.dismiss())
        try:
            pg.goto(base + path, wait_until="load", timeout=20000)
            pg.wait_for_timeout(1000)
        except Exception:
            return []
        best, best_mut = None, 0
        for c in _candidates(pg, 6):
            if DESTRUCTIVE.search(c["label"] or ""):
                continue
            try:
                pg.evaluate("window.__ux.reset()")
                url0 = pg.url
                pg.click(f'[data-ux-i="{c["i"]}"]', timeout=1500, no_wait_after=True)
                pg.wait_for_timeout(250)
                m = pg.evaluate("__ux.mut") if pg.url == url0 else 0
                if m > best_mut:
                    best, best_mut = c, m
                if pg.url != url0:
                    pg.goto(base + path, wait_until="load", timeout=10000); pg.wait_for_timeout(500); _candidates(pg, 6)
            except Exception:
                continue
        if not best:
            return []
        pg.goto(base + path, wait_until="load", timeout=15000); pg.wait_for_timeout(900)
        _candidates(pg, 6)
        stem = re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-") or "home"
        files: List[Path] = []
        t0 = time.time()
        pg.click(f'[data-ux-i="{best["i"]}"]', timeout=2000, no_wait_after=True)
        for target in frames_ms:
            wait = target / 1000 - (time.time() - t0)
            if wait > 0:
                pg.wait_for_timeout(int(wait * 1000))
            real = int((time.time() - t0) * 1000)
            f = out_dir / f"ux-{stem}-clique-{real:04d}ms.png"
            pg.screenshot(path=str(f)); files.append(f)
        return files
    except Exception:
        return []
    finally:
        for route, _t in pending:
            try:
                route.abort()
            except Exception:
                pass
        ctx.close()


def render(achados: List[Dict[str, Any]]) -> str:
    """Texto para o avaliador e o construtor (vazio se a experiência está boa)."""
    if not achados:
        return ""
    graves = [a for a in achados if a["severity"] == "grave"]
    avisos = [a for a in achados if a["severity"] != "grave"]
    lines = ["EXPERIÊNCIA DE USO (medida por comportamento num navegador real: cliques, espera de 0,9 s simulada, hover, Tab, formulários, navegação):"]
    if graves:
        lines.append("  falhas GRAVES de experiência:")
        lines += [f"  ✗ [{a['kind']}] {a['page']}: {a['msg']}" for a in graves]
    if avisos:
        lines.append("  avisos de experiência:")
        lines += [f"  ! [{a['kind']}] {a['page']}: {a['msg']}" for a in avisos]
    return "\n".join(lines)


def audit_project(project, max_pages: int = 3, out_dir: Optional[Path] = None):
    """Sobe o produto e audita. Devolve (achados, quadros, erro). Nunca levanta exceção."""
    from autodev.quality import playwright_check
    from autodev.quality import visual
    why = playwright_check.available()
    if why:
        return [], [], why
    proc = None
    try:
        proc, port, err = visual.start_product(project)
        if not proc:
            return [], [], f"o produto não subiu: {err}"
        from playwright.sync_api import sync_playwright
        paths = list(visual.pages(project, limit=max_pages))
        with heavy.slot("navegador"), sync_playwright() as pw:
            browser = launch(pw)
            try:
                base = f"http://127.0.0.1:{port}"
                achados = audit(browser, base, paths) + titles_check(browser, base, paths)
                frames = filmstrip(browser, base, paths[0], out_dir) if (out_dir and paths) else []
                return achados, frames, ""
            finally:
                browser.close()
    except Exception as e:
        return [], [], f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        if proc:
            visual.stop(proc)
