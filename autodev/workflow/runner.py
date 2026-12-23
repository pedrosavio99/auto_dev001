"""O LAÇO AUTÔNOMO, uma tarefa por vez: o CÓDIGO escolhe a tarefa, monta o contexto, roda os testes, decide e faz o merge; o modelo só edita arquivos dentro de um worktree descartável.
A classe `Runner` reúne por herança as partes: `git_ops` (worktree/commit), `builder` (testador/construtor), `research` e `goal` (o mandato)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from autodev.core import verify
from autodev.core.project import file_cmd, git, Project, ProjectError, run_tests
from autodev.core.store import DONE, FAILED, PENDING, RUNNING, Store
from autodev.engines import agent, modelmem
from autodev.engines.groq import groqbrain
from autodev.knowledge import diagnose, learning
from autodev.quality import invariants
from autodev.workflow import blackbox, budget, feedback, greentree, handoff, hygiene, planner, priority, requirements, suggestions, supervisor, wall
from autodev.workflow.runner_shared import BudgetExceeded, GIT_ID, PLACEHOLDER  # noqa: F401  (reexportados: `runner.PLACEHOLDER` etc.)
from autodev.workflow.builder import Builder
from autodev.workflow.git_ops import GitOps
from autodev.workflow.goal import Goal
from autodev.workflow.research import Research


class Runner(GitOps, Builder, Research, Goal):
    _red = _stuck = ""      # suíte já vermelha antes da tarefa / e sem conserto possível

    def __init__(self, project: Project, log=print, max_turns: int = 80, deadline: Optional[float] = None):
        self.p = project
        self.store = Store(project.state_dir, project.name)
        self.log = log
        self.max_turns, self.turns = max_turns, 0
        self.deadline = deadline
        self._findings: List[Dict[str, Any]] = []
        self.checkpoints = False                     # só o fluxo `goal` (que avalia depois) para a fila cedo para avaliar
        self._orphan_tried: set = set()
        self._passed: Optional[Tuple[Any, Dict]] = None   # (árvore, suítes) da última implementação aprovada: não roda de novo o que não mudou
        self._guards: Dict[str, List[str]] = {}      # tarefa -> classes de erro cuja guarda preventiva foi injetada (learning.py)
        self._task_usd: Dict[str, float] = {}        # tarefa -> US$ gastos (provedores pagos por token)
        self._cls: Dict[str, str] = {}               # tarefa -> classe (fase + tipo de arquivo) para a memória de acertos
        self._task_tokens: Dict[str, int] = {}       # tarefa -> tokens reais gastos (todas as tentativas); a tela mostra ao vivo
        try:                                  # selo: este trabalhador serializa o git do repositório (permite 2 projetos no mesmo repo)
            (self.store.dir / "caps.json").write_text(json.dumps({"pid": os.getpid(), "repo_lock": True}))
        except OSError:
            pass
        learning.backfill(self.store)
        self._code_stamp = supervisor.code_stamp()          # o código que ESTE processo carregou
        agent.reset()

    # ---------- infra ----------
    def _turn(self, prompt: str, cwd: Path, model: str, label: str, gate=None) -> agent.AgentResult:
        if self.turns >= self.max_turns:
            raise BudgetExceeded(f"limite de {self.max_turns} turnos de agente atingido")
        if self.deadline and time.time() > self.deadline:
            raise BudgetExceeded("tempo limite atingido")
        self.turns += 1
        self.store.set_active(**{**self.store.active, "phase": label, "model": agent.shown(model)})
        g = learning.hint(self._guards.get(self.store.active.get("task") or "", []), label)
        if g:
            prompt = prompt + "\n\n" + g
        agent.set_context(phase=label, attempt=int(self.store.active.get("attempt") or 1), task=self.store.active.get("task"),
                          gate=self._logged(gate, label) if gate else None)
        tid = self.store.active.get("task") or "_geral"
        before, live_tok = self._task_tokens.get(tid, 0), [0]
        usd0, live_usd = self._task_usd.get(tid, 0.0), [0.0]
        self.store.update_active(model_live=agent.shown(model), tok_task=before, tok_turn=0, usd_task=round(usd0, 4))

        def on_ev(e: Dict[str, Any]) -> None:           # transparência: qual modelo/chave está respondendo AGORA e quanto já gastou
            try:
                if isinstance(e.get("tokens"), int):
                    live_tok[0] += e["tokens"]
                    self.store.update_active(tok_turn=live_tok[0], tok_task=before + live_tok[0])
                if isinstance(e.get("custo"), (int, float)):
                    live_usd[0] += e["custo"]
                    self.store.update_active(usd_task=round(usd0 + live_usd[0], 4))
                if e.get("modelo"):
                    self.store.update_active(model_live=e["modelo"], chave=e.get("chave", ""))
            except Exception:
                pass
            self.store.live(e)
        try:
            res = agent.run(prompt, cwd, model, self.p.cfg["agent_timeout"], on_event=on_ev)
        finally:
            agent.clear_context()                       # planejar/avaliar/triar (fora de _turn) nunca herdam a fase de uma tentativa
        self._task_tokens[tid] = before + (res.tokens or live_tok[0])
        self._task_usd[tid] = usd0 + (res.cost or live_usd[0])
        self.store.update_active(model_live=res.model or model, tok_task=self._task_tokens[tid], tok_turn=0, usd_task=round(self._task_usd[tid], 4))
        self.store.transcript(self.store.active.get("task") or "_geral", label, model, prompt, res, self._changes(cwd))
        self.store.event("agent_turn", task=self.store.active.get("task"), phase=label, model=model, model_real=res.model or model,
                         ok=res.ok, seconds=round(res.seconds, 1), tokens=res.tokens, usd=round(res.cost or 0.0, 5), error=res.error[:150])
        return res

    def _logged(self, gate, label: str):
        """O portão que vai para dentro da chamada, anotando cada conferência no histórico (é assim que se mede se ele ajuda)."""
        tid = self.store.active.get("task")

        def f(text: str) -> Optional[str]:
            problem = gate(text)
            self.store.event("portao", task=tid, phase=label, ok=not problem, motivo=(problem or "")[:200])
            return problem or None
        return f

    def _verdict(self, phase: str, r: Optional[agent.AgentResult], ok: bool) -> None:
        """Livro-razão do Groq: a tentativa foi aceita (teste vermelho válido / código passou) ou recusada? Falha de infraestrutura não conta."""
        if r is None or r.infra:
            return
        try:
            tid = self.store.active.get("task")
            modelmem.record(r.model or "?", phase, tid, self._cls.get(tid or "", phase), ok, r.tokens, r.cost, r.seconds)       # memória de acertos por modelo/tarefa
            groqbrain.record(phase, groqbrain.engine_of(r.model), ok)
        except OSError:
            pass

    def _suite(self, pdir: Path, file: Optional[str] = None) -> verify.Suite:
        scratch = self.p.worktrees in pdir.parents                 # só em worktree descartável: na pasta do dono nada é apagado
        before = self._untracked(pdir) if scratch else set()
        # um arquivo só não ganha prazo esticado: laço no código continua sendo da tarefa
        res = verify.run_cmd(file_cmd(self.p.cfg, file), pdir, self.p.cfg["test_timeout"]) if file else run_tests(self.p.cfg, pdir)
        if scratch:
            for f in self._untracked(pdir) - before:                # o que a própria suíte criou é sobra, não entrega
                (pdir / f).unlink(missing_ok=True)
        return res

    def _base_suite(self, pdir: Path, tid: str) -> Tuple[verify.Suite, str]:
        """A suíte BASE (antes de a tarefa mexer em qualquer coisa). Se esta árvore, sem nenhuma mudança, já passou inteira com o mesmo comando
        (a tarefa anterior acabou de provar e o merge ficou idêntico), repete o resultado em vez de gastar minutos de CPU. Devolve (suíte, nota)."""
        cmd = self.p.cfg["test_cmd"]
        try:
            clean = not git(pdir, "status", "--porcelain").strip()
            tree = git(pdir, "rev-parse", "HEAD^{tree}") if clean else ""
        except ProjectError:
            tree = ""
        hit = greentree.lookup(self.store.dir, tree, cmd)
        if hit:
            return verify.Suite(True, 0, hit["total"], hit["passed"], 0, 0.0, "", cmd), f" — reaproveitada: esta árvore já passou inteira em {hit['task']}"
        return self._full_suite(pdir, tid)[0], ""

    def _remember_green(self, wt: Path, sha: str, merged: str, tid: str, suite: Optional[verify.Suite]) -> None:
        """Depois do merge: se o que ficou no repositório é EXATAMENTE a árvore que acabou de passar na suíte completa, anota para a próxima tarefa."""
        if not suite or not suite.ok or suite.slow or not suite.total:
            return
        try:
            tested, now = git(wt, "rev-parse", f"{sha}^{{tree}}"), git(self.p.repo, "rev-parse", f"{merged}^{{tree}}")
        except ProjectError:
            return
        if tested == now:
            greentree.record(self.store.dir, now, self.p.cfg["test_cmd"], suite.total, suite.passed, tid)

    def _full_suite(self, pdir: Path, tid: str) -> Tuple[verify.Suite, Optional[verify.Suite]]:
        """Suíte completa; se falhar, roda mais uma vez antes de culpar alguém. Devolve (resultado, 1ª rodada se o teste era instável)."""
        first = self._suite(pdir)
        if first.ok or not first.total:                             # 0 testes = ambiente/timeout: repetir não esclarece nada
            return first, None
        again = self._suite(pdir)
        if not again.ok:
            return again, None
        names = "; ".join(n for n, _ in verify.tap_failures(first.output))[:300] or first.line()
        self.store.event("suite_instavel", task=tid, testes=names)
        self.log(f"  ≈ teste instável (falhou e passou sem mudança): {names[:160]}")
        return again, first

    # ---------- run principal ----------
    def run(self, max_tasks: Optional[int] = None, only: Optional[str] = None) -> Dict[str, Any]:
        lock = self._lock()
        done_now, failed_now = [], []
        checkpoint, reload, self._stuck = "", False, ""
        try:
            snap = self.p.snapshot_if_dirty()
            if snap:
                self.log(f"• mudanças locais salvas em commit {snap} (para os worktrees enxergarem)")
            for t in self.store.tasks():           # sobras de um run que morreu no meio
                if t["status"] == RUNNING:
                    self._cleanup(t["id"])
                    self.store.update(t["id"], status=PENDING, error="run anterior interrompido")
            if self.p.cfg.get("product"):
                self.store.set_active(phase="feedback/regras")
                feedback.ingest(self.p, self.store, agent, self.log)
                for tid in invariants.ensure(self.p, self.store):
                    self.log(f"⚖ regra imutável violada: criada a tarefa {tid} (prioridade máxima)")
                if self.p.snapshot_if_dirty():
                    self.log("• base de interface instalada por código e salva em commit")
                self._ux_audit_if_due()
                self.store.set_active()
            n = 0
            while True:
                if not only:
                    self._take_suggestions()           # sugestões que o dono escreveu enquanto isso entram na fila entre uma tarefa e outra
                    if n % 10 == 0:
                        self._tidy_queue()
                    self._wall_release()
                reqs = requirements.load(self.p)
                ready = priority.rank(self.store.tasks(), reqs, only)           # por valor, com motivo (autodev/workflow/priority.py)
                if not ready or (max_tasks and n >= max_tasks):
                    break
                if not only and supervisor.code_stamp() > self._code_stamp + 1:      # código do AutoDev mudou: recarrego ENTRE tarefas (nunca no meio de uma)
                    self.store.event("reload_codigo", motivo="o código do AutoDev mudou")
                    self.log("♻ código novo do AutoDev: reinicio sozinho para carregá-lo")
                    reload = True
                    break
                if self.checkpoints and not only:
                    why_cp = priority.needs_checkpoint(self.store, self.store.tasks(), reqs)
                    if why_cp:                                                 # avalia agora, não só quando a fila acabar
                        self.store.event("checkpoint", motivo=why_cp)
                        self.log(f"⏸ checkpoint: {why_cp}; avalio antes de seguir")
                        checkpoint = why_cp
                        break
                t = ready[0]
                n += 1
                if t["_why"]:
                    self.store.event("task_pick", task=t["id"], pontos=t["_score"], motivos="; ".join(t["_why"])[:300])
                    self.log(f"  ↳ próxima {t['id']}: " + "; ".join(t["_why"][:3]))
                if not only and (self._wall_guard(t) or self._presplit(t)):
                    continue                           # a triagem dividiu a tarefa antes de gastar outra tentativa: a fila se reordena
                ok = self.run_task(t["id"])
                if self._red:                                  # adiada: não foi tentada, não conta como falha
                    if self._stuck or only:
                        break
                    continue
                (done_now if ok else failed_now).append(t["id"])
        except BudgetExceeded as e:
            self.log(f"⏹  {e}")
            self.store.event("budget_stop", reason=str(e))
            for t in self.store.tasks():
                if t["status"] == RUNNING:
                    self._cleanup(t["id"])
                    self.store.update(t["id"], status=PENDING, error=f"interrompida: {e}")
        finally:
            self.store.set_active()
            lock.unlink(missing_ok=True)
        return {"done": done_now, "failed": failed_now, "blocked": [t["id"] for t in self.store.blocked()],
                "turns": self.turns, "checkpoint": checkpoint, "reload": reload,
                "suite_vermelha": self._stuck}

    def _revive_failed(self) -> List[str]:
        """SEGUNDA CHANCE AUTOMÁTICA: tarefa que falhou (e esgotou a triagem) é reaberta UMA vez, agora com a memória do que deu errado,
        em vez de ficar 'precisando de você'. Falha de ambiente (cota/modelo/rede) também volta. Decisão de produto (precisa_de_voce) não."""
        out: List[str] = []
        for t in self.store.tasks():
            d = diagnose.diagnose(t) if t["status"] == FAILED else None
            if d and t.get("revives", 0) < 1 and not d["precisa_de_voce"]:
                self.store.update(t["id"], status=PENDING, attempts=0, replans=0, error=None, revives=t.get("revives", 0) + 1)
                self.store.event("task_revived", task=t["id"], motivo=d["titulo"])
                out.append(t["id"])
        if out:
            self.log(f"↻ segunda chance automática para {len(out)} tarefa(s) que falharam: {', '.join(out)}")
        return out

    def _take_suggestions(self) -> None:
        if not suggestions.pending(self.p):
            return
        self.store.set_active(phase="lendo sugestões do dono")
        try:
            suggestions.ingest(self.p, self.store, agent, self.log)
        finally:
            self.store.set_active()

    def run_task(self, tid: str) -> bool:
        t = self.store.update(tid, status=RUNNING, attempts=0, error=None)
        self.store.set_active(task=tid, title=t["title"], phase="preparando", attempt=0)
        self.store.event("task_start", task=tid, title=t["title"], tipo=t.get("kind", "build"))
        self.log(f"\n▶ {tid} [{t.get('kind', 'build')}] {t['title']}")
        gc = learning.guard_classes(self.store, t)
        if gc:
            self._guards[tid] = gc
            for c in gc:
                learning.record(self.store, "guard", task=tid, cls=c)
            self.log(f"  ⚠ guarda preventiva ({', '.join(gc)}): esta classe de erro já se repetiu")
        wt, branch = self._worktree(tid)
        self._red = ""                      # o construtor preenche se a suíte já estiver vermelha antes da tarefa
        try:
            if t.get("kind") == "research":
                ok, info = self._research(t, wt)
            elif t.get("repair_base"):
                ok, info = self._repair(t, wt)
                if ok and info is None:                    # já está verde (o que derrubava sumiu): nada a integrar
                    self.store.update(tid, status=DONE, error=None)
                    self.store.event("suite_ja_verde", task=tid)
                    self.log(f"✓ {tid}: a suíte já está verde, nada a consertar")
                    return True
            else:
                ok, info = self._build(t, wt)
            if ok:
                self._finish(t, wt, branch, info)
                return True
            return self._postpone(t) if self._red else self._fail(t, info)
        except BudgetExceeded:
            raise
        except Exception as e:  # erro de infraestrutura nunca pode matar o run inteiro
            self.store.event("task_error", task=tid, error=str(e)[:300])
            self.store.update(tid, status=FAILED, error=f"erro interno: {e}"[:500])
            self.log(f"✗ {tid} erro interno: {e}")
            return False
        finally:
            self._cleanup(tid)

    def _presplit(self, t: Dict[str, Any]) -> bool:
        """Tarefa que já estourou o tempo (ou falhou) várias vezes é DIVIDIDA pela triagem ANTES de gastar mais uma tentativa de 15 min. Uma vez por tarefa."""
        if t.get("dividida") or t.get("kind") == "research" or t.get("repair_base"):
            return False
        h = budget.history(self.store, t["id"])
        if budget.verdict(h) != "dividir":
            return False
        self.store.update(t["id"], dividida=True)
        self.store.set_active(task=t["id"], title=t["title"], phase="dividindo a tarefa", attempt=0)
        self.log(f"  ✂ {t['id']} já falhou {h['falhas']}x ({h['tempo']} por tempo): a triagem divide antes de tentar de novo")
        analysis, errs = planner.triage(self.p, self.store, agent, self.store.get(t["id"]), "A tarefa NÃO foi tentada de novo agora: o histórico abaixo pede para dividir.\n\n" + budget.hint(h))
        self.store.event("pre_divisao", task=t["id"], ok=not errs, analise=analysis[:200])
        self.store.set_active()
        return not errs

    def _wall_guard(self, t: Dict[str, Any]) -> bool:
        """Tarefa que mexe num arquivo colado num TETO de teste (que tarefas diferentes já quebraram) espera o conserto de folga, em vez de queimar 3 a 4 M de tokens por tentativa."""
        if t.get("repair_base") or t.get("kind") == "research" or str(t.get("origin", "")).startswith("auto:muro") or t.get("muro"):
            return False
        walls = wall.active(self.p.state_dir)
        if not walls:
            return False
        texts = self._test_texts(self.p.dir)
        blurb = " ".join([t.get("title", ""), t.get("goal", ""), t.get("contract", ""), *map(str, t.get("spec", [])), *map(str, t.get("reads", []))])
        for w in walls:
            src = wall.mentioned(w, list(t.get("files", [])), texts, blurb)
            if not src:
                continue
            k = wall.key(w["name"])
            fix = next((x for x in self.store.tasks() if str(x.get("origin", "")) == f"auto:muro:{k}"), None)
            if fix is None:
                fix = self.store.add({"id": self.store.next_id(), "status": PENDING, "depends_on": [], **wall.fix_task(w, src)})
                self.store.event("muro_conserto", task=fix["id"], teste=w["name"][:120], arquivo=w["file"], tarefas=w["tasks"][:6])
                self.log(f"  🧱 muro: {len(w['tasks'])} tarefas quebraram em «{w['name'][:70]}»; criada a tarefa {fix['id']} para abrir folga")
            self.store.update(t["id"], depends_on=list(t.get("depends_on", [])) + [fix["id"]], muro=fix["id"])
            self.store.event("muro_adiou", task=t["id"], conserto=fix["id"], teste=w["name"][:120])
            return True
        return False

    def _wall_release(self) -> None:
        """O conserto de folga acabou: entregue fecha o muro; falhou fecha também e solta quem esperava (sem outro conserto em laço)."""
        for fix in [x for x in self.store.tasks() if str(x.get("origin", "")).startswith("auto:muro:")]:
            if fix["status"] not in (DONE, FAILED, "dropped"):
                continue
            for w in [w for w in wall.active(self.p.state_dir) if wall.key(w["name"]) == fix["origin"].rsplit(":", 1)[-1]]:
                wall.close(self.p.state_dir, w["name"], "entregue" if fix["status"] == DONE else "falhou")
            if fix["status"] == FAILED:
                for x in self.store.tasks():
                    if x.get("muro") == fix["id"] and fix["id"] in x.get("depends_on", []):
                        self.store.update(x["id"], depends_on=[d for d in x["depends_on"] if d != fix["id"]])

    def _tidy_queue(self) -> None:
        """Tarefas pendentes que pedem a mesma coisa viram uma só (feedback repetido enchia a fila)."""
        dropped = hygiene.merge_similar(self.store)
        if dropped:
            self.log(f"  ⌫ fila enxuta: {len(dropped)} tarefa(s) repetida(s) descartada(s) ({', '.join(a for a, _ in dropped[:6])})")

    def _postpone(self, t: Dict[str, Any]) -> bool:
        """Suíte vermelha ANTES da tarefa: ela nem foi tentada. Volta para a fila (sem triagem, lição nem tentativa) e o conserto passa na frente."""
        tid = t["id"]
        self._guards.pop(tid, None)
        self.store.update(tid, status=PENDING, attempts=0, error=None)
        self.store.event("tarefa_adiada", task=tid, reason=self._red)
        self.log(f"  ↺ {tid} volta para a fila: a suíte já estava vermelha antes dela ({self._red})")
        if not self._ensure_repair(self._red):
            self._stuck = self._red
        return False

    def _ensure_repair(self, line: str) -> bool:
        """UM conserto por vez para a suíte vermelha. False = o conserto falhou e nada foi entregue desde então: criar outro seria queimar modelo em laço."""
        tasks = self.store.tasks()
        repairs = [t for t in tasks if t.get("repair_base")]
        if any(t["status"] in (PENDING, RUNNING) for t in repairs):
            return True
        delivered = max((float(t.get("updated") or 0) for t in tasks if t["status"] == DONE), default=0.0)
        if any(t["status"] == FAILED and float(t.get("updated") or 0) > delivered for t in repairs):
            return False
        tid = self.store.next_id()
        self.store.add({"id": tid, "kind": "build", "repair_base": True, "priority": 0, "replans": 2, "origin": "auto:suite-vermelha",
                        "title": "Consertar a suíte de testes que já falha",
                        "goal": f"A suíte do projeto já falha antes de qualquer mudança nova ({line}). Deixe-a verde sem apagar testes.",
                        "files": [], "test_file": None, "contract": "", "spec": [], "depends_on": []})
        self.store.event("repair_base", task=tid, line=line)
        self.log(f"🩹 a suíte já falha ({line}): criada a tarefa {tid} (vai na frente de tudo)")
        return True

    def _fail(self, t: Dict[str, Any], reason: str) -> bool:
        tid = t["id"]
        self.log(f"✗ {tid} falhou: {reason.splitlines()[0][:160] if reason else '?'}")
        cls = learning.classify(reason)
        if cls.startswith("infra_"):
            # FALHA DE AMBIENTE (cota/modelo/rede): a tarefa não tem culpa. Sem triagem (modelo forte), sem lição, volta para a fila.
            learning.record(self.store, "infra", task=tid, cls=cls)
            self.store.event("task_failed", task=tid, reason=reason[:300], infra=True)
            n = int(self.store.get(tid).get("infra_retries", 0))
            if n < learning.MAX_INFRA_RETRIES:
                self.store.update(tid, status=PENDING, attempts=0, error=f"ambiente: {reason[:300]}", infra_retries=n + 1)
                self.log(f"  ↺ falha do ambiente ({cls[6:]}): a tarefa volta para a fila, sem triagem nem lição ({n + 1}/{learning.MAX_INFRA_RETRIES})")
            else:
                self.store.update(tid, status=FAILED, error=reason[:800])
            return False
        learning.record(self.store, "fail", task=tid, cls=cls)
        if tid in self._guards:
            learning.record(self.store, "outcome", task=tid, ok=False, attempts=int(self.store.get(tid).get("attempts") or 99))
            self._guards.pop(tid, None)
        self.store.event("task_failed", task=tid, reason=reason[:300])
        self.store.add_lesson(f"{tid} ({t['title']}) falhou: {reason[:200]}", t.get("files"))
        cur = self.store.update(tid, status=FAILED, error=reason[:800])
        h = budget.history(self.store, tid)
        state = budget.verdict(h)
        if state == "parar":                                # disjuntor: a mesma tarefa já falhou demais, mais uma triagem só queimaria modelo
            self.store.update(tid, status="dropped", error=f"disjuntor: {h['falhas']} falhas ({h['tempo']} por tempo, {h['bloqueios']} bloqueios); o requisito volta ao planejador. Último: {reason[:300]}")
            self.store.event("disjuntor", task=tid, falhas=h["falhas"], tempo=h["tempo"], bloqueios=h["bloqueios"])
            self.log(f"  ⛔ disjuntor: {tid} falhou {h['falhas']}x; encerrada (o requisito volta ao planejamento)")
            return False
        if cur.get("replans", 0) < 2 or (state == "dividir" and cur.get("replans", 0) < 4):
            self.log("  ↺ triagem: o modelo forte vai reavaliar o plano…")
            self.store.set_active(task=tid, title=t["title"], phase="triagem", attempt=0)
            analysis, errs = planner.triage(self.p, self.store, agent, cur, reason + (f"\n\n# HISTÓRICO DESTA TAREFA\n{budget.hint(h)}" if state != "ok" else ""))
            if not errs:
                self.log(f"  ↺ plano ajustado: {analysis[:160]}")
            else:
                self.log(f"  ↺ triagem sem proposta válida: {errs[0][:120]}")
        if self.store.get(tid)["status"] == FAILED:   # falhou de vez: já deixa tudo na caixa-preta
            box = blackbox.auto(self.p, f"falha-{tid}")
            if box:
                self.log(f"  📦 caixa-preta salva: {box.name}")
        return False

    # ---------- PREPARAR uma pasta existente: estudar o que há e checar se a suíte já nasce quebrada ----------
    def prepare(self) -> None:
        snap = self.p.snapshot_if_dirty()
        if snap:
            self.log(f"• mudanças locais salvas em commit {snap}")
        if planner.needs_analysis(self.p):
            self.log("🔬 a pasta já tem código e o CONTEXT.md está em branco: o analista vai estudar o projeto…")
            ok, err = planner.analyze(self.p, self.store, agent)
            self._restore_except(self.p.cfg["brief"])
            if ok:
                self.p.snapshot_if_dirty()
                self.log("   ✓ CONTEXT.md escrito a partir do código real")
            else:
                self.log(f"   ⚠ análise não concluída ({err[:120]}); sigo com o mapa do código")
        self.store.set_active(phase="conferindo a suíte de testes")
        base = self._suite(self.p.dir)
        self.store.set_active()
        if not base.ok and not base.slow:
            self._ensure_repair(base.line())

    # ---------- fechamento: evidência + merge ----------
    def _finish(self, t: Dict[str, Any], wt: Path, branch: str, info: Dict[str, Any]) -> None:
        tid = t["id"]
        self.store.set_active(**{**self.store.active, "phase": "integrando"})
        if tid in self._guards:                       # a guarda ajudou? (passou em até 2 tentativas) — é isso que decide se ela continua existindo
            learning.record(self.store, "outcome", task=tid, ok=True, attempts=int(self.store.get(tid).get("attempts") or 1))
            self._guards.pop(tid, None)
        sha = self._commit(wt, f"feat({tid}): {t['title']}")
        try:  # auditoria de escopo: o que o agente mexeu além do declarado (só registra; o relatório mostra)
            base = git(self.p.repo, "merge-base", sha, self.p.branch())
            changed = git(wt, "diff", "--name-only", base, sha).splitlines()
            rel = (self.p.rel.as_posix() + "/") if str(self.p.rel) != "." else ""
            ok_prefix = tuple(rel + x for x in (list(t.get("files", [])) + list(t.get("outputs", [])) + list(t.get("protect", []))
                              + list((t.get("fixtures") or {}).keys()) + [t.get("test_file") or "", "docs/", "tests/"]) if x)
            extra = [c for c in changed if not c.startswith(ok_prefix)]
            if extra and not t.get("repair_base"):
                self.store.event("scope_extra", task=tid, arquivos=", ".join(extra)[:300])
        except Exception:
            pass
        ev = verify.write_evidence(self.p.evidence_dir, tid, sha, info["suites"],
                                   note=f"modelo={info['model']} tentativa={info['attempt']} tipo={t.get('kind', 'build')}")
        snap = self.p.snapshot_if_dirty()             # arquivo mexido na pasta durante a tarefa: sem isto o git recusa e a entrega se perde
        if snap:
            self.log(f"• mudanças locais salvas em commit {snap} antes de integrar")
        try:
            git(self.p.repo, *GIT_ID, "merge", "--no-ff", "-q", "-m", f"autodev: {tid} {t['title']}", branch)
        except ProjectError as e:
            git(self.p.repo, "merge", "--abort", check=False)
            raise ProjectError(f"merge falhou (arquivos locais conflitantes?): {e}")
        merged = self.p.head()
        self._remember_green(wt, sha, merged, tid, info["suites"].get("suíte completa"))
        self.store.update(tid, status=DONE, commit=merged, evidence=str(ev), error=None)
        self.store.event("task_done", task=tid, commit=merged, model=info["model"], attempt=info["attempt"],
                         tests=info["suites"].get("suíte completa").line())
        self.log(f"✓ {tid} concluída e integrada em {merged} — evidência: {ev.name}")
        if self.p.cfg.get("product"):
            for fid in feedback.sync_resolved(self.p, self.store, merged):
                self.store.event("feedback_resolvido", id=fid, commit=merged)
        suggestions.sync(self.p, self.store)
        if self.p.cfg.get("product") and self._touches_ui(t):
            try:                                        # tela nova ou mudada: a base de interface entra por código, sem esperar o próximo run
                ch = invariants.install_ui(self.p)
                if ch:
                    self.p.snapshot_if_dirty()
                    self.log("• base de interface aplicada por código em: " + ", ".join(ch[:4]))
            except Exception as e:
                self.store.event("ui_instalacao_falhou", motivo=f"{type(e).__name__}: {e}"[:200])
        self._handoff()

    # ---------- objetivo: planejar -> executar -> avaliar -> repetir ----------
    def _needs(self, kind: str, reason: str) -> None:
        """Marca que o AutoDev NÃO terminou por falha dele (não do produto): o app mostra 'Preciso de você' + 'Tentar de novo'."""
        (self.p.state_dir / "needs.json").write_text(json.dumps({"kind": kind, "reason": reason[:600], "t": time.time()}, ensure_ascii=False))

    def _clear_needs(self) -> None:
        (self.p.state_dir / "needs.json").unlink(missing_ok=True)

    def _handoff(self) -> None:
        try:
            handoff.handoff(self.p, self.store)
        except Exception as e:                      # o resumo é auxiliar: jamais derruba o trabalho
            self.log(f"⚠ HANDOFF não atualizado: {type(e).__name__}: {e}")
