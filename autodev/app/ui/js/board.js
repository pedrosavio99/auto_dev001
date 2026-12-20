// O QUADRO (kanban): cartões por coluna, quem está trabalhando, tempo contra estimativa, previsão, equipe e nova ideia (dados de /api/board).
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- quadro ---------- */
const BD = {data: null, memo: {}, at: 0, p: localStorage.getItem("bdproj") || "", dias: Number(localStorage.getItem("bddias") || 7), q: "", busy: false, els: new Map()};
const BD_COLS = [
  {key: "fila", nome: "Fila", icon: "layers", vazio: "Nada esperando. Descreva uma ideia para começar."},
  {key: "andamento", nome: "Em andamento", icon: "activity", vazio: "Ninguém trabalhando agora."},
  {key: "problema", nome: "Com problema", icon: "alert", vazio: "Nenhuma tarefa travada."},
  {key: "entregue", nome: "Entregue", icon: "check-c", vazio: "Nenhuma entrega neste período."}];
const BD_HUE = {planejador: "--acc", testador: "--acc2", construtor: "--e-s", conferente: "--info", integrador: "--e-d", triagem: "--e-c", reparador: "--e-r", pesquisador: "--e-q", avaliador: "--e-o", testes: "--e-o"};
const BD_STATE = {no_prazo: "No ritmo", acima: "Acima do normal", atrasada: "Atrasada"};

// duração curta para estimativas; bdWork é para a fila inteira (dias de trabalho contínuo)
const bdDur = s => s < 60 ? Math.round(s) + "s" : s < 3600 ? Math.round(s / 60) + "min" : Math.floor(s / 3600) + "h" + String(Math.round(s % 3600 / 60) % 60).padStart(2, "0");
const bdWork = s => s < 3600 ? Math.max(1, Math.round(s / 60)) + " min" : s < 172800 ? Math.round(s / 3600) + " h" : Math.round(s / 86400) + " dias";
function bdRange(f){                                                             // "27 a 30 dias": a unidade só se repete quando muda
  const a = bdWork(f.p50), b = bdWork(f.p85), unit = b.split(" ")[1];
  return a === b ? "cerca de " + a : (a.split(" ")[1] === unit ? a.split(" ")[0] : a) + " a " + b;
}
const bdHours = s => s < 3600 ? Math.round(s / 60) + " min" : Math.round(s / 3600) + " h";
const bdElapsed = c => c.ativo_s + (c.status === "running" ? (Date.now() - BD.at) / 1000 : 0);

function bdAvatar(id, name){
  const a = el("span", "bdav", name.slice(0, 2)); a.style.setProperty("--hue", "var(" + (BD_HUE[id] || "--e-o") + ")"); a.title = name; return a;
}
async function pollBoard(){
  if (BD.busy) return; BD.busy = true;
  try {
    const asked = BD.p + "|" + BD.dias;
    const r = await api("/api/board?p=" + encodeURIComponent(BD.p) + "&dias=" + BD.dias, undefined, BD.memo);
    if (asked !== BD.p + "|" + BD.dias) return;
    if (!r.colunas) {                                                           // app antigo (sem /api/board) ou projeto que sumiu
      if (BD.p && r.erro) { BD.p = ""; localStorage.setItem("bdproj", ""); BD.memo = {}; return; }
      if (!BD.data && !r._offline) { $("bdcols").textContent = ""; $("bdcols").appendChild(emptyBox("retry", "Use Reabrir app (rodapé da barra lateral) para ligar o quadro.")); }
      return;
    }
    const sig = JSON.stringify({...r, now: 0});
    if (sig !== BD.sig) { BD.sig = sig; BD.data = r; BD.at = Date.now(); renderBoard(); }
  } finally { BD.busy = false; }
}

