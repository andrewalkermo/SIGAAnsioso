# GitHub Actions

## Configurar no mesmo repositório

Use **Use this template → Create a new repository** ou sua cópia existente, pública ou privada.
Não é necessário manter outro repositório para esconder as notas: o estado persistente e a
fila são criptografados, e os logs públicos não exibem notas nem disciplinas.

Em **Settings → Secrets and variables → Actions**, cadastre:

| Secret | Conteúdo |
| --- | --- |
| `SIGAA_USERNAME` | Login do SIGAA |
| `SIGAA_PASSWORD` | Senha do SIGAA |
| `TELEGRAM_BOT_TOKEN` | Token do bot |
| `TELEGRAM_CHAT_ID` | Chat que receberá somente mudanças |
| `MONITOR_STATE_KEY` | Chave Fernet gerada conforme o [guia de configuração](configuracao.md) |
| `SIGAA_REGISTRATION` | Opcional: matrícula para selecionar um vínculo |

As Variables opcionais são `SIGAA_BASE_URL`, `SIGAA_SEMESTER`, `SIGAA_TRANSPORT`,
`SIGAA_GRADE_SOURCE`, `SIGAA_DETAIL_INTERVAL_SECONDS`, `MONITOR_RUNNER` e
`MONITOR_FALLBACK_RUNNER`.
Os padrões são UFBA, período mais recente, HTTP, modo automático, 6 horas entre verificações
detalhadas, runner principal `macos-15` e alternativo `ubuntu-24.04-arm`.

Execute **Actions → Monitorar notas → Run workflow** na branch padrão, com `grade_source=auto`.
Sem os cinco Secrets obrigatórios, o workflow informa o que falta e não tenta autenticar.
O primeiro uso salva a referência silenciosamente; depois, somente notas novas/alteradas
geram mensagem. Configuração, falhas e consultas sem mudanças não enviam Telegram.

## Agendamento e conectividade

O cron `17,47 * * * *` agenda uma consulta a cada 30 minutos, em UTC. O GitHub pode atrasar
ou descartar agendamentos em períodos de carga.
[Documentação dos agendamentos](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

A conectividade com o SIGAA varia entre as máquinas fornecidas pelo GitHub: tanto Linux
x64 quanto ARM já apresentaram timeout. O monitor usa macOS como principal e Linux ARM como
alternativa. Na própria máquina que fará a coleta, duas requisições HTTPS públicas verificam
a conexão antes de restaurar o estado ou usar as credenciais. Se esse teste falhar, a coleta
é ignorada nessa máquina e o runner alternativo assume sequencialmente.

O alternativo só é acionado pela falha desse teste inicial. Erros de senha, leitura das notas
ou entrega ao Telegram interrompem a execução sem repetir essas operações em outro runner.
Se nenhuma máquina concluir a coleta e persistir o estado criptografado, o workflow falha;
o teste de conectividade sozinho nunca conta como uma consulta bem-sucedida. A concorrência
continua serializada para preservar a fila e evitar duas consultas simultâneas.

Para repetir a comparação sem credenciais, execute **Diagnosticar conexão pública**.
Esse workflow não consulta notas nem envia Telegram. `MONITOR_RUNNER` e
`MONITOR_FALLBACK_RUNNER` permitem selecionar outros runners Unix compatíveis. A alternativa
reduz falhas de conectividade, mas não garante disponibilidade do SIGAA ou dos runners.

O timeout de conexão HTTP é limitado a 8 segundos, ou ao timeout configurado se ele for menor.
O timeout de leitura continua sendo configurável. Apenas GET tem uma segunda tentativa;
um formulário com senha ou uma entrega ao Telegram não é repetido automaticamente.

Opções manuais do monitor:

- `grade_source`: `auto`, `consolidated` ou `classrooms`.
- `reset_state`: cria outra referência silenciosa; use apenas em recuperação consciente.

Nenhuma opção envia resumo ou força o reenvio de notas existentes. Na execução manual, a
escolha de `grade_source` prevalece sobre a Variable; no cron, vale a Variable configurada.
Para diagnóstico acadêmico detalhado, use `--diagnose` localmente.

## Estado e recuperação

O artefato `sigaansioso-state` contém apenas **`state.enc`**, criptografado e autenticado com
Fernet da biblioteca `cryptography`. O runner recupera `state.json` temporariamente, consulta
e protege novamente o estado antes do upload. Nenhum `state.json` é publicado.

A busca considera este workflow, o ID imutável do repositório e a branch padrão. Pagina os
artefatos e escolhe pela **data de criação**, incluindo filas preservadas em execuções com
falha. IDs e ordem da API não são tratados como indicação de qual estado é o mais novo.

Estado e fila são retidos por até 90 dias, sujeitos à política do repositório. Em falha,
`sigaansioso-diagnostics` pode conter somente `monitor.enc`, também criptografado, por um dia.
Os logs comuns informam apenas sucesso/falha, sem dados acadêmicos. O CI não recebe Secrets.

Para recuperar um backup em sua máquina, disponibilize `MONITOR_STATE_KEY` no ambiente sem
registrá-la no histórico do shell e execute:

```bash
python -m sigaansioso.protected_state decrypt --input state.enc --output data/state.json
# Para um diagnóstico de falha:
python -m sigaansioso.protected_state decrypt --input monitor.enc --output monitor.log --purpose diagnostics
```

Guarde a chave junto ao seu backup seguro. Não a troque sem antes recuperar o estado com a
chave anterior e protegê-lo novamente. Chave incorreta, arquivo adulterado, falta de estado
após execução anterior ou artefato sem criptografia interrompem a restauração; não criam
silenciosamente uma referência vazia.

`reset_state=true` descarta a referência anterior e não recupera avisos de mudanças durante
a perda do histórico. Na migração de uma instalação existente, a referência precisa ser
importada antes da primeira coleta; não redefina o estado apenas para transferir o monitor.

## Atualizar

Mantenha um backup do estado e da chave. Atualize o código, preserve os Secrets e confira
a restauração na próxima execução. Uma cópia criada por template tem histórico próprio:
revise os arquivos/commits antes de aplicá-los. Não envie `settings.toml`, `.env`, chaves,
`state.json` ou diagnósticos decriptados ao Git.
