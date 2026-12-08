// A JANELA DE MOTORES: uma página por motor (chaves, cotas, Claude, DeepSeek, SenseNova, OpenRouter, Groq, execução).
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- Motores: janela de ajustes (barra lateral + uma página por motor) ---------- */
let G = null, GT = {}, PG = null, pgTimer = null, CT = null, wantApi = false, pane = "geral";
const DR = {};                                                      // o que está sendo digitado sobrevive ao redesenho
const PANES = [
  {id: "geral", nome: "Visão geral", icon: "grid", tile: "t-blue"},
  {id: "claude", nome: "Claude", icon: "sparkles", tile: "t-claude"},
  {id: "deepseek", nome: "DeepSeek", icon: "zap", tile: "t-ds"},
  {id: "sense", nome: "SenseNova", icon: "layers", tile: "t-sense"},
  {id: "openrouter", nome: "OpenRouter", icon: "box", tile: "t-or"},
  {id: "groq", nome: "Groq", icon: "cpu", tile: "t-groq"},
  {id: "exec", nome: "Execução", icon: "sliders", tile: "t-gray"},
];
const PHASES = {plan_turn: "Planejar", assess_turn: "Avaliar requisitos", triage_turn: "Triar falhas", destilar_turn: "Resumir memória", requisitos_turn: "Extrair requisitos", builder: "Escrever o código", tester: "Escrever o teste", repairer: "Consertar a suíte", researcher: "Pesquisar", analise: "Analisar o projeto", teste: "Testar conexão"};
const pctTxt = (a, n) => n ? a + " de " + n + " (" + Math.round(100 * a / n) + "%)" : "sem dados";
const agoTxt = s => "há " + fmtLeft(Math.max(60, s));

async function pollPings(){ PG = await api("/api/pings"); renderEngines(); if (PG && PG.rodando) { clearTimeout(pgTimer); pgTimer = setTimeout(pollPings, 2500); } }
async function gact(path, body){
  const r = await api(path, body); if (r.ok === false) toast(r.erro || "não deu certo");
  if (r.testes) Object.assign(GT, r.testes);
  if (!r._offline && r.ok !== false) G = Object.assign({}, G, r);
  else ["claude", "sense", "deepseek", "openrouter", "keys"].forEach(k => { if (r[k]) G[k] = r[k]; });
  renderEngines(); pollCredits(); return r;
}

/* peças */
function etile(p, cls){ const t = el("span", "tile " + p.tile + (cls ? " " + cls : "")); t.appendChild(ic(p.icon)); return t; }
function group(box, title, foot){
  if (title) box.appendChild(el("h3", "pgt", title));
  const g = el("div", "pg"); box.appendChild(g);
  if (foot) box.appendChild(el("div", "pf", foot));
  return g;
}
function row(label0, value, sub){
  const r = el("div", "prow"), t = el("div", "tx"); t.appendChild(el("b", "", label0)); if (sub) t.appendChild(el("small", "", sub)); r.appendChild(t);
  if (value instanceof Node) r.appendChild(value); else if (value != null) r.appendChild(el("span", "val", String(value)));
  return r;
}
function swbtn(label0, on, fn){
  const sw = el("button", "switch" + (on ? " on" : "")); sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", String(!!on)); sw.setAttribute("aria-label", label0);
  sw.onclick = ev => { ev.stopPropagation(); fn(!sw.classList.contains("on")); }; return sw;
}
function swrow(title, sub, on, fn){ const r = row(title, swbtn(title, on, fn), sub); r.classList.add("srow"); return r; }
function segmented(label0, options, value, fn){
  const s = el("span", "seg"); s.setAttribute("role", "group"); s.setAttribute("aria-label", label0);
  options.forEach(o => { const b = el("button", o.v === value ? "on" : "", o.t); b.setAttribute("aria-pressed", String(o.v === value)); b.onclick = () => fn(o.v); s.appendChild(b); });
  return s;
}
function field(key, label0, initial, placeholder, tag, type){
  const i = document.createElement(tag || "input"); if (type) i.type = type;
  i.value = DR[key] != null ? DR[key] : (initial == null ? "" : initial); i.placeholder = placeholder || ""; i.dataset.k = key; i.setAttribute("aria-label", label0); i.autocomplete = "off"; i.spellcheck = false;
  i.oninput = () => { DR[key] = i.value; }; return i;
}
function meter(label0, pct, right){
  const m = el("div", "meter"), h = el("div", "mh"), bar = el("div", "cbar"), f = el("i", "");
  h.append(el("span", "", label0), el("span", "val", right));
  const p = Math.max(0, Math.min(100, pct || 0)); f.style.width = p + "%"; if (p >= 85) f.className = "hot"; bar.appendChild(f); m.append(h, bar); return m;
}
function stats(box, list){
  const g = el("div", "stats4"); list.forEach(x => { const d = el("div", "stat"); d.append(el("span", "", x.k), el("b", "", x.v), el("small", "", x.s || "")); g.appendChild(d); }); box.appendChild(g);
}
function hero(box, p, title, sub, st){
  const h = el("div", "hero"), t = el("div", "tx"); t.append(el("b", "", title), el("small", "", sub));
  h.append(etile(p, "big"), t, el("span", "pill " + st.cls, st.txt)); box.appendChild(h);
}

