// PRODUTO, DIÁLOGOS, transparência do modelo em uso e USO SEMANAL (barra lateral).
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- produto ---------- */
async function runProduct(){
  const w = window.open("", "_blank"); const r = await api("/api/product/start", {p: P});
  if (r.ok === false) { if (w) w.close(); return toast(r.erro || "não consegui rodar o produto"); }
  if (w) w.location = r.url; else toast("Produto rodando em " + r.url + " (o navegador bloqueou a aba nova)", "info"); poll();
}
$("bprod").onclick = runProduct;
$("bprodstop").onclick = async () => { await api("/api/product/stop", {p: P}); toast("Produto desligado", true, "power"); poll(); };

/* ---------- diálogos ---------- */
function modal(build){
  const b = $("dlgbody"), d = $("dlg"); b.textContent = ""; build(b); d.scrollTop = 0;
  if (!d.open) { d.showModal(); if (document.activeElement === $("dlgclose")) d.focus(); }     // o X não nasce com contorno de foco
}
$("dlgclose").onclick = () => $("dlg").close();
/* clicar fora fecha qualquer janela; um arrasto que começa dentro (selecionar texto) não conta */
document.querySelectorAll("dialog").forEach(d => {
  const outside = e => { const r = d.getBoundingClientRect(); return e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom); };
  let began = false;
  d.addEventListener("pointerdown", e => { began = outside(e); });
  d.addEventListener("click", e => { if (began && outside(e)) d.id === "dlg2" ? $("askno").click() : d.close(); began = false; });     // na confirmação, fora = Cancelar
});
function h2(icon, text){ const h = el("h2"); h.appendChild(ic(icon, "lg")); h.appendChild(document.createTextNode(text)); return h; }
async function openTask(id){
  const r = await api("/api/task?p=" + encodeURIComponent(P) + "&id=" + id);
  modal(b => {
    const t = r.task || {}; b.appendChild(h2("route", id + " — " + (t.title || "")));
    b.appendChild(el("div", "mut", [t.kind, t.status, "tentativas: " + (t.attempts || 0), t.model, t.commit && ("commit " + t.commit)].filter(Boolean).join(" · ")));
    if (t.goal) b.appendChild(el("p", "", t.goal)); if (t.error) b.appendChild(el("div", "bad", String(t.error)));
    if (t.spec && t.spec.length) { b.appendChild(el("h3", "", "Critérios")); t.spec.forEach(x => b.appendChild(el("div", "", "• " + x))); }
    b.appendChild(el("h3", "", "O que cada agente fez (clique: prompt e resposta completos)"));
    (r.transcripts || []).forEach(f => { const d = el("div", "task", f.file + " — " + f.resposta.replace(/\s+/g, " ").slice(0, 150));
      d.onclick = async () => { const x = await api("/api/transcript?p=" + encodeURIComponent(P) + "&task=" + id + "&file=" + encodeURIComponent(f.file)); modal(bb => { bb.appendChild(h2("file", f.file)); bb.appendChild(el("pre", "big", x.text)); }); }; b.appendChild(d); });
    if (!(r.transcripts || []).length) b.appendChild(el("div", "mut", "Sem transcrições ainda."));
  });
}
async function openFolderDialog(){
  let path = "";
  modal(b => {
    b.appendChild(h2("folder-open", "Abrir pasta de projeto"));
    b.appendChild(el("div", "mut", "Escolha uma pasta existente (o AutoDev estuda o que há nela) ou escreva o caminho de uma nova (ela é criada)."));
    const inp = document.createElement("input"); inp.style.cssText = "width:100%;margin-top:10px"; const list = el("div"); list.id = "fslist";
    const open = btn("Abrir esta pasta", "check", "primary", async () => {
      const target = inp.value.trim() || path, r = await api("/api/add-folder", {path: target}); if (r.ok === false) return toast(r.erro);
      $("dlg").close(); loadFolders.sig = ""; await loadFolders(); selectFolder(r.projeto); setView("proj"); setTimeout(() => $("txt").focus(), 200);
    });
    async function go(p){
      const r = await api("/api/fs?path=" + encodeURIComponent(p)); if (r.erro) return; path = r.path; inp.value = r.path; list.textContent = "";
      if (r.parent) { const u = el("div", "fsrow"); u.append(ic("arrow-d", "sm"), el("span", "", "..")); u.firstChild.style.transform = "rotate(180deg)"; u.onclick = () => go(r.parent); list.appendChild(u); }
      r.dirs.forEach(d => { const x = el("div", "fsrow"); x.append(ic(d.project ? "box" : "folder"), el("span", "", d.name)); if (d.project) x.appendChild(el("span", "chipm", "projeto")); x.onclick = () => go(d.path); list.appendChild(x); });
      if (!r.dirs.length) list.appendChild(el("div", "mut fsrow", "(sem subpastas)"));
    }
    inp.addEventListener("keydown", e => { if (e.key === "Enter") go(inp.value); });
    b.append(inp, list, open, el("span", "mut", "  Dica: edite o caminho acima para criar uma pasta nova."));
    go("~"); setTimeout(() => inp.focus(), 50);
  });
}
$("addf").onclick = openFolderDialog;
$("bside").onclick = $("bside2").onclick = $("bside3").onclick = $("bside4").onclick = () => { document.body.classList.toggle("noside"); localStorage.setItem("sideSeen", "1"); };
$("bmore").onclick = e => { e.stopPropagation(); $("menu").hidden = !$("menu").hidden; };
addEventListener("click", () => { $("menu").hidden = true; });
$("menu").addEventListener("click", () => { $("menu").hidden = true; });
function setTech(on){ techOn = on; localStorage.setItem("tech", on ? "1" : "0"); document.body.classList.toggle("techon", on); $("segT").classList.toggle("on", on); $("segS").classList.toggle("on", !on); }
$("segS").onclick = () => setTech(false); $("segT").onclick = () => setTech(true); setTech(techOn);
function setLive(open){ $("live").classList.toggle("open", open); $("lmore").hidden = !open; $("lmin").setAttribute("aria-expanded", open ? "true" : "false"); }
$("lmin").onclick = () => setLive($("lmore").hidden);
$("attn").onclick = () => setLive($("lmore").hidden);
document.addEventListener("click", e => { if (!$("lmore").hidden && !$("live").contains(e.target)) setLive(false); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("lmore").hidden) { setLive(false); $("lmin").focus(); } });
$("bhelp").onclick = () => modal(b => {
  b.appendChild(h2("help", "Como ler esta tela"));
  [["activity", "Faixa do topo", "Uma linha só: o que o AutoDev está fazendo AGORA, em que tarefa, e quanto já foi feito (Tarefas e Requisitos). O ícone à direita diz se algo precisa de você: o visto verde significa que não."],
   ["route", "Histórico", "Uma linha por tarefa: o ícone mostra se está em andamento, concluída ou falhou. Clique numa linha para ver as etapas dela."],
   ["terminal", "Resumo / Detalhado", "Resumo mostra só o essencial. Detalhado mostra também as etapas de cada tarefa e eventos menores. As ações técnicas (cada arquivo lido, cada comando) ficam atrás de 'Ver ações técnicas' em cada tarefa."],
   ["chev-d", "Detalhes", "Clique na faixa do topo para ver o que está sendo feito neste segundo, por que, as etapas, há quanto tempo está rodando e as pendências. O botão de painel (canto direito) abre requisitos, tarefas, sugestões e memória."],
   ["bulb", "Caixa de baixo", "Parado: descreva o que quer. Trabalhando: anote sugestões; elas entram na fila sem parar nada."]].forEach(([i, t, d]) => {
    const r = el("div", "mile"); r.style.cssText = "padding:8px 0;font-size:13.5px;color:var(--txt)"; const w = el("div"); w.append(el("b", "", t), el("div", "mut", d)); r.append(ic(i), w); b.appendChild(r); });
});
$("btasks").onclick = () => $("right").classList.toggle("open");
$("bfold").onclick = () => api("/api/open-folder", {p: P});
$("bbox").onclick = async () => { const bb = $("bbox"); bb.classList.add("busy"); const r = await api("/api/blackbox", {p: P, reason: "manual"}); bb.classList.remove("busy");
  if (r.file) { modal(b => { b.appendChild(h2("box", "Caixa-preta salva")); b.appendChild(el("p", "mono", r.file)); const a = btn("Baixar .zip", "download", "primary"); const l = document.createElement("a"); l.href = "/api/blackbox/download?p=" + encodeURIComponent(P) + "&file=" + encodeURIComponent(r.file); l.style.textDecoration = "none"; l.appendChild(a); b.append(l, el("p", "mut", "Dentro: LEIA-PRIMEIRO.md. Gerada sozinha também quando uma tarefa falha, o AutoDev quebra ou alguém manda feedback.")); }); } else toast(r.erro || "falhou"); };
