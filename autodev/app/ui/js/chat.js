// A CONVERSA e a linha do tempo do projeto: mensagens, trabalho ao vivo, caixa de envio.
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- conversa ---------- */
let byTask = new Map(), curRound = null, techOn = localStorage.getItem("tech") === "1", unfold = false;
function skeleton(){ const t = $("tlc"); t.textContent = ""; t.dataset.sk = "1"; for (let i = 0; i < 3; i++) t.appendChild(el("div", "skel")); }
function resetTimeline(){ since = 0; seen = new Set(); cur = null; curRound = null; byTask = new Map(); unfold = false; unread = 0; firstLoad = true; const t = $("tlc"); t.textContent = ""; delete t.dataset.w; $("jump").classList.remove("show"); if (P) skeleton(); }
function renderWelcome(){
  const t = $("tlc"); if (t.dataset.w) return; t.dataset.w = "1"; delete t.dataset.sk; t.textContent = "";
  const d = el("div", "empty"), art = el("div", "art"); art.appendChild(ic("cpu", "xl")); d.appendChild(art); d.appendChild(el("h2", "", "Bem-vindo ao AutoDev"));
  d.appendChild(el("div", "sub", "Abra a pasta de um projeto (ou crie uma nova) e descreva o que quer.\nO AutoDev estuda o que existe, planeja, escreve os testes primeiro, constrói, verifica e mostra tudo aqui, ao vivo."));
  d.appendChild(btn("Abrir pasta", "plus", "primary", openFolderDialog)); t.appendChild(d);
}
function renderEmpty(){
  const t = $("tlc"); t.textContent = ""; t.dataset.w = "1"; delete t.dataset.sk;
  const d = el("div", "empty"), art = el("div", "art"); art.appendChild(ic("sparkles", "xl")); d.append(art, el("h2", "", P));
  const has = S && S.codeFiles > 0;
  d.appendChild(el("div", "sub", has ? "Esta pasta já tem código. Pode pedir direto o que quer: o AutoDev estuda o que existe antes de planejar." : "Pasta vazia. Descreva o que quer construir na caixa abaixo."));
  const sugs = has ? [["search", "Analise o projeto e me diga o que falta para ficar bom", "só leitura do plano: vira tarefas pequenas e testadas"], ["wrench", "Corrija o que estiver quebrado e adicione testes onde faltam", "começa conferindo a suíte de testes"], ["eye", "Melhore a aparência e a facilidade de uso", "o avaliador confere por capturas de tela reais"]]
    : [["grid", "Um site simples com página inicial e página de contato", "exemplo: troque pelo que você quer"], ["terminal", "Uma ferramenta de linha de comando que organiza arquivos por tipo", "exemplo: troque pelo que você quer"]];
  const box = el("div", "sugs"); sugs.forEach(([icn, a, b]) => { const s = el("button", "sug"); const tx = el("div"); tx.append(el("span", "", a), el("small", "", b)); s.append(ic(icn, "lg"), tx); s.onclick = () => { $("txt").value = a; $("txt").focus(); syncComposer(); }; box.appendChild(s); });
  d.appendChild(box); t.appendChild(d);
}
const FASE = {tester: "testador", builder: "construtor", researcher: "pesquisador", repairer: "reparador", plan_turn: "planejador", assess_turn: "avaliador", triage_turn: "triagem"};
const ROUND_TITLE = {plan_turn: "Planejando as tarefas", assess_turn: "Conferindo se o pedido foi atendido", triage_turn: "Decidindo como destravar uma tarefa", researcher: "Pesquisando"};
function taskTitle(id){ const t = S && S.tasks.find(x => x.id === id); return t ? t.title : ""; }
function setState(c, st, text){
  c.state = st; c.el.dataset.s = st; c.si.textContent = ""; c.si.appendChild(ic(st === "run" ? "loader" : st === "done" ? "check-c" : st === "fail" ? "x-c" : "pause", st === "run" ? "spin" : "")); c.tstate.textContent = text;
}
function logLabel(c){ c.lb.lastChild.textContent = (c.el.classList.contains("showlog") ? "Ocultar" : "Ver") + " ações técnicas (" + c.n + ")"; }
function newRow(j, task, title, round){
  const r = el("div", "trow"), th = el("div", "th"), si = el("span", "si"), tt = el("span", "tt2", title || ""), ts = el("span", "tstate");
  th.appendChild(si); if (task) th.appendChild(el("span", "tid", task)); th.append(tt, ts, ic("chev-r", "sm cv"));
  const teng = el("div", "teng"), fail = el("div", "tfail"); fail.style.display = "none"; const sub = el("div", "tsub"), tb = el("div", "tb"), miles = el("div", "miles"), bar = el("div", "tlbar"), tlog = el("div", "tlog");
  const lb = el("button", "btn ghost sm"); lb.append(ic("terminal", "sm"), el("span")); bar.appendChild(lb); tb.append(miles, bar, tlog); r.append(th, teng, fail, sub, tb);
  th.onclick = () => r.classList.toggle("open");
  $("tlc").appendChild(r);
  const c = {el: r, si, tt, tstate: ts, teng, eng: new Map(), fail, sub, miles, tlog, lb, task, round: !!round, first: j.t, last: j.t, n: 0, err: false, done: false, pend: new Map(), fase: j.fase, phase: null, state: "run"};
  lb.onclick = e => { e.stopPropagation(); r.classList.toggle("showlog"); logLabel(c); };
  logLabel(c); setState(c, "run", "em andamento"); return c;
}
function closeRound(){ if (curRound && !curRound.done) { curRound.done = true; setState(curRound, curRound.err ? "fail" : "done", (curRound.err ? "com erros" : "concluído") + " · " + secs(curRound.last - curRound.first)); } curRound = null; }
function rowFor(j){
  if (j.task) { let c = byTask.get(j.task); if (!c) { closeRound(); c = newRow(j, j.task, taskTitle(j.task)); byTask.set(j.task, c); } return c; }
  if (curRound && !curRound.done && curRound.fase === j.fase && j.tipo !== "inicio") return curRound;
  closeRound(); curRound = newRow(j, null, ROUND_TITLE[j.fase] || "Agente trabalhando", true); return curRound;
}
function mile(c, icon, text, j, cls){ const d = el("div", "mile" + (cls ? " " + cls : "")); d.append(ic(icon, "sm"), el("span", "", text), el("span", "tm", hhmmss(j.t))); c.miles.appendChild(d); }
function rowOf(j){ let c = byTask.get(j.task); if (!c) { c = newRow(j, j.task, taskTitle(j.task)); byTask.set(j.task, c); } return c; }
function handleEvent(j){
  const t = j.task;
  switch (j.kind) {
    case "task_start": { closeRound(); const prev = byTask.get(t), c = newRow(j, t, j.title || taskTitle(t)); setState(c, "run", prev ? "nova tentativa" : "em andamento"); byTask.set(t, c); cur = c; return; }
    case "agent_turn": { const c = t ? byTask.get(t) : (curRound && !curRound.done ? curRound : null); if (c && j.tokens) { const m = j.model_real || j.model; c.eng.set(m, (c.eng.get(m) || 0) + (j.tokens || 0)); if (j.usd) { c.usd = c.usd || new Map(); c.usd.set(m, (c.usd.get(m) || 0) + j.usd); } renderEng(c); } return; }
    case "verificacao": return;                       // a reprovação já chega como attempt_failed; o detalhe fica em "Por dentro"
    case "test_red": if (t) { mile(rowOf(j), "flask", "Teste escrito e falhando como esperado (" + (j.cases || "?") + " casos)", j); return; } break;
    case "task_done": { const c = rowOf(j); c.done = true; c.fail.style.display = "none"; setState(c, "done", "concluída · " + secs(j.t - c.first)); mile(c, "commit", "Integrada ao projeto (" + (j.commit || "") + ") — " + (j.tests || ""), j, "ok"); return; }
    case "task_failed": case "task_fail": case "task_error": {
      const c = rowOf(j); c.done = true; c.err = true; setState(c, "fail", "falhou"); c.fail.style.display = ""; c.fail.textContent = (j.reason || j.error || j.motivo || "sem motivo registrado"); return; }
    case "scope_extra": case "retry": case "repair_base": if (t && byTask.get(t)) { const c = byTask.get(t); mile(c, j.kind === "retry" ? "retry" : "warn", j.kind === "retry" ? "Reaberta por você" + (j.nota ? ": " + j.nota : "") : j.kind === "scope_extra" ? "O agente mexeu fora do escopo: " + (j.arquivos || "") : "A suíte já falhava antes de mexer", j); return; } break;
  }
  closeRound(); $("tlc").appendChild(eventChip(j));
}
/* caminhos de worktree são ruído: mostra só o relativo ao projeto */
function short(t){ return t.replace(/\/[^\s"']*?\.worktrees\/[^\/\s"']+\//g, "").replace(/\/tmp\/claude-[^\s"']*?\/scratchpad\//g, "…/"); }
function toolIcon(n){ n = (n || "").toLowerCase(); return /bash|shell|run|exec|command|terminal/.test(n) ? "terminal" : /grep|search|glob|find|list|ls/.test(n) ? "search" : /read|write|edit|file|view|create|patch/.test(n) ? "file" : "zap"; }
function toolRow(j){
  const r = el("div", "row run"); const i = el("span", "ic"); i.appendChild(ic("loader", "sm spin")); r.appendChild(i); const tx = el("span", "tx"); tx.appendChild(el("span", "tn", j.ferramenta + " ")); tx.appendChild(document.createTextNode(short(j.resumo || ""))); r.appendChild(tx); r.dataset.tool = toolIcon(j.ferramenta); return r;
}
function finishRow(r, j){
  r.classList.remove("run"); r.classList.add("done"); const i = r.firstChild; i.textContent = ""; i.appendChild(ic(r.dataset.tool || "check", "sm")); if (j.seg != null) r.appendChild(el("span", "tm", j.seg + "s"));
  if (j.saida) { r.classList.add("has"); const o = el("div", "out", j.saida.replace(/^(Created|Completed) At:.*\n?/gm, "").trim()); r.after(o); r.onclick = () => o.classList.toggle("open"); }
}
function iconRow(cls, icon, text){ const r = el("div", "row " + cls); const i = el("span", "ic"); i.appendChild(ic(icon, "sm")); r.append(i, el("span", "tx", text)); return r; }
function addItem(j){   // devolve true quando o item era novo
  const k = j.src + "|" + j.t + "|" + (j.kind || j.tipo || j.text || "") + "|" + (j.resumo || j.task || "") + "|" + (j.estado || "");
  if (seen.has(k)) return false; seen.add(k); if (seen.size > 6000) seen = new Set(Array.from(seen).slice(-3000));
  since = Math.max(since, j.t);
  const tlc = $("tlc"); if (tlc.dataset.w) { tlc.textContent = ""; delete tlc.dataset.w; }
  if (j.src === "idea") { closeRound(); tlc.appendChild(ideaBubble(j)); return true; }
  if (j.src === "event") { handleEvent(j); return true; }
  if (j.tipo === "cota") { closeRound(); tlc.appendChild(quotaChip(j)); return true; }
  const c = rowFor(j); cur = c; c.last = j.t;
  if (j.tipo === "inicio" || c.phase !== j.fase) { c.phase = j.fase; if (j.tipo === "inicio" || c.n || c.tlog.children.length) c.tlog.appendChild(el("div", "phase", (FASE[j.fase] || j.fase || "agente") + (j.modelo ? " · " + j.modelo : ""))); }
  if (j.tipo === "ferramenta") {
    const key = j.ferramenta + "|" + (j.resumo || "").slice(0, 160);
    if (j.estado === "rodando") { const r = toolRow(j); c.tlog.appendChild(r); c.pend.set(key, r); c.n++; lastAction = {t: j.t, tool: j.ferramenta, text: short(j.resumo || "")}; }
    else { let r = c.pend.get(key); if (r) c.pend.delete(key); else { r = toolRow(j); c.tlog.appendChild(r); c.n++; } finishRow(r, j); }
  } else if (j.tipo === "erro") { c.err = true; c.tlog.appendChild(iconRow("err", "x-c", j.resumo)); }
  else if (j.tipo === "pensamento") { c.tlog.appendChild(iconRow("think", "brain", j.resumo)); }
  else if (j.tipo === "resposta") { c.tlog.appendChild(md(j.resumo)); }
  logLabel(c); return true;
}
function ideaBubble(j){
  const sug = /^Sugestão /.test(j.text || ""), b = el("div", "bubble" + (sug ? " sug" : ""));
  if (sug) { const w = el("div"); w.appendChild(el("span", "tag", "Sua sugestão")); w.appendChild(document.createTextNode(j.text.replace(/^Sugestão S-\d+: /, ""))); b.append(ic("bulb"), w); } else b.textContent = j.text;
  return b;
}
function chipEl(icon, cls, txt, t){
  const c = el("div", "chip" + (cls ? " " + cls : "")); c.appendChild(el("span", "tm", t ? hhmmss(t) : "")); const ci = el("span", "ci"); ci.appendChild(ic(icon, "sm")); c.append(ci, el("span", "", txt)); return c;
}
function quotaChip(j){
  const c = chipEl("hourglass", "quota", j.resumo || "cota do modelo esgotada, aguardando", j.t);
  c.title = "O AutoDev usa outro modelo ou espera a cota renovar; nada foi perdido."; return c;
}
function eventChip(j){
  const t = j.task ? j.task + " " : ""; const MINOR = new Set(["suite_base", "memoria_gravada", "scope_extra", "blackbox", "agent_turn", "plan_turn", "assess_turn", "triage_turn", "requisitos_turn", "feedback_ingested", "feedback_resolvido", "replanned", "sugestao_recebida"]);
  let txt = "", cls = "", icn = "activity", minor = MINOR.has(j.kind);
  switch (j.kind) {
    case "task_start": txt = t + "— " + (j.title || ""); cls = "big"; icn = "play"; break;
    case "task_done": txt = t + "concluída e integrada (" + (j.commit || "") + ") — " + (j.tests || ""); cls = "ok"; icn = "check-c"; break;
    case "task_failed": case "task_fail": txt = t + "falhou: " + (j.reason || j.error || j.motivo || ""); cls = "err"; icn = "x-c"; break;
    case "task_error": txt = t + "erro interno: " + (j.error || ""); cls = "err"; icn = "x-c"; break;
    case "test_red": txt = t + "o teste nasceu vermelho (" + (j.cases || "?") + " casos) — " + (j.line || ""); icn = "flask"; break;
    case "suite_base": txt = "suíte antes da tarefa: " + (j.line || ""); icn = "checks"; break;
    case "memoria_gravada": txt = "memória gravada (" + (j.itens || "") + ", fonte: " + (j.fonte || "?") + ")"; icn = "brain"; break;
    case "memoria_promovida": txt = (j.itens || 0) + " aprendizado(s) deste projeto foram para a memória global"; cls = "ok"; icn = "database"; break;
    case "sugestao_recebida": txt = "sugestão " + (j.id || "") + " recebida: entra na fila entre uma tarefa e outra"; icn = "bulb"; cls = "info"; break;
    case "sugestao_enfileirada": txt = (j.itens || "") + " virou tarefa(s) " + (j.tarefas || "") + " (à frente da fila comum)"; cls = "ok"; icn = "bulb"; break;
    case "sugestao_falhou": txt = "não consegui planejar a sugestão " + (j.itens || "") + ": " + (j.motivo || ""); cls = "err"; icn = "warn"; break;
    case "sugestao_aplicada": txt = "sugestão " + (j.id || "") + " aplicada (todas as tarefas concluídas)"; cls = "ok"; icn = "check-c"; break;
    case "planned": txt = "plano com " + (j.count || "?") + " tarefa(s)"; cls = "big"; icn = "route"; break;
    case "analyzed": txt = "projeto estudado: CONTEXT.md escrito a partir do código real (" + (j.arquivos || "?") + " arquivos de código)"; cls = "ok"; icn = "search"; break;
    case "repair_base": txt = "a suíte de testes já falhava antes de mexer: criada a tarefa " + (j.task || "") + " — " + (j.line || ""); icn = "bug"; cls = "warn"; break;
    case "visual": txt = (j.arquivos || "?") + " captura(s) de tela do produto rodando entregues ao avaliador"; icn = "camera"; break;
    case "visual_falhou": txt = "não consegui fotografar o produto: " + (j.motivo || ""); cls = "err"; icn = "camera"; break;
    case "blackbox": txt = "caixa-preta salva: " + (j.arquivo || ""); icn = "box"; break;
    case "assessed": txt = (j.done ? "avaliador: pronto" : "avaliador: faltam coisas") + (j.total ? " (" + j.atendidos + " de " + j.total + " requisitos atendidos; core " + j.core + ")" : "") + " — " + (j.summary || ""); cls = j.done ? "ok" : "info"; icn = j.done ? "shield-ok" : "target"; break;
    case "requisitos": txt = "matriz de requisitos: " + (j.total || "?") + " requisitos (" + (j.core || "?") + " core) — é ela que define pronto"; cls = "big"; icn = "checks"; break;
    case "requisitos_falhou": txt = "não consegui montar a matriz de requisitos: " + (j.motivo || ""); cls = "err"; icn = "checks"; break;
    case "sonda": txt = "sonda de uso real: " + (j.ok ? (j.graves ? j.graves + " achado(s) GRAVE(S), " : "sem achados graves, ") + (j.avisos || 0) + " aviso(s)" : "não rodou — " + (j.motivo || "indisponível")); cls = j.graves ? "err" : "info"; icn = "eye"; break;
    case "assess_falhou": txt = "NÃO AVALIADO: a avaliação falhou — " + (j.motivo || "") + ". Nada foi dado como pronto; use Tentar de novo."; cls = "err"; icn = "warn"; break;
    case "plan_falhou": txt = "NÃO PLANEJADO: " + (j.motivo || ""); cls = "err"; icn = "warn"; break;
    case "stalled": txt = "sem avanço em 2 rodadas (" + (j.atendidos || 0) + " de " + (j.total || "?") + " requisitos): " + (j.motivo || ""); cls = "err"; icn = "warn"; break;
    case "done_rejected": txt = "pronto recusado: " + (j.regras || ""); cls = "err"; icn = "shield"; break;
    case "crash": txt = "o AutoDev quebrou em " + (j.onde || "?") + ": " + (j.erro || ""); cls = "err"; icn = "bug"; break;
    case "app_start": txt = "trabalho iniciado (" + (j.comando || "") + ")"; icn = "play"; cls = "info"; break;
    case "app_stop": txt = "parada pedida"; icn = "stop"; break;
    case "retry": txt = t + "reaberta por você" + (j.nota ? ": " + j.nota : ""); icn = "retry"; break;
    case "interrompido": txt = "interrompido (estado salvo)"; icn = "stop"; break;
    case "scope_extra": txt = t + "o agente mexeu fora do escopo: " + (j.arquivos || ""); cls = "warn"; icn = "warn"; break;
    case "invariant_violated": txt = "regra imutável violada: " + (j.regra || "") + " — " + (j.motivo || ""); cls = "err"; icn = "shield"; break;
    default: minor = true; txt = j.kind + " " + Object.entries(j).filter(([k]) => !["ts", "t", "src", "kind", "task"].includes(k)).map(([k, v]) => k + "=" + (typeof v === "object" ? JSON.stringify(v) : v)).join(" ").slice(0, 260);
  }
  const ce = chipEl(icn, cls, txt, j.t); if (minor) ce.classList.add("minor"); return ce;
}
let pinned = true;
function nearBottom(){ const t = $("tl"); return t.scrollTop + t.clientHeight >= t.scrollHeight - 80; }
function toBottom(){ setTimeout(() => { const t = $("tl"); t.scrollTop = t.scrollHeight; $("jump").classList.remove("show"); }, 30); }
async function pollTL(){
  if (!P) return; const mine = P;
  const r = await api("/api/timeline?p=" + encodeURIComponent(P) + "&since=" + since); if (!r.items || mine !== P) return;
  skew = r.now - Date.now() / 1000;
  const tlc = $("tlc"); if (tlc.dataset.sk) { tlc.textContent = ""; delete tlc.dataset.sk; }
  let added = 0; r.items.forEach(j => { if (addItem(j)) added++; }); unread = added;
  if (!tlc.children.length) renderEmpty();
  if (firstLoad && added) { firstLoad = false; pinned = true; }
  if (added) { if (pinned) toBottom(); else { $("jump").classList.add("show"); $("jumpn").textContent = added + " novidade(s)"; } }
  reconcileRows(); regroup();
}
function reconcileRows(){
  const act = (S && S.active && S.active.task) || null;
  document.querySelectorAll(".trow.live").forEach(e => e.classList.remove("live"));
  byTask.forEach(c => { if (c.state === "run" && (!running || (c.task !== act && now() - c.last > 60))) { c.done = true; setState(c, "stop", "interrompida"); } });
  if (!running) closeRound();
  if (cur && !cur.done && running && now() - cur.last < 40) {
    cur.el.classList.add("live"); cur.tstate.textContent = "em andamento · " + secs(now() - cur.first);
    cur.sub.textContent = (PHASE[cur.fase] ? PHASE[cur.fase].t : "Trabalhando") + (lastAction ? " · " + friendlyAction(lastAction) : "");
  }
}
function regroup(){
  const tlc = $("tlc"), rows = Array.from(tlc.querySelectorAll(".trow")), done = rows.filter(r => r.dataset.s === "done"), old = done.slice(0, Math.max(0, done.length - 6));
  rows.forEach(r => r.classList.toggle("fold", !unfold && old.indexOf(r) >= 0));
  let fr = $("foldrow");
  if (!old.length) { if (fr) fr.remove(); return; }
  if (!fr) { fr = el("button", "foldrow"); fr.id = "foldrow"; fr.onclick = () => { unfold = !unfold; regroup(); }; }
  fr.textContent = ""; fr.append(ic(unfold ? "chev-d" : "check-c", "sm"), el("span", "", unfold ? "Ocultar as " + old.length + " etapas concluídas mais antigas" : old.length + " etapas concluídas mais antigas ocultas · mostrar"));
  if (fr.nextSibling !== old[0]) old[0].before(fr);
}
$("jump").onclick = () => { pinned = true; toBottom(); };
$("tl").addEventListener("scroll", () => { pinned = nearBottom(); if (pinned) $("jump").classList.remove("show"); });
