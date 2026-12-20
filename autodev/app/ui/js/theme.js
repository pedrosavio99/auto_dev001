// TEMA claro, escuro ou automático (segue o sistema). Carrega no <head>, antes da primeira pintura, para não piscar no tema errado.
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
const themeMedia = matchMedia("(prefers-color-scheme: light)");
const themePref = () => localStorage.getItem("theme") || "auto";
function applyTheme(){
  const pref = themePref();
  document.documentElement.dataset.theme = pref === "auto" ? (themeMedia.matches ? "light" : "dark") : pref;
  document.querySelectorAll("[data-theme-set]").forEach(b => { const on = b.dataset.themeSet === pref; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
}
applyTheme();
themeMedia.addEventListener("change", applyTheme);
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-theme-set]").forEach(b => b.onclick = () => { localStorage.setItem("theme", b.dataset.themeSet); applyTheme(); });
  applyTheme();
});