$("brm").onclick = async () => { if (!P || !await ask("Tirar '" + P + "' da lista?", "Os arquivos não são apagados.", "Tirar da lista", true)) return; const r = await api("/api/remove-folder", {p: P}); if (r.ok === false) return toast(r.erro); P = ""; loadFolders.sig = ""; resetTimeline(); await loadFolders(); if (P) selectFolder(P); };
$("reopen").onclick = async () => {        // o app se reinicia (mesma porta); esta aba espera o app NOVO responder e recarrega sozinha
  const b = $("reopen"); if (b.disabled) return; b.disabled = true;
  const antes = (await api("/api/ping")).started; let r;
  try { r = await (await fetch("/api/app/reopen", {method: "POST", headers: {"content-type": "application/json", "x-autodev-intent": "reopen-app"}, body: "{}"})).json(); }
  catch (e) { r = {ok: false, erro: "sem resposta do app: " + e}; }
  if (!r.ok) { b.disabled = false; toast(r.erro || "não consegui reabrir o app"); return; }
  toast("Reabrindo o app… a tela recarrega sozinha", "info", "retry");
  for (let i = 0; i < 80; i++) { await new Promise(x => setTimeout(x, 500)); const p = await api("/api/ping"); if (p.autodev && p.started !== antes) { location.replace(location.pathname); return; } }
  b.disabled = false; toast("O app não voltou em 40 s. Feche e abra pelo ícone do AutoDev.");
};
$("doc").onclick = async () => { const d = await api("/api/doctor"); modal(b => { b.appendChild(h2("gauge", "Diagnóstico do ambiente")); b.appendChild(el("pre", "big", JSON.stringify(d, null, 2))); }); };
addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openFolderDialog(); } });