/* estado de cada motor, num lugar só (barra lateral, cartões e cabeçalhos) */
function engineState(id){
  const g = G, off = {cls: "", txt: "desligado"};
  if (id === "claude") {
    const c = g.claude; if (!c) return off; const cx = c.conexao || {};
    if (!c.enabled) return off;
    if (cx.erro || cx.cli === false) return {cls: "bad", txt: "sem conexão"};
    if (c.sem_cota_s) return {cls: "cota", txt: "volta em " + fmtLeft(c.sem_cota_s)};
    return c.ativo ? {cls: "ok", txt: "pronto"} : {cls: "cota", txt: "em pausa"};
  }
  const v = id === "deepseek" ? g.deepseek : id === "sense" ? g.sense : id === "openrouter" ? g.openrouter : {enabled: g.enabled, keys: g.keys};
  if (!v || !(v.keys || []).length) return {cls: "", txt: "sem chave"};
  if (!v.enabled) return off;
  if (!v.keys.some(k => k.status === "ok")) return v.keys.some(k => k.status === "espera") ? {cls: "cota", txt: "em espera"} : {cls: "bad", txt: id === "deepseek" || v.keys.some(k => k.status === "sem_saldo") ? "sem saldo" : "recusada"};
  if (id === "deepseek" && v.saldo != null && v.saldo < 0.5) return {cls: "cota", txt: "saldo baixo"};
  return {cls: "ok", txt: "pronto"};
}
function engineSummary(id){
  const g = G;
  if (id === "claude") {
    const c = g.claude, w = (((c.conexao || {}).plano || {}).windows || {}).seven_day;
    return w ? {big: String(w.pct).replace(".", ",") + "%", sub: "da semana do plano usados · " + fmtTok(c.usado_24h) + " tokens do AutoDev hoje"} : {big: fmtTok(c.usado_24h), sub: "tokens hoje, de " + fmtTok(c.daily_cap)};
  }
  if (id === "deepseek") { const d = g.deepseek; return {big: d.keys.length && d.saldo != null ? fmtUsd(d.saldo) : "—", sub: d.keys.length ? "de saldo · " + fmtUsd(d.gasto_hoje.usd) + " gastos hoje" : "cole uma chave para começar"}; }
  const keys = id === "sense" ? g.sense.keys : id === "openrouter" ? g.openrouter.keys : g.keys, ok = keys.filter(k => k.status === "ok").length;
  return {big: keys.length ? ok + " de " + keys.length : "—", sub: keys.length ? "chaves prontas" : "cole uma chave para começar"};
}
function toggleEngine(id, v){ return gact(id === "claude" ? "/api/claude" : "/api/" + id + "/options", {enabled: v}); }
function engineOn(id){ return id === "claude" ? G.claude.enabled : id === "groq" ? G.enabled : G[id].enabled; }
const ENGS = ["claude", "deepseek", "sense", "openrouter", "groq"];

