// O PAINEL DO TOPO e o ESTADO do projeto: o que está acontecendo AGORA, em português claro.
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- painel principal: o que está acontecendo AGORA, em português claro ---------- */
const STOPT = {pedido: "Parado a pedido", interrompido: "Interrompido", orcamento: "Parei pelo teto de orçamento", crash: "O AutoDev quebrou"};
const PHASE = {
  tester: {t: "Escrevendo o teste", w: "Primeiro um teste que precisa FALHAR; só depois o código. Assim dá para provar que o código resolveu de verdade.", step: 0},
  builder: {t: "Escrevendo o código", w: "Agora o código é escrito até o teste da tarefa e toda a suíte passarem.", step: 1},
  repairer: {t: "Consertando um erro", w: "Os testes já falhavam antes de mexer; isso é consertado primeiro.", step: 1},
  researcher: {t: "Pesquisando", w: "Buscando material e fontes com licença livre em vez de inventar.", step: 1},
  plan_turn: {t: "Planejando as tarefas", w: "Quebrando o pedido em tarefas pequenas, cada uma com um teste concreto."},
  assess_turn: {t: "Conferindo se o pedido foi atendido", w: "Um avaliador cético confere cada requisito com prova (testes, tela real)."},
  triage_turn: {t: "Decidindo como destravar uma tarefa", w: "Uma tarefa falhou várias vezes; o modelo forte divide ou corrige o plano."}};