/* ---------- transparência: qual modelo está respondendo e quanto gastou ---------- */
function engName(m){
  m = String(m || ""); let p = "", n = m;
  if (/^deepseek:/.test(m)) { p = "DeepSeek "; n = m.slice(9).replace(/^deepseek-/, ""); } else if (/^sense:/.test(m)) { p = "SenseNova "; n = m.slice(6).replace(/^sensenova-/, ""); } else if (/^groq:/.test(m)) { p = "Groq "; n = m.slice(5).split("/").pop(); } else if (/^or:/.test(m)) { p = "OpenRouter "; n = m.slice(3).split("/").pop().replace(/:free$/, " (grátis)"); }
  else if (/^gemini/.test(m)) { p = "Gemini "; n = m.replace(/^gemini-/, ""); } else if (/^claude/.test(m)) { p = "Claude "; n = m.replace(/^claude-/, ""); }
  n = n.replace(/-(low|medium|high)$/, " ($1)").replace(/-/g, " ").replace(/\b(\d) (\d)\b/, "$1.$2");
  return (p + n).replace(/\b([a-z])/g, c => c.toUpperCase()).replace(/\bGpt Oss\b/, "GPT-OSS").trim();
}
function engCls(m){ m = String(m || ""); return /^deepseek:/.test(m) ? "d" : /^sense:/.test(m) ? "s" : /^groq:/.test(m) ? "q" : /^or:/.test(m) ? "r" : /^claude/.test(m) ? "c" : "g"; }
function fmtUsd(x){ x = x || 0; return "US$ " + x.toLocaleString("pt-BR", {minimumFractionDigits: 2, maximumFractionDigits: x < 0.1 ? 4 : 2}); }
function engChip(m, tok, usd){ const c = el("span", "chipm " + engCls(m)); c.append(document.createTextNode(engName(m)), el("b", "", tok != null ? fmtTok(tok) + " tokens" + (usd ? " · " + fmtUsd(usd) : "") : "")); return c; }
function renderEng(c){ if (!c.eng) return; const box = c.teng; box.textContent = ""; c.eng.forEach((t, m) => box.appendChild(engChip(m, t, c.usd && c.usd.get(m)))); }
function renderEngBar(){
  const b = $("eng"), a = (S && S.active) || {}, on = running && a.task;
  b.classList.toggle("on", !!on);
  const m = a.model_live || a.model || "", ph = PHASE && PHASE[a.phase] ? PHASE[a.phase].t : (FASE[a.phase] || a.phase || "");
  const parts = on ? [engName(m) || "escolhendo o motor", a.chave ? "· chave " + a.chave : "", "· " + (ph || "trabalhando"), fmtTok(a.tok_task || 0) + " tokens" + (a.usd_task ? " · " + fmtUsd(a.usd_task) : ""),
    a.tok_turn ? "(" + fmtTok(a.tok_turn) + " nesta etapa)" : ""] : null;
  once(b, parts, box => {
    if (!parts) return; const [name, chave, fase, tok, turn] = parts;
    box.append(el("span", "dot"), el("span", "", "Agora:"), el("span", "em", name));
    if (chave) box.appendChild(el("span", "", chave));
    box.append(el("span", "", fase), el("span", "", "· nesta tarefa:"), el("span", "ec", tok));
    if (turn) box.appendChild(el("span", "", turn));
  });
  renderCredits();
}

