"""CLI: autodev init|plan|run|do|study|status|dashboard|tasks|verify|retry|drop|use"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import time
import traceback
from pathlib import Path

from autodev.core import verify
from autodev.core.project import Project, ProjectError, run_tests
from autodev.core.store import Store
from autodev.core.toolchain import ensure_node
from autodev.engines import agent
from autodev.knowledge import memory
from autodev.quality import invariants, uiquality, uxaudit, uxtasks
from autodev.workflow import blackbox, feedback, handoff, planner, report
from autodev.workflow.runner import Runner

ICON = {"pending": "·", "running": "▶", "done": "✓", "failed": "✗", "dropped": "⊘"}
COLOR = {"pending": "\033[33m", "running": "\033[34m", "done": "\033[32m", "failed": "\033[31m", "dropped": "\033[90m"}
R = "\033[0m"
KNOWN = {"app", "play", "map", "cpu", "flow", "observe", "shims", "ui", "release", "memory", "bundle", "feedback", "report", "check", "init", "plan", "run", "do", "study", "status", "dashboard", "tasks", "verify", "retry", "drop", "use", "-h", "--help"}


def render_status(p: Project, store: Store, events: int = 8) -> str:
    c = store.counts()
    total = sum(c.values())
    pct = int(100 * (c["done"]) / total) if total else 0
    out = [f"\033[1mAutoDev · {p.name}\033[0m  ({p.dir})",
           f"Progresso: {c['done']}/{total} ({pct}%)  pendentes {c['pending']} · rodando {c['running']} · falhas {c['failed']} · removidas {c['dropped']}"]
    st = store.status_file
    if st.exists():
        import json
        s = json.loads(st.read_text())
        if s.get("suite"):
            out.append(f"Última suíte medida: {s['suite'].get('passed')}/{s['suite'].get('total')} testes às {s['suite'].get('when')}")
        a = s.get("active") or {}
        if a.get("task"):
            out.append(f"\033[34mAgora:\033[0m {a.get('task')} · {a.get('phase', '')} · tentativa {a.get('attempt', 0)} · {a.get('model', '')} ({int(time.time() - a.get('since', time.time()))}s)")
    out.append("")
    for t in store.tasks():
        dep = f" ← {','.join(t['depends_on'])}" if t["depends_on"] else ""
        out.append(f"{COLOR[t['status']]}{ICON[t['status']]}{R} {t['id']} [{t.get('kind', 'build')}] {t['title']}{dep}"
                   + (f"\n    \033[31m{(t.get('error') or '').splitlines()[0][:110]}{R}" if t["status"] == "failed" and t.get("error") else "")
                   + (f"  \033[90m@{t['commit']}{R}" if t.get("commit") else ""))
    ev = store.tail_events(events)
    if ev:
        out.append("\nEventos reais (produzidos pelo código):")
        for e in ev:
            rest = {k: v for k, v in e.items() if k not in ("ts", "kind")}
            out.append(f"  {e['ts'][11:]} {e['kind']:<14} {' '.join(f'{k}={str(v)[:60]}' for k, v in rest.items())}")
    return "\n".join(out)


def _runner(p: Project, a) -> Runner:
    import os
    deadline = time.time() + a.hours * 3600 if getattr(a, "hours", None) else None
    return Runner(p, max_turns=getattr(a, "max_turns", 80), deadline=deadline)


def cmd_init(a):
    p = Project.init(Path(a.dir))
    print(f"✓ projeto '{p.name}' pronto em {p.dir}\n  comandos de teste: {p.cfg['test_cmd']}\n"
          f"  edite {p.dir}/CONTEXT.md (resumo curto do projeto) e rode:  autodev -C {p.dir} do \"sua ideia\"")


def cmd_use(a):
    p = Project(Path(a.dir))
    f = p.repo / ".autodev" / "active_project"
    f.parent.mkdir(exist_ok=True)
    f.write_text(str(p.dir))
    print(f"✓ projeto ativo: {p.name}")


def cmd_plan(p, a):
    store = Store(p.state_dir, p.name)
    created, errs = planner.plan(p, store, agent, a.idea, a.max_tasks)
    if errs:
        print("✗ não consegui um plano válido:\n  - " + "\n  - ".join(errs)); return 1
    for c in created:
        print(f"{c['id']} [{c['kind']}] {c['title']}" + (f"  ← {','.join(c['depends_on'])}" if c["depends_on"] else ""))
    print("\nRode `autodev run` para executar.")


def cmd_run(p, a):
    r = _runner(p, a)
    if a.retry_failed:
        for t in r.store.tasks():
            if t["status"] == "failed":
                r.store.update(t["id"], status="pending", attempts=0, replans=0, error=None)
    res = r.run(max_tasks=a.max_tasks, only=a.only)
    print(f"\nResumo: {len(res['done'])} concluídas, {len(res['failed'])} falharam, {len(res['blocked'])} bloqueadas — {res['turns']} turnos de agente")


def cmd_do(p, a):
    r = _runner(p, a)
    res = r.goal(a.idea, rounds=a.rounds, replan=not a.no_plan)
    cov = res.get("coverage")
    cvs = f" — {cov['atendidos']} de {cov['total']} requisitos atendidos (core {cov['core_atendidos']}/{cov['core_total']})" if cov else ""
    print(f"\n{'✅ Objetivo atendido' if res['done'] else '⚠ Objetivo ainda NÃO atendido'}{cvs} após {res['rounds']} rodada(s), {r.turns} turnos.\n{res['summary']}")
    print(render_status(p, r.store, events=0))


def cmd_study(p, a):
    store = Store(p.state_dir, p.name)
    slug = "".join(ch if ch.isalnum() else "-" for ch in a.topic.lower())[:40].strip("-")
    t = store.add({"id": store.next_id(), "kind": "research", "title": f"Estudar: {a.topic[:70]}", "goal": a.topic,
                   "spec": [a.topic], "outputs": [f"docs/research/{slug}.md"], "origin": "manual", "replans": 0})
    print(f"✓ tarefa de pesquisa {t['id']} criada. Rode `autodev run`.")


def cmd_bundle(p, a):
    f = blackbox.bundle(p, a.reason)
    print(f"✓ caixa-preta: {f}  ({f.stat().st_size // 1024} KB)\n  abra LEIA-PRIMEIRO.md dentro dela")


def cmd_release(a):
    from autodev.delivery import release
    try:
        info = release.build(Path(a.out))
    except release.ReleaseError as e:
        print(f"✗ {e}"); return 1
    print(f"✓ montado em {info['out']}  (versão {info['version']})\n  pacotes e site são gerados no build: python3 scripts/build-packages.py && node scripts/build-site.mjs (o Netlify faz isso a cada push)\n  próximo passo: leia o README.md (seção Netlify)")
    return 0


def cmd_play(a):
    from autodev.delivery import play
    if a.list:
        for x in play.products():
            print(f"{'✓' if x['runnable'] else '-'} {x['name']:<20} {x['cmd'] or 'sem produto para abrir'}")
        return 0
    return play.play(a.names or None, open_browser=not a.no_browser)


def cmd_shims(a):
    """Ponteiros transitórios dos caminhos antigos (`autodev.runner` -> `autodev.workflow.runner`) para processos antigos não quebrarem."""
    from autodev.delivery import legacy
    from autodev.paths import PKG_DIR
    if a.remove:
        gone = legacy.remove_shims(PKG_DIR); print(f"✓ {len(gone)} ponteiro(s) removido(s)"); return 0
    if a.write:
        done = legacy.write_shims(PKG_DIR); print(f"✓ {len(done)} ponteiro(s) escrito(s) em {PKG_DIR}"); return 0
    have = [p.stem for p in PKG_DIR.glob("*.py") if legacy.is_shim(p)]
    print(f"{len(have)} ponteiro(s) de caminho antigo presente(s): {', '.join(have) or '-'}"); return 0


def cmd_cpu(a):
    from autodev.workflow import resources
    if a.watch:                                                   # sem o app aberto: olha por conta própria durante N segundos
        s = resources.Sampler(resources.discover_roots, interval=min(5.0, a.watch))
        end = time.time() + a.watch
        while time.time() < end:
            s.sample(); time.sleep(s.interval)
        s.sample()
    r = resources.summary(resources.log_file(), a.min)
    print(json.dumps(r, ensure_ascii=False, indent=1) if a.json else resources.render_summary(r) + f"\n\n(registro bruto: {resources.log_file()})")
    return 0


def cmd_flow(a):
    """Mapa do fluxo de tokens de todos os projetos: etapa por etapa, entrega x desperdício e por quê (o mesmo da tela Fluxo de tokens)."""
    from autodev.core.project import known_projects
    from autodev.paths import REPO_ROOT
    from autodev.workflow import flowmap
    dirs = {}
    for name, d in known_projects(REPO_ROOT).items():
        try:
            dirs[name] = Project(d).state_dir
        except ProjectError:
            pass
    o = flowmap.overview(dirs, time.time() - a.days * 86400 if a.days > 0 else None)
    if a.json:
        print(json.dumps(o, ensure_ascii=False, indent=1))
    else:
        flowmap.print_overview(o)
    return 0


def cmd_observe(a):
    """Por dentro de um projeto em texto: onde a tarefa está, por que espera e os últimos logs (o mesmo do modal do Orquestrador)."""
    from autodev.app.common import _alive
    from autodev.core.project import known_projects
    from autodev.paths import REPO_ROOT
    from autodev.workflow import observe, obstext
    known = known_projects(REPO_ROOT)
    if a.project and a.project not in known:
        print(f"✗ projeto '{a.project}' não encontrado: {', '.join(sorted(known))}"); return 1
    p = Project(known[a.project]) if a.project else Project.find(Path(a.chdir) if a.chdir else None)
    try:
        pid = json.loads((p.state_dir / "app_run.json").read_text()).get("pid")
    except (OSError, ValueError, AttributeError):
        pid = None
    print(obstext.report(p.name, observe.snapshot(p.state_dir, a.task, bool(_alive(pid)))))
    return 0


def cmd_map(a):
    """Mapa do código (pastas e módulos, gerado das docstrings). --write atualiza o bloco do ARCHITECTURE.md."""
    from autodev.delivery import archmap
    from autodev.paths import REPO_ROOT
    if not a.write:
        print(archmap.render()); return 0
    doc = next((p for p in (REPO_ROOT / "ARCHITECTURE.md", REPO_ROOT / "docs" / "ARCHITECTURE.md") if p.exists()), None)
    if not doc:
        print("✗ não achei ARCHITECTURE.md"); return 1
    doc.write_text(archmap.embed(doc.read_text()))
    print(f"✓ mapa atualizado em {doc}")
    return 0


def cmd_app(a):
    from autodev.app.server import serve
    from autodev.app import terminal
    mode, open_browser = terminal.modo(sys.stdout.isatty(), a.browser, a.no_browser)
    kw = {"root": Path(a.root).resolve()} if a.root else {}
    serve(port=a.port, open_browser=open_browser, auto=not a.no_auto, show_terminal=(mode == "terminal"), **kw)


def cmd_report(p, a):
    store = Store(p.state_dir, p.name)
    f = report.write(store)
    print(f.read_text() if a.print else f"✓ relatório: {f}\n  transcrições completas: {store.dir / 'transcripts'}")


def cmd_check(p, a):
    if getattr(a, "apply", False):
        ch = invariants.install_errors(p)
        print("✓ painel de erros visíveis instalado por código em: " + ", ".join(ch) if ch else "• painel de erros visíveis já estava instalado")
        ch = invariants.install_ui(p)
        print("✓ base de interface (autodev-ui.css) instalada por código em: " + ", ".join(ch) if ch else "• base de interface já estava instalada (ou o produto não tem páginas)")
    broken = invariants.violations(p)
    print("Regras imutáveis aplicáveis:\n" + invariants.rules_text(p))
    if not broken:
        print("\n✓ todas as regras imutáveis passam"); return 0
    for rid, errs in broken.items():
        print(f"\n✗ [{rid}] {errs[0][:600]}")
    if a.fix:
        store = Store(p.state_dir, p.name)
        print("\ntarefas criadas:", ", ".join(invariants.ensure(p, store)) or "(já existiam)")
    else:
        print("\n(use `autodev check --fix` para criar a tarefa que conserta, ou `autodev run`, que faz isso sozinho)")
    return 1


def cmd_ui(p: Project, a) -> int:
    """Mede a experiência e a interface do produto rodando (comportamento + layout em 390/768/1280 px); sem modelo, sem gasto.
    --only tipos --page /x --json: usado pelo teste de contrato que o AutoDev escreve para cada tarefa de UX. --tasks: grava as tarefas (só com o laço parado)."""
    as_json = bool(getattr(a, "json", False))

    def out(obj, text):
        print(json.dumps(obj, ensure_ascii=False) if as_json else text)
    if not p.cfg.get("product"):
        out({"achados": [], "erro": "este projeto não tem produto para abrir"}, "este projeto não tem produto para abrir (veja `autodev play --list`)"); return 2
    if a.apply:
        ch = invariants.install_ui(p)
        if not as_json:
            print("✓ base de interface instalada em: " + ", ".join(ch) if ch else "• base de interface já estava instalada")
    only = [x for x in (getattr(a, "only", "") or "").split(",") if x]
    page = getattr(a, "page", None)
    frames_dir = None if (only or as_json) else p.evidence_dir
    achados, frames, err = uxtasks.measure(p, [page] if page else None, only, frames_dir)
    if err:
        out({"achados": [], "erro": err}, f"✗ não consegui medir: {err}"); return 2
    txt = (uiquality.render([x for x in achados if x["kind"] in uiquality.KINDS]) + "\n" + uxaudit.render([x for x in achados if x["kind"] in uxaudit.KINDS])).strip()
    if frames and not as_json:
        txt += "\nquadros da transição: " + ", ".join(str(f) for f in frames)
    if getattr(a, "tasks", False):
        from autodev.workflow import requirements
        ids = uxtasks.enqueue(p, Store(p.state_dir, p.name), achados, requirements.load(p))
        txt += "\ntarefas de UX criadas: " + (", ".join(ids) or "(nenhuma: já estavam na fila ou esgotaram as tentativas)")
    out({"achados": achados, "erro": "", "quadros": [str(f) for f in frames]}, txt or "✓ nenhum defeito de experiência ou interface medido")
    return 1 if any(x["severity"] == "grave" for x in achados) else 0


def cmd_memory(p: Project, a) -> int:
    store = Store(p.state_dir, p.name)
    if a.action == "handoff":
        print(handoff.handoff(p, store)); return 0
    if a.action == "promote":
        n, why = memory.promote(p, store, agent, planner._ask)
        print(f"{n} aprendizado(s) para a memória global" + (f" ({why})" if why else "")); return 0 if not why or n else 1
    if a.action == "revoke":
        print("ok" if a.text and memory.unpin(p.state_dir, a.text) else "id não encontrado"); return 0
    if a.action == "add":
        if not a.text:
            print("uso: autodev memory add \"texto da decisão\" [--global] [--kind regra] [--why motivo]"); return 2
        mid = memory.gadd(a.kind, a.text, a.why, source="dono", pin=True) if a.glob else memory.add(p.state_dir, a.kind, a.text, a.why, source="dono", pin=True)
        print(mid or "texto recusado (curto demais, ou contém caminho local/segredo na memória global)"); return 0 if mid else 1
    if a.action == "search":
        q = a.text or ""
        print((memory.grecall(q, 4000) if a.glob else memory.recall(p.state_dir, q, 4000)) or "(nada relevante)"); return 0
    mine = memory.load(p.state_dir)
    print(f"\033[1mMemória do projeto {p.name}\033[0m ({len(mine)} itens ativos)")
    for i in sorted(mine, key=lambda i: (not i.get("pin"), i["kind"], i["id"])):
        print(f"  {i['id']} {'📌' if i.get('pin') else '  '} [{i['kind']}] {i['text'][:160]}")
    g = memory.gload()
    print(f"\n\033[1mMemória global\033[0m ({len(g)} itens: padrões, lições gerais)")
    for i in g[:30]:
        print(f"  {i['id']} [{i['kind']}] {i['text'][:110]}")
    return 0


def cmd_feedback(p, a):
    store = Store(p.state_dir, p.name)
    if a.action == "ingest":
        created = feedback.ingest(p, store, agent)
        print(f"{len(created)} tarefa(s) criada(s)" if created else "nada novo para ingerir")
    elif a.action == "show":
        item = next((i for i in feedback.load_all(p) if i["id"] == a.id), None)
        if not item:
            print("não encontrado"); return 1
        item = {k: v for k, v in item.items() if k not in ("keyHash", "ipHash", "screenshot")}
        print(json.dumps(item, indent=2, ensure_ascii=False)[:4000])
    elif a.action == "resolve":
        for i in feedback.load_all(p):
            if i["id"] == a.id:
                i["status"] = "resolvido"; feedback._save(p, i); print("ok")
    else:
        items = feedback.load_all(p)
        print(f"{len(items)} feedback(s) em {feedback.folder(p)}")
        for i in items:
            print(f"  {i['id']} [{i['status']}] {i.get('page', '')} — {i['text'][:90]}" + (f"  → {','.join(i.get('tasks', []))}" if i.get("tasks") else ""))


def cmd_verify(p, a):
    s = run_tests(p.cfg, p.dir)
    ev = verify.write_evidence(p.evidence_dir, "manual", p.head(), {"suíte completa": s})
    print(s.line() + f"\nevidência: {ev}")
    if not s.ok:
        print(verify.trim_failure(s.output))
    return 0 if s.ok else 1


def main(argv=None):
    try:
        sys.stdout.reconfigure(line_buffering=True)  # log em arquivo/pipe aparece ao vivo
    except Exception:
        pass
    ensure_node()                                # app e trabalhador: nunca rodar a suíte com um Node velho só porque o PATH do ícone é curto
    argv = list(sys.argv[1:] if argv is None else argv)
    root = argparse.ArgumentParser(prog="autodev", description="Loop autônomo de desenvolvimento que verifica de verdade.")
    root.add_argument("-C", dest="chdir", default=None, help="pasta do projeto (padrão: a pasta atual ou acima)")
    sub = root.add_subparsers(dest="cmd")
    s = sub.add_parser("init", help="prepara uma pasta como projeto AutoDev"); s.add_argument("dir", nargs="?", default=".")
    s = sub.add_parser("use", help="define o projeto padrão"); s.add_argument("dir")
    s = sub.add_parser("plan", help="só planeja (não executa)"); s.add_argument("idea"); s.add_argument("--max-tasks", type=int, default=8)
    s = sub.add_parser("run", help="executa a fila")
    s.add_argument("--max-tasks", type=int); s.add_argument("--only"); s.add_argument("--retry-failed", action="store_true")
    s.add_argument("--max-turns", type=int, default=80); s.add_argument("--hours", type=float)
    s = sub.add_parser("do", help="PLANEJA + EXECUTA + AVALIA até a ideia ficar pronta")
    s.add_argument("idea", nargs="?"); s.add_argument("--rounds", type=int, default=4)
    s.add_argument("--no-plan", action="store_true", help="não planeja de novo: executa a fila e AVALIA (usa a última ideia)")
    s.add_argument("--max-turns", type=int, default=80); s.add_argument("--hours", type=float)
    s = sub.add_parser("study", help="manda estudar/baixar algo"); s.add_argument("topic")
    sub.add_parser("status", help="estado atual")
    s = sub.add_parser("dashboard", help="painel ao vivo"); s.add_argument("--interval", type=int, default=2)
    sub.add_parser("tasks", help="lista tarefas")
    s = sub.add_parser("app", help="abre o aplicativo (painel ao vivo, 1 clique)"); s.add_argument("--port", type=int, default=0, help="0 = automática")
    s.add_argument("--no-browser", action="store_true", help="nunca abre o navegador"); s.add_argument("--browser", action="store_true", help="abre o navegador também quando roda de um terminal (do terminal o padrão é mostrar o painel aqui)"); s.add_argument("--no-auto", action="store_true", help="não retoma o trabalho sozinho ao abrir")
    s.add_argument("--root", default=None, help="raiz com a pasta projetos/ (padrão: a deste AutoDev)")
    s = sub.add_parser("play", help="sobe o PRODUTO de cada projeto (testar tudo de uma vez); sem nome = todos")
    s.add_argument("names", nargs="*"); s.add_argument("--list", action="store_true", help="só lista quem tem produto para abrir"); s.add_argument("--no-browser", action="store_true")
    s = sub.add_parser("release", help="monta a pasta-repositório do AutoDev (README, lançadores Linux/Windows, site para o Netlify, pacotes)")
    s.add_argument("--out", default="autodev-repo", help="pasta de saída (padrão: ./autodev-repo)")
    s = sub.add_parser("bundle", help="gera a CAIXA-PRETA (.zip com tudo para diagnóstico)"); s.add_argument("--reason", default="manual")
    s = sub.add_parser("report", help="relatório de diagnóstico (eventos + transcrições) para o mantenedor"); s.add_argument("--print", action="store_true")
    s = sub.add_parser("shims", help="ponteiros transitórios dos caminhos antigos (--write / --remove)"); s.add_argument("--write", action="store_true"); s.add_argument("--remove", action="store_true")
    s = sub.add_parser("cpu", help="onde a CPU da máquina está indo: por projeto e tipo (laço, testes, navegador), filas de vaga pesada"); s.add_argument("--min", type=float, default=10, help="janela em minutos (padrão 10)"); s.add_argument("--watch", type=float, default=0, help="olha por N segundos antes de resumir (use com o app fechado)"); s.add_argument("--json", action="store_true")
    s = sub.add_parser("flow", help="mapa do fluxo de tokens de todos os projetos (etapas, entrega x desperdício, causas)"); s.add_argument("--days", type=float, default=0, help="só os últimos N dias (padrão: tudo)"); s.add_argument("--json", action="store_true")
    s = sub.add_parser("observe", help="por dentro de um projeto: etapa da tarefa, espera por motor e logs em português"); s.add_argument("project", nargs="?", default=""); s.add_argument("task", nargs="?", default="")
    s = sub.add_parser("map", help="mapa do código (cada pasta e módulo numa linha, das docstrings)"); s.add_argument("--write", action="store_true", help="atualiza o bloco do ARCHITECTURE.md")
    s = sub.add_parser("ui", help="mede a interface do produto rodando (celular/tablet/desktop)"); s.add_argument("--apply", action="store_true", help="instala antes a base autodev-ui.css/js"); s.add_argument("--only", default="", help="tipos de achado separados por vírgula"); s.add_argument("--page", default=None, help="mede só esta página (ex.: /)"); s.add_argument("--json", action="store_true"); s.add_argument("--tasks", action="store_true", help="cria as tarefas de conserto (use com o laço parado)")
    s = sub.add_parser("check", help="confere as regras imutáveis"); s.add_argument("--fix", action="store_true"); s.add_argument("--apply", action="store_true", help="instala por código o painel de erros visíveis (idempotente) nas páginas que não o têm")
    s = sub.add_parser("feedback", help="feedback dos usuários do produto"); s.add_argument("action", nargs="?", default="list", choices=["list", "ingest", "show", "resolve"]); s.add_argument("id", nargs="?")
    s = sub.add_parser("memory", help="memória durável: decisões, lições e padrões (projeto e global)")
    s.add_argument("action", nargs="?", default="show", choices=["show", "add", "search", "handoff", "promote", "revoke"])
    s.add_argument("text", nargs="?"); s.add_argument("--global", dest="glob", action="store_true", help="grava/busca na memória GLOBAL (vale para todos os projetos)")
    s.add_argument("--kind", default="decisao", choices=list(memory.KINDS)); s.add_argument("--why", default="")
    sub.add_parser("verify", help="roda a suíte completa agora e grava evidência")
    s = sub.add_parser("retry", help="recoloca tarefa na fila"); s.add_argument("id")
    s = sub.add_parser("drop", help="remove tarefa da fila"); s.add_argument("id")

    # texto livre: `autodev "adicione X"` == `autodev do "adicione X"`
    rest = [x for x in argv if x != "-C"]
    first = next((x for x in argv if not x.startswith("-") and (argv.index(x) == 0 or argv[argv.index(x) - 1] != "-C")), None)
    if first and first not in KNOWN:
        if " " not in first.strip():
            print(f"comando desconhecido: {first}\nuse: {', '.join(sorted(k for k in KNOWN if not k.startswith('-')))}"); return 2
        i = argv.index(first); argv = argv[:i] + ["do"] + argv[i:]
    a = root.parse_args(argv)

    def _term(*_):          # "Parar" no app: mata os agentes filhos e sai deixando o estado salvo
        agent.kill_all()
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _term)
    proj = None
    try:
        if a.cmd == "init":
            return cmd_init(a)
        if a.cmd == "use":
            return cmd_use(a)
        if a.cmd == "app":
            return cmd_app(a)
        if a.cmd == "play":
            return cmd_play(a)
        if a.cmd == "release":
            return cmd_release(a)
        if a.cmd == "map":
            return cmd_map(a)
        if a.cmd == "cpu":
            return cmd_cpu(a)
        if a.cmd == "flow":
            return cmd_flow(a)
        if a.cmd == "observe":
            return cmd_observe(a)
        if a.cmd == "shims":
            return cmd_shims(a)
        p = proj = Project.find(Path(a.chdir) if a.chdir else None)
        if a.cmd in (None, "status"):
            print(render_status(p, Store(p.state_dir, p.name)))
        elif a.cmd == "tasks":
            print(render_status(p, Store(p.state_dir, p.name), events=0))
        elif a.cmd == "dashboard":
            store = Store(p.state_dir, p.name)
            try:
                while True:
                    sys.stdout.write("\033[H\033[J" + render_status(p, store, events=12) + "\n"); sys.stdout.flush()
                    time.sleep(a.interval)
            except KeyboardInterrupt:
                return 0
        else:
            return {"plan": cmd_plan, "run": cmd_run, "bundle": cmd_bundle, "report": cmd_report, "check": cmd_check, "ui": cmd_ui, "feedback": cmd_feedback, "memory": cmd_memory, "do": cmd_do, "study": cmd_study, "verify": cmd_verify,
                    "retry": lambda p, a: Store(p.state_dir, p.name).update(a.id, status="pending", attempts=0, replans=0, error=None) and print("ok"),
                    "drop": lambda p, a: Store(p.state_dir, p.name).update(a.id, status="dropped") and print("ok")}[a.cmd](p, a)
    except ProjectError as e:
        print(f"✗ {e}"); return 1
    except KeyboardInterrupt:
        print("\ninterrompido (o estado está salvo; rode de novo para retomar)")
        if proj:
            Store(proj.state_dir, proj.name).event("interrompido", comando=a.cmd)
        return 130
    except Exception:     # falha inesperada do próprio AutoDev: registra TUDO na caixa-preta
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        if proj:
            Store(proj.state_dir, proj.name).crash(f"cli:{a.cmd}", tb)
            box = blackbox.auto(proj, f"crash-{a.cmd}")
            print(f"📦 caixa-preta salva: {box}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main() or 0)