/* chaves */
/* cofre: a chave inteira só sai por pedido explícito desta tela (keyvault.py); nada é guardado aqui */
async function vault(){
  try {
    const r = await fetch("/api/keys/export", {method: "POST", headers: {"content-type": "application/json", "x-autodev-intent": "export-keys"}, body: "{}"});
    const d = await r.json(); if (!r.ok || d.ok === false) { toast(d.erro || "não consegui ler as chaves"); return null; }
    return d;
  } catch (e) { toast("não consegui ler as chaves: " + e.message); return null; }
}
async function vaultKey(id, prov){
  const d = await vault(); if (!d) return null;
  const f = d.chaves.find(x => x.id === id && x.provider === prov); if (!f) toast("essa chave não está mais cadastrada"); return f || null;
}
async function copyText(t){
  try { await navigator.clipboard.writeText(t); return true; } catch (e) {
    const a = el("textarea"); a.value = t; a.style.cssText = "position:fixed;opacity:0"; document.body.appendChild(a); a.select();
    let ok = false; try { ok = document.execCommand("copy"); } catch (_) {} a.remove(); return ok;
  }
}
function saveFile(name, text, mime){
  const u = URL.createObjectURL(new Blob([text], {type: mime})), a = el("a"); a.href = u; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(u), 4000);
}
function exportKeys(box){
  const g = group(box, "Levar as chaves com você", "Baixa ou copia TODAS as chaves inteiras (Claude, DeepSeek, SenseNova, OpenRouter e Groq). O arquivo .txt pode ser colado inteiro em Adicionar chaves, em outra máquina. Guarde com cuidado: quem tem as chaves usa as suas contas.");
  const w = el("div", "pacts");
  const baixar = (campo, ext, mime) => async () => {
    const d = await vault(); if (!d) return;
    if (!d.count) return toast("Nenhuma chave cadastrada ainda.", "info");
    saveFile(d.arquivo + ext, d[campo], mime); toast(d.count + " chave(s) no arquivo " + d.arquivo + ext, true, "download");
  };
  w.append(btn("Baixar todas as chaves (.txt)", "download", "primary", baixar("texto", ".txt", "text/plain")),
    btn("Baixar (.json)", "download", "", baixar("json", ".json", "application/json")),
    btn("Copiar todas", "file", "", async () => {
      const d = await vault(); if (!d) return; if (!d.count) return toast("Nenhuma chave cadastrada ainda.", "info");
      toast((await copyText(d.texto)) ? d.count + " chave(s) copiada(s)" : "o navegador não deixou copiar; use Baixar", true, "check-c");
    }));
  g.appendChild(w);
}
function addKeys(box, hint){
  const g = group(box, "Adicionar chave", "O prefixo diz o provedor: sk-ant- (Claude), sk-or-v1- (OpenRouter), gsk_ (Groq), sk- (DeepSeek ou SenseNova). As chaves ficam só neste computador, fora do git.");
  const w = el("div", "addk"), ta = field("keys", "Chaves de API", "", hint, "textarea"); ta.className = "kbox";
  w.append(ta, btn("Adicionar chaves", "plus", "primary", async () => {
    const text = ta.value; const r = await api("/api/keys/add", {text});
    if (r.ok === false) { toast(r.erro || "não deu certo"); return; }
    delete DR.keys; ta.value = ""; G = Object.assign({}, G, r);
    if (r.claude_novas) { wantApi = false; G = Object.assign(G, await api("/api/claude")); }
    toast(r.added + " chave(s) adicionada(s)" + (r.claude_novas ? " · Claude passa a usar a chave de API" : "") + (r.deepseek_novas ? " · " + r.deepseek_novas + " DeepSeek" : "") + (r.sense_novas ? " · " + r.sense_novas + " SenseNova" : "") + (r.openrouter_novas ? " · " + r.openrouter_novas + " OpenRouter" : "") + (r.groq_novas ? " · " + r.groq_novas + " Groq" : "") + (r.duplicadas ? ", " + r.duplicadas + " já existia(m)" : ""), true);
    renderEngines(); pollCredits();
  }));
  g.appendChild(w);
  exportKeys(box);
}
function keyRow(k, prov){
  const base = "/api/" + prov, nm = prov === "deepseek" ? "DeepSeek" : prov === "sense" ? "SenseNova" : prov === "openrouter" ? "OpenRouter" : "Groq";
  const r = el("div", "krow"), t = el("div", "kt"), st = el("span", "pill " + (k.status === "ok" ? "ok" : k.status === "espera" ? "cota" : "bad"), k.status === "ok" ? "pronta" : k.status === "espera" ? "em espera " + fmtLeft(k.espera) : k.status === "sem_saldo" ? "sem saldo" : "recusada");
  const mk = el("span", "km", k.mask); let shown = false;
  const eyeb = btn("Mostrar", "eye", "ghost sm", async () => {
    if (shown) { mk.textContent = k.mask; mk.classList.remove("full"); shown = false; eyeb.lastChild.textContent = "Mostrar"; return; }
    const f = await vaultKey(k.id, prov); if (!f) return;
    mk.textContent = f.key; mk.classList.add("full"); shown = true; eyeb.lastChild.textContent = "Ocultar";
  });
  const cpb = btn("Copiar", "file", "ghost sm", async () => { const f = await vaultKey(k.id, prov); if (!f) return; toast((await copyText(f.key)) ? "Chave copiada" : "o navegador não deixou copiar; use Mostrar e selecione", true, "check-c"); });
  t.append(el("span", "prov " + prov, nm), el("span", "kn", k.label), mk, st, el("span", "sp"), eyeb, cpb, btn("Testar", "flask", "ghost sm", () => gact(base + "/test", {id: k.id})),
    btn("Remover", "trash", "ghost sm danger", async () => { if (await ask("Remover " + k.label + "?", "A chave sai deste computador; ela continua cadastrada na sua conta do " + nm + ".", "Remover", true)) await gact(base + "/remove", {id: k.id}); }));
  r.appendChild(t);
  const x = GT[k.id], info = el("div", "kinfo" + (x ? (x.ok ? (x.aviso || x.tem_modelo === false ? " warn" : " ok") : " bad") : (k.erro ? " bad" : "")));
  if (prov === "deepseek") info.textContent = x ? (x.ok ? "Funciona · saldo " + (x.saldo != null ? fmtUsd(x.saldo) : "?") + " · teste custou " + fmtUsd(x.custo_usd) : "Erro: " + (x.erro || "falhou")) : (k.erro ? k.erro : k.saldo != null ? "saldo " + fmtUsd(k.saldo) + " · " + k.usos + " chamada(s)" : "ainda não testada");
  else if (prov === "sense") info.textContent = x ? (x.ok ? "Funciona · " + Object.entries(x.modelos || {}).map(([m, v]) => m.replace("sensenova-", "") + ": " + v).join(" · ") : "Erro: " + (x.erro || Object.values(x.modelos || {}).join(" · ") || "falhou")) : (k.erro ? k.erro : k.usos ? k.usos + " chamada(s) · " + fmtTok(k.tokens) + " tokens" : "ainda não testada");
  else if (prov === "openrouter") info.textContent = x ? (x.ok ? "Funciona · " + (x.gratis ? "conta grátis" : "conta com crédito") + (x.dia_limite != null ? " · " + x.dia_restante + " de " + x.dia_limite + " pedidos grátis restam hoje" : "") + (x.credito != null ? " · crédito " + fmtUsd(x.credito) : "") : "Erro: " + (x.erro || "falhou"))
    : (k.erro ? k.erro : k.usos ? k.usos + " chamada(s) · " + k.hoje_gratis + " pedido(s) grátis hoje" + (k.custo ? " · " + fmtUsd(k.custo) : "") : "ainda não testada");
  else info.textContent = x ? (x.ok ? "Funciona" + (x.tpm ? " · limite de " + fmtTok(x.tpm) + " tokens por minuto" : "") + (x.tem_modelo === false ? " · o modelo escolhido não aparece nesta conta" : "") + (x.aviso ? " · " + x.aviso : "") : "Erro: " + (x.erro || "falhou"))
    : (k.erro ? k.erro : k.usos ? k.usos + " chamada(s) · " + fmtTok(k.tokens) + " tokens" + (k.tpm ? " · limite de " + fmtTok(k.tpm) + "/min" : "") : "ainda não testada");
  r.appendChild(info);
  if (prov === "sense") {
    const pw = el("div", "pools");
    Object.entries(k.pools || {}).forEach(([pn, p]) => { const d = el("div", "pool"); d.appendChild(meter("pool " + pn + (p.espera ? " · espera " + fmtLeft(p.espera) : ""), p.limite_5h ? 100 * p.h5 / p.limite_5h : 0, fmtTok(p.h5) + " em 5 h" + (p.limite_5h ? " de ~" + fmtTok(p.limite_5h) : "")));
      d.appendChild(el("div", "pf", fmtTok(p.d7) + " na semana" + (p.limite_5h ? "" : " · limite real desconhecido"))); pw.appendChild(d); });
    r.appendChild(pw);
  } else if (prov !== "openrouter") {
    const lm = Object.entries(k.modelos || {}).filter(([, p]) => p.tpm || p.espera).map(([m, p]) => m.split("/").pop() + (p.tpm ? " " + fmtTok(p.tpm) + "/min" : "") + (p.espera ? " (espera " + fmtLeft(p.espera) + ")" : ""));
    if (lm.length) r.appendChild(el("div", "kinfo", "Limites medidos: " + lm.join(" · ")));
  }
  return r;
}
function keyList(box, prov, keys, foot){
  const g = group(box, "Chaves (" + keys.length + ")", foot);
  if (!keys.length) g.appendChild(el("div", "pempty", "Nenhuma chave ainda."));
  keys.forEach(k => g.appendChild(keyRow(k, prov)));
  if (keys.length) { const w = el("div", "pacts"); w.appendChild(btn("Testar todas", "flask", "", () => gact("/api/" + prov + "/test", {}))); g.appendChild(w); }
}

