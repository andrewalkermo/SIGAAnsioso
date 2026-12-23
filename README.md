# SIGAAnsioso

Monitor de notas do **SIGAA da UFBA**, em Python, com notificações pelo Telegram.
Roda localmente ou no GitHub Actions. Projeto independente, sem vínculo oficial com a UFBA.

**O Telegram só recebe uma mensagem quando uma nota é publicada ou alterada.** A primeira
consulta cria uma referência silenciosa. Consultas sem mudanças, erros, diagnósticos e
configuração não enviam mensagens. Não há resumo, mensagem de teste ou reenvio de notas antigas.

```text
Nova nota no SIGAA
MAT101 — CÁLCULO A
Período: 2026.2
Unidade 1 / Primeira prova: 8.5
```

## Como funciona

- O modo `auto` consulta o relatório consolidado em **SIGAA móvel → Minhas Notas**.
  A tabela do período reúne disciplinas, unidades, recuperação e resultado final.
- A cada **6 horas**, consulta também **Alunos → Ver Notas** nas salas para acompanhar provas
  e trabalhos que podem não aparecer no consolidado. O horário fica salvo entre execuções.
- O workflow agenda verificações a cada **30 minutos**. A execução local usa `--watch 1800`.
- Usa HTTP direto e os formulários JSF do próprio sistema. Chromium é uma alternativa opcional.
- Compara notas com o estado anterior e persiste os avisos. `0,0` é nota; campos vazios e `--`
  não são. Sem novidade, fica em silêncio.

Na coleta detalhada, o seletor **Trocar de Turma** complementa o resumo do portal clássico,
que pode estar incompleto. O resultado final é lido somente no consolidado: a coluna
`Resultado` da sala pode conter uma média parcial calculada.

## Rodar localmente

Requer Python **3.11+**, Linux ou macOS e login direto no SIGAA.

```bash
git clone https://github.com/andrewalkermo/SIGAAnsioso.git
cd SIGAAnsioso
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps .
cp settings.example.toml settings.toml
chmod 600 settings.toml
```

Preencha `settings.toml` com login e senha do SIGAA, token do bot e chat ID do Telegram.
O arquivo é ignorado pelo Git. Abra uma conversa com seu bot e envie `/start` para permitir
futuros avisos. Veja a [configuração completa](docs/configuracao.md).

```bash
python -m sigaansioso --dry-run       # Consulta sem salvar nem enviar
python -m sigaansioso --diagnose      # Verifica o relatório consolidado, sem enviar
python -m sigaansioso                 # Uma verificação
python -m sigaansioso --watch 1800    # Repete a cada 30 minutos
```

As notas existentes no primeiro uso viram a referência e não geram aviso.
Diagnóstico e simulação exibem resultados somente no terminal.

## Rodar no GitHub Actions

O monitor pode executar no **mesmo repositório público**. Estado e fila são publicados somente
como um artefato criptografado com Fernet, da biblioteca `cryptography`. A chave fica em um
Secret; notas e disciplinas são omitidas dos logs. Diagnósticos de falhas também são criptografados.

1. Use **Use this template → Create a new repository**, público ou privado.
2. Cadastre `SIGAA_USERNAME`, `SIGAA_PASSWORD`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   e `MONITOR_STATE_KEY` nos **Secrets do Actions**.
3. Execute **Actions → Monitorar notas → Run workflow**, com `grade_source=auto`.
4. Mantenha o Actions habilitado. O primeiro uso é silencioso; depois chegam apenas mudanças.

O runner principal é macOS, com Linux ARM como alternativa. Cada máquina testa a conexão
pública antes do login; se a principal não alcançar o SIGAA, a alternativa assume a consulta.
Consulte o [guia de Actions](docs/github-actions.md) para gerar a chave, recuperar o estado e
verificar a conectividade. O CI usa dados fictícios e não recebe Secrets.

## Documentação

- [Configuração e Telegram](docs/configuracao.md)
- [GitHub Actions, privacidade e recuperação](docs/github-actions.md)
- [Arquitetura, fontes de notas e limites](docs/arquitetura.md)
- [Como contribuir](CONTRIBUTING.md)
- [Relatar um problema de segurança](SECURITY.md)

## Créditos e licença

Inspirado no [AnSIAC](https://github.com/andrewalkermo/AnSIAC). O mapeamento do
[sigaa-ufba-api](https://github.com/caioalcarria/sigaa-ufba-api) ajudou a compreender a navegação
JSF e o menu móvel; o [sigaa-api](https://github.com/GeovaneSchmitz/sigaa-api) também foi consultado
como referência. O monitor acessa diretamente o SIGAA; não envia credenciais a essas integrações.

Distribuído sob a [licença MIT](LICENSE).
