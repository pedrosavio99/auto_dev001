// POR DENTRO DE UM PROJETO: o modal do Orquestrador com o grafo do caminho da tarefa (nós, voltas, motores) e os logs dela.
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- por dentro ---------- */
const OBS = {p: "", task: "", data: null, memo: {}, sig: "", filtro: "tudo", no: "", timer: null};
const OBS_STATE = {agora: "agora", feito: "feito", falhou: "falhou", pulado: "pulado", pendente: "pendente"};
const OBS_LEVEL = {erro: "ERRO", aviso: "AVISO", ok: "OK", info: "info"};
const OBS_WHO = {sistema: "código", motor: "motor", ferramenta: "ferramenta", agente: "agente"};
const obsTok = n => n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace(".", ",") + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n || 0);
const obsCut = (s, n) => s.length > n ? s.slice(0, n - 1) + "…" : s;

function openObserve(name){
  Object.assign(OBS, {p: name, task: "", data: null, memo: {}, sig: "", no: ""});
  $("obstitle").textContent = name; $("obspill").textContent = "carregando"; $("obspill").className = "pill";
  ["obsalerts", "obsstats", "obsgraph", "obslog", "obstask"].forEach(id => { $(id).textContent = ""; }); $("obsgraph").dataset.task = ""; $("obstask").dataset.sig = "";
  if (!$("obs").open) $("obs").showModal();
  clearInterval(OBS.timer); OBS.timer = setInterval(() => { if (!document.hidden) pollObserve(); }, 2000);
  pollObserve();
}
async function pollObserve(){
  if (!$("obs").open) return; const mine = OBS.p + "|" + OBS.task;
  const d = await api("/api/observe?p=" + encodeURIComponent(OBS.p) + "&task=" + encodeURIComponent(OBS.task), undefined, OBS.memo);
  if (mine !== OBS.p + "|" + OBS.task || !d.nos) return;
  const sig = JSON.stringify({...d, now: 0}); if (sig === OBS.sig) return; OBS.sig = sig; OBS.data = d; renderObserve();
}
function renderObserve(){
  const d = OBS.data; if (!d) return;
  const pill = $("obspill"); pill.textContent = d.espera ? "aguardando motor" : d.rodando ? "trabalhando" : "parado"; pill.className = "pill" + (d.espera ? " cota" : d.rodando ? " on" : "");
  const sel = $("obstask"), opts = JSON.stringify(d.tarefas) + (d.tarefa ? d.tarefa.id : "");
  if (sel.dataset.sig !== opts) {
    sel.dataset.sig = opts; sel.textContent = "";
    d.tarefas.forEach(t => { const o = el("option", "", t.id + " · " + t.title); o.value = t.id; o.selected = !!d.tarefa && t.id === d.tarefa.id; sel.appendChild(o); });
    sel.hidden = !d.tarefas.length;
  }
  const al = $("obsalerts"); al.textContent = "";
  if (d.alertas.length) {                                       // um quadro só: o grafo e os logs não podem ser empurrados para fora
    const b = el("div", "banner"), tx = el("div"); b.append(ic("alert"), tx);
    d.alertas.forEach(a => tx.appendChild(el("div", "", a)));
    if (d.espera && d.espera.motivos.length) {
      const det = document.createElement("details"); det.open = innerHeight >= 820 && innerWidth > 700;
      det.appendChild(el("summary", "", "Por que cada motor não respondeu (" + d.espera.motivos.length + ")")); d.espera.motivos.forEach(m => det.appendChild(el("div", "why", m))); tx.appendChild(det);
    }
    al.appendChild(b);
  }
  const st = $("obsstats"); st.textContent = "";
  if (d.tarefa) {
    st.append(chipm("target", d.tarefa.id + (d.tarefa.req ? " · " + d.tarefa.req : "")), chipm("retry", d.totais.execucoes + " execução(ões) · tentativa " + (d.tarefa.attempts || 0)),
      chipm("bot", d.totais.turnos + " chamada(s) · " + obsTok(d.totais.tokens) + " tokens"), chipm("clock", secs(d.totais.segundos) + " de máquina"));
    if (d.agora && d.agora.modelo) st.appendChild(chipm("cpu", "agora: " + d.agora.modelo));
  }
  drawObserve(d); renderObsLog();
}
function svgEl(tag, attrs, text){ const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (text != null) e.textContent = text; return e; }
function drawObserve(d){
  const box = $("obsgraph"), keepX = box.scrollLeft; box.textContent = "";
  if (!d.tarefa) { box.appendChild(emptyBox("route", "Nenhuma tarefa rodou neste projeto ainda.")); return; }
  const W = 124, H = 66, TOP = 56, LOW = 196, svg = svgEl("svg", {viewBox: "0 0 1160 282", role: "group", "aria-label": "Caminho da tarefa " + d.tarefa.id});
  const defs = svgEl("defs", {}), mk = svgEl("marker", {id: "obsarrow", viewBox: "0 0 8 8", refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse"});
  mk.appendChild(svgEl("path", {d: "M0 0L8 4L0 8z"})); defs.appendChild(mk); svg.appendChild(defs);
  const pos = {}; d.nos.filter(n => n.id !== "triagem").forEach((n, i) => { pos[n.id] = {x: 10 + i * 144, y: TOP}; }); pos.triagem = {x: pos.verificar.x, y: LOW};
  const path = (dd, cls) => svg.appendChild(svgEl("path", {d: dd, class: "edge " + cls, "marker-end": "url(#obsarrow)"}));
  const tag = (x, y, text) => svg.appendChild(svgEl("text", {x, y, class: "elab", "text-anchor": "middle"}, text));
  d.arestas.forEach(a => {
    const f = pos[a.de], t = pos[a.para]; if (!f || !t) return;
    if (a.tipo === "segue") return path(`M${f.x + W} ${TOP + H / 2}L${t.x - 2} ${TOP + H / 2}`, d.agora && d.agora.no === a.para ? "live" : "");
    const times = a.vezes + "x";
    if (a.de === a.para) { path(`M${f.x + 30} ${TOP}C${f.x + 20} ${TOP - 38} ${f.x + 104} ${TOP - 38} ${f.x + 94} ${TOP - 2}`, "back"); return tag(f.x + W / 2, TOP - 34, times + " recusado"); }
    if (a.para === "triagem") { path(`M${f.x + W / 2} ${TOP + H}C${f.x + W / 2} ${LOW - 30} ${t.x + W / 2} ${TOP + H + 20} ${t.x + W / 2} ${LOW - 2}`, "back"); return tag((f.x + t.x) / 2 + W / 2 + 26, LOW - 34, times); }
    if (a.de === "triagem") { path(`M${f.x + W} ${LOW + H / 2}C${f.x + 200} ${LOW + 110} ${t.x + 60} ${LOW + 110} ${t.x + W / 2 - 30} ${TOP + H + 2}`, "back"); return tag(f.x + W + 40, LOW + H / 2 - 4, times + " volta à fila"); }
    const lift = a.de === "verificar" ? 52 : 30, from = f.x + W / 2, to = t.x + W / 2 + (a.de === "verificar" ? -12 : 12);
    path(`M${from} ${TOP}C${from} ${TOP - lift} ${to} ${TOP - lift} ${to} ${TOP - 2}`, "back"); tag((from + to) / 2, TOP - lift * .75 - 3, times);
  });
  // motores que responderam (ou estão respondendo), ligados à etapa Construir
  const shown = d.motores.slice(0, 3), EW = 206;
  shown.forEach((m, i) => {
    const x = 130 + i * (EW + 24), c = pos.construir;
    path(`M${c.x + W / 2} ${TOP + H}C${c.x + W / 2} ${LOW - 40} ${x + EW / 2} ${TOP + H + 20} ${x + EW / 2} ${LOW - 2}`, m.agora ? "live" : "use");
    const g = svgEl("g", {class: "eng " + (m.agora ? "agora" : m.ok ? "feito" : "falhou")});
    g.appendChild(svgEl("rect", {x, y: LOW, width: EW, height: H, rx: 12}));
    g.appendChild(svgEl("title", {}, m.modelo + (m.pedido.length ? " (pedido como " + m.pedido.join(", ") + ")" : "")));
    g.appendChild(svgEl("text", {x: x + 12, y: LOW + 20, class: "nm"}, obsCut(m.modelo, 30)));
    g.appendChild(svgEl("text", {x: x + 12, y: LOW + 38, class: "st"}, m.agora ? (d.espera ? "esperando resposta" : "respondendo agora") : m.ok ? "respondeu" : "só falhou"));
    g.appendChild(svgEl("text", {x: x + 12, y: LOW + 54, class: "sm"}, m.turnos ? m.turnos + " chamada(s), " + m.ok + " ok · " + obsTok(m.tokens) + " tokens" : "chamada em andamento"));
    svg.appendChild(g);
  });
  if (d.motores.length > shown.length) svg.appendChild(svgEl("text", {x: 130, y: LOW + H + 16, class: "sm"}, "e mais " + (d.motores.length - shown.length) + " motor(es) nos logs"));
  d.nos.forEach(n => {
    const {x, y} = pos[n.id], g = svgEl("g", {class: "onode " + n.estado + (OBS.no === n.id ? " sel" : ""), tabindex: 0, role: "button", "data-no": n.id,
      "aria-label": n.rotulo + ": " + OBS_STATE[n.estado] + ". Filtrar os logs desta etapa"});
    g.appendChild(svgEl("title", {}, n.nota || n.rotulo));
    g.appendChild(svgEl("rect", {x, y, width: W, height: H, rx: 12}));
    g.appendChild(svgEl("text", {x: x + W / 2, y: y + 21, class: "nm", "text-anchor": "middle"}, obsCut(n.rotulo, 19)));
    g.appendChild(svgEl("text", {x: x + W / 2, y: y + 39, class: "st", "text-anchor": "middle"}, (n.id === "teste" && n.estado === "pulado" ? "já existia" : OBS_STATE[n.estado]) + (n.falhas ? " · " + n.falhas + " falha(s)" : "")));
    g.appendChild(svgEl("text", {x: x + W / 2, y: y + 55, class: "sm", "text-anchor": "middle"}, n.turnos ? n.turnos + "x · " + obsTok(n.tokens) : n.segundos ? secs(n.segundos) : ""));
    const pick = () => { OBS.no = OBS.no === n.id ? "" : n.id; drawObserve(OBS.data); renderObsLog(); };
    g.onclick = pick; g.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } };
    svg.appendChild(g);
  });
  const at = d.agora && pos[d.agora.no];
  box.appendChild(svg);
  box.scrollLeft = box.dataset.task === d.tarefa.id ? keepX : at ? at.x * svg.getBoundingClientRect().width / 1160 - box.clientWidth / 3 : 0;   // em tela estreita abre na etapa atual
  box.dataset.task = d.tarefa.id;
}
function renderObsLog(){
  const d = OBS.data, box = $("obslog"); if (!d) return;
  const stick = !box.children.length || box.scrollTop + box.clientHeight >= box.scrollHeight - 40, top = box.scrollTop;
  const open = new Set(Array.from(box.querySelectorAll("details[open]")).map(x => x.dataset.k));
  const chosen = d.nos.find(n => n.id === OBS.no), nb = $("obsnode"); nb.hidden = !chosen; nb.textContent = chosen ? "Só a etapa " + chosen.rotulo + " (limpar)" : "";
  const keep = l => (!OBS.no || l.no === OBS.no) && (OBS.filtro === "tudo" || (OBS.filtro === "problema" ? l.nivel === "erro" || l.nivel === "aviso" : l.origem === OBS.filtro));
  const rows = d.logs.filter(keep); box.textContent = "";
  if (!rows.length) box.appendChild(emptyBox("search", "Nada neste filtro."));
  rows.forEach(l => {
    const r = el("div", "olog " + l.nivel), tx = el("div", "tx");
    if (l.detalhe) { const det = document.createElement("details"); det.dataset.k = l.t + l.texto; det.open = open.has(det.dataset.k); det.append(el("summary", "", l.texto), el("pre", "", l.detalhe)); tx.appendChild(det); }
    else tx.appendChild(document.createTextNode(l.texto));
    if (l.vezes > 1) tx.appendChild(el("small", "", "  " + l.vezes + " vezes"));
    r.append(el("span", "h", hhmmss(l.t)), el("span", "lv", OBS_LEVEL[l.nivel]), el("span", "w", OBS_WHO[l.origem]), tx); box.appendChild(r);
  });
  box.scrollTop = stick ? box.scrollHeight : top;
}
$("obsclose").onclick = () => $("obs").close();
$("obs").addEventListener("close", () => { clearInterval(OBS.timer); });
$("obstask").onchange = () => { Object.assign(OBS, {task: $("obstask").value, memo: {}, sig: "", no: ""}); $("obslog").textContent = ""; pollObserve(); };
$("obsnode").onclick = () => { OBS.no = ""; drawObserve(OBS.data); renderObsLog(); };
document.querySelectorAll("#obsseg button").forEach(b => b.onclick = () => {
  OBS.filtro = b.dataset.f; document.querySelectorAll("#obsseg button").forEach(x => x.classList.toggle("on", x === b)); $("obslog").textContent = ""; renderObsLog();
});
