# Configuração

Copie [settings.example.toml](../settings.example.toml) para `settings.toml`. Variáveis de
ambiente têm prioridade. Use `--config /caminho/settings.toml` para outro arquivo.

## SIGAA

| Campo em `[sigaa]` | Variável | Padrão / finalidade |
| --- | --- | --- |
| `base_url` | `SIGAA_BASE_URL` | `https://sigaa.ufba.br/sigaa`; HTTPS sem credenciais na URL |
| `username` | `SIGAA_USERNAME` | Seu login; e-mail, se for o login utilizado no SIGAA |
| `password` | `SIGAA_PASSWORD` | Sua senha; nunca colocar no Git |
| `registration` | `SIGAA_REGISTRATION` | Matrícula exata quando houver mais de um vínculo |
| `semester` | `SIGAA_SEMESTER` | Vazio escolhe o período mais recente encontrado |
| `transport` | `SIGAA_TRANSPORT` | `http` ou `browser`; padrão `http` |
| `grade_source` | `SIGAA_GRADE_SOURCE` | `auto`, `consolidated` ou `classrooms`; padrão `auto` |
| `detail_interval_seconds` | `SIGAA_DETAIL_INTERVAL_SECONDS` | `21600`: detalhes a cada 6 horas |
| `timeout_seconds` | `SIGAA_TIMEOUT_SECONDS` | `45`: timeout de navegação/requisição |
| `request_delay_seconds` | `SIGAA_REQUEST_DELAY_SECONDS` | `0.5`: intervalo entre requisições |
| `headless` | `SIGAA_HEADLESS` | `true`; afeta somente o navegador de compatibilidade |

Para fixar um semestre, use, por exemplo, `semester = "2026.2"`. A seleção usa o período
presente no portal/relatório, não o calendário civil. Não escolhe um vínculo por posição.

O modo `auto` usa o consolidado entre as verificações detalhadas. No primeiro uso, ou quando
o estado ainda não contém o horário da última verificação detalhada, consulta as salas.
Falhas não avançam esse horário. `consolidated` força o relatório direto; `classrooms` força
as salas e não interpreta sua média parcial de `Resultado` como resultado oficial.

Para `browser`, instale Chromium com `python -m playwright install chromium`.
Use `headless = false` para observar a navegação local. O HTTP não precisa desse download.

## Telegram

1. Crie um bot com [@BotFather](https://t.me/BotFather).
2. Abra a conversa com seu bot e envie `/start`.
3. Obtenha seu chat ID e configure os campos abaixo. Não informe a senha do SIGAA a outro bot.

| Campo em `[telegram]` | Variável |
| --- | --- |
| `bot_token` | `TELEGRAM_BOT_TOKEN` |
| `chat_id` | `TELEGRAM_CHAT_ID` |

O monitor não responde ao `/start`; esse passo permite entregar futuros avisos.
Não envia confirmação de configuração, resumo, teste ou notas antigas.
Use `--dry-run` para verificar a coleta sem enviar nada.

## Chave do estado no GitHub

Cadastre `MONITOR_STATE_KEY` nos Secrets do Actions. Gere uma chave com a biblioteca instalada:

```bash
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Copie a saída para o Secret e guarde um backup seguro. A chave é independente da senha do
SIGAA e do token do Telegram. Sem ela, não será possível recuperar os artefatos criptografados.
Na execução local comum, `state.json` continua sendo um arquivo privado com permissão `0600`.

## Estado e comportamento

`monitor.state_file` / `MONITOR_STATE_FILE` define o arquivo, por padrão `data/state.json`.
O caminho relativo parte do diretório de execução; use um caminho absoluto para serviços locais.

A primeira consulta normal cria uma referência silenciosa. Depois, cada nota nova ou alterada
gera um aviso. Os antigos controles `notify_existing`, `--notify-current`, `--summary` e
`--test-telegram` não habilitam envios extras. Mensagens antigas de resumo/teste na fila são
descartadas, preservando avisos reais de mudanças que ainda precisem ser entregues.

O estado usa escrita atômica, permissão `0600` e trava local. Use uma execução ativa por
conta/estado. Trocar conta, instância ou matrícula exige outro arquivo de estado.
