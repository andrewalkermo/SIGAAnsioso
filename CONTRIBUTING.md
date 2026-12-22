# Como contribuir

Abra uma issue para descrever um erro ou uma melhoria. Informe a versão do Python, o modo
de coleta e a etapa em que ocorreu o problema. Não inclua notas, matrícula, credenciais,
cookies, HTML autenticado ou artefatos de estado. Para segurança, siga [SECURITY.md](SECURITY.md).

## Desenvolvimento

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m pip install pytest==9.2.0 ruff==0.17.8
python -m playwright install chromium
ruff check .
ruff format --check .
python -m pytest -q
```

Em Linux, dependências do navegador podem exigir `python -m playwright install --with-deps chromium`.
Use uma branch que descreva o trabalho, como `corrigir-periodo`. Não use os prefixos
`codex/`, `claude/` ou `clade/`. Envie um pull request com motivação e checks executados.
Este repositório usa Conventional Commits em português.

Mudanças de parser/navegação devem ter fixtures **sintéticas** e testes do comportamento
observado. Não copie uma página autenticada para os testes. O CI não recebe Secrets nem
acessa contas reais.

Preserve o contrato: primeiro uso silencioso, apenas notas novas/alteradas, nenhum aviso
de rotina e nenhuma alteração da referência a partir de uma coleta incompleta.
