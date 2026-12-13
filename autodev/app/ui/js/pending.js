// PENDÊNCIAS: o que o AutoDev pede ao dono, decisões, sugestões e a caixa de memória.
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- pendências ---------- */
function problemBox(pb){
  const need = pb.precisa_de_voce, d = el("div", "need" + (need ? "" : " auto"));
  const b = el("b"); b.appendChild(ic(need ? "alert" : "bot")); b.appendChild(document.createTextNode((need ? "Preciso de você · " : "Posso resolver sozinho · ") + (pb.origem === "tarefa" ? pb.id + " — " + (pb.tarefa || "") : pb.titulo))); d.appendChild(b);
  if (pb.origem === "tarefa") d.appendChild(el("div", "why", "O que é: " + pb.titulo));
  d.appendChild(el("div", "why", pb.explicacao || ""));
  if (pb.detalhe) d.appendChild(el("div", "why mono", "Erro real: " + pb.detalhe));
  d.appendChild(el("div", "why", (need ? "O que preciso: sua orientação. " : "O que o AutoDev faz: ") + (pb.acao_auto || "")));
  return d;
}
async function resolveAll(){ const g = await api("/api/resolve", {p: P}); if (g.ok === false) return toast(g.erro || "não consegui iniciar"); toast("Reabri " + (g.reabertas || []).length + " tarefa(s) e voltei a trabalhar, sem precisar de você", true, "bot"); wasRunning = true; poll(); pollTL(); }
function problemsDialog(){
  const L = (S && S.problems) || []; if (!L.length) return;
  modal(b => {
    const auto = auto0(L); b.appendChild(h2("alert", L.length + " pendência(s): " + auto + " eu resolvo sozinho" + (L.length - auto ? ", " + (L.length - auto) + " precisa(m) de você" : "")));
    if (S.stop && S.stop.texto) b.appendChild(el("div", "mut", S.stop.texto));
    const top = el("div", "row2"); top.style.margin = "12px 0"; const rb = btn("Resolver sozinho (" + auto + ")", "bot", "primary", async () => { $("dlg").close(); await resolveAll(); }); rb.disabled = !auto || running; top.appendChild(rb); b.appendChild(top);
    L.slice(0, 12).forEach(pb => {
      const d = problemBox(pb);
      if (pb.origem === "needs") {
        const row = el("div", "row2"), inp = document.createElement("input"); inp.placeholder = pb.id === "sem_avanco" ? "Dê uma orientação e eu continuo…" : "Tento só essa etapa de novo…";
        const bt = btn("Continuar", "retry", "", async () => { const g = await api("/api/start", {p: P, idea: pb.id === "sem_avanco" && inp.value.trim() ? inp.value.trim() : undefined}); if (g.ok === false) return toast(g.erro); $("dlg").close(); poll(); pollTL(); });
        inp.addEventListener("keydown", e => { if (e.key === "Enter") bt.click(); }); row.append(inp, bt); d.appendChild(row);
      } else if (pb.origem === "tarefa") {
        const row = el("div", "row2"), inp = document.createElement("input"); inp.placeholder = "Quer orientar? (opcional) e eu tento de novo…";
        const bt = btn("Tentar de novo", "retry", "", async () => { const r = await api("/api/retry", {p: P, id: pb.id, note: inp.value}); if (r.ok === false) return toast(r.erro); const g = await api("/api/start", {p: P}); if (g.ok === false) toast(g.erro); $("dlg").close(); poll(); pollTL(); });
        inp.addEventListener("keydown", e => { if (e.key === "Enter") bt.click(); }); row.append(inp, bt, btn("Detalhes", "", "ghost", () => openTask(pb.id))); d.appendChild(row);
      }
      b.appendChild(d);
    });
  });
}
function renderAttn(s){
  const box = $("attn"), lng = $("alng"), L = s.problems || [], auto = auto0(L), me = L.length - auto, a = s.active || {};
  let cls = "ok", icon = "check-c", short = "ok", text = "Nada precisa de você agora.", acts = [];
  if (running && a.cota) { cls = "warn"; icon = "hourglass"; short = "Aguardando cota"; text = "Esperando a cota do modelo voltar. Nada foi perdido: continua sozinho."; }
  else if (me) { const first = L.find(x => x.precisa_de_voce); cls = "bad"; icon = "alert"; short = "Precisa de você"; text = "Precisa de você: " + (first.titulo || "veja os detalhes"); acts = [btn("Ver o que fazer", "chev-r", "sm", problemsDialog)]; }
  else if (L.length && running) { cls = "info"; icon = "bot"; short = L.length + (L.length > 1 ? " falhas" : " falha"); text = L.length + " tarefa(s) falharam antes; o AutoDev tenta de novo sozinho no fim da rodada."; acts = [btn("Detalhes", "", "ghost sm", problemsDialog)]; }
  else if (L.length) { cls = "info"; icon = "bot"; short = L.length + (L.length > 1 ? " pendências" : " pendência"); text = L.length + " pendência(s) que o AutoDev resolve sozinho. Nada precisa de você."; acts = [btn("Resolver agora", "bot", "primary sm", resolveAll), btn("Detalhes", "", "ghost sm", problemsDialog)]; }
  const key = [cls, icon, short, text, acts.map(x => x.textContent), acts.map(x => x.disabled)];
  box.className = cls; box.title = text; box.setAttribute("aria-label", text); lng.className = "alng " + cls;
  once(box, key, b => b.append(ic(icon), el("span", "lbl", short)));
  once(lng, key, l => l.append(ic(icon), el("span", "", text), el("span", "sp"), ...acts));
}
function renderNeeds(){ if (S) renderAttn(S); }
function emptyBox(icon, text){ const e = el("div", "empty2"); e.append(ic(icon), document.createTextNode(text)); return e; }
const PF = {task: null, req: "faltam"};                           // filtro escolhido em cada aba
const OPEN = new Set();                                                 // linhas abertas continuam abertas quando a lista é redesenhada
const norm = t => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const cut1 = (t, n) => { t = String(t || "").trim().split("\n")[0]; return t.length > n ? t.slice(0, n) + "…" : t; };
function pnRow(cls, icon, title, state, meta, key){
  const r = el(key ? "div" : "button", "pn-row " + cls + (key && OPEN.has(key) ? " open" : "")), body = el("span"), m = el("span", "pn-m");
  m.append(el("b", "", state), document.createTextNode(meta ? " · " + meta : "")); body.append(el("span", "pn-t", title), m); r.append(ic(icon), body);
  if (key) { r.tabIndex = 0; const flip = () => { r.classList.toggle("open"); r.classList.contains("open") ? OPEN.add(key) : OPEN.delete(key); }; r.onclick = flip; r.onkeydown = e => { if (e.key === "Enter" && e.target === r) flip(); }; }
  return r;
}
function pnMore(row, parts){ const d = el("span", "pn-more"); parts.filter(x => x[1]).forEach(([t, v]) => d.append(el("em", "", t), document.createTextNode(v))); row.children[1].appendChild(d); return d; }
function pnChips(box, defs, cur, pick){
  once(box, [defs, cur], b => defs.forEach(({id, label, n}) => { const c = el("button", "pn-chip" + (id === cur ? " on" : "")); c.append(document.createTextNode(label), el("b", "", String(n))); c.onclick = () => pick(id); b.appendChild(c); }));
}
function openList(name, filter){ if (filter) PF[name === "pr" ? "req" : "task"] = filter; $("qtask").value = ""; openPane(name); if (S) renderPanel(S); }

