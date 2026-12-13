# Como contribuir com o AutoDev

Obrigado por querer ajudar. O AutoDev é software livre (licença MIT) e melhora com gente usando de verdade e contando o que aconteceu. **Você não precisa programar para contribuir.**

## Jeitos de ajudar

| Eu quero... | Faça isto |
|---|---|
| Relatar um problema | Abra uma issue com o modelo **Problema** (diga sistema, versão do Python e o texto exato do erro) |
| Sugerir uma ideia | Abra uma issue com o modelo **Ideia** e conte o problema que ela resolve |
| Testar em outro sistema | Windows (WSL2), macOS, outras distribuições Linux: conte a versão e o resultado numa issue |
| Melhorar textos | README, `docs/`, o manual do site (`site/`), mensagens de erro, traduções |
| Corrigir ou criar código | Veja abaixo |

Procure antes nas issues abertas para não duplicar. Para algo grande, **abra uma issue antes de escrever código** e conte a ideia.

## Onde há trabalho de verdade

- **Windows nativo** (hoje só via WSL2: o código usa `fcntl`, `killpg`, `xdg-open`).
- **macOS** (nunca foi testado).
- **Feedback automático para produtos Python e só-HTML** (hoje o widget e o servidor de feedback são Node: `autodev/templates/feedback/`).
- **Novos motores de IA** (veja `autodev/engines/groq/groq_agent.py`, `deepseek_agent.py`, `sense_agent.py`: o laço de ferramentas é `groq_agent.run_loop`).
- **Mais testes** do painel (`autodev/app/ui/`) e dos lançadores.

## Preparar o ambiente

Só precisa de Python 3.10+ e git (Node.js 18+ para os testes que sobem produtos node).

```bash
git clone <seu-fork>
cd autodev
PYTHONPATH=. python3 -m unittest discover -s autodev/tests -p "test_*.py"
```

Para ver o painel: `./bin/autodev app`. Para rodar um teste só: `PYTHONPATH=. python3 -m unittest autodev.tests.test_play`.

Alguns testes de navegador precisam de Firefox e `playwright==1.49.1`; sem eles são pulados ou avisam.

## As regras do projeto (valem para todo pull request)

1. **Teste primeiro.** O teste nasce vermelho (falha sem a sua mudança) e só então o código. Valores esperados são escritos à mão, nunca calculados com o código testado. Não edite testes só para fazê-los passar.
2. **Mudança pequena.** Em geral até 3 arquivos e ~150 linhas por pull request, um assunto por vez.
3. **Ligado ou não existe.** Código que ninguém usa no fluxo do produto não entra, mesmo com teste verde.
4. **Honestidade.** Não escreva "100% concluído". Diga o que foi testado e o que não foi.
5. **Nada de segredos.** Nunca coloque chaves de API, caminhos pessoais (`/home/seu-nome`), nem conteúdo de caixa-preta sem revisar em commits, issues ou pull requests. A montagem (`autodev release`) recusa terminar se achar chave ou caminho pessoal.
6. **Interface sem emojis** (ícones SVG): `autodev/tests/test_ui.py` guarda isso.
7. **Python só com a biblioteca padrão** no núcleo (sem `pip install` para rodar o AutoDev).
8. Textos para o usuário em **português do Brasil**, claros e sem jargão.

## Enviar o pull request

1. Faça um fork, crie uma branch (`git checkout -b minha-melhoria`).
2. Escreva o teste, depois o código; rode a suíte inteira.
3. Se mudou algo que aparece no site ou no pacote, rode `./bin/autodev release --out /tmp/autodev-repo` para conferir que a montagem continua passando.
4. Abra o pull request preenchendo o modelo: o que mudou, por quê, como você conferiu.
5. Os testes rodam sozinhos no GitHub. Alguém revisa e conversa com você; ajustes fazem parte.

## Sobre a pasta `site/` e as variáveis de ambiente

`site/` é a fonte da página de download (HTML estático). `node scripts/build-site.mjs` gera `dist/` trocando os links pelas variáveis descritas em `.env.example`. Nunca ponha chaves nessas variáveis: tudo ali é público.

## Conduta e segurança

Ao participar você concorda com o [Código de Conduta](CODE_OF_CONDUCT.md). Vulnerabilidades: veja [SECURITY.md](SECURITY.md); não abra issue pública.

Ao contribuir, você concorda que sua contribuição entra sob a licença MIT do projeto.