function renderBoard(){
  const d = BD.data; if (!d) return;
  bdProjects(d); bdKpis(d); bdColumns(d); bdTeam(d); bdTime(d);
  $("bddays").querySelectorAll("button").forEach(b => b.classList.toggle("on", Number(b.dataset.days) === BD.dias));
}
function bdProjects(d){
  const sel = $("bdproj"), sig = d.nomes.join("|") + "#" + BD.p; if (sel.dataset.sig === sig) return; sel.dataset.sig = sig; sel.textContent = "";
  [["", "Todos os projetos"], ...d.nomes.map(n => [n, n])].forEach(([v, t]) => { const o = el("option", "", t); o.value = v; o.selected = v === BD.p; sel.appendChild(o); });
}
function bdKpi(value, caption, extra, cls){
  const k = el("div", "bdkpi" + (cls ? " " + cls : "")); k.append(el("span", "", caption), el("b", "", value)); if (extra) k.appendChild(extra); return k;
}
function bdKpis(d){
  const r = d.resumo, box = $("bdkpis"); box.textContent = "";
  const who = d.colunas.andamento.map(c => c.quem);
  box.appendChild(bdKpi(String(r.andamento), "Trabalhando agora", el("small", "", who.length ? [...new Set(who)].join(", ") : "ninguém no momento"), r.andamento ? "live" : ""));
  const spark = el("div", "bdspark"), top = Math.max(1, ...r.por_dia.map(x => x.entregas));
  r.por_dia.forEach(x => { const i = document.createElement("i"); i.style.height = Math.max(6, 100 * x.entregas / top) + "%"; i.title = x.dia.split("-").reverse().join("/") + ": " + x.entregas + " entregas"; spark.appendChild(i); });
  box.appendChild(bdKpi(String(r.entregues), "Entregues no período", spark));
  box.appendChild(bdKpi(r.mediana_s ? bdDur(r.mediana_s) : "sem dados", "Tempo típico por tarefa", el("small", "", "metade leva menos que isso")));
  box.appendChild(bdKpi(r.primeira_pct == null ? "sem dados" : r.primeira_pct + "%", "Acertou de primeira", el("small", "", "entregas sem precisar tentar de novo")));
  const withF = d.projetos.filter(p => p.previsao && p.fila), longest = withF.sort((a, b) => b.previsao.p85 - a.previsao.p85)[0];
  const note = longest ? (d.projetos.length > 1 ? "o mais longo: " + longest.nome : "provável e com folga, contando retrabalho") : (r.fila ? "histórico curto para prever" : "fila vazia");
  box.appendChild(bdKpi(longest ? bdRange(longest.previsao) : r.fila ? "sem dados" : "em dia", "Previsão para zerar a fila (" + r.fila + ")", el("small", "", note), "wide"));
}