/* páginas */
function paneGeral(b){
  const g = G, cards = el("div", "cards");
  ENGS.forEach(id => {
    const p = PANES.find(x => x.id === id), st = engineState(id), s = engineSummary(id), c = el("div", "ecard" + (engineOn(id) ? "" : " dim")), h = el("div", "eh");
    c.dataset.engine = id; c.tabIndex = 0; c.setAttribute("role", "button"); c.setAttribute("aria-label", "Abrir " + p.nome);
    h.append(etile(p), el("b", "", p.nome), swbtn("Ligar o " + p.nome, engineOn(id), v => toggleEngine(id, v)));
    c.append(h, el("div", "ebig", s.big), el("div", "esub", s.sub), el("span", "pill " + st.cls, st.txt));
    c.onclick = () => showPane(id); c.onkeydown = e => { if (e.key === "Enter" && e.target === c) showPane(id); };
    cards.appendChild(c);
  });
  b.appendChild(cards);

  const ds = g.deepseek, sn = g.sense, cl = g.claude, ord = [];
  if (ds && ds.enabled && ds.keys.length) ord.push("DeepSeek (principal)");
  if (g.gemini !== false) ord.push("Gemini");
  if (sn.enabled && sn.keys.length) ord.push("SenseNova (" + sn.keys.length + " chave" + (sn.keys.length > 1 ? "s" : "") + ")");
  const orr = g.openrouter;
  if (orr && orr.enabled && orr.keys.length) ord.push("OpenRouter (" + orr.keys.length + " chave" + (orr.keys.length > 1 ? "s" : "") + ")");
  if (g.enabled && g.keys.length) ord.push("Groq (" + g.keys.length + " chave" + (g.keys.length > 1 ? "s" : "") + ")");
  const how = group(b, "Como eles trabalham juntos");
  how.appendChild(row("Ordem de reserva", null, ord.length ? ord.join(", depois ") + "." : cl.enabled ? "Só o Claude." : "Nenhum motor ligado: o trabalho não anda."));
  how.appendChild(row("Papel do Claude", null, !cl.enabled ? "Desligado." : cl.mode === "forte" ? "Vai na frente ao escrever código e avalia com esforço alto." : "Avalia e tria; no código só entra quando o motor barato falha."));
  if (g.gemini !== false) how.appendChild(row("Gemini (agy) ainda ligado", btn("Desligar", "x", "sm", async () => { await gact("/api/runopts", {gemini: false}); PG = await api("/api/pings"); renderEngines(); }), "Se a assinatura foi cancelada, desligue: ele some das cadeias e desta tela."));

  if (PG && PG.modelos) {
    const pb = group(b, "Verificação de cota", "Quem está marcado como sem cota é conferido sozinho a cada " + PG.a_cada_min + " min. O teste do Claude gasta alguns milhares de tokens."); pb.classList.add("pingbox");
    const ST = {ok: {cls: "ok", t: "responde"}, quota: {cls: "cota", t: "sem cota"}, erro: {cls: "bad", t: "erro"}, nunca: {cls: "", t: "não verificado"}};
    PG.modelos.forEach(x => { const st = ST[x.status] || ST.erro;
      pb.appendChild(row(engName(x.model), el("span", "pill " + st.cls, st.t + (x.status === "quota" && x.reset_s ? " · volta em " + fmtLeft(x.reset_s) : "")),
        x.ha_s == null ? null : agoTxt(x.ha_s) + (x.ok ? " · " + (x.ms / 1000).toFixed(1).replace(".", ",") + " s" : x.erro ? " · " + x.erro.slice(0, 90) : ""))); });
    const ck = Object.values(PG.chaves || {});
    const w = el("div", "pacts"), bt = btn(PG.rodando ? "Verificando…" : "Verificar agora", "flask", "", async () => { const r = await api("/api/pings", {}); if (r.ok === false) toast(r.erro); PG = r; renderEngines(); pollPings(); });
    bt.disabled = !!PG.rodando; w.appendChild(bt);
    if (ck.length) w.appendChild(el("span", "mut", ck.filter(x => x.ok).length + " de " + ck.length + " chaves respondem"));
    pb.appendChild(w);
  }
  addKeys(b, "Cole aqui uma ou várias chaves, de qualquer provedor");
}

