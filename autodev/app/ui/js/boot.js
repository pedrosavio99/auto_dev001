// A PARTIDA: espera o servidor, abre a tela, liga as atualizações periódicas e o "um clique" (auto).
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- partida ---------- */
if (innerWidth < 1000 && !localStorage.getItem("sideSeen")) { document.body.classList.add("noside"); }
(async () => {
  for (let i = 0; i < 40; i++) { const r = await api("/api/ping"); if (r.autodev) break; await new Promise(r => setTimeout(r, 500)); }
  setView(["orch", "flow", "board"].includes(view) ? view : "proj", true);
  await loadFolders(); if (P) { resetTimeline(); await poll(); await pollTL(); }
  await pollOrch(); if (view === "flow") await pollFlow(true); if (view === "board") await pollBoard();
  $("conn").classList.add("hide");
  const every = (ms, f) => { let last = 0; setInterval(() => { if (document.hidden && Date.now() - last < 10000) return; last = Date.now(); f(); }, ms); };
  const tick = [[1500, () => { if (view === "proj") poll(); }], [1000, () => { if (view === "proj") pollTL(); }], [4000, loadFolders], [2500, pollOrch], [15000, () => { if (view === "flow") pollFlow(); }], [4000, () => { if (view === "board") pollBoard(); }]];
  tick.forEach(([ms, f]) => every(ms, f)); pollUsage(); setInterval(pollUsage, 20000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick.forEach(([, f]) => f()); });
  if (new URLSearchParams(location.search).get("auto") === "1" && P && !autoDone && S) {   // "um clique": abriu, já retoma o que estava pendente
    autoDone = true; if (!S.runner.running && ((S.counts.pending || 0) + (S.counts.running || 0)) > 0) { await api("/api/start", {p: P}); poll(); }
  }
})();
