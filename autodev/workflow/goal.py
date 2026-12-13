"""O MANDATO (`autodev do`): planejar → executar → avaliar em rodadas, mais a auditoria de UX periódica e a evidência final."""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from autodev.core import verify
from autodev.engines import agent
from autodev.knowledge import memory
from autodev.quality import invariants, probe, uxtasks, visual
from autodev.workflow import planner, priority, requirements, suggestions


class Goal:
    def goal(self, idea: Optional[str], rounds: int = 4, max_tasks_per_plan: int = 8, replan: bool = True) -> Dict[str, Any]:
        try:
            if idea:
                memory.add(self.p.state_dir, "decisao", f"PEDIDO DO DONO ({time.strftime('%Y-%m-%d')}): {idea}", source="dono", pin=True)
            memory.facts(self.p)
            memory.backfill(self.p)
            summary = self._goal(idea, rounds, max_tasks_per_plan, replan)
        finally:
            self._handoff()
        try:                                        # o que este projeto aprendeu vira memória GLOBAL (outros protótipos já nascem sabendo)
            n, why = memory.promote(self.p, self.store, agent, planner._ask)
            if n:
                self.log(f"🧠 {n} aprendizado(s) deste projeto foram para a memória global")
        except Exception as e:
            self.store.event("memoria_promocao_falhou", motivo=f"{type(e).__name__}: {e}"[:200])
        return summary

    def _goal(self, idea: Optional[str], rounds: int = 4, max_tasks_per_plan: int = 8, replan: bool = True) -> Dict[str, Any]:
        summary: Dict[str, Any] = {"rounds": 0, "done": False, "summary": ""}
        goal_file = self.p.state_dir / "goal.txt"
        old = goal_file.read_text() if goal_file.exists() else ""
        if idea:
            goal_file.parent.mkdir(parents=True, exist_ok=True)
            if old and " ".join(idea.split()) not in " ".join(old.split()):      # pedido novo SOMA ao mandato: não o apaga
                idea = f"{old.rstrip()}\n\n# PEDIDO ADICIONAL ({time.strftime('%Y-%m-%d %H:%M')})\n{idea}"
            elif old:
                idea = old
            goal_file.write_text(idea)
        elif old:
            idea = old
        else:
            summary["summary"] = "sem ideia salva: passe a ideia"; return summary
        self._clear_needs()
        findings: List[Dict[str, Any]] = []
        if replan:
            self.prepare()
        ok_req, req_err = requirements.ensure(self.p, self.store, agent, idea, planner._ask)       # matriz: o que define 'pronto'
        if not ok_req:
            self.store.event("requisitos_falhou", motivo=req_err[:300])
            self.log(f"⚠ não consegui montar a matriz de requisitos ({req_err[:160]}); sigo sem ela")
        if replan:
            created, errs = planner.plan(self.p, self.store, agent, idea, max_tasks_per_plan)
            if errs:
                self.log("✗ planejamento inválido: " + "; ".join(errs[:3]))
                self.store.event("plan_falhou", motivo="; ".join(errs)[:400])
                self._needs("nao_planejado", "; ".join(errs)[:400])
                summary["summary"] = "NÃO PLANEJADO (" + "; ".join(errs[:2])[:300] + ")"; summary["needs"] = "nao_planejado"; return summary
            self.log(f"📋 {len(created)} tarefas planejadas:")
            for c in created:
                self.log(f"   {c['id']} [{c.get('kind', 'build')}] {c['title']}" + (f" → {c['req']}" if c.get("req") else ""))
        best, stall = -1, 0
        used = 0
        self.checkpoints = True
        while used < rounds:
            used += 1
            r = used - 1
            summary["rounds"] = used
            res = self.run()
            if res.get("reload"):
                summary["summary"] = "reiniciando para carregar o código novo do AutoDev"; summary["reload"] = True
                break
            cp = res.get("checkpoint") or ""
            if goal_file.exists():                       # sugestões do dono acrescentam ao pedido: o avaliador enxerga a versão atual
                idea = goal_file.read_text()
            if not (self.turns >= self.max_turns or (self.deadline and time.time() > self.deadline)) and self._revive_failed():
                continue                                 # roda de novo as reabertas antes de avaliar
            if self.turns >= self.max_turns or (self.deadline and time.time() > self.deadline):
                summary["summary"] = "orçamento esgotado; rode `autodev run` para continuar"; break
            if res.get("suite_vermelha"):                # avaliar ou planejar agora só queimaria modelo: nenhuma tarefa começa
                why = f"os testes do projeto já falham e o conserto automático não fechou ({res['suite_vermelha']}). Use Tentar de novo no conserto"
                self.store.event("stalled", motivo=why)
                self._needs("suite_vermelha", why)
                summary["summary"] = f"SUÍTE VERMELHA: {why}"; summary["needs"] = "suite_vermelha"; break
            self.store.set_active(phase="avaliando objetivo")
            evidence = self._evidence()
            findings = list(self._findings)
            verdict, errs = planner.assess(self.p, self.store, agent, idea, evidence, findings=findings)
            self.store.set_active()
            if errs:                                     # NUNCA termina em silêncio: o motivo real vai para a tela
                why = "; ".join(errs[:2])[:400]
                self.log("✗ avaliação inválida: " + why)
                self.store.event("assess_falhou", motivo=why)
                self._needs("nao_avaliado", why)
                summary["summary"] = f"NÃO AVALIADO ({why})"; summary["needs"] = "nao_avaliado"; break
            summary["summary"] = verdict.get("summary", "")
            cov = verdict.get("coverage")
            if cov:
                summary["coverage"] = cov
                self.log(f"🔎 avaliação (rodada {r + 1}): {cov['atendidos']}/{cov['total']} requisitos atendidos "
                         f"(core {cov['core_atendidos']}/{cov['core_total']}) — {'ATENDIDO' if verdict['done'] else 'faltam lacunas'}"
                         + (f" — provados agora: {verdict['verificados']}, restam provar: {verdict['restam_verificar']}" if "verificados" in verdict else "")
                         + f" — {summary['summary'][:240]}")
            else:
                self.log(f"🔎 avaliação (rodada {r + 1}): {'ATENDIDO' if verdict['done'] else 'faltam lacunas'} — {summary['summary'][:300]}")
            if verdict["done"] and not cov and requirements.blockers(findings):     # sem matriz: a sonda ainda veta o 'pronto'
                verdict["done"] = False
                self.store.event("done_rejected", regras="sonda")
                self.log("🕵 o avaliador disse 'pronto', mas a sonda de uso real achou erro grave — não aceito.")
            if not verdict["done"]:
                self._plan_orphans(idea)
            if (cp or verdict.get("reverify")) and not verdict["done"]:
                used -= 1                                # checkpoint/reverificação não gastam rodada nem contam como 'sem avanço'
                continue
            if verdict["done"]:
                broken = invariants.violations(self.p) if self.p.cfg.get("product") else {}
                if not broken:
                    summary["done"] = True; break
                self.log(f"⚖ o avaliador disse 'pronto', mas regra imutável falha: {list(broken)} — não aceito.")
                self.store.event("done_rejected", regras=",".join(broken))
                invariants.ensure(self.p, self.store)
                self.p.snapshot_if_dirty()
            elif cov:
                if cov["atendidos"] > best:
                    best, stall = cov["atendidos"], 0
                else:
                    stall += 1
                if stall >= 2:                           # nada avançou em 2 rodadas: não gira em falso, pede ajuda
                    pend = requirements.pending(requirements.load(self.p))
                    why = "sem avanço em 2 rodadas; pendentes: " + ", ".join(f"{i['id']} {i['titulo'][:50]}" for i in pend[:5])
                    self.store.event("stalled", motivo=why[:400], atendidos=cov["atendidos"], total=cov["total"])
                    self._needs("sem_avanco", why)
                    summary["summary"] = f"SEM AVANÇO: {why}"; summary["needs"] = "sem_avanco"; break
            if not self.store.ready() and not suggestions.pending(self.p):
                break
        return summary

    def _plan_orphans(self, idea: str) -> None:
        """Requisito core não atendido SEM nenhuma tarefa na fila não anda sozinho: o código manda planejar o caminho dele (uma vez por requisito)."""
        reqs = requirements.load(self.p)
        orph = [i for i in priority.orphans(self.store.tasks(), reqs, verified_only=True) if i["id"] not in self._orphan_tried][:priority.MAX_ORPHAN_TASKS]
        if not orph:
            return
        self._orphan_tried.update(i["id"] for i in orph)
        ids = ", ".join(i["id"] for i in orph)
        self.log(f"🧭 requisitos core sem nenhuma tarefa na fila: {ids}; planejando o caminho deles")
        self.store.event("orfaos", requisitos=ids)
        self.store.set_active(phase="planejando requisitos sem caminho")
        ask = (f"Os requisitos core abaixo estão NÃO atendidos e NÃO têm nenhuma tarefa na fila. Planeje tarefas pequenas que os façam avançar "
               f"(cada tarefa com `req`), respeitando as decisões fixadas:\n" + requirements.render(
                   {"items": orph}, with_scenario=True) + f"\n\n# PEDIDO\n{idea[:1500]}")
        created, errs = planner.plan(self.p, self.store, agent, ask, len(orph) + 1)
        self.store.set_active()
        if errs:
            self.log("   ✗ não consegui planejar o caminho deles: " + "; ".join(errs[:2])[:200])
            self.store.event("orfaos_falhou", motivo="; ".join(errs)[:300])
        else:
            self.log(f"   ✓ {len(created)} tarefa(s) planejada(s) para: " + ", ".join(f"{c['id']}→{c.get('req')}" for c in created))

    def _ux_pass(self, findings: List[Dict[str, Any]], why: str = "") -> List[str]:
        """ROTINA DE UX: achados medidos viram tarefas de conserto (dedupe, teto, sem insistir para sempre) e a auditoria é marcada como feita."""
        try:
            ids = uxtasks.enqueue(self.p, self.store, findings, requirements.load(self.p))
            uxtasks.mark(self.p, self.store)
            if ids:
                self.log(f"🎨 experiência de uso ({why}): {len(ids)} tarefa(s) de UX criada(s): " + ", ".join(ids))
            return ids
        except Exception as e:
            self.store.event("ux_passada_falhou", motivo=f"{type(e).__name__}: {e}"[:200])
            return []

    def _ux_audit_if_due(self) -> None:
        """No começo do laço: projeto que nunca foi auditado (ou com N tarefas novas) é medido agora e o que estiver errado HOJE vira tarefa."""
        if not self.p.cfg.get("product") or not uxtasks.due(self.p, self.store):
            return
        self.store.set_active(phase="auditando a experiência de uso")
        try:
            achados, _frames, err = uxtasks.measure(self.p)
            if err:
                self.log(f"⚠ auditoria de UX não rodou: {err[:140]}")
                self.store.event("ux_auditoria_falhou", motivo=err[:200])
                return
            graves = sum(1 for a in achados if a["severity"] == "grave")
            self.store.event("ux_auditoria", achados=len(achados), graves=graves)
            self._ux_pass(achados, "auditoria inicial")
        finally:
            self.store.set_active()

    def _evidence(self) -> str:
        suite = self._suite(self.p.dir)
        lines = [f"suíte completa agora: {suite.line()}"]
        if self.p.cfg.get("smoke_cmd"):
            s = verify.run_cmd(self.p.cfg["smoke_cmd"], self.p.dir, self.p.cfg["test_timeout"])
            lines.append(f"smoke_cmd: {s.line()}\n{s.output[-800:]}")
        self._findings = []
        if self.p.cfg.get("product"):
            self.store.set_active(phase="usando o produto de verdade (sonda)")
            rep = probe.run(self.p, self.p.evidence_dir)
            self._findings = rep.get("achados", [])
            lines.append(probe.render(rep))
            if self._findings:
                self._ux_pass(self._findings, "sonda")
            if rep.get("ux_quadros"):
                lines.append("QUADROS DA TRANSIÇÃO depois de um clique (ABRA em ordem; o nome diz o instante em ms; veja se a troca anima ou pisca):\n" + "\n".join(f"- {x}" for x in rep["ux_quadros"]))
            if not rep.get("disponivel"):
                self.log(f"⚠ sonda de uso real indisponível ({rep.get('motivo', '')[:120]}); sigo só com as capturas de tela")
            elif not rep.get("ok"):
                self.log(f"⚠ a sonda não rodou: {rep.get('motivo', '')[:160]}")
            self.store.event("sonda", disponivel=rep.get("disponivel"), ok=rep.get("ok"), graves=sum(1 for a in self._findings if a["severity"] == "grave"),
                             avisos=sum(1 for a in self._findings if a["severity"] != "grave"), motivo=str(rep.get("motivo", ""))[:200])
            self.store.set_active(phase="fotografando o produto")
            shots, err = visual.capture(self.p, self.p.evidence_dir)
            if shots:
                lines.append("CAPTURAS DE TELA do produto rodando de verdade (ABRA cada arquivo e descreva o que vê):\n" + "\n".join(f"- {x}" for x in shots))
                self.store.event("visual", arquivos=len(shots))
            else:
                lines.append(f"captura de tela NÃO foi possível: {err[:300]}")
                self.store.event("visual_falhou", motivo=err[:200])
        lines.append("falhas/lições recentes:\n" + (self.store.lessons(6) or "(nenhuma)"))
        return "\n".join(lines)