function paneClaude(b){
  const c = G.claude, cx = c.conexao || {login: {}, plano: {windows: {}}}, mode = wantApi ? "api" : cx.auth;
  hero(b, PANES[1], "Claude Sonnet 5.5", "Pelo Claude Code desta máquina · " + c.estado, engineState("claude"));
  if (cx.erro) { const e = el("div", "perr"); e.setAttribute("role", "alert"); e.append(ic("alert"), el("span", "", cx.erro)); b.appendChild(e); }
  const use = group(b, null, c.mode === "forte" ? "Forte: vai na frente ao escrever e consertar código, e julga com esforço alto. Teste e pesquisa ficam com os motores baratos."
    : "Economia: avalia requisitos e tria falhas; no código só entra como 2º degrau. Teste e pesquisa ficam com os motores baratos.");
  use.appendChild(swrow("Usar o Claude", "Desligado, nenhum token dele é gasto.", c.enabled, v => gact("/api/claude", {enabled: v})));
  use.appendChild(row("Quando ele entra", segmented("Quando o Claude entra", [{v: "economia", t: "Economia"}, {v: "forte", t: "Forte"}], c.mode, v => gact("/api/claude", {mode: v}))));

  const acc = group(b, "Conta", mode === "api" ? "A chave é cobrada por token na sua conta da Anthropic (teto de US$ 1 por chamada). Fica em " + (cx.arquivo || "~/.autodev/anthropic.json") + ", só o seu usuário lê."
    : "Usa o login que o Claude Code já tem aqui. O consumo sai do seu plano, o mesmo que você usa no terminal.");
  acc.appendChild(row("Entrar com", segmented("Conta do Claude", [{v: "login", t: "Minha assinatura"}, {v: "api", t: "Chave de API"}], mode, async v => {
    CT = null;
    if (v === "api" && !cx.chave) { wantApi = true; renderEngines(); return; }
    wantApi = false; await gact("/api/claude/auth", {auth: v});
  })));
  if (cx.cli === false) acc.appendChild(row("Claude Code", el("span", "pill bad", "não instalado"), "Instale o comando `claude` e faça login."));
  else if (mode === "login") {
    const lg = cx.login || {};
    acc.appendChild(row("Login nesta máquina", el("span", "pill " + (lg.logged ? "ok" : "bad"), lg.logged ? "conectado" + (lg.plan ? " · " + lg.plan.replace(/_/g, " ") : "") : "não conectado"), lg.logged ? null : "Abra um terminal, rode `claude` e use /login."));
  } else {
    const w = el("div", "keyline"), i = field("antkey", "Chave de API da Anthropic", "", cx.chave ? cx.chave + " (cole outra para trocar)" : "sk-ant-…", "input", "password");
    w.append(i, btn("Salvar chave", "check", "primary", async () => { const r = await gact("/api/claude/auth", {key: i.value.trim()}); if (r.ok !== false && i.value.trim()) { delete DR.antkey; i.value = ""; wantApi = false; CT = null; toast("Chave salva", true); renderEngines(); } }));
    if (cx.chave) w.appendChild(btn("Remover", "trash", "ghost danger", async () => { if (await ask("Remover a chave da Anthropic?", "O Claude volta a usar o login da sua assinatura.", "Remover", true)) { CT = null; await gact("/api/claude/auth", {key: ""}); } }));
    acc.appendChild(w);
  }
  const tw = el("div", "pacts");
  tw.appendChild(btn("Testar conexão", "flask", "", async () => { CT = null; const r = await api("/api/claude/test", {}); CT = r.teste || {ok: false, erro: r.erro || "falhou"}; if (r.claude) G.claude = r.claude; renderEngines(); }));
  if (CT) { const m = el("span", "ctest " + (CT.ok ? "ok" : "bad"), CT.ok ? "Funciona · " + CT.modelo + " respondeu em " + (CT.ms / 1000).toFixed(1).replace(".", ",") + " s" : "Falhou: " + CT.erro); m.setAttribute("role", "status"); tw.appendChild(m); }
  acc.appendChild(tw);

  const use2 = group(b, "Consumo", "O teto conta tokens novos (entrada, escrita de cache e saída) das últimas 24 h. Estourou, o Claude descansa e os outros motores seguem.");
  const W = {five_hour: "Janela de 5 horas do plano", seven_day: "Semana do plano"};
  if (mode === "login") Object.entries((cx.plano || {}).windows || {}).forEach(([k, w]) => use2.appendChild(meter(W[k] || k.replace(/_/g, " "), w.pct, String(w.pct).replace(".", ",") + "% · zera em " + fmtLeft(Math.max(60, w.resets - now())))));
  use2.appendChild(meter("Teto diário do AutoDev", 100 * c.usado_24h / Math.max(1, c.daily_cap), fmtTok(c.usado_24h) + " de " + fmtTok(c.daily_cap)));
  const cap = el("div", "keyline"), ci = field("cap", "Teto diário do Claude em milhares de tokens", Math.round(c.daily_cap / 1000), "", "input", "number"); ci.min = "100"; ci.step = "100";
  cap.append(ci, el("span", "mut grow", "mil tokens por dia"), btn("Salvar teto", "check", "", async () => { const r = await gact("/api/claude", {daily_cap: Math.round(Number(ci.value) * 1000)}); if (r.ok !== false) { delete DR.cap; renderEngines(); } }));
  use2.appendChild(cap);

  if (c.enabled) {
    const res = group(b, "O que ele resolveu no código", "Se resolver pouco numa fase, sai dela por 24 h.");
    ["builder", "repairer"].forEach(ph => { const x = (c.fases || {})[ph]; if (x) res.appendChild(row(PHASES[ph], x.claude[1] ? pctTxt(x.claude[0], x.claude[1]) + (x.usa ? "" : " · fora desta fase") : "ainda sem tentativas")); });
  }
}

