"""CONSTRUIR uma tarefa: prompts do testador e do construtor, a escada de modelos, a checagem por código do que foi construído e o reparo."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from autodev.core import testcheck, verify
from autodev.core.project import file_cmd, git
from autodev.engines import agent, modelmem
from autodev.engines.claude import claudemotor
from autodev.engines.deepseek import deepseekkeys
from autodev.engines.groq import groqbrain
from autodev.engines.openrouter import orkeys
from autodev.knowledge.context import build_pack
from autodev.quality import impacted, modular, oldtest, uiquality, uxtasks
from autodev.workflow import budget, feedback, wall

ENV_FAIL = "AMBIENTE:"          # começo do problema quando o runner falha sem nenhum teste falhar: não é culpa do modelo
IMPORT_LINE = re.compile(r"^\s*(?:import\b|from\b|(?:const|let|var)\b.*\brequire\()")   # acrescentar um caso pode mexer nos imports



TESTER_CTX = 12000            # caracteres de código que o testador recebe (mapa + trechos dos arquivos da tarefa); sem isto ele gastava ~10 inspeções por execução


class Builder:
    # ---------- BUILD: teste primeiro, depois implementação ----------
    def _models(self, key: str, task: Optional[Dict[str, Any]] = None) -> List[str]:
        if task and task.get("models"):          # a tarefa pode fixar seus próprios modelos
            return claudemotor.ladder(list(task["models"]), key, pinned=True)
        m = self.p.cfg["models"].get(key) or self.p.cfg["models"]["build"]
        ladder = claudemotor.ladder(m if isinstance(m, list) else [m], key)       # Claude: fora (padrão) ou 2º degrau do código (ligado)
        if key == "build":                        # dois degraus no mesmo modelo real (ex.: os dois `gemini-*` caindo no SenseNova) não é escalar
            spares = [orkeys.spare(), claudemotor._name("medium") if claudemotor.usable("builder")[0] else None]   # outro modelo de verdade: OpenRouter, senão o Claude
            ladder = agent.dedupe_ladder(ladder, agent.head, next((x for x in spares if x and x not in ladder), None))
        phase = {"build": "builder", "test": "tester", "research": "researcher"}.get(key, key)
        if not task:
            return ladder
        cls = modelmem.task_class(phase, task)
        self._cls[task["id"]] = cls
        try:                                      # memória de acertos: quem já passou esta tarefa vai na frente; quem não resolve sai; custo esperado decide o resto
            ladder, why = modelmem.arrange(ladder, lambda g: deepseekkeys.identity(g, phase), phase, task["id"], cls)
            for w in why:
                self.log(f"  ◆ memória de acertos: {w}")
        except OSError:
            pass
        if key == "build":                        # tarefa que já falhou várias vezes: o motor forte assume (dentro do teto), em vez de repetir o barato
            state = budget.verdict(budget.history(self.store, task["id"]))
            strong = claudemotor._name("medium") if state != "ok" and claudemotor.usable("builder")[0] else ""
            if strong and ladder[:1] != [strong]:
                ladder = budget.escalate(ladder, state, strong)
                self.log(f"  ◆ disjuntor: {task['id']} já falhou {budget.history(self.store, task['id'])['falhas']}x; {agent.shown(strong)} assume")
                self.store.event("disjuntor_escalou", task=task["id"], estado=state)
        return ladder

    def _prompts(self, t: Dict[str, Any], wt: Path, pdir: Path) -> Tuple[str, str]:
        fcmd = file_cmd(self.p.cfg, t["test_file"])
        spec = "\n".join(f"- {s}" for s in t["spec"])
        reads = "\n".join(f"- {r}" for r in t.get("reads", []))
        head = (f"# TAREFA {t['id']}: {t['title']}\n{t['goal']}\n\n## Contrato (API exata)\n{t['contract']}\n\n"
                f"## Comportamentos exigidos\n{spec}\n"
                + (f"\n## Leia antes\n{reads}\n" if reads else "")
                + f"\n## Arquivos de implementação previstos\n" + "\n".join(f"- {f}" for f in t["files"])
                + f"\n\nTrabalhe SOMENTE dentro de {pdir}. Não toque em nada fora dessa pasta.")
        hint = ("\n" + uiquality.TEST_HINT) if self._touches_ui(t) else ""
        tester = (f"Você é o TESTER. Escreva SOMENTE o arquivo `{t['test_file']}`. Não crie nem altere nenhum outro arquivo.\n"
                  f"- O teste deve FALHAR agora (a implementação ainda não existe) e PASSAR quando a implementação certa existir.\n"
                  f"- Valores esperados escritos À MÃO a partir do spec; nunca recalcule o esperado chamando o código testado.\n"
                  f"- Um caso de teste por comportamento do spec, mais casos de borda e de erro. Mínimo 3 casos.\n"
                  f"- Importe exatamente os caminhos/nomes do contrato. Siga o estilo dos testes existentes.\n"
                  f"- Teste o COMPORTAMENTO (importe e chame), não o texto do código-fonte: não exija linha de import nem trecho exato de código, não conte "
                  f"linhas, não use git nem rode outro runner de testes dentro do teste. Em lista que cresce, verifique que o item existe, não o total exato. "
                  f"Todo servidor ou processo que o teste abrir tem de ser encerrado.\n"
                  f"{hint}\n- Não rode nada. Responda em 1 linha.\n\n{head}")
        ui = "\n\n" + uiquality.GUIDE if self._touches_ui(t) else ""
        builder = (f"Você é o BUILDER. Faça o teste `{t['test_file']}` passar sem quebrar os demais.\n"
                   f"- NÃO edite arquivos de teste (qualquer mudança neles é descartada automaticamente).\n"
                   f"- Código real e completo: sem TODO/stub/placeholder e sem valores fixos que só satisfaçam o teste.\n"
                   f"- Siga o contrato e o estilo do projeto; reutilize o que já existe no mapa de código.\n"
                   f"- Uma responsabilidade por arquivo; arquivo novo tem até 300 linhas e uma linha no topo dizendo para que serve. Não engorde arquivo que já passa de 700.\n"
                   f"- Rode `{fcmd}` na pasta do projeto e corrija até passar.\n"
                   f"- Se for IMPOSSÍVEL por falta de algo que não existe (módulo, dado, asset), não improvise: responda uma linha "
                   f"começando com `PRECISA:` explicando o que falta.\n"
                   f"- Se um teste ANTIGO exigir um valor que o spec muda, não contorne: responda `PRECISA:` citando o arquivo e o número da linha.\n"
                   f"- Termine com 3 linhas: o que fez / arquivos / resultado do teste.\n\n{head}{ui}")
        return tester, builder

    def _tester_pack(self, t: Dict[str, Any], pdir: Path) -> str:
        """O código atual (mapa + trechos dos arquivos da tarefa), com teto: o testador escreve o esperado à mão e precisa ver nomes e assinaturas reais sem caçá-los com grep."""
        pack = build_pack(self.p, pdir, self.store, t, budget=TESTER_CTX)
        return f"\n\n## O código atual do projeto está abaixo\nUse-o para os nomes e assinaturas reais; só abra um arquivo que não esteja aqui.\n\n{pack}"

    def _touches_ui(self, t: Dict[str, Any]) -> bool:
        """A tarefa mexe na interface de um produto web? (só então tester e construtor recebem as diretrizes de UX)"""
        return bool(self.p.cfg.get("product")) and uxtasks.touches_ui(t.get("files"))

    def _build(self, t: Dict[str, Any], wt: Path) -> Tuple[bool, str]:
        pdir = wt / self.p.rel
        tid, tf = t["id"], t["test_file"]
        tester_p, builder_p = self._prompts(t, wt, pdir)
        tester_p += self._tester_pack(t, pdir)
        self.store.set_active(task=tid, title=t["title"], phase="suíte base", attempt=0)
        base, note = self._base_suite(pdir, tid)
        self.store.event("suite_base", task=tid, line=base.line() + note)
        if base.slow:
            return False, verify.slow_reason(base)
        if not base.ok:
            self._red = base.line()
            return False, f"A suíte base JÁ FALHA antes da tarefa ({base.line()}). Conserte primeiro:\n{verify.trim_failure(base.output)}"
        self.store.suite = {"total": base.total, "passed": base.passed, "when": time.strftime("%H:%M:%S")}

        # arquivos escritos POR CÓDIGO (templates, fixtures de feedback): o modelo nunca os reescreve
        for rel, content in (t.get("fixtures") or {}).items():
            (pdir / rel).parent.mkdir(parents=True, exist_ok=True)
            (pdir / rel).write_text(content)
        # --- 1) TESTER: o teste nasce vermelho ---
        tfile = pdir / tf
        need = min(3, len(t["spec"]))
        # teste que já existe e passa não prova nada desta tarefa (e a suíte não teria como crescer): o testador acrescenta um caso
        before = ""
        if tfile.exists() and tf not in (t.get("fixtures") or {}) and self._suite(pdir, tf).ok:
            before, need = tfile.read_text(errors="ignore"), max(need, verify.count_test_cases(tfile) + 1)
            tester_p += (f"\n\n## O arquivo `{tf}` JÁ EXISTE e passa\nACRESCENTE nele ao menos um caso que falhe sem esta tarefa (algo do spec "
                         f"que ainda não é verificado). Não apague nem altere os casos que já estão lá.")
        if before or not tfile.exists():
            fb, tmodels, pend = "", self._models("test", t), None
            total = self.p.cfg["attempts_per_model"] * len(tmodels)
            for i in range(total):
                if pend:
                    self._verdict("tester", pend, False); pend = None           # a tentativa anterior não virou um teste válido
                model = tmodels[min(i // self.p.cfg["attempts_per_model"], len(tmodels) - 1)]
                self.store.set_active(task=tid, title=t["title"], phase="escrevendo teste", attempt=i + 1, model=agent.shown(model))
                strict = i < total - 1                      # na última tentativa um teste frágil ainda vale mais que nenhum
                r = self._turn(tester_p + (f"\n\n## Sua tentativa anterior foi rejeitada\n{fb}" if fb else ""), pdir, model, "tester",
                               gate=lambda _text, strict=strict: self._test_problem(t, pdir, need, strict, before)[0])
                model = r.model or model
                pend = r
                if not r.ok:
                    fb = f"agente falhou: {r.error}"; continue
                problem, drop, red = self._test_problem(t, pdir, need, strict, before)
                if problem:
                    fb = problem
                    self.store.event("teste_recusado", task=tid, motivo=problem[:200])
                    if drop:
                        if before:
                            tfile.write_text(before)          # o que já existia volta como estava
                        else:
                            tfile.unlink()
                    continue
                cases = verify.count_test_cases(tfile)
                self.store.event("test_red", task=tid, cases=cases, line=red.line())
                self.log(f"  ✎ teste escrito ({cases} casos) e está VERMELHO como esperado")
                self._verdict("tester", r, True); pend = None
                break
            else:
                if pend:
                    self._verdict("tester", pend, False)
                return False, f"não foi possível obter um teste válido: {fb}"
        tester_sha = self._commit(wt, f"test({tid}): {t['title']}")
        released = False                         # teste antigo que contradiz o spec: o testador ajusta o valor uma vez por tarefa
        clash = testcheck.clash_with_old((pdir / t["test_file"]).read_text(errors="ignore"), before)
        if clash:                                # já sabemos que o teste novo briga com uma linha antiga: ajusta agora, em vez de esperar o construtor parar
            updated = self._release_old_asserts(t, wt, pdir, tester_sha, clash)
            self.store.event("conflito_antigo", task=tid, resolvido=bool(updated), motivo=clash[:200])
            if updated:
                released, tester_sha = True, updated

        # --- 2) BUILDER: ciclos com escalonamento de modelo ---
        bmodels, apm = self._models("build", t), self.p.cfg["attempts_per_model"]
        feedback, pend, cut, skip = "", None, "", 0
        nudged = False
        for i in range(apm * len(bmodels)):
            pos = i + skip                               # `skip`: tentativas puladas num degrau que empacou (vigia de progresso)
            model = bmodels[min(pos // apm, len(bmodels) - 1)]
            self.store.update(tid, attempts=i + 1, model=agent.shown(model))
            if pend:
                self._verdict("builder", pend, False); pend = None             # a tentativa anterior não passou nos testes
            self.store.set_active(task=tid, title=t["title"], phase="implementando", attempt=i + 1, model=agent.shown(model))
            hint = groqbrain.route_hint("builder", i + 1)                       # Groq na frente com janela pequena: remonta o pacote menor
            pack = build_pack(self.p, pdir, self.store, t, extra=(f"# O QUE FALHOU NA TENTATIVA ANTERIOR\n{feedback}" if feedback else ""), budget=hint["budget_chars"])
            if cut:
                pack += f"\n\n# AVISO\nA chamada anterior foi CORTADA ({cut}). O que ela escreveu continua na pasta: continue dali, em passos menores."
                cut = ""
            ask = builder_p
            if not model.startswith("claude"):          # o Claude segue com o pedido de sempre
                ask += ("\n\nNão precisa rodar a suíte completa (é lenta): quando você disser que terminou, o sistema roda o teste da tarefa e a suíte "
                        "e devolve o que quebrar.")

            def gate(_text: str) -> str:
                nonlocal nudged
                undone = self._protect_tests(wt, pdir, tester_sha, t.get("protect", []))
                problem = self._check_build(t, wt, pdir, tester_sha, base)[0]
                if problem.startswith(verify.SLOW):
                    return ""                        # lentidão da máquina não é coisa que o modelo conserte
                if problem and undone:
                    problem = f"Suas mudanças em testes existentes foram descartadas ({', '.join(undone[:3])}): corrija o código, não o teste.\n{problem}"
                if not problem and not nudged:          # um aviso de tamanho por tarefa; nunca reprova
                    problem = modular.nudge(self._size_changes(wt, tester_sha))
                    if problem:
                        nudged = True
                        self.store.event("modular_aviso", task=tid, detalhe=problem[:300])
                return problem

            r = self._turn(f"{ask}\n\n{pack}", pdir, model, "builder", gate=gate)
            model = r.model or model; self.store.update(tid, model=model)
            pend = r
            if not r.ok:
                feedback = f"agente falhou: {r.error}"
                if r.error.startswith(("sem progresso", "laço detectado")) and pos // apm < len(bmodels) - 1:
                    skip += apm - pos % apm - 1            # o mesmo degrau de novo só repetiria os ciclos sem melhora: o próximo assume já
                    self.log(f"  ↷ {model} empacou ({r.error[:90]}): o próximo degrau assume")
                if not self._cut_but_changed(wt, r):
                    continue
                cut = r.error[:200]
            m = re.search(r"(?m)^\s*PRECISA:\s*(.+)$", r.text)
            if m:
                updated = "" if released else self._release_old_asserts(t, wt, pdir, tester_sha, m.group(1))
                if not updated:
                    return False, f"BLOQUEIO declarado pelo executor: {m.group(1)[:300]}"
                released, tester_sha = True, updated
            # tests são sagrados: reverte qualquer modificação em testes existentes
            self._protect_tests(wt, pdir, tester_sha, t.get("protect", []))
            self.store.set_active(**{**self.store.active, "phase": "verificando"})
            t0 = time.time()
            problem, line, suites = self._check_build(t, wt, pdir, tester_sha, base)
            self.store.event("verificacao", task=tid, attempt=i + 1, ok=not problem, linha=line or (suites["suíte completa"].line() if suites else ""),
                             seconds=round(time.time() - t0, 1))
            if problem.startswith(verify.SLOW):
                return False, problem                # sem cobrar o modelo nem subir a escada: a tarefa volta para a fila
            if problem:
                feedback = problem
                if problem.startswith(ENV_FAIL):
                    pend = None                            # ambiente, não o modelo: não entra no livro de acertos (nem contra, nem a favor)
                if line:
                    self.store.event("attempt_failed", task=tid, attempt=i + 1, model=model, line=line)
                    self.log(f"  ✗ tentativa {i + 1} ({model}): {'regressão — ' if 'QUEBROU' in problem else ''}{line}")
                continue
            full = suites["suíte completa"]
            self.log(f"  ✓ tentativa {i + 1} ({model}): {full.line()} (base {base.total})")
            if i > 0:
                self.store.add_lesson(f"{tid} só passou na tentativa {i + 1} ({model}). Primeiro erro: {feedback[:160]}")
            self.store.suite = {"total": full.total, "passed": full.passed, "when": time.strftime("%H:%M:%S")}
            self._verdict("builder", r, True); pend = None
            return True, {"suites": suites, "model": model, "attempt": i + 1}
        if pend:
            self._verdict("builder", pend, False)
        return False, f"esgotadas as tentativas do builder. Último erro:\n{feedback}"

    def _release_old_asserts(self, t: Dict[str, Any], wt: Path, pdir: Path, ref: str, reason: str) -> str:
        """O executor parou citando verificação ANTIGA que contradiz a tarefa: o TESTADOR (nunca quem escreve o código) pode trocar só o valor
        esperado daquelas linhas. Devolve o novo commit dos testes, ou "" se nada foi liberado ou a mudança passou do permitido."""
        tid, start = t["id"], f"{ref}~1"
        dirs = tuple(f"{d}/" for d in self.p.cfg["test_dirs"])
        found = {}                                # arquivo -> (texto agora, linhas liberadas)
        for name in {t["test_file"], *re.findall(r"[\w./\-]+\.(?:py|js|mjs|cjs|ts)\b", reason)}:
            if not name.startswith(dirs):
                continue
            base = git(wt, "show", f"{start}:{(self.p.rel / name).as_posix()}", check=False)
            now = git(wt, "show", f"{ref}:{(self.p.rel / name).as_posix()}", check=False)
            lines = oldtest.released(reason, name, base, now) if base and now else set()
            if lines:
                found[name] = (now, lines)
        if not found:
            return ""
        where = "\n".join(f"- `{n}`, linha {i}: `{text.splitlines()[i - 1].strip()}`" for n, (text, lines) in found.items() for i in sorted(lines))
        ask = (f"Você é o TESTER. O executor parou porque um teste antigo contradiz esta tarefa:\n> {reason[:600]}\n\n"
               f"## Spec da tarefa\n" + "\n".join(f"- {x}" for x in t["spec"]) + f"\n\n## Linhas liberadas\n{where}\n\n"
               f"Se, e só se, o spec MUDA o que a linha afirma, troque nela SOMENTE o valor esperado e ponha no fim da mesma linha um comentário "
               f"`atualizado ({tid}): motivo`. A verificação continua a mesma, o número de linhas não muda e nada mais é alterado. "
               f"Se a linha antiga continua certa, não mude nada. Não rode nada.")

        def problem(_text: str = "") -> str:
            for n, (text, lines) in found.items():
                bad = oldtest.violation(text.rstrip("\n"), (pdir / n).read_text(errors="ignore").rstrip("\n"), lines) if (pdir / n).exists() else "o teste sumiu"
                if bad:
                    return f"{n}: {bad}"
            return ""

        self.store.set_active(**{**self.store.active, "phase": "ajustando teste antigo"})
        r = self._turn(ask, pdir, self._models("test", t)[0], "tester", gate=problem)
        bad = problem() if r.ok else r.error
        changes = [] if bad else [(n, i, text.splitlines()[i - 1].strip(), (pdir / n).read_text(errors="ignore").splitlines()[i - 1].strip())
                                  for n, (text, lines) in found.items() for i in sorted(lines)]
        changes = [c for c in changes if c[2] != c[3]]
        if not changes:
            for n in found:
                git(wt, "checkout", ref, "--", (self.p.rel / n).as_posix(), check=False)
            self.store.event("teste_recusado", task=tid, motivo=f"ajuste de teste antigo: {bad or 'o testador manteve a linha'}"[:200])
            return ""
        for n, i, old, new in changes:
            self.store.event("teste_antigo_atualizado", task=tid, arquivo=n, linha=i, antes=old[:200], depois=new[:200], motivo=reason[:200])
            self.log(f"  ✎ teste antigo atualizado ({n}:{i}): {new[:110]}")
        return self._commit_only(wt, [(self.p.rel / n).as_posix() for n in found], f"test({tid}): atualiza valor de teste antigo que contradizia a tarefa")

    def _test_problem(self, t: Dict[str, Any], pdir: Path, need: int, strict: bool, before: str = "") -> Tuple[str, bool, Optional[verify.Suite]]:
        """(problema, apagar o arquivo?, rodada vermelha). Sem problema = o teste vale e falha pelo motivo certo."""
        tfile = pdir / t["test_file"]
        if not tfile.exists():
            return f"o arquivo {t['test_file']} não foi criado", False, None
        if before:
            kept = set(tfile.read_text(errors="ignore").splitlines())
            gone = [x for x in before.splitlines() if x.strip() and x not in kept and not IMPORT_LINE.match(x)]
            if gone:
                return f"você apagou ou alterou o que já existia no teste (ex.: `{gone[0].strip()[:80]}`): só acrescente", True, None
        cases = verify.count_test_cases(tfile)
        if cases < need:
            return f"só {cases} casos de teste; precisa de pelo menos {need}", False, None
        why = testcheck.brittle(tfile.read_text(errors="ignore")) if strict else None
        if why:
            return f"o teste é frágil: {why}", True, None
        impossible = testcheck.contradiction(tfile.read_text(errors="ignore"), before)  # sempre: teste impossível só queima o construtor
        if impossible:
            self.store.event("teste_contraditorio", task=t["id"], motivo=impossible[:300])
            return impossible, True, None
        red = self._suite(pdir, t["test_file"])
        if red.ok and not red.total:
            return (f"o sistema não contou NENHUM caso em {t['test_file']} (comando: {red.cmd}). Escreva os casos de um jeito que esse comando execute "
                    "(no unittest: classe TestCase com métodos test_*)."), True, None
        if red.ok:
            return "o teste PASSA sem implementação — ele não testa nada de real. Verifique comportamentos concretos do contrato.", True, None
        bad = testcheck.red_problem(red.output, tfile, pdir, t)
        if bad:
            return bad, True, None
        return "", False, red

    def _check_build(self, t: Dict[str, Any], wt: Path, pdir: Path, ref: str, base: verify.Suite) -> Tuple[str, str, Dict[str, verify.Suite]]:
        """A conferência de uma implementação, igual no portão (dentro da chamada) e no fim: (problema, linha da suíte que falhou, suítes)."""
        if not git(wt, "status", "--porcelain").strip():
            return "nenhum arquivo foi alterado.", "", {}
        bad = self._placeholders(wt, ref)
        if bad:
            return f"código com placeholder/stub proibido: {bad}", "", {}
        giant = modular.refused(self._size_changes(wt, ref))
        if giant:
            return f"arquivo gigante: {giant}", "", {}
        key = self._tree_key(wt, ref)
        if key and self._passed and self._passed[0] == key:        # o portão já aprovou exatamente estes arquivos
            return "", "", self._passed[1]
        one = self._suite(pdir, t["test_file"])
        if verify.env_broken(one):
            return f"{ENV_FAIL} o runner falhou sem nenhum teste falhar ({one.line()}):\n{verify.trim_failure(one.output)}", one.line(), {}
        if not one.ok:
            return f"O teste da tarefa ainda falha ({one.line()}):\n{verify.trim_failure(one.output)}", one.line(), {}
        self._impacted_flaky = None
        broke = self._impacted_first(t, wt, pdir, ref)
        if broke:
            return broke, "", {}
        full, flaky = self._full_suite(pdir, t["id"])
        flaky = flaky or self._impacted_flaky
        if full.slow:
            return verify.slow_reason(full), "", {}
        if verify.env_broken(full):
            return f"{ENV_FAIL} a suíte falhou sem nenhum teste falhar ({full.line()}):\n{verify.trim_failure(full.output)}", full.line(), {}
        if not full.ok:
            wall.record(self.p.state_dir, [n for n, _ in verify.tap_failures(full.output)], t["id"], self._test_texts(pdir))
            return f"O teste da tarefa passa mas QUEBROU outros testes ({full.line()}):\n{verify.trim_failure(full.output)}", full.line(), {}
        if full.total < base.total + 1:
            return f"a suíte não cresceu ({base.total} -> {full.total}); o teste da tarefa não foi contado", "", {}
        suites = {"teste da tarefa": one, "suíte completa": full, "suíte base (antes)": base}
        if self.p.cfg.get("smoke_cmd"):
            smoke = verify.run_cmd(self.p.cfg["smoke_cmd"], pdir, self.p.cfg["test_timeout"])
            if not smoke.ok:
                return f"smoke_cmd falhou:\n{verify.trim_failure(smoke.output)}", "", {}
            suites["smoke"] = smoke
        if flaky:
            suites["suíte completa, 1ª rodada (teste instável)"] = flaky
        if key and key == self._tree_key(wt, ref):
            self._passed = (key, suites)
        return "", "", suites

    def _test_texts(self, pdir: Path) -> Dict[str, str]:
        """Caminho -> texto dos arquivos de teste do projeto (para escolher os afetados e achar o dono de um teste que falhou)."""
        texts: Dict[str, str] = {}
        for d in self.p.cfg["test_dirs"]:
            for f in sorted((pdir / d).rglob("*"))[:400] if (pdir / d).is_dir() else []:
                if f.is_file() and f.suffix in (".js", ".mjs", ".cjs", ".py", ".ts") and f.stat().st_size < 400_000:
                    texts[f.relative_to(pdir).as_posix()] = f.read_text(errors="ignore")
        return texts

    def _impacted_first(self, t: Dict[str, Any], wt: Path, pdir: Path, ref: str) -> str:
        """Roda ANTES da suíte inteira os testes que citam o que a tarefa mudou: regressão aparece em segundos, não depois de minutos de CPU."""
        rel = self.p.rel.as_posix().strip(".") if str(self.p.rel) not in ("", ".") else ""
        names = set(git(wt, "diff", "--name-only", ref, check=False).splitlines()) | set(git(wt, "ls-files", "--others", "--exclude-standard", check=False).splitlines())
        changed = [n[len(rel) + 1:] if rel and n.startswith(rel + "/") else n for n in sorted(names)]
        pick = impacted.select(changed, self._test_texts(pdir), own=t["test_file"], hot=wall.hot(self.p.state_dir))
        for n, f in enumerate(pick):
            r = self._suite(pdir, f)
            if r.ok or verify.env_broken(r) or r.slow:
                continue
            if self._suite(pdir, f).ok:                                      # falhou e passou sem mudança: instável (registrado como na suíte completa)
                self.store.event("suite_instavel", task=t["id"], testes=f"{f} (teste afetado)")
                self._impacted_flaky = r
                continue
            self.store.event("teste_afetado", task=t["id"], arquivos=len(pick), rodados=n + 1, quebrou=f)
            return f"O teste da tarefa passa mas QUEBROU um teste que usa o que você mudou ({f}: {r.line()}):\n{verify.trim_failure(r.output)}"
        if pick:
            self.store.event("teste_afetado", task=t["id"], arquivos=len(pick), rodados=len(pick), quebrou="")
        return ""

    def _size_changes(self, wt: Path, ref: str):
        """(arquivo, linhas antes, linhas agora) do que a tarefa mudou, para a catraca de tamanho."""
        names = set(git(wt, "diff", "--name-only", ref, check=False).splitlines())
        names |= set(git(wt, "ls-files", "--others", "--exclude-standard", check=False).splitlines())
        out = []
        for name in sorted(names):
            f = wt / name
            if not modular.measured(name) or not f.is_file():
                continue
            old = git(wt, "show", f"{ref}:{name}", check=False)
            known = git(wt, "ls-tree", "--name-only", ref, "--", name, check=False).strip()
            out.append((name, modular.size(old) if known else None, modular.size(f.read_text(errors="ignore"))))
        return out

    def _repair(self, t: Dict[str, Any], wt: Path) -> Tuple[bool, str]:
        pdir, tid = wt / self.p.rel, t["id"]
        base, note = self._base_suite(pdir, tid)
        self.store.event("suite_base", task=tid, line=base.line() + note)
        if base.ok:
            return True, None
        if base.slow:
            return False, verify.slow_reason(base)
        ref = git(wt, "rev-parse", "HEAD")
        bmodels, apm, feedback = self._models("build", t), self.p.cfg["attempts_per_model"], ""
        for i in range(apm * len(bmodels)):
            model = bmodels[min(i // apm, len(bmodels) - 1)]
            self.store.update(tid, attempts=i + 1, model=agent.shown(model))
            self.store.set_active(task=tid, title=t["title"], phase="consertando a suíte", attempt=i + 1, model=agent.shown(model))
            prompt = (f"Você é o REPARADOR. A suíte de testes deste projeto JÁ FALHA antes de qualquer mudança nova. Deixe-a VERDE.\n"
                      f"- Comando: `{self.p.cfg['test_cmd']}` (rode na pasta {pdir}).\n"
                      f"- Descubra a causa real: código quebrado, dependência ausente, teste obsoleto. Conserte a causa.\n"
                      f"- Você pode corrigir um teste SOMENTE se ele estiver comprovadamente errado/obsoleto. NUNCA apague testes nem enfraqueça "
                      f"asserções só para passar (o sistema confere que o total de testes não diminuiu).\n"
                      f"- Sem TODO/stub. Trabalhe SOMENTE dentro de {pdir}.\n- Se faltar algo impossível de criar (serviço externo, chave), "
                      f"responda uma linha começando com `PRECISA:`.\n\n# FALHA ATUAL\n{verify.trim_failure(base.output, 3500)}\n\n"
                      f"# RESUMO DO PROJETO\n{self.p.brief()}" + (f"\n\n# O QUE FALHOU NA TENTATIVA ANTERIOR\n{feedback}" if feedback else ""))

            def gate(_text: str) -> str:
                full = self._suite(pdir)
                return "" if full.ok or full.slow else f"a suíte ainda falha ({full.line()}):\n{verify.trim_failure(full.output)}"

            r = self._turn(prompt, pdir, model, "repairer", gate=gate)
            model = r.model or model; self.store.update(tid, model=model)
            if not r.ok:
                feedback = f"agente falhou: {r.error}"
                if not self._cut_but_changed(wt, r):
                    continue
            m = re.search(r"(?m)^\s*PRECISA:\s*(.+)$", r.text)
            if m:
                return False, f"BLOQUEIO declarado pelo executor: {m.group(1)[:300]}"
            if not git(wt, "status", "--porcelain").strip():
                feedback = "nenhum arquivo foi alterado."; continue
            bad = self._placeholders(wt, ref)
            if bad:
                feedback = f"código com placeholder/stub proibido: {bad}"; continue
            gone = [x for x in git(wt, "diff", "--diff-filter=D", "--name-only", ref, check=False).splitlines()
                    if any(x.startswith((str(self.p.rel / d) + "/") if str(self.p.rel) != "." else d + "/") for d in self.p.cfg["test_dirs"])]
            if gone:
                for g in gone:                       # desfaz: o teste volta, a próxima tentativa começa limpa
                    git(wt, "checkout", ref, "--", g, check=False)
                feedback = f"você apagou arquivos de teste ({gone[:3]}); isso é proibido (eles foram restaurados)"; continue
            full = self._suite(pdir)
            if full.slow:
                return False, verify.slow_reason(full)
            if not full.ok:
                feedback = f"a suíte ainda falha ({full.line()}):\n{verify.trim_failure(full.output)}"
                self.store.event("attempt_failed", task=tid, attempt=i + 1, model=model, line=full.line()); continue
            if full.total < base.total:
                feedback = f"o total de testes diminuiu ({base.total} -> {full.total}): testes foram removidos"; continue
            self.store.suite = {"total": full.total, "passed": full.passed, "when": time.strftime("%H:%M:%S")}
            self.log(f"  ✓ suíte consertada na tentativa {i + 1} ({model}): {full.line()}")
            return True, {"suites": {"suíte completa": full, "suíte antes": base}, "model": model, "attempt": i + 1}
        return False, f"esgotadas as tentativas do reparador. Último erro:\n{feedback}"