/* ---------- uso semanal ---------- */
let U = null;
function fmtTok(n){ n = n || 0; const f = (v, u) => (v >= 100 ? Math.round(v) : v >= 10 ? v.toFixed(1) : v.toFixed(2)).toString().replace(".", ",").replace(/,?0+$/, m => m.includes(",") ? "" : m) + u; return n >= 1e9 ? f(n / 1e9, "B") : n >= 1e6 ? f(n / 1e6, "M") : n >= 1e3 ? f(n / 1e3, "k") : String(n); }
function fmtLeft(sec){ const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60); return d ? d + "d " + h + "h" : h ? h + "h " + String(m).padStart(2, "0") + "min" : m + "min"; }
const FAMS = [["DeepSeek", "d"], ["Claude", "c"], ["SenseNova", "s"], ["OpenRouter", "r"], ["Groq", "q"], ["Gemini", "g"], ["Outros", "o"]];     // ordem fixa: a cor segue o motor
function famOf(m){ m = String(m || ""); return /^deepseek/.test(m) ? "DeepSeek" : /^claude/.test(m) ? "Claude" : /^sense/.test(m) ? "SenseNova" : /^groq/.test(m) ? "Groq" : /^or:/.test(m) ? "OpenRouter" : /^gemini/.test(m) ? "Gemini" : "Outros"; }
function famUsed(u){ return FAMS.map(([k, c]) => [k, c, (u.by_family || {})[k] || 0]).filter(x => x[2]).sort((a, b) => b[2] - a[2]); }
function pctOf(v, total){ const p = 100 * v / (total || 1); return p > 0 && p < 1 ? "<1%" : Math.round(p) + "%"; }
function usageBar(u, el0){
  el0.textContent = ""; el0.className = "ubar";
  const seg = (cls, v, title) => { const i = document.createElement("i"); i.className = cls; i.style.flex = v + " " + v + " 0"; if (title) i.title = title; el0.appendChild(i); };
  FAMS.forEach(([k, c]) => { const v = (u.by_family || {})[k]; if (v) seg(c, v, k + ": " + fmtTok(v)); });
  if (u.limit > u.total) seg("rest", u.limit - u.total);
}
let C = null;
/* acordeões da lateral: fechados de saída para não cobrir os projetos; a escolha fica guardada neste navegador */
const ACC = {get: k => { try { return localStorage.getItem("acc." + k) === "1"; } catch (e) { return false; } },
  set: (k, v) => { try { localStorage.setItem("acc." + k, v ? "1" : "0"); } catch (e) {} }};