const STEPS = ["Escrever o teste", "Escrever o código", "Verificar e integrar"];
function chipm(icon, text, cls){ const c = el("span", "chipm" + (cls ? " " + cls : "")); c.append(ic(icon, "sm"), document.createTextNode(text)); return c; }
function fileName(x){ const m = (x || "").match(/[\w.\-]+\.[A-Za-z0-9]{1,6}/g); return m ? m[m.length - 1] : "arquivos"; }
function friendlyAction(a){
  const t = (a.tool || "").toLowerCase(), x = a.text || "";
  if (/read|view|cat/.test(t)) return "lendo " + fileName(x); if (/write|create/.test(t)) return "escrevendo " + fileName(x); if (/edit|replace|patch/.test(t)) return "editando " + fileName(x);
  if (/search_web/.test(t)) return "pesquisando na internet"; if (/run_command|bash|shell|exec/.test(t)) return "rodando " + (x.length > 60 ? x.slice(0, 60) + "…" : x || "um comando");
  if (/grep|search|glob|find|list/.test(t)) return "procurando no código"; if (/update_steps|manage_task|schedule/.test(t)) return "organizando os passos"; return "trabalhando";
}
function tile(label, value, total, pct, onclick){
  const d = el("div", "pt" + (onclick ? " click" : "")), l = el("div", "pl"), v = el("span", "pv"), b = el("div", "pb"), i = document.createElement("i");
  v.appendChild(document.createTextNode(String(value))); v.appendChild(el("small", "", "/" + total)); l.append(el("span", "", label), v); i.style.width = pct + "%"; b.appendChild(i); d.append(l, b); if (onclick) d.onclick = onclick; return d;
}
function renderHero(s, bcls){
  const c = s.counts || {}, tot = s.total || 0, a = s.active || {}, cv = s.coverage, idle = a.last_live ? s.now - a.last_live : null;
  const live = $("live"), ph = PHASE[a.phase], n = a.task ? (s.tasks.findIndex(t => t.id === a.task) + 1) : 0;
  let kind = "idle", head = tot ? "Parado" : "Pronto para começar", sub = (s.stop && s.stop.texto) || (tot ? (c.pending || 0) + " tarefa(s) na fila" : "Descreva o que quer construir na caixa abaixo."), why = "";
  if (running && a.cota) { kind = "cota"; head = "Esperando a cota do modelo"; sub = a.cota.msg || "O AutoDev troca de modelo ou espera a cota renovar."; }
  else if (running) { kind = "run"; head = ph ? ph.t : "Trabalhando"; why = ph ? ph.w : ""; sub = a.task ? a.task + " · " + n + "/" + tot : (a.phase ? "" : "iniciando…"); }
  else if (bcls.indexOf("ok") >= 0) { kind = "ok"; head = "Tudo pronto"; sub = "Tudo que foi pedido está atendido e comprovado."; }
  else if (bcls.indexOf("bad") >= 0) { kind = "err"; head = STOPT[(s.stop || {}).kind] || "Parado com pendências"; }
  live.className = kind + (live.classList.contains("open") ? " open" : ""); $("lh").textContent = head; $("ls").textContent = sub; $("lwhy").textContent = why; $("ltask").textContent = a.task ? "Tarefa " + n + " de " + tot + " · " + (taskTitle(a.task) || a.task) : "";
  const orbIcon = kind === "run" ? "loader" : kind === "cota" ? "hourglass" : kind === "err" ? "alert" : kind === "ok" ? "check-c" : "power";
  once($("orb"), orbIcon, e => e.appendChild(ic(orbIcon, "lg" + (kind === "run" ? " spin" : ""))));
  const acting = !!(running && !a.cota), fresh = lastAction && now() - lastAction.t < 90;
  const actTxt = !acting ? "" : fresh ? friendlyAction(lastAction).replace(/^./, m => m.toUpperCase()) : "Aguardando o modelo responder";
  const sinal = !acting || idle == null ? "" : "último sinal há " + secs(idle) + " · há " + secs(s.now - s.runner.since) + " no total" + (a.model ? " · " + a.model : "");
  once($("lact"), [actTxt, sinal, idle > 120], act => { if (!acting) return; act.append(ic("activity", "sm"), document.createTextNode(actTxt)); if (sinal) act.appendChild(el("span", "mut", sinal)); if (idle > 120) act.appendChild(el("span", "bad", "  silêncio longo: se passar do limite o agente é reiniciado sozinho")); });
  renderPipeline(s, running, ph);
  const real = tot - (c.dropped || 0);
  once($("lprog"), [tot && [c.done || 0, real], cv && [cv.atendidos, cv.total, cv.percent]], pg => {
    if (tot) pg.appendChild(tile("Tarefas", c.done || 0, real, real ? Math.round(100 * (c.done || 0) / real) : 0, () => openPane("pt")));
    if (cv) pg.appendChild(tile("Requisitos", cv.atendidos, cv.total, cv.percent, () => openPane("pr")));
  });
}
/* ---------- esteira: Planejador -> Testador -> Construtor -> Conferente (vem de s.pipeline, do servidor) ---------- */
function renderPipeline(s, running, ph){
  const pl = s.pipeline;
  if (!pl || !pl.stages){   // estado antigo, sem esteira: mantém os passos de antes
    const step = running && ph && ph.step != null ? ph.step : null;
    once($("steps"), step, st => { if (step != null) STEPS.forEach((nm, i) => { const e = el("span", "step" + (i < step ? " done" : i === step ? " cur" : "")); e.append(ic(i < step ? "check" : "circle-dot", "sm"), document.createTextNode(nm)); st.appendChild(e); }); });
    return;
  }
  once($("steps"), pl, st => {
    const n = pl.stages.length, feitas = pl.stages.filter(x => x.status === "done").length, emCurso = pl.stages.some(x => x.status === "active" || x.status === "stalled");
    const bar = el("div", "pbar"), fill = document.createElement("i"); fill.style.width = Math.round(100 * (feitas + (emCurso ? 0.5 : 0)) / n) + "%"; bar.appendChild(fill);
    const row = el("div", "pnodes");
    pl.stages.forEach((x, i) => {
      if (i) row.appendChild(el("span", "plink" + (pl.stages[i - 1].status === "done" ? " done" : "")));
      const node = el("div", "pnode " + ({done: "done", active: "cur", stalled: "stalled"}[x.status] || ""));
      const head = el("div", "ph");
      head.append(ic({done: "check", active: "loader", stalled: "alert"}[x.status] || "circle-dot", "sm" + (x.status === "active" ? " spin" : "")), document.createTextNode(x.label));
      node.appendChild(head);
      if (x.status === "active") node.append(el("span", "pm", x.model || "modelo…"), el("span", "pc", secs(x.elapsed_s)));
      if (x.status === "stalled") node.appendChild(el("span", "pr", (pl.support && pl.support.reason) || x.reason));
      row.appendChild(node);
    });
    st.append(bar, row);
  });
}
/* ---------- estado ---------- */
const stateMemo = {};
// só refaz um bloco quando o que ele mostra muda (recriar a cada volta reiniciava o ícone que gira e gastava CPU)
function once(el, key, build){ key = JSON.stringify(key); if (el.dataset.k === key) return; el.dataset.k = key; el.textContent = ""; build(el); }
async function poll(){
  if (!P) return; const mine = P;
  const s = await api("/api/state?p=" + encodeURIComponent(P), undefined, stateMemo); if (s.erro || mine !== P) { if (s.erro && !s._offline) toast(s.erro); return; }
  S = s; skew = s.now - Date.now() / 1000; running = s.runner.running;
  if (wasRunning === true && !running) {                      // acabou de terminar
    pollTL().then(() => { closeRound(); $("tlc").appendChild(summaryCard(s)); pinned = true; toBottom(); });
    notify("AutoDev · " + s.project + " terminou", (s.counts.done || 0) + " concluída(s)" + (s.counts.failed ? ", " + s.counts.failed + " falhou(aram)" : ""));
  }
  wasRunning = running;
  $("ttl").textContent = s.project; $("tpath").textContent = pretty(s.dir).split("/").slice(-3).join("/");
  const b = $("badge"), c = s.counts || {}, tot = s.total || 0, a0 = s.active || {};
  b.className = "pill" + (running ? " on" : c.failed ? " bad" : (tot && c.done === tot - (c.dropped || 0) && !(s.coverage && !s.coverage.done)) ? " ok" : "");
  const cota = running && a0.cota;
  if (cota) b.className = "pill cota";
  const cvg = s.coverage, unmet = cvg && !cvg.done;
  if (!running && (s.needs || (tot && !c.pending && unmet))) b.className = "pill bad";
  const btxt = cota ? "aguardando cota" : running ? "trabalhando há " + secs(s.now - s.runner.since) : ((s.problems || []).some(x => x.precisa_de_voce)) ? "precisa de você" : (c.failed || s.needs) ? "pendências (resolvo sozinho)" : (tot && !c.pending) ? (unmet ? "não atendido (" + cvg.atendidos + "/" + cvg.total + ")" : "pronto") : "parado";
  b.textContent = btxt;
  document.title = (running ? "● " : c.failed ? "! " : "") + s.project + " — AutoDev"; setFav(running ? "#fbbf24" : c.failed ? "#f87171" : "#34d399");
  renderHero(s, b.className); renderAttn(s);
  renderPanel(s);
  const pr = s.product || {}, bp = $("bprod"); bp.style.display = pr.canRun ? "" : "none"; bp.querySelector("span").textContent = pr.running ? "Abrir produto" : "Rodar produto"; bp.firstChild.firstChild.setAttribute("href", pr.running ? "#i-ext" : "#i-play"); $("bprodstop").style.display = pr.running ? "" : "none";
  const tc = $("tlc");     // o estado vazio depende de a pasta já ter código: redesenha quando o estado chega
  if (tc.dataset.w && tc.querySelector(".sug") && poll.emptyFor !== P + ":" + s.codeFiles) { poll.emptyFor = P + ":" + s.codeFiles; renderEmpty(); }
  syncComposer();
}
function setSend(icon, text, cls, disabled){ const b = $("send"); b.className = "btn " + cls; b.disabled = disabled; once(b, [icon, text], e => e.append(ic(icon), el("span", "", text))); }
function syncComposer(){
  const t = $("txt"), has = t.value.trim().length > 0, pend = S ? (S.counts.pending || 0) + (S.counts.running || 0) + (S.suggestions || []).filter(x => x.status === "nova").length : 0;
  $("stopbtn").style.display = running ? "" : "none"; $("restartbtn").style.display = running ? "" : "none"; renderEngBar(); $("compbox").classList.toggle("sugmode", running);
  if (running) { t.disabled = false; t.placeholder = "Anote uma sugestão…"; setSend("bulb", "Enviar sugestão", "primary", !has);
    $("hint2").textContent = has ? "" : "trabalhando — sua sugestão entra na fila"; return; }
  t.disabled = false; t.placeholder = S && S.total ? "Peça a próxima coisa, ou deixe vazio e continue a fila…" : "Descreva o que quer construir…";
  if (has) { setSend("send", "Enviar", "primary", false); $("hint2").textContent = ""; }
  else if (pend) { setSend("play", "Continuar (" + pend + ")", "primary", false); $("hint2").textContent = "fila com " + pend + " tarefa(s)"; }
  else { setSend("send", "Enviar", "primary", true); $("hint2").textContent = ""; }
}
async function stopRun(){
  if (!await ask("Parar agora?", "O estado fica salvo e você pode continuar depois.", "Parar", true)) return; const r = await api("/api/stop", {p: P}); if (r.erro) toast(r.erro); else toast("Parada pedida: o agente termina o passo atual com segurança", "info", "stop"); return poll();
}
$("stopbtn").onclick = stopRun;
async function restartRun(p){
  const r = await api("/api/restart", {p: p || P}); if (r.ok === false) toast(r.erro || "não consegui reiniciar"); else toast("Reiniciado: o estado ficou salvo e a fila continua", true, "retry"); return p ? pollOrch() : poll();
}
$("restartbtn").onclick = () => restartRun();
async function sendSuggestion(){
  const text = $("txt").value.trim(); if (!text) return;
  const r = await api("/api/suggest", {p: P, text});
  if (!r.ok) return toast(r.erro || "não consegui guardar a sugestão");
  $("txt").value = ""; $("txt").style.height = "auto"; syncComposer();
  toast(r.rodando ? "Sugestão " + r.item.id + " guardada: entra na fila assim que a tarefa atual terminar" : "Sugestão guardada: clique em Continuar para aplicar", true, "bulb"); poll(); pollTL();
}
async function send(){
  if (running) return sendSuggestion();
  try { if ("Notification" in window && Notification.permission === "default") Notification.requestPermission(); } catch (e) {}
  const idea = $("txt").value.trim(), sb = $("send"); sb.classList.add("busy"); const r = await api("/api/start", {p: P, idea: idea || undefined}); sb.classList.remove("busy");
  if (r.ok === false) return toast(r.erro || "não consegui iniciar");
  $("txt").value = ""; $("txt").style.height = "auto"; wasRunning = true; toast("Trabalho iniciado", true, "play"); setTimeout(() => { poll(); pollTL(); }, 300);
}
$("send").onclick = send;
$("txt").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!$("send").disabled) send(); } });
$("txt").addEventListener("input", e => { e.target.style.height = "auto"; e.target.style.height = Math.min(200, e.target.scrollHeight) + "px"; syncComposer(); });