function bdMatch(c){ return !BD.q || (c.id + " " + c.titulo + " " + (c.req || "") + " " + c.p).toLowerCase().includes(BD.q); }
function bdColumns(d){
  const root = $("bdcols");
  if (!root.querySelector("[data-col]")) {
    root.textContent = "";
    BD_COLS.forEach(col => {
      const s = el("section", "bdcol"); s.dataset.col = col.key; s.setAttribute("aria-label", col.nome);
      const h = el("header"); h.append(ic(col.icon, "sm"), el("h2", "", col.nome), el("span", "bdn", "0"));
      s.append(h, el("div", "bdlist")); root.appendChild(s);
    });
  }
  const keep = new Set();
  BD_COLS.forEach(col => {
    const s = root.querySelector('[data-col="' + col.key + '"]'), list = s.querySelector(".bdlist"), cards = d.colunas[col.key].filter(bdMatch);
    s.querySelector(".bdn").textContent = BD.q ? String(cards.length) : String(d.totais[col.key]);
    const nodes = cards.map(c => {
      const key = col.key + "|" + c.p + "|" + c.id, sig = JSON.stringify({...c, ativo_s: c.status === "running" ? 0 : c.ativo_s}) + BD.p;
      let n = BD.els.get(key);
      if (!n || n.dataset.sig !== sig) { const fresh = bdCard(c); fresh.dataset.sig = sig; if (!n) fresh.classList.add("new"); n = fresh; BD.els.set(key, n); }
      n.bdData = c; keep.add(key); return n;
    });
    const hidden = BD.q ? 0 : d.totais[col.key] - cards.filter(c => c.tipo !== "ideia" && !(col.key === "fila" && c.status === "running")).length;
    if (!nodes.length) nodes.push(el("div", "bdempty", BD.q ? "Nada com esse texto." : col.vazio));
    if (hidden > 0) nodes.push(el("div", "bdmore", "mais " + hidden + " que não aparecem aqui"));
    nodes.forEach((n, i) => { if (list.children[i] !== n) list.insertBefore(n, list.children[i] || null); });
    while (list.children.length > nodes.length) list.lastChild.remove();
  });
  [...BD.els.keys()].forEach(k => { if (!keep.has(k)) BD.els.delete(k); });
  tickBoard();
}
function bdCard(c){
  const idea = c.tipo === "ideia", a = el("article", "bdcard " + c.status + (c.situacao ? " " + c.situacao : ""));
  const top = el("div", "bdtop"); top.appendChild(el("span", "bdid", c.id));
  if (!BD.p) top.appendChild(el("span", "bdtag", c.p));
  if (c.req) top.appendChild(el("span", "bdtag req", c.req));
  if (c.tipo === "research") top.appendChild(el("span", "bdtag", "pesquisa"));
  if (c.situacao && c.status === "running") top.appendChild(el("span", "bdflag " + c.situacao, BD_STATE[c.situacao]));
  a.append(top, el("h3", "", c.titulo || "sem título"));
  if (idea) { a.appendChild(el("p", "bdnote", c.erro ? "Falhou ao virar requisito; será tentada de novo." : "Sua ideia: vira requisito e depois tarefas.")); return a; }
  if (c.status === "running") {
    const who = el("div", "bdwho"); who.append(bdAvatar(c.papel, c.quem), el("b", "", c.quem), el("span", "", c.tentativa > 1 ? "tentativa " + c.tentativa : "primeira tentativa")); a.appendChild(who);
    const steps = el("ol", "bdsteps"); BD.data.passos.forEach((name, i) => { const li = el("li", i < c.passo ? "done" : i === c.passo ? "now" : ""); li.title = name; steps.appendChild(li); });
    a.append(steps, el("p", "bdstep", "Passo " + (c.passo + 1) + " de " + BD.data.passos.length + ": " + BD.data.passos[c.passo]));
  }
  if (c.motivo) a.appendChild(el("p", "bdnote err", c.motivo));
  const foot = el("div", "bdfoot");
  if (c.status === "running") {
    const bar = el("div", "bdbar"); bar.appendChild(document.createElement("i"));
    foot.append(ic("clock", "sm"), el("span", "bdtime", ""), c.modelo ? el("span", "bdmodel", c.modelo.split(":").pop().split("/").pop()) : el("span"));
    a.append(foot, bar);
  } else if (c.ativo_s) {
    foot.append(ic("clock", "sm"), el("span", "bdtime", (c.status === "done" ? "levou " : "já gastou ") + bdDur(c.ativo_s) + (c.estimativa ? " (típico " + bdDur(c.estimativa.p50) + ")" : "")));
    if (c.tokens) foot.appendChild(el("span", "bdmodel", fmtTok(c.tokens) + " tokens"));
    a.appendChild(foot);
  } else if (c.estimativa) { foot.append(ic("clock", "sm"), el("span", "bdtime", "estimado " + bdDur(c.estimativa.p50) + " a " + bdDur(c.estimativa.p85))); a.appendChild(foot); }
  a.tabIndex = 0; a.setAttribute("role", "button"); a.setAttribute("aria-label", "Ver o caminho da tarefa " + c.id);
  const open = () => { openObserve(c.p); OBS.task = c.id; OBS.sig = ""; pollObserve(); };
  a.onclick = open; a.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } };
  return a;
}
function tickBoard(){                                                            // só o relógio dos cartões em andamento; não redesenha nada
  if (view !== "board") return;
  document.querySelectorAll('#bdcols [data-col="andamento"] .bdcard').forEach(n => {
    const c = n.bdData; if (!c) return; const s = bdElapsed(c), est = c.estimativa;
    n.querySelector(".bdtime").textContent = secs(s) + (est ? " de ~" + bdDur(est.p50) : "");
    const state = !est ? "" : s > est.p85 ? "atrasada" : s > est.p50 ? "acima" : "no_prazo";
    n.querySelector(".bdbar i").style.width = (est ? Math.min(100, 100 * s / est.p85) : 35) + "%";
    n.classList.toggle("atrasada", state === "atrasada"); n.classList.toggle("acima", state === "acima");
    const flag = n.querySelector(".bdflag"); if (flag && state) { flag.textContent = BD_STATE[state]; flag.className = "bdflag " + state; }
  });
}
function bdTeam(d){
  const box = $("bdteam"); box.textContent = "";
  box.appendChild(el("h2", "", "Equipe"));
  const list = el("div", "bdagents");
  d.equipe.forEach(a => {
    const row = el("div", "bdag" + (a.agora ? " on" : "")); row.title = a.faz + " " + a.nunca;
    const name = el("div", "bdagn"); name.append(el("b", "", a.nome), el("span", "", a.agora ? "agora em " + a.onde : a.tipo === "código" ? "feito por código" : "feito por modelo"));
    const rate = a.ok_pct, cls = rate == null ? "" : rate >= 80 ? "ok" : rate >= 60 ? "warn" : "err";
    const meter = el("div", "bdmeter " + cls), fill = document.createElement("i"); fill.style.width = (rate || 0) + "%"; meter.appendChild(fill);
    const verb = a.id === "conferente" ? "aprova " : a.id === "integrador" ? "integrou " : "acerta ";
    const num = el("div", "bdagv");
    num.append(el("b", cls, rate == null ? "sem dados" : a.id === "integrador" ? String(a.turnos) : verb + rate + "%"),
      el("span", "", a.id === "integrador" ? "entregas juntadas" : a.turnos + " vezes" + (a.media_s ? ", " + bdDur(a.media_s) + " em média" : "") + (a.tokens ? ", " + fmtTok(a.tokens) + " tokens" : "")));
    row.append(bdAvatar(a.id, a.nome), name, meter, num); list.appendChild(row);
  });
  box.appendChild(list);
}
function bdTime(d){
  const box = $("bdtime"); box.textContent = "";
  const t = d.resumo.tempo, total = t.reduce((s, x) => s + x.s, 0);
  box.appendChild(el("h2", "", "Para onde vai o tempo"));
  if (!total) box.appendChild(el("div", "bdempty", "Sem tarefas medidas neste período."));
  else {
    const stack = el("div", "bdstack"), legend = el("ul", "bdlegend");
    t.forEach(x => {
      const pct = Math.round(100 * x.s / total), hue = "var(" + (BD_HUE[x.id] || "--e-o") + ")";
      const i = document.createElement("i"); i.style.width = (100 * x.s / total) + "%"; i.style.background = hue; i.title = x.nome + ": " + bdHours(x.s) + " (" + pct + "%)"; stack.appendChild(i);
      const li = el("li"), sw = el("i"); sw.style.background = hue; li.append(sw, el("span", "", x.nome), el("b", "", pct + "%"), el("small", "", bdHours(x.s))); legend.appendChild(li);
    });
    box.append(stack, legend);
  }
  const fs = d.projetos.filter(p => p.fila || p.rodando);
  if (fs.length) {
    box.appendChild(el("h2", "", "Previsão por projeto"));
    const ul = el("ul", "bdfore");
    fs.forEach(p => {
      const li = el("li"); li.append(el("b", "", p.nome), el("span", "stw " + (p.rodando ? "run" : "idle"), p.rodando ? "Trabalhando" : "Parado"),
        el("span", "", p.fila + " na fila"), el("strong", "", !p.fila ? "em dia" : p.previsao ? bdRange(p.previsao) : "sem dados"));
      li.title = "Tempo de trabalho contínuo, do provável ao com folga. Retrabalho medido: " + String(p.retrabalho).replace(".", ",") + " vez(es) o tempo do que é entregue."; ul.appendChild(li);
    });
    box.appendChild(ul);
  }
}