function accordion(button, body, key){
  const show = open => { button.setAttribute("aria-expanded", String(open)); body.hidden = !open; };
  show(ACC.get(key));
  button.addEventListener("click", ev => { ev.stopPropagation(); const open = body.hidden; ACC.set(key, open); show(open); });
}
function renderCredits(){
  const box = $("credits"); if (!C || !C.linhas) return; box.hidden = !C.linhas.length;
  const a = (S && S.active) || {}, live = running && a.task ? {d: "deepseek", s: "sense", r: "openrouter", q: "groq", c: "claude", g: "gemini"}[engCls(a.model_live || a.model)] : null;
  const rows = C.linhas.map(x => [x.id, x.nome, x.id === live ? "work" : x.estado, x.id === live ? "Trabalhando" : x.rotulo, x.resumo, x.id === "claude" && x.pct != null ? Math.min(100, Math.round(x.pct)) : null, x.principal + (x.detalhe ? " · " + x.detalhe : "")]);
  once(box, rows, b => {
    const prontos = C.linhas.filter(x => x.estado === "ok" || x.estado === "aviso").length, head = el("button", "chead"), now = rows.find(r => r[2] === "work");
    head.append(el("span", "", "Motores"), el("span", "sum " + (now ? "work" : prontos ? "ok" : "sem"), now ? now[1] + " trabalhando" : prontos + " de " + C.linhas.length + (prontos === 1 ? " pronto" : " prontos")), ic("chev-d", "sm"));
    if (now) head.title = prontos + " de " + C.linhas.length + " prontos";
    const body = el("div", "cbody");
    rows.forEach(([id, nome, estado, rotulo, resumo, pct, tip]) => {
      const r = el("div", "cr " + estado), n = el("button", "cn"), tag = el("span", "tag"), det = el("div", "cdet");
      tag.append(ic({ok: "check", work: "activity", aviso: "alert", pausa: "hourglass", sem: "x-c"}[estado] || "check"), document.createTextNode(rotulo));      // cor nunca sozinha: ícone e palavra
      n.append(el("span", "dot"), el("span", "", nome), tag);
      det.append(el("div", "cd", resumo), el("div", "cd", tip));
      if (pct != null) { const m = el("div", "meter"), i = document.createElement("i"); i.style.width = pct + "%"; m.appendChild(i); det.appendChild(m); }
      r.append(n, det); body.appendChild(r); accordion(n, det, "motor." + id);
    });
    const go = el("button", "clink", "Abrir Motores"); go.onclick = () => $("beng").click(); body.appendChild(go);
    b.append(head, body); accordion(head, body, "credits");
  });
}
async function pollCredits(){ const c = await api("/api/credits"); if (!c || !c.linhas) return; C = c; renderCredits(); }
async function pollUsage(){
  pollCredits();
  const u = await api("/api/usage"); if (!u || u.total == null) return; U = u;
  const box = $("usage"); box.hidden = false; $("uval").textContent = fmtTok(u.total);
  usageBar(u, $("ubar"));
  const lab = $("ulab"); lab.textContent = "";
  famUsed(u).forEach(([k, c, v]) => { const s = el("span"); s.append(el("i", "sw " + c), document.createTextNode(k + " " + fmtTok(v))); lab.appendChild(s); });
  if (!lab.firstChild) lab.appendChild(el("span", "", "nenhum turno medido ainda"));
  if (u.limit) lab.appendChild(el("span", "lim" + (u.percent >= 100 ? " err" : u.percent >= 80 ? " warn" : ""), Math.round(u.percent) + "% do seu limite de " + fmtTok(u.limit)));
  const w = $("uwarn"); w.textContent = ""; w.hidden = !u.exhausted.length;
  if (u.exhausted.length) { const x = u.exhausted[0]; w.append(ic("hourglass", "sm"), document.createTextNode(x.family + " sem cota · volta em " + fmtLeft(x.seconds_left) + (x.verificado ? " · conferido há " + fmtLeft(Math.max(60, u.now - x.verificado)) : " · ainda não conferido") + (u.exhausted.length > 1 ? " (+" + (u.exhausted.length - 1) + ")" : ""))); }
}
function openUsage(){
  const u = U; if (!u) return;
  modal(b => {
    b.appendChild(h2("gauge", "Consumo de tokens · 7 dias"));
    const tiles = el("div", "utiles");
    [[fmtTok(u.total), "no total"], [fmtTok(u.daily[6]), "nas últimas 24 h"], [String(u.turns), "turnos dos agentes"]].forEach(([v, t]) => { const d = el("div"); d.append(el("b", "", v), el("span", "", t)); tiles.appendChild(d); });
    b.appendChild(tiles);
    if (u.limit) { const bar = el("div"); usageBar(u, bar); b.append(bar, el("div", "unote", Math.round(u.percent) + "% do limite de referência (" + fmtTok(u.limit) + " tokens)")); }
    b.appendChild(el("h3", "", "Por motor e por modelo"));
    const used = famUsed(u), top = used.length ? used[0][2] : 1;
    if (!used.length) b.appendChild(el("div", "unote", "Nenhum turno nos últimos 7 dias."));
    used.forEach(([k, c, v]) => {
      const r = el("div", "mrow"), nm = el("span", "nm"), track = el("div", "mbar " + c), fill = document.createElement("i");
      nm.append(el("i", "sw " + c), document.createTextNode(k)); fill.style.width = (100 * v / top) + "%"; track.appendChild(fill);
      const ms = Object.entries(u.by_model).filter(([m]) => k !== "Outros" && famOf(m) === k);
      const det = ms.map(([m, t]) => engName(m).replace(new RegExp("^" + k + " "), "") + (ms.length > 1 ? " " + fmtTok(t) : "")).join(" · ");
      r.append(nm, track, el("span", "v", fmtTok(v)), el("span", "p", pctOf(v, u.total)), el("span", "md", k === "Outros" ? "motores que você não usa mais" : det));
      b.appendChild(r);
    });
    b.appendChild(el("h3", "", "Por dia"));
    const mx = Math.max(1, ...u.daily), days = el("div", "udays");
    u.daily.forEach((v, i) => { const d = el("div", i === 6 ? "hoje" : ""), bar2 = document.createElement("i"); bar2.style.height = (68 * v / mx) + "px"; const dt = new Date((u.now - (6 - i) * 86400) * 1000); d.append(el("em", "", fmtTok(v)), bar2, el("span", "", i === 6 ? "24 h" : dt.toLocaleDateString("pt-BR", {weekday: "short"}).replace(".", ""))); days.appendChild(d); });
    b.appendChild(days);
    if (u.exhausted.length) { b.appendChild(el("h3", "", "Modelos sem cota")); u.exhausted.forEach(x => { const r = el("div", "urow"); r.append(el("span", "", engName(x.model)), el("span", "", "volta em " + fmtLeft(x.seconds_left) + " · " + new Date(x.resets_at * 1000).toLocaleString("pt-BR", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}))); b.appendChild(r); }); b.appendChild(el("div", "unote", "O horário vem do próprio erro de cota do provedor.")); }
    const more = el("details"); more.open = !!u.limit; more.appendChild(el("summary", "", u.limit ? "Limite semanal de referência" : "Definir um limite semanal (opcional)"));
    const fld = el("div", "fld"), inp = document.createElement("input"); inp.type = "number"; inp.min = "1000"; inp.placeholder = "ex.: 50000000 (tokens por semana)"; inp.value = u.limit || ""; inp.setAttribute("aria-label", "Limite semanal em tokens");
    const save = btn("Salvar", "check", "", async () => { const v = inp.value.trim() ? Number(inp.value) : null; const r = await api("/api/usage/limit", {limit: v}); if (r.ok === false) return toast(r.erro); toast(v ? "Limite de referência salvo" : "Limite removido", true); await pollUsage(); $("dlg").close(); });
    fld.append(inp, save); more.append(fld, el("div", "unote", "Com um limite, o card passa a mostrar a porcentagem já usada.")); b.appendChild(more);
    b.appendChild(el("div", "unote", "Conta só o que passou pelo AutoDev (tokens informados pelo provedor em cada turno)." + (u.partial ? " Medição começou em " + new Date(u.since * 1000).toLocaleString("pt-BR", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}) + "." : "")));
  });
}
$("uopen").onclick = openUsage; $("ubody").onclick = openUsage; accordion($("utoggle"), $("ubody"), "usage");