/* tarefas: o que está sendo feito primeiro; o histórico fica em filtros */
const TSTATE = {running: ["Fazendo agora", "loader", "run"], failed: ["Falhou", "x-c", "bad"], pending: ["Na fila", "clock", "wait"], done: ["Feita", "check-c", "ok"], dropped: ["Removida", "trash", "off"]};
const TFILTERS = [{id: "abertas", label: "A fazer", of: ["running", "pending"]}, {id: "falhas", label: "Falharam", of: ["failed"]}, {id: "feitas", label: "Feitas", of: ["done"]}, {id: "removidas", label: "Removidas", of: ["dropped"]}];
function taskStates(s){                                                  // uma conta só: Resumo e lista nunca divergem
  const all = s.tasks || [], act = running ? (s.active || {}).task : null;
  const st = t => t.id === act ? "running" : t.status === "running" || !TSTATE[t.status] ? "pending" : t.status;
  return {all, act, st, count: id => all.filter(t => TFILTERS.find(f => f.id === id).of.includes(st(t))).length};
}
function renderTasks(s){
  const {all, act, st, count: countOf} = taskStates(s), q = norm($("qtask").value.trim());
  const why = new Map((s.problems || []).filter(x => x.origem === "tarefa").map(x => [x.id, x.titulo]));
  // sem escolha do dono: o que há a fazer; se nada, as feitas (nunca uma lista vazia de cara)
  const cur = TFILTERS.find(f => f.id === (PF.task || (countOf("abertas") ? "abertas" : "feitas")));
  $("ntask").textContent = countOf("abertas") || "";
  pnChips($("ftask"), TFILTERS.map(f => ({id: f.id, label: f.label, n: countOf(f.id)})), q ? "" : cur.id, id => { PF.task = id; $("qtask").value = ""; renderTasks(S); $("panes").scrollTop = 0; });
  once($("tasks"), [P, cur.id, q, act, all.map(t => [t.id, t.status, t.title, why.get(t.id)])], box => {
    let L = q ? all.filter(t => norm(t.id + " " + t.title).includes(q)) : all.filter(t => cur.of.includes(st(t)));
    if (!q && cur.id !== "abertas") L = L.slice().reverse();                                    // histórico: o mais novo primeiro
    L = L.slice().sort((a, b) => (st(b) === "running") - (st(a) === "running"));
    if (q) box.appendChild(el("div", "pn-note", L.length + (L.length === 1 ? " tarefa encontrada" : " tarefas encontradas") + " (em todas as situações)"));
    if (!L.length && !q) { box.appendChild(emptyBox("route", all.length ? "Nada nesta lista." : "As tarefas aparecem quando o AutoDev planejar.")); return; }
    L.forEach(k => {
      const [label, icon, cls] = TSTATE[st(k)], r = pnRow(cls, icon, k.title, label, k.id + (k.attempts > 1 ? " · " + k.attempts + " tentativas" : ""));
      if (st(k) === "failed") r.children[1].appendChild(el("span", "pn-e", why.get(k.id) || cut1(k.error, 140)));
      r.onclick = () => openTask(k.id); box.appendChild(r);
    });
  });
}