function paneDeepseek(b){
  const d = G.deepseek;
  hero(b, PANES[2], "DeepSeek", "Motor principal, pago por token: gasta o saldo da conta.", engineState("deepseek"));
  stats(b, [{k: "Saldo", v: d.saldo != null ? fmtUsd(d.saldo) : "—", s: d.keys.length && d.keys[0].saldo_ha_s != null ? "conferido " + agoTxt(d.keys[0].saldo_ha_s) : "ainda não conferido"},
    {k: "Gasto hoje", v: fmtUsd(d.gasto_hoje.usd), s: d.gasto_hoje.calls + " chamadas"},
    {k: "Em 7 dias", v: fmtUsd(d.gasto_7d.usd), s: d.dias_restantes != null ? "saldo dura ~" + String(d.dias_restantes).replace(".", ",") + " dia(s)" : ""},
    {k: "Cache", v: String(d.gasto_hoje.cache_pct).replace(".", ",") + "%", s: d.pico ? "agora: preço cheio" : "agora: metade do preço"}]);
  const use = group(b, null);
  use.appendChild(swrow("Usar o DeepSeek", "Liga sozinho ao colar a primeira chave.", d.enabled, v => gact("/api/deepseek/options", {enabled: v})));
  use.appendChild(swrow("Na frente de todos", "Flash executa; Pro planeja, avalia e tria. Desligado: só reserva.", d.use === "primary", v => gact("/api/deepseek/options", {use: v ? "primary" : "fallback"})));
  const pf = Object.entries(d.por_fase || {});
  if (pf.length) { const w = group(b, "Onde o dinheiro foi hoje"); pf.slice(0, 6).forEach(([ph, v]) => { const pc = 100 * v / Math.max(0.0001, d.gasto_hoje.usd); w.appendChild(meter(PHASES[ph] || ph, pc, fmtUsd(v) + " · " + Math.round(pc) + "%")); }); }
  keyList(b, "deepseek", d.keys);
  const w = el("div", "pacts"); w.appendChild(btn("Conferir saldo agora", "retry", "", () => gact("/api/deepseek/balance", {}))); b.appendChild(w);
  addKeys(b, "Cole a chave do DeepSeek (sk-…)");
}