/* nova ideia: entra pelo mesmo motor da caixa de baixo (sugestão, requisito, tarefas) */
function bdOpenIdea(){
  const sel = $("bdideaproj"), names = (BD.data && BD.data.nomes) || []; sel.textContent = "";
  names.forEach(n => { const o = el("option", "", n); o.value = n; o.selected = n === (BD.p || P); sel.appendChild(o); });
  $("bdidea").showModal(); $("bdideatext").focus();
}
async function bdSendIdea(){
  const text = $("bdideatext").value.trim(), p = $("bdideaproj").value; if (!text || !p) return $("bdideatext").focus();
  const b = $("bdideasend"); b.disabled = true;
  const r = await api("/api/suggest", {p, text}); b.disabled = false;
  if (!r.ok) return toast(r.erro || "não consegui guardar a ideia");
  $("bdideatext").value = ""; $("bdidea").close();
  toast(r.rodando ? "Ideia guardada: vira requisito assim que a tarefa atual terminar" : "Ideia guardada: será aplicada quando o projeto for iniciado", true, "bulb");
  BD.memo = {}; BD.sig = ""; pollBoard();
}
$("bdnew").onclick = bdOpenIdea;
$("bdideasend").onclick = bdSendIdea;
$("bdideacancel").onclick = () => $("bdidea").close();
$("bdideatext").addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); bdSendIdea(); } });
$("bdproj").onchange = () => { BD.p = $("bdproj").value; localStorage.setItem("bdproj", BD.p); BD.memo = {}; BD.sig = ""; BD.els.clear(); pollBoard(); };
$("bdq").addEventListener("input", () => { BD.q = $("bdq").value.trim().toLowerCase(); if (BD.data) bdColumns(BD.data); });
$("bddays").querySelectorAll("button").forEach(b => b.onclick = () => { BD.dias = Number(b.dataset.days); localStorage.setItem("bddias", String(BD.dias)); BD.memo = {}; BD.sig = ""; pollBoard(); });
setInterval(() => { if (!document.hidden) tickBoard(); }, 1000);