/* requisitos: o que falta primeiro */
const RSTATE = {falhou: ["Falhou", "x-c", "bad"], parcial: ["Pela metade", "alert", "wait"], nao_verificado: ["Sem prova ainda", "clock", "off"], atendido: ["Pronto", "check-c", "ok"], substituido: ["Substituído", "trash", "off"]};
function renderReqs(s){
  const L = s.requirements || [], cv = s.coverage; if (!cv) { $("nreq").textContent = ""; return; }
  const order = Object.keys(RSTATE), falta = L.filter(r => ["falhou", "parcial", "nao_verificado"].includes(r.status)), prontos = L.filter(r => r.status === "atendido");
  const q = norm($("qreq").value.trim()), orph = new Set(s.orphans || []);
  $("nreq").textContent = falta.length || ""; $("cfill2").style.width = cv.percent + "%"; $("covtxt").textContent = cv.atendidos + " de " + cv.total + " prontos (" + cv.percent + "%)";
  pnChips($("freq"), [{id: "faltam", label: "Faltam", n: falta.length}, {id: "prontos", label: "Prontos", n: prontos.length}, {id: "todos", label: "Todos", n: L.length}], q ? "" : PF.req, id => { PF.req = id; $("qreq").value = ""; renderReqs(S); $("panes").scrollTop = 0; });
  once($("reqs"), [P, PF.req, q, L.map(r => [r.id, r.status, r.evidencia]), [...orph]], box => {
    let R = q ? L.filter(r => norm(r.id + " " + r.titulo).includes(q)) : PF.req === "prontos" ? prontos : PF.req === "todos" ? L : falta;
    if (!q && PF.req === "faltam") R = R.slice().sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status) || (b.prioridade === "core") - (a.prioridade === "core"));
    if (!R.length) box.appendChild(emptyBox("checks", "Nada nesta lista."));
    R.forEach(r => { const [label, icon, cls] = RSTATE[r.status] || RSTATE.nao_verificado;
      const d = pnRow(cls, icon, r.titulo, label, r.id + (r.prioridade === "core" ? " · essencial" : " · extra") + (orph.has(r.id) ? " · sem tarefa na fila" : ""), "r" + r.id);
      pnMore(d, [["Como testar", r.cenario], ["O que foi visto", r.evidencia]]); box.appendChild(d); });
  });
}