function modelsRow(g, key, label0, models, path){
  const w = el("div", "keyline"), i = field(key, label0, models.join(", "), "modelos separados por vírgula");
  w.append(i, btn("Salvar modelos", "check", "", async () => { const r = await gact(path, {models: i.value.split(",").map(x => x.trim()).filter(Boolean)}); if (r.ok !== false) { delete DR[key]; renderEngines(); } }));
  g.appendChild(w);
}
function learning(b, title, data, prov, label0, front){
  const rows = Object.entries(data || {}); if (!rows.length) return;
  const g = group(b, title, "Cada tentativa vira um veredito real: o teste ou o código passou?");
  rows.forEach(([ph, x]) => g.appendChild(row(PHASES[ph] || ph, label0 + " " + pctTxt(x[prov][0], x[prov][1]), "outros " + pctTxt(x.outros[0], x.outros[1]) + " · " + front(x))));
}
function paneSense(b){
  const s = G.sense;
  hero(b, PANES[3], "SenseNova", "Reserva com cota própria, sem limite por minuto.", engineState("sense"));
  const use = group(b, null);
  use.appendChild(swrow("Usar o SenseNova", "Liga sozinho ao colar a primeira chave.", s.enabled, v => gact("/api/sense/options", {enabled: v})));
  use.appendChild(swrow("Na frente nas primeiras tentativas", "Teste, código e conserto; se não resolver, escala para o forte.", s.use === "primary", v => gact("/api/sense/options", {use: v ? "primary" : "fallback"})));
  const m = group(b, "Modelos", "Do mais forte ao mais leve. Cada chave tem um pool para cada um.");
  modelsRow(m, "snm", "Modelos do SenseNova, do mais forte ao mais leve", s.models || [s.model], "/api/sense/options");
  keyList(b, "sense", s.keys);
  if (s.enabled) learning(b, "Aproveitamento", s.aprendizado, "sense", "SenseNova", x => s.use !== "primary" ? "só reserva" : x.tentativas_sense ? "pega " + x.tentativas_sense + " tentativa(s)" : "fora da frente");
  addKeys(b, "Cole a chave do SenseNova (sk-…)");
}
function paneOpenrouter(b){
  const o = G.openrouter, L = o.limites;
  hero(b, PANES[4], "OpenRouter", "Outro modelo de verdade na escada: entra quando dois degraus cairiam no mesmo motor.", engineState("openrouter"));
  const use = group(b, null, "Modelos grátis (:free): " + L.por_minuto + " pedidos por minuto e " + L.dia_sem_credito + " por dia; com 10 créditos comprados, " + L.dia_com_credito + " por dia. Um turno de código faz dezenas de pedidos: sem créditos ele serve de reserva, não de motor principal.");
  use.appendChild(swrow("Usar o OpenRouter", "Liga sozinho ao colar a primeira chave.", o.enabled, v => gact("/api/openrouter/options", {enabled: v})));
  use.appendChild(swrow("Na frente de todos", "Desligado: só reserva e degrau diferente na escada do código.", o.use === "primary", v => gact("/api/openrouter/options", {use: v ? "primary" : "fallback"})));
  const m = group(b, "Modelos", "O primeiro é o usado. Termine com :free para não gastar crédito; só modelos que aceitam ferramentas servem.");
  modelsRow(m, "orm", "Modelos do OpenRouter, o primeiro é o usado", o.models || [o.model], "/api/openrouter/options");
  keyList(b, "openrouter", o.keys, "Testar não gasta nada: lê o limite do dia e o crédito da conta.");
  addKeys(b, "Cole a chave do OpenRouter (sk-or-v1-…)");
}
function paneGroq(b){
  const g = G;
  hero(b, PANES[5], "Groq", "Trabalho pequeno e reserva.", engineState("groq"));
  if (g.enabled && g.use === "primary" && g.na_frente === false) { const e = el("div", "perr warn"); e.append(ic("warn"), el("span", "", "Seus limites medidos (" + g.tpm_max.toLocaleString("pt-BR") + " tokens/min) não comportam um turno de código (mínimo " + g.tpm_minimo_na_frente.toLocaleString("pt-BR") + "): o Groq fica de reserva.")); b.appendChild(e); }
  const use = group(b, null);
  use.appendChild(swrow("Usar o Groq", "As chaves se revezam.", g.enabled, v => gact("/api/groq/options", {enabled: v})));
  use.appendChild(swrow("Na frente nas primeiras tentativas", "Teste, código, conserto e pesquisa. Nunca planeja nem avalia na frente.", g.use === "primary", v => gact("/api/groq/options", {use: v ? "primary" : "fallback"})));
  const m = group(b, "Modelos", "Do mais forte ao mais fraco. Cada um tem limite próprio.");
  modelsRow(m, "gqm", "Modelos do Groq, do mais forte ao mais fraco", g.models || [g.model], "/api/groq/options");
  keyList(b, "groq", g.keys, "O limite é por organização (conta), não por chave: só chaves de contas diferentes somam.");
  if (g.enabled) learning(b, "Aproveitamento", g.aprendizado, "groq", "Groq", x => x.tentativas_groq ? "pega " + x.tentativas_groq + " tentativa(s)" : "fora da frente");
  addKeys(b, "Cole a chave do Groq (gsk_…)");
}
function paneExec(b){
  const g = G, ex = group(b, null);
  ex.appendChild(swrow("Piloto automático", "Retoma e reinicia sozinho; só chama você quando reiniciar não adianta. O botão Parar o pausa.", g.autopilot !== false, v => gact("/api/runopts", {autopilot: v})));
  ex.appendChild(swrow("Continuar sem parar até a cota acabar", "Sem teto de 6 h nem de 250 turnos. Vale a partir do próximo início.", g.unlimited, v => gact("/api/runopts", {unlimited: v})));
  const mm = g.memoria;
  if (mm && mm.linhas && mm.linhas.length) {
    const m = group(b, "Memória de acertos", "Lembra quem passou cada tarefa (" + mm.tarefas + " na memória) e começa pelo menor custo esperado até acertar."); m.classList.add("brain");
    mm.linhas.forEach(x => m.appendChild(row((PHASES[x.fase] || x.fase) + " · " + engName(x.modelo), x.acertos + "/" + x.n + " (" + Math.round(100 * x.taxa) + "%)",
      [x.usd_tentativa != null ? fmtUsd(x.usd_tentativa) + " por tentativa" : "", x.tokens_tentativa ? fmtTok(x.tokens_tentativa) + " tokens" : ""].filter(Boolean).join(" · "))));
    (mm.decisoes || []).slice(0, 4).forEach(d => m.appendChild(el("div", "pempty", d.texto)));
  }
  const f = group(b, "Onde ficam as chaves");
  [(g.claude.conexao || {}).arquivo, g.deepseek.arquivo, g.sense.arquivo, (g.openrouter || {}).arquivo, g.arquivo].filter(Boolean).forEach(a => f.appendChild(el("div", "pempty mono", pretty(a))));
}
const RENDER = {geral: paneGeral, claude: paneClaude, deepseek: paneDeepseek, sense: paneSense, openrouter: paneOpenrouter, groq: paneGroq, exec: paneExec};

