# GitHub Actions

## Criar sua execução privada

O repositório público distribui o código. Use **Use this template → Create a new repository**
e escolha **Private** para manter notas, logs e Secrets privados. Uma cópia pública
executa o CI, mas o job do monitor fica desativado.

Em **Settings → Secrets and variables → Actions**, cadastre:

| Secret | Conteúdo |
| --- | --- |
| `SIGAA_USERNAME` | Login do SIGAA |
| `SIGAA_PASSWORD` | Senha do SIGAA |
| `TELEGRAM_BOT_TOKEN` | Token do bot |
| `TELEGRAM_CHAT_ID` | Chat que receberá as mudanças |
| `SIGAA_REGISTRATION` | Opcional: matrícula para selecionar um vínculo |

Em **Variables**, são opcionais `SIGAA_BASE_URL`, `SIGAA_SEMESTER`, `SIGAA_TRANSPORT`,
`SIGAA_GRADE_SOURCE` e `SIGAA_DETAIL_INTERVAL_SECONDS`. Os padrões são UFBA, período mais
recente encontrado, HTTP, modo automático e 6 horas entre verificações detalhadas.

Execute **Actions → Monitorar notas → Run workflow** na branch padrão. Com `grade_source=auto`,
o programa respeita o intervalo salvo. Sem os quatro Secrets obrigatórios, informa
o que falta no log e não tenta autenticar. Configuração e primeiro uso são silenciosos no Telegram.

## Agendamento e verificações manuais

O cron `17,47 * * * *` roda a cada 30 minutos, em UTC. O GitHub pode atrasar ou descartar
agendamentos durante períodos de carga; não há garantia de entrega no minuto exato.
[Documentação dos agendamentos](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

Opções manuais:

- `grade_source`: `auto`, `consolidated` ou `classrooms`.
- `check_general_access`: verifica o relatório geral e registra o resultado no log.
- `debug_layout`: permite diagnóstico privado temporário; pode conter dados acadêmicos visíveis.
- `reset_state`: ignora o histórico e cria outra referência silenciosa. Use apenas em recuperação consciente.

Nenhuma opção envia resumo, teste ou força o reenvio de notas existentes. Na execução manual,
a escolha de `grade_source` prevalece sobre a Variable; no agendamento, vale a Variable configurada.

## Persistência e recuperação

Cada runner restaura o artefato `sigaansioso-state` mais recente deste workflow na branch
padrão. A busca pagina os resultados e compara a **data de criação**, incluindo estados de
execuções que falharam após persistir uma fila. Ordem e IDs da API não indicam necessariamente
qual arquivo é o mais novo. O log identifica a execução restaurada.
No runner, a origem é conferida pelo ID imutável do repositório, preservando a restauração
quando o repositório é renomeado, sem aceitar artefatos de outro repositório.

O estado é salvo como artefato por até 90 dias, sujeito à política do repositório. A fila
também é preservada em falhas de entrega. Diagnósticos solicitados ficam por um dia.
Não há commit de notas nem branch de estado. O token do workflow tem apenas leitura.

Se a restauração falhar, a coleta não começa para evitar perder a referência. Restaure
um backup do último `state.json`. Se não for possível, `reset_state=true` inicia outra
referência, mas não recupera avisos de mudanças ocorridas durante a perda do histórico.

Para mover a execução para sua máquina, baixe o artefato e mantenha o mesmo SIGAA, login e
matrícula. Desative um dos agendamentos antes de ativar o outro. Ao renomear um repositório,
preserve Secrets e artefatos e confira a restauração antes de retomar o agendamento.

## Atualizar uma cópia privada

Guarde um backup do estado. Em um clone da cópia privada, adicione o código público como
remoto adicional e revise as alterações antes de aplicar uma atualização:

```bash
git remote add upstream https://github.com/andrewalkermo/SIGAAnsioso.git
git fetch upstream main
```

Uma cópia criada por template começa com histórico próprio. Aplique os arquivos/commits
revisados no seu histórico sem sobrescrever Secrets, estado ou alterações locais.
Não publique sua cópia privada nem envie artefatos para o repositório público.