/* sugestões: o que virou de cada pedido */
const SSTATE = {nova: ["Aguardando leitura", "clock", "off"], na_fila: ["Sendo feita", "hourglass", "wait"], aplicada: ["Feita", "check-c", "ok"], erro: ["Não consegui planejar", "x-c", "bad"]};
function renderSugs(s){
  const L = s.suggestions || [], byId = new Map((s.tasks || []).map(t => [t.id, t.status]));
  const n = $("nsug"), open = L.filter(x => x.status !== "aplicada").length; n.textContent = open || ""; n.className = "n" + (L.some(x => x.status === "erro") ? " hot" : "");
  const prog = x => { const T = (x.tasks || []).map(id => byId.get(id)).filter(Boolean); if (!T.length) return ""; const c = k => T.filter(v => v === k).length;
    return [c("done") + " de " + T.length + " tarefas feitas", c("failed") ? c("failed") + (c("failed") === 1 ? " falhou" : " falharam") : ""].filter(Boolean).join(" · "); };
  const state = x => { const T = (x.tasks || []).map(id => byId.get(id)); return x.status === "na_fila" && T.length && !T.includes("done") ? ["Na fila", "clock", "wait"] : SSTATE[x.status] || SSTATE.nova; };
  once($("sugs"), [P, L.map(x => [x.id, x.status, x.erro, prog(x)])], box => {
    if (!L.length) { box.appendChild(emptyBox("bulb", "Escreva na caixa de baixo enquanto o AutoDev trabalha: vira requisito e entra na fila.")); return; }
    L.slice().reverse().forEach(x => { const [label, icon, cls] = state(x), d = pnRow(cls, icon, x.text, label, prog(x), "s" + x.id);
      const more = pnMore(d, [["Requisito", x.req], ["Tarefas", (x.tasks || []).join(", ")], ["Erro", x.erro]]);
      if (x.status === "erro") more.appendChild(btn("Tentar de novo", "retry", "sm", async ev => { ev.stopPropagation(); await api("/api/suggest-retry", {p: P, id: x.id}); poll(); }));
      box.appendChild(d); });
  });
}

/* memória */
function renderLearn(s){
  const L = s.learning || [];
  $("learnn").textContent = L.length ? "(" + L.length + ")" : "";
  once($("learn"), [P, L], box => {
    if (!L.length) box.appendChild(emptyBox("brain", "Nenhum erro repetido ainda."));
    L.forEach(x => box.appendChild(pnRow(x.ineficaz ? "bad" : "off", x.ineficaz ? "alert" : "brain", x.titulo, x.falhas + (x.falhas === 1 ? " falha" : " falhas"), (x.tarefas ? "em " + x.tarefas + " tarefas · " : "") + x.estado, "l" + x.classe)));
  });
  once($("lessons"), [P, s.lessons], b => { b.textContent = String(s.lessons || "").slice(-900) || "Ainda sem lições."; });
}
function renderMem(s){
  renderLearn(s);
  const L = s.memory || [], q = norm($("qmem").value.trim());
  $("memn").textContent = L.length ? "Mostrando as " + L.length + " decisões e regras mais recentes (de " + (s.memoryTotal || 0) + " anotações; " + (s.globalMemory || 0) + " valem para todos os projetos)." : "";
  once($("mem"), [P, q, L.map(x => [x.id, x.pin, x.text])], box => {
    const R = L.slice().reverse().sort((a, b) => !!b.pin - !!a.pin).filter(x => !q || norm(x.id + " " + x.text).includes(q));
    if (!R.length) box.appendChild(emptyBox("brain", q ? "Nada encontrado." : "Decisões e regras que o AutoDev lembra em toda tarefa."));
    R.forEach(x => { const d = pnRow(x.pin ? "wait" : "off", x.pin ? "pin" : "brain", x.text, x.pin ? "Fixada por você" : x.kind === "regra" ? "Regra" : "Decisão", x.id, "m" + x.id);
      const more = pnMore(d, [["Por quê", x.why], ["Origem", x.source]]);
      if (x.pin) more.appendChild(btn("Revogar", "x", "sm danger", async ev => { ev.stopPropagation(); if (!await ask("Revogar esta decisão?", "O AutoDev deixa de aplicá-la nas próximas tarefas.", "Revogar", true)) return; await api("/api/memory-revoke", {p: P, id: x.id}); poll(); }));
      box.appendChild(d); });
  });
}
$("membtn").onclick = async () => { const t = $("memtxt").value.trim(); if (!t) return; const r = await api("/api/memory-add", {p: P, text: t}); if (!r.ok) return toast(r.erro || "não consegui fixar"); $("memtxt").value = ""; toast("Decisão " + r.id + " fixada: vale para todas as tarefas daqui pra frente", true, "pin"); poll(); };
$("memtxt").addEventListener("keydown", e => { if (e.key === "Enter") $("membtn").click(); });
$("qtask").addEventListener("input", () => S && renderTasks(S)); $("qreq").addEventListener("input", () => S && renderReqs(S)); $("qmem").addEventListener("input", () => S && renderMem(S));

