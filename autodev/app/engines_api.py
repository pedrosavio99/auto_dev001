"""A API da tela de MOTORES (chaves, Groq, DeepSeek, SenseNova, Claude, opções, pings) e o consumo de tokens."""
from __future__ import annotations

from typing import Any, Dict

from autodev.core.project import Project, ProjectError
from autodev.engines import agent, credits, modelmem, pings, runopts, usage
from autodev.engines.claude import claude_agent, claudemotor
from autodev.engines.deepseek import deepseekkeys
from autodev.engines.groq import groqbrain, groqkeys
from autodev.engines.openrouter import orkeys
from autodev.engines.sense import sensekeys


class EnginesApi:
    def groq_api(self, method: str, path: str, b: Dict[str, Any]) -> Dict[str, Any]:
        """Chaves Groq (rodízio) e opção 'sem parar até a cota acabar'. Nunca devolve a chave inteira."""
        try:
            if path == "/api/runopts":
                if method == "POST":
                    if "unlimited" in b:
                        runopts.set_unlimited(bool(b.get("unlimited")))
                    if "autopilot" in b:
                        runopts.set_autopilot(bool(b.get("autopilot")))
                    if "gemini" in b:
                        runopts.set_gemini(bool(b.get("gemini")))
                        usage._cache["v"] = None
                return {"ok": True, "unlimited": runopts.unlimited(), "autopilot": runopts.autopilot(), "gemini": runopts.gemini_on()}
            if method == "POST" and path in ("/api/keys/add", "/api/groq/add", "/api/sense/add"):
                text = str(b.get("text", ""))                                   # uma caixa só: o prefixo diz o provedor (sk-ant- = Claude, gsk_ = Groq, sk- = DeepSeek/SenseNova)
                anth, text = claude_agent.take_keys(text)                       # as da Anthropic saem primeiro (também começam com sk-)
                if anth:
                    claude_agent.set_auth(key=anth[-1])
                orr = orkeys.add_keys(text)                                     # sk-or-v1- antes: as outras regras de sk- não as pegam
                g, n, ds = groqkeys.add_keys(text), sensekeys.add_keys(text), deepseekkeys.add_keys(text)
                if not anth and not g["encontradas"] and not n["encontradas"] and not ds["encontradas"] and not orr["encontradas"]:
                    return {"ok": False, "erro": "não achei nenhuma chave. Anthropic começa com sk-ant-, OpenRouter com sk-or-v1-, Groq com gsk_, DeepSeek e SenseNova com sk-. Cole o texto com as chaves.", **groqbrain.view(), "sense": sensekeys.view(), "deepseek": deepseekkeys.view(), "openrouter": orkeys.view()}
                if anth and not (g["encontradas"] or n["encontradas"] or ds["encontradas"] or orr["encontradas"]):
                    return {"ok": True, "added": 1, "duplicadas": 0, "claude_novas": 1, "groq_novas": 0, "sense_novas": 0, "deepseek_novas": 0, "openrouter_novas": 0,
                            "claude": claudemotor.summary(), **groqbrain.view(), "sense": sensekeys.view(), "deepseek": deepseekkeys.view(), "openrouter": orkeys.view()}
                return {"ok": True, "added": g["added"] + n["added"] + ds["added"] + orr["added"], "duplicadas": g["duplicadas"] + n["duplicadas"] + ds["duplicadas"] + orr["duplicadas"],
                        "groq_novas": g["added"], "sense_novas": n["added"], "deepseek_novas": ds["added"], "openrouter_novas": orr["added"],
                        **groqbrain.view(), "sense": sensekeys.view(), "deepseek": deepseekkeys.view(), "openrouter": orkeys.view()}
            if method == "POST" and path == "/api/deepseek/remove":
                return {"ok": deepseekkeys.remove_key(str(b.get("id", ""))), "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/deepseek/options":
                deepseekkeys.set_options(b.get("enabled"), b.get("use"), b.get("models") if isinstance(b.get("models"), dict) else None)
                return {"ok": True, "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/deepseek/test":
                ids = [str(b["id"])] if b.get("id") else [k["id"] for k in deepseekkeys.load()["keys"]]
                return {"ok": True, "testes": {i: deepseekkeys.test_key(i) for i in ids}, "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/deepseek/balance":                    # saldo real, de graça
                return {"ok": True, "saldos": deepseekkeys.refresh_balances(force=True), "deepseek": deepseekkeys.view()}
            if method == "POST" and path == "/api/openrouter/remove":
                return {"ok": orkeys.remove_key(str(b.get("id", ""))), "openrouter": orkeys.view()}
            if method == "POST" and path == "/api/openrouter/options":
                orkeys.set_options(b.get("enabled"), b.get("use"), b.get("models"))
                return {"ok": True, "openrouter": orkeys.view()}
            if method == "POST" and path == "/api/openrouter/test":                  # GET /key: de graça
                ids = [str(b["id"])] if b.get("id") else [k["id"] for k in orkeys.load()["keys"]]
                return {"ok": True, "testes": {i: orkeys.test_key(i) for i in ids}, "openrouter": orkeys.view()}
            if method == "POST" and path == "/api/sense/remove":
                return {"ok": sensekeys.remove_key(str(b.get("id", ""))), "sense": sensekeys.view()}
            if method == "POST" and path == "/api/sense/options":
                sensekeys.set_options(b.get("enabled"), b.get("use"), b.get("models"))
                return {"ok": True, "sense": sensekeys.view()}
            if method == "POST" and path == "/api/sense/test":
                ids = [str(b["id"])] if b.get("id") else [k["id"] for k in sensekeys.load()["keys"]]
                return {"ok": True, "testes": {i: sensekeys.test_key(i) for i in ids}, "sense": sensekeys.view()}
            if method == "POST" and path == "/api/groq/remove":
                return {"ok": groqkeys.remove_key(str(b.get("id", ""))), **groqbrain.view()}
            if method == "POST" and path == "/api/groq/options":
                groqkeys.set_options(b.get("enabled"), b.get("use"), b.get("model"), b.get("models"))
                return {"ok": True, **groqbrain.view()}
            if method == "POST" and path == "/api/groq/test":
                ids = [str(b["id"])] if b.get("id") else [k["id"] for k in groqkeys.load()["keys"]]
                return {"ok": True, "testes": {i: groqkeys.test_key(i) for i in ids}, **groqbrain.view()}
            if method == "GET" and path == "/api/groq":
                return {"ok": True, "unlimited": runopts.unlimited(), "autopilot": runopts.autopilot(), "gemini": runopts.gemini_on(), "claude": claudemotor.summary(),
                        "sense": sensekeys.view(), "deepseek": deepseekkeys.view(), "openrouter": orkeys.view(), "memoria": modelmem.summary(), **groqbrain.view()}
            if method == "GET" and path == "/api/credits":
                return {"ok": True, **credits.summary()}
            if path == "/api/pings":
                if method == "POST":
                    if not self.pinger.run_now(b.get("models") if isinstance(b.get("models"), list) else None):
                        return {"ok": False, "erro": "já estou verificando; aguarde o fim", **self.pinger.view()}
                return {"ok": True, **self.pinger.view()}
            if path == "/api/claude":
                if method == "POST":
                    claudemotor.set_options(b.get("enabled"), b.get("mode"), b.get("daily_cap"))
                return {"ok": True, "claude": claudemotor.summary()}
            if method == "POST" and path == "/api/claude/auth":                      # conta: assinatura logada ou chave de API (key="" remove)
                claude_agent.set_auth(b.get("auth"), b.get("key") if isinstance(b.get("key"), str) else None)
                agent.clear_cooling("claude")
                claudemotor.clear_cool()
                return {"ok": True, "claude": claudemotor.summary()}
            if method == "POST" and path == "/api/claude/test":                      # chamada real e pequena; devolve o erro verdadeiro
                claude_agent._ACCOUNT["v"] = None
                res = claudemotor.test_connection()
                if res["ok"]:
                    agent.clear_cooling("claude")
                    claudemotor.clear_cool()
                elif res["quota"]:
                    claudemotor.mark_cool(max(60, res["retry_after"]))
                return {"ok": True, "teste": res, "claude": claudemotor.summary()}
        except (ValueError, KeyError, TypeError) as e:
            return {"ok": False, "erro": str(e)}
        return {"ok": False, "erro": "rota desconhecida"}

    def usage(self) -> Dict[str, Any]:
        dirs = []
        for d in self.projects().values():
            try:
                dirs.append(Project(d).state_dir)
            except ProjectError:
                pass
        return usage.cached(dirs)
