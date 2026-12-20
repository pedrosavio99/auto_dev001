// NAVEGAÇÃO entre telas (Projeto atual / Orquestrador / Fluxo de tokens) e a lista de PASTAS (projetos) da barra lateral.
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- navegação entre telas ---------- */
function setView(v, quiet){
  view = v; localStorage.setItem("view", v);
  $("viewProj").hidden = v !== "proj"; $("viewOrch").hidden = v !== "orch"; $("viewFlow").hidden = v !== "flow"; $("viewBoard").hidden = v !== "board";
  $("navProj").classList.toggle("on", v === "proj"); $("navOrch").classList.toggle("on", v === "orch"); $("navFlow").classList.toggle("on", v === "flow"); $("navBoard").classList.toggle("on", v === "board");
  if (quiet) return; if (v === "orch") pollOrch(); else if (v === "flow") pollFlow(true); else if (v === "board") pollBoard(); else { poll(); pollTL(); }
}
$("navProj").onclick = () => setView("proj"); $("navOrch").onclick = () => setView("orch"); $("navFlow").onclick = () => setView("flow"); $("navBoard").onclick = () => setView("board");
const PANE_INFO = {pv: ["Resumo", "Como o projeto está agora"], pt: ["Tarefas", "Os pedaços de trabalho, feitos um por vez"], pr: ["Requisitos", "O que o produto precisa fazer; só conta com prova"],
  ps: ["Sugestões", "O que você pediu pela caixa de baixo"], pm: ["Memória", "Decisões e regras lembradas em toda tarefa"]};
function openPane(name){
  $("right").classList.add("open"); document.querySelectorAll(".tab").forEach(t => t.classList.toggle("on", t.dataset.pane === name)); document.querySelectorAll(".pane").forEach(p => p.classList.toggle("on", p.id === name));
  $("rtitle").textContent = PANE_INFO[name][0]; $("rhint").textContent = PANE_INFO[name][1]; $("panes").scrollTop = 0; navState();
}
function navState(){ const p = $("panes"), max = p.scrollHeight - p.clientHeight; $("ptop").disabled = p.scrollTop < 8; $("pend").disabled = p.scrollTop > max - 8; }
document.querySelectorAll(".tab").forEach(t => t.onclick = () => openPane(t.dataset.pane));
$("rclose").onclick = () => $("right").classList.remove("open");
$("panes").addEventListener("scroll", navState, {passive: true});
$("ptop").onclick = () => $("panes").scrollTo({top: 0, behavior: "smooth"});
$("pend").onclick = () => $("panes").scrollTo({top: $("panes").scrollHeight, behavior: "smooth"});
{ const ro = new ResizeObserver(navState); ro.observe($("panes")); document.querySelectorAll(".pane").forEach(p => ro.observe(p)); }     // conteúdo mudou de altura: botões acompanham

/* ---------- pastas ---------- */
const pretty = d => (d || "").replace(/^\/home\/[^/]+/, "~");
async function loadFolders(){
  const l = await api("/api/projects"); if (!Array.isArray(l)) return;
  const sig = JSON.stringify(l) + P + JSON.stringify(O && O.queue); if (sig === loadFolders.sig) return; loadFolders.sig = sig;
  if (!P || !l.some(f => f.name === P)) { P = l[0] ? l[0].name : ""; localStorage.setItem("proj", P); }
  const box = $("folders"); box.textContent = ""; $("fcount").textContent = l.length ? String(l.length) : "";
  l.forEach(f => {
    const c = f.counts || {}, tot = (c.done || 0) + (c.pending || 0) + (c.running || 0) + (c.failed || 0), q = O && O.queue.indexOf(f.name) >= 0;
    const kind = f.running ? "run" : f.erro ? "fail" : c.failed ? "fail" : (c.done && !c.pending) ? "done" : "idle";
    const d = el("div", "folder" + (f.name === P ? " sel" : "") + (f.running ? " running" : "")); d.tabIndex = 0; d.setAttribute("role", "button");
    const st = el("div", "st " + kind); st.appendChild(ic(f.running ? "loader" : kind === "fail" ? "alert" : kind === "done" ? "check-c" : q ? "hourglass" : "folder", f.running ? "spin" : "")); d.appendChild(st);
    const bd = el("div", "bd"); bd.appendChild(el("div", "n", f.name)); bd.appendChild(el("div", "p", pretty(f.dir)));
    const frac = tot ? (c.done || 0) + "/" + tot : "";                                   // estado em PALAVRA + cor; o ícone só reforça
    const [cls, word, det] = f.running ? ["run", "Trabalhando", frac] : q ? ["wait", "Na fila", "aguardando vaga"] : f.erro ? ["fail", "Erro", ""]
      : c.failed ? ["fail", "Atenção", c.failed + " com problema" + (frac ? " · " + frac : "")] : (c.done && !c.pending) ? ["done", "Concluído", frac]
      : tot ? ["idle", "Parado", frac + " concluídas"] : ["idle", "Vazio", ""];
    const cl = el("div", "c"); cl.appendChild(el("span", "stw " + cls, word)); if (det) cl.appendChild(el("span", "", det)); bd.appendChild(cl);
    if (tot) { const m = el("div", "mini"), i = document.createElement("i"); i.style.width = Math.round(100 * (c.done || 0) / tot) + "%"; m.appendChild(i); bd.appendChild(m); }
    d.appendChild(bd); d.onclick = () => { selectFolder(f.name); setView("proj"); }; d.onkeydown = e => { if (e.key === "Enter") d.onclick(); }; box.appendChild(d);
  });
  if (!l.length) { const e = el("div", "empty2"); e.append(ic("folder"), document.createTextNode("Nenhum projeto ainda. Use Abrir pasta.")); box.appendChild(e); renderWelcome(); }
}
function selectFolder(name){
  P = name; localStorage.setItem("proj", P); loadFolders.sig = ""; poll.sig = ""; wasRunning = null; resetTimeline(); S = null; acts = []; lastAction = null; renderNeeds(); loadFolders(); poll(); pollTL();
}