function renderEngines(){
  if (!G || !$("prefs").open) return;
  const nav = $("pnavs"); nav.textContent = "";
  PANES.forEach(p => {
    const b = el("button", "pnav" + (p.id === pane ? " on" : "")); b.dataset.p = p.id; b.setAttribute("aria-current", p.id === pane ? "page" : "false");
    b.append(etile(p), el("span", "lb", p.nome));
    if (ENGS.includes(p.id)) { const st = engineState(p.id), d = el("i", "pdot " + st.cls); d.title = st.txt; b.appendChild(d); }
    b.onclick = () => showPane(p.id); nav.appendChild(b);
  });
  $("ptitle").textContent = PANES.find(p => p.id === pane).nome;
  const body = $("pbody"), y = body.scrollTop, f = document.activeElement, fk = f && body.contains(f) ? f.dataset.k : null;
  body.textContent = ""; RENDER[pane](body); body.scrollTop = y;
  if (fk) { const i = body.querySelector('[data-k="' + fk + '"]'); if (i) i.focus(); }
}
function showPane(id){ pane = id; Object.keys(DR).forEach(k => delete DR[k]); CT = null; wantApi = false; $("pbody").scrollTop = 0; renderEngines(); }
async function openPrefs(){
  const r = await api("/api/groq"); if (!r.keys) return toast(r.erro || "não consegui ler as chaves");
  G = r; PG = await api("/api/pings"); pane = "geral"; CT = null; wantApi = false;
  if (!$("prefs").open) $("prefs").showModal();
  renderEngines(); $("pbody").scrollTop = 0; if (PG && PG.rodando) pollPings();
}
$("beng").onclick = openPrefs;
$("pclose").onclick = () => $("prefs").close();
$("prefs").addEventListener("close", () => { document.body.appendChild($("toast")); Object.keys(DR).forEach(k => delete DR[k]); });
