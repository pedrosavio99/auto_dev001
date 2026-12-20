// O ORQUESTRADOR: vários projetos ao mesmo tempo (vagas, fila de espera).
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- orquestrador ---------- */
async function pollOrch(){
  const o = await api("/api/overview"); if (!o.projects) return; O = o;
  $("orchcnt").textContent = o.running + (o.queue.length ? "+" + o.queue.length : ""); $("orchcnt").className = "cnt" + (o.running ? " live" : "");
  if (view === "orch") renderOrch(); else loadFolders();
}
function renderOrch(){
  const o = O; if (!o) return; const sig = JSON.stringify({...o, now: 0, projects: o.projects.map(p => ({...p, since: 0}))}); if (sig === renderOrch.sig) { tickOrch(); return; } renderOrch.sig = sig;
  $("omax").textContent = o.max_parallel; const sw = $("oauto"); sw.classList.toggle("on", o.auto); sw.setAttribute("aria-checked", String(o.auto)); $("ostopall").disabled = !o.running;
  const k = $("okpis"); k.textContent = ""; const kp = (v, l, cls) => { const d = el("div", "kpi " + (cls || "")); d.append(el("b", "", String(v)), el("span", "", l)); return d; };
  k.append(kp(o.running + "/" + o.max_parallel, "projetos trabalhando", o.running ? "warn" : ""), kp(o.slots, "vagas livres", o.slots ? "ok" : ""), kp(o.queue.length, "na fila de espera", o.queue.length ? "warn" : ""), kp(o.projects.filter(p => p.failed).length, "com pendências", o.projects.some(p => p.failed) ? "err" : ""));
  const g = $("ogrid"); g.textContent = "";
  if (o.espera) { const n = el("div", "note"); n.append(ic("hourglass", "sm"), document.createTextNode(o.espera)); g.appendChild(n); }
  if (!o.projects.length) g.appendChild(emptyBox("folder", "Nenhum projeto ainda. Use Abrir pasta."));
  o.projects.slice().sort((a, b) => (b.running - a.running) || ((b.queued ? 1 : 0) - (a.queued ? 1 : 0))).forEach(p => g.appendChild(projCard(p, o)));
}
function projCard(p, o){
  const c = p.counts || {}, tot = (c.done || 0) + (c.pending || 0) + (c.running || 0) + (c.failed || 0), a = p.active || {};
  const d = el("div", "pcard" + (p.running ? " run" : p.failed ? " fail" : "")); d.dataset.name = p.name;
  d.tabIndex = 0; d.setAttribute("aria-label", "Ver por dentro: " + p.name);
  d.onclick = e => { if (!e.target.closest("button")) openObserve(p.name); };
  d.onkeydown = e => { if (e.key === "Enter" && e.target === d) openObserve(p.name); };
  const hd = el("div", "hd"), nm = el("div", "nm"); nm.append(document.createTextNode(p.name), el("small", "", pretty(p.dir)));
  const pill = el("span", "pill" + (p.running ? (a.cota ? " cota" : " on") : p.queued ? " info" : p.failed ? " bad" : (tot && !c.pending && !c.failed) ? " ok" : ""));
  pill.textContent = p.running ? (a.cota ? "aguardando cota" : "trabalhando") : p.queued ? "fila #" + p.queued : p.failed ? "pendências" : (tot && !c.pending) ? "concluído" : "parado"; hd.append(nm, pill); d.appendChild(hd);
  const act = el("div", "act"); if (p.running) { act.appendChild(ic("loader", "spin")); const w = el("div"); w.append(el("b", "", (a.task || "iniciando") + (a.title ? " — " + a.title : "")), el("div", "mut", (FASE[a.phase] || a.phase || "") + (a.model_live || a.model ? " · " + (a.model_live || a.model) : "")), p.since ? sinceLine(p.since, o.now) : el("span")); act.appendChild(w); }
  else { act.appendChild(ic(p.queued ? "hourglass" : "clock")); act.appendChild(el("span", "", queueText(p, o, c))); }
  d.appendChild(act);
  if (p.trilha && p.trilha.tarefa) d.appendChild(trailBox(p));
  if (tot) { const m = el("div", "mini"), i = document.createElement("i"); i.style.width = Math.round(100 * (c.done || 0) / tot) + "%"; m.appendChild(i); d.appendChild(m); }
  const st = el("div", "stats"); st.append(chipm("check", (c.done || 0) + " ok"));
  if (c.pending) st.append(chipm("clock", c.pending + " na fila")); if (c.failed) st.append(chipm("alert", c.failed + " falhou", "warn")); if (p.coverage) st.append(chipm("target", "req " + p.coverage.atendidos + "/" + p.coverage.total)); d.appendChild(st);
  if ((o.erro || "").startsWith(p.name + ": ")) { const n = el("div", "note"); n.append(ic("warn", "sm"), document.createTextNode("Não consegui iniciar: " + o.erro.slice(p.name.length + 2))); d.appendChild(n); }
  if (p.blockedBy) { const n = el("div", "note"); n.append(ic("warn", "sm"), document.createTextNode("Mesmo repositório que '" + p.blockedBy + "', que roda com versão antiga: espera ele terminar.")); d.appendChild(n); }
  const bs = el("div", "btns");
  if (p.running) bs.append(btn("Reiniciar", "retry", "sm", () => restartRun(p.name)));
  if (p.running) bs.append(btn("Parar", "stop", "danger sm", async () => { await api("/api/stop", {p: p.name}); toast("Parada pedida em " + p.name, "info", "stop"); await pollOrch(); }));
  else if (p.queued) bs.append(btn("Sair da fila", "x", "sm", async () => { await api("/api/orch/dequeue", {p: p.name}); await pollOrch(); }));
  if (!p.running && (o.slots > 0 || !p.queued)) bs.append(btn(o.slots > 0 ? "Iniciar agora" : "Entrar na fila", o.slots > 0 ? "play" : "hourglass", "primary sm", async () => {
    const r = await api(o.slots > 0 ? "/api/orch/start" : "/api/orch/enqueue", {p: p.name}); if (r.ok === false) return toast(r.erro);
    const me = (r.projects || []).find(x => x.name === p.name);
    if (me && !me.running && !me.queued) toast("Nada para fazer em " + p.name + ": abra o projeto e escreva uma ideia.", "info"); else toast(me && me.running ? p.name + " iniciado" : p.name + " entrou na fila", true, me && me.running ? "play" : "hourglass");
    O = r; renderOrch.sig = ""; renderOrch();
  }));
  bs.append(btn("Por dentro", "activity", "sm", () => openObserve(p.name)));
  bs.append(btn("Abrir", "ext", "sm", () => { selectFolder(p.name); setView("proj"); }));
  d.appendChild(bs); return d;
}
function queueText(p, o, c){
  if (p.queued && !o.auto) return "Na fila, mas o início automático está desligado: só começa se você clicar em Iniciar agora.";
  if (p.queued) return "Esperando uma vaga (" + o.running + "/" + o.max_parallel + " em uso).";
  return p.erro ? p.erro : (c.pending ? c.pending + " tarefa(s) esperando para rodar." : "Nada na fila de trabalho.");
}
function trailBox(p){
  const t = p.trilha, box = el("div", "trail"), bar = el("div", "seg9");
  t.nos.forEach(n => { const s = el("i", n.estado); s.title = n.rotulo + ": " + n.estado + (n.falhas ? " (" + n.falhas + " falha(s))" : ""); bar.appendChild(s); });
  const at = t.nos.find(n => n.id === t.agora) || t.nos.filter(n => n.estado === "falhou").pop() || t.nos.filter(n => n.estado === "feito").pop();
  const word = !at ? "" : at.id === t.agora ? "agora" : at.estado;
  if (t.fazendo) box.appendChild(el("div", "where", "Agora: " + t.fazendo + ". Caminho da última tarefa (" + t.tarefa + "):"));
  box.append(bar, el("div", "where", (p.running ? "" : "Última: " + t.tarefa + " · ") + (at ? at.rotulo + " · " + word + (at.falhas ? " · " + at.falhas + " falha(s)" : "") : "")));
  if (t.espera) box.appendChild(el("div", "waitmsg", "Sem motor há " + t.espera + " voltas" + (t.motivos.length ? ": " + t.motivos[0] : "")));
  if (!p.running && t.fim) box.appendChild(el("div", "where", t.fim));
  return box;
}
function sinceLine(since, at){ const d = el("div", "mut since", "há " + secs(at - since)); d.dataset.since = since; return d; }
function tickOrch(){ document.querySelectorAll("#ogrid .since").forEach(d => { d.textContent = "há " + secs(O.now - Number(d.dataset.since)); }); }   // o relógio anda sem reconstruir os cartões
$("omin").onclick = async () => { O = Object.assign(O || {}, await api("/api/orch/max", {n: ((O && O.max_parallel) || 2) - 1})); renderOrch.sig = ""; renderOrch(); };
$("oplus").onclick = async () => { O = Object.assign(O || {}, await api("/api/orch/max", {n: ((O && O.max_parallel) || 2) + 1})); renderOrch.sig = ""; renderOrch(); };
$("oauto").onclick = async () => { O = Object.assign(O || {}, await api("/api/orch/auto", {on: !(O && O.auto)})); renderOrch.sig = ""; renderOrch(); };
$("ostopall").onclick = async () => { if (!await ask("Parar todos os projetos?", "Cada um termina o passo atual com segurança; o estado fica salvo e o início automático da fila é pausado.", "Parar tudo", true)) return;
  const r = await api("/api/orch/stop-all", {}); toast((r.parados || []).length + " projeto(s) com parada pedida", "info", "stop"); O = Object.assign(O || {}, r); renderOrch.sig = ""; await pollOrch(); };

/* autodiagnóstico (?debug=1): descreve a tela para o log de erros da interface */
if (new URLSearchParams(location.search).get("debug")) setTimeout(() => {
  const t = $("tl"), c = $("tlc"), cs = c.children[0] ? getComputedStyle(c.children[0]) : null;
  report({debug: {children: c.children.length, first: c.children[0] ? c.children[0].className + "|" + c.children[0].textContent.slice(0, 60) : null, scrollH: t.scrollHeight, clientH: t.clientHeight, scrollTop: t.scrollTop,
    since, seen: seen.size, tlRect: JSON.stringify(t.getBoundingClientRect()), firstRect: c.children[0] ? JSON.stringify(c.children[0].getBoundingClientRect()) : null, opacity: cs && cs.opacity, display: cs && cs.display, P, hasS: !!S, running}});
}, 5000);