/* resumo: o que está fazendo, quanto falta e por que algo travou */
function renderSummary(s){
  const cv = s.coverage, a = s.active || {}, ph = PHASE[a.phase], min = a.since ? Math.floor(Math.max(0, s.now - a.since) / 60) : 0;
  const now_ = running ? ["Fazendo agora", ph ? ph.t : "Trabalhando", a.task || "", a.title || "", a.task ? (min ? "há " + min + " min" : "começou agora") : ""]
                       : ["Parado", (s.stop && s.stop.texto) || "sem trabalho em andamento", "", "", ""];
  once($("pnow"), [P, now_], box => {
    const [head, phase, id, title, since] = now_, d = el(id ? "button" : "div", "pn-card");
    d.append(el("h4", "", head + (since ? " · " + since : "")), el("div", "pn-big", phase));
    if (id) { d.appendChild(el("div", "pn-m", id + " · " + title)); d.onclick = () => openTask(id); }
    box.appendChild(d);
  });
  once($("pprog"), [P, cv && [cv.atendidos, cv.total, cv.percent]], box => {
    if (!cv) return; const d = el("button", "pn-card"), bar = el("div", "pn-bar"), i = document.createElement("i"); i.style.width = cv.percent + "%"; bar.appendChild(i);
    d.append(el("h4", "", "Quanto do pedido está pronto"), el("div", "pn-big", cv.atendidos + " de " + cv.total + " requisitos (" + cv.percent + "%)"), bar); d.onclick = () => openList("pr", "faltam"); box.appendChild(d);
  });
  const T = taskStates(s), kn = [T.count("feitas"), T.count("abertas"), T.count("falhas"), s.suite && s.suite.total ? s.suite.passed : "—"];
  once($("kpis"), [kn], kb => {
    [["tarefas feitas", "ok", "feitas"], ["a fazer", kn[1] ? "warn" : "", "abertas"], ["falharam", kn[2] ? "err" : "", "falhas"], ["testes do produto passando", "", null]].forEach(([label, cls, f], i) => {
      const d = el(f ? "button" : "div", "kpi " + cls); d.append(el("b", "", String(kn[i])), el("span", "", label)); if (f) d.onclick = () => openList("pt", f); kb.appendChild(d); });
  });
  const L = (s.problems || []).filter(x => x.origem === "tarefa"), mine = (s.problems || []).filter(x => x.precisa_de_voce).length, groups = new Map();
  L.forEach(x => groups.set(x.titulo, (groups.get(x.titulo) || 0) + 1));
  once($("pattn"), [P, [...groups], mine], box => {
    if (!groups.size && !mine) return; const d = el("div", "pn-card");
    d.append(el("h4", "", "Por que tarefas falharam"), el("div", "pn-note", mine ? mine + (mine === 1 ? " pendência precisa de você." : " pendências precisam de você.") : "Nada disso precisa de você: o AutoDev tenta de novo sozinho."));
    [...groups].sort((a, b) => b[1] - a[1]).slice(0, 4).forEach(([t, n]) => { const r = pnRow("bad", "x-c", t, n + (n === 1 ? " tarefa" : " tarefas"), ""); r.onclick = () => openList("pt", "falhas"); d.appendChild(r); });
    const b = btn("Ver pendências", "alert", "sm", problemsDialog); b.style.marginTop = "8px"; d.appendChild(b); box.appendChild(d);
  });
  once($("fbp"), [P, s.pendingFeedback || 0], box => { if (s.pendingFeedback) box.appendChild(el("div", "pn-card", s.pendingFeedback + " feedback(s) novo(s) do produto viram tarefas na próxima rodada.")); });
  once($("goal"), [P, s.goal], b => { b.textContent = String(s.goal || "Sem meta definida ainda.").replace(/^#+\s*/gm, ""); });
}
function renderPanel(s){ renderSummary(s); renderTasks(s); renderReqs(s); renderSugs(s); renderMem(s); }
function auto0(L){ return L.filter(x => !x.precisa_de_voce).length; }
function summaryCard(s){
  const c = s.counts || {}, cv = s.coverage, st = s.stop || {kind: "terminou"}, L = s.problems || [], unmet = cv && !cv.done, bad = L.length > 0;
  const d = el("div", "sumcard" + (bad ? " bad" : unmet ? " warn" : ""));
  const TT = {pedido: "Parado a pedido", interrompido: "Interrompido", orcamento: "Parei pelo teto de orçamento", crash: "O AutoDev quebrou", precisa: "Parei: faltou uma etapa"};
  const h = el("h3"); h.appendChild(ic(bad ? "alert" : unmet ? "target" : "check-c", "lg"));
  h.appendChild(document.createTextNode(TT[st.kind] || (s.needs && s.needs.kind === "nao_avaliado" ? "NÃO AVALIADO — não dou como pronto" : bad ? "Terminei a fila, com pendências" : unmet ? "Parei, mas o pedido ainda NÃO está atendido" : (c.pending ? "Parei com tarefas na fila" : "Terminei")))); d.appendChild(h);
  d.appendChild(el("div", "mut", "Por que parei: " + (st.texto || "—")));
  d.appendChild(el("div", "mut", (c.done || 0) + " concluída(s)" + (c.failed ? " · " + c.failed + " falhou(aram)" : "") + (c.pending ? " · " + c.pending + " na fila" : "") + (cv ? " · " + cv.atendidos + " de " + cv.total + " requisitos atendidos" : "") + (s.suite && s.suite.total ? " · suíte com " + s.suite.total + " testes verdes" : "")));
  const b = el("div", "btns"), ap = s.autopilot || {}, auto = ap.on && !ap.paused, mine = L.some(x => x.precisa_de_voce);
  const resume = lbl => btn(lbl, "play", "primary", () => api("/api/start", {p: P}).then(g => { if (g.ok === false) toast(g.erro); poll(); pollTL(); }));
  if (auto) { if (ap.acao && ap.acao !== "none" && ap.texto) d.appendChild(el("div", "mut", "Piloto automático: " + ap.texto + "."));
    else if (c.pending) d.appendChild(el("div", "mut", "Piloto automático: já retomei " + (ap.retomadas_6h || 0) + " vez(es) nas últimas 6 h.")); }
  else if (ap.on && ap.paused) { d.appendChild(el("div", "mut", ap.reason === "parado por você" ? "Piloto automático em pausa porque você parou. Ele não retoma sozinho enquanto estiver assim." : "Piloto automático pausado: " + ap.reason + "."));
    b.appendChild(resume(ap.reason === "parado por você" ? "Retomar o trabalho" : "Retomar mesmo assim")); }
  else { if (auto0(L)) b.appendChild(btn("Resolver sozinho (" + auto0(L) + ")", "bot", "primary", resolveAll));
    if (c.pending && !auto0(L)) b.appendChild(resume("Continuar a fila (" + c.pending + ")")); }
  if (L.length && (mine || !auto)) b.appendChild(btn("Ver pendências", "alert", "", problemsDialog));
  if (s.product && s.product.canRun) b.appendChild(btn("Rodar e abrir o produto", "play", "", runProduct));
  b.appendChild(btn("Ver tarefas", "route", "ghost", () => openList("pt", "abertas")));
  d.appendChild(b); return d;
}
