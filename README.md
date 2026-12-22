# SIGAAnsioso

Monitor das suas notas no SIGAA, inspirado no [AnSIAC](https://github.com/andrewalkermo/AnSIAC).
Feito em Python 3.11+ com Requests, Beautiful Soup e Telegram. Roda localmente
ou nos runners do GitHub Actions, sem precisar manter o computador ligado.

O monitor entra com sua conta e avisa quando uma nota numérica é publicada ou alterada.
O modo padrão `auto` combina duas consultas:

- **A cada 30 minutos:** abre **Minhas Notas** no menu móvel e lê o relatório consolidado
  nativo, com todas as disciplinas do período, unidades, recuperação e resultado final.
- **A cada 6 horas:** entra em **Alunos → Ver Notas** de cada matéria para também acompanhar
  provas e trabalhos individuais que podem não aparecer no consolidado.

O horário da última coleta detalhada fica salvo no estado entre os runners. No primeiro uso,
ou ao migrar um estado que ainda não tem esse horário, faz a coleta detalhada para criar a
referência completa. Uma falha não avança esse horário. `0,0` é uma nota; campos vazios e `--`
ainda não são. Faltas e situação não geram notificações.
Na sala virtual, **Resultado** e **Situação** podem ser calculados antes da consolidação oficial.
O resultado final é acompanhado **somente pelo relatório consolidado**; a consulta à sala
acompanha unidades e avaliações. Assim, uma média parcial repetida em Resultado não vira outra
nota, mesmo que a sala já mostre aprovação calculada.

Na consulta detalhada, o resumo do Portal Discente pode mostrar menos matérias que a lista de matrículas.
O coletor abre uma sala virtual e confere o seletor **Trocar de Turma** para consultar a lista
completa do semestre. Se um item dessa lista não puder ser identificado, interrompe a coleta
em vez de ignorar a matéria silenciosamente.

A coleta padrão usa **HTTP direto**, com uma sessão e os formulários JSF enviados pelo próprio
SIGAA. Não baixa imagens, scripts ou estilos, nem precisa iniciar ou instalar Chromium no runner.
Na consulta detalhada, as matérias são consultadas em sequência: a turma ativa pertence à sessão, portanto consultas
simultâneas com os mesmos cookies poderiam misturar disciplinas. Cada formulário usa o estado
da tela recém-carregada. Os logs indicam, por matéria, a resposta de ausência de notas ou a
quantidade de campos preenchidos, além do tempo e número de requisições da coleta completa.
Quando a resposta de uma turma já traz o seletor com estado atualizado, ele é usado diretamente
para abrir a próxima. Há uma pausa padrão de 0,5 segundo entre requisições, configurável em
`request_delay_seconds`; não são feitas consultas simultâneas na mesma sessão.

## Consulta direta na UFBA

O mapeamento específico da UFBA no projeto
[sigaa-ufba-api](https://github.com/caioalcarria/sigaa-ufba-api/blob/main/docs/mapeamento/turma_virtual.md)
documenta uma rota agregada `/v1/notas` que consulta **Ver Notas** em cada turma. Esse trabalho
serviu de referência para a navegação HTTP dos formulários JSF.
Não é preciso enviar suas credenciais a uma API de terceiros: o monitor conversa com o SIGAA.

Foi validado na UFBA um caminho nativo mais direto: o monitor segue o link `lnkMinhasNotas`
enviado pelo menu `/sigaa/mobile/touch/menu.jsf`. A consulta rápida usa o formulário de login
móvel e reaproveita o menu devolvido após autenticar, quando disponível. Se a tela móvel não
oferecer esse formulário, usa o login clássico antes de enviar credenciais. Uma recusa de
autenticação interrompe a consulta; não tenta enviar a senha novamente por outro formulário.
Ele abre **Relatório de Notas do Aluno(a)**, com uma tabela por semestre e as disciplinas em linhas.
A tabela do período validado contém as cinco matérias, inclusive as quatro sem notas lançadas.
As notas de unidade foram comparadas com a consulta detalhada e coincidiram.

O semestre é selecionado pela legenda da tabela. Notas de períodos anteriores não são misturadas
às atuais, mesmo quando uma disciplina foi cursada mais de uma vez. O monitor mantém a identidade
das unidades e da recuperação ao alternar as duas fontes, preservando também o histórico das provas.
No modo `auto`, se o consolidado não for reconhecido ou omitir uma matéria já monitorada,
recorre à consulta detalhada. Não presume que a ausência do menu geral no portal clássico
impeça o acesso pelo menu móvel.

O endereço padrão é o [SIGAA da UFBA](https://sigaa.ufba.br/sigaa/verTelaLogin.do), confirmado
pelo endereço informado. A página pública de login foi inspecionada e usa os campos
`user.login` e `user.senha`. O fluxo por turma já foi validado com cinco disciplinas de um
mesmo período na UFBA. Para investigar também o atalho **Minhas Notas** do menu móvel, execute:

```bash
python -m sigaansioso --diagnose
```

Esse comando informa se o relatório consolidado foi reconhecido, recusado ou não encontrado.
Com `SIGAA_TRANSPORT=browser`, verifica o menu geral do portal clássico usando Chromium.
Não envia Telegram nem salva notas.

## Rodar localmente

No Linux ou macOS, com Python 3.11 ou superior:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps .
cp settings.example.toml settings.toml
chmod 600 settings.toml
```

Para o modo opcional `SIGAA_TRANSPORT=browser`, instale o Chromium com
`python -m playwright install chromium`. Em Linux, se faltarem bibliotecas de sistema, execute
`python -m playwright install --with-deps chromium`. Em distribuições mínimas,
o Node usado pelo Playwright também pode precisar de `libatomic1`.

Preencha `settings.toml` com seu login e senha do SIGAA, token do bot e chat do Telegram.
O arquivo é ignorado pelo Git. Variáveis de ambiente têm prioridade sobre o TOML.

```bash
python -m sigaansioso --test-telegram  # Testa somente o Telegram
python -m sigaansioso --diagnose       # Verifica o relatório geral do seu perfil
python -m sigaansioso --dry-run        # Consulta sem enviar nem salvar notas
python -m sigaansioso --notify-current # Envia as notas atuais uma vez, preservando o histórico
python -m sigaansioso --summary        # Envia resumo de todas as matérias, inclusive sem notas
python -m sigaansioso                  # Uma verificação
python -m sigaansioso --watch 1800     # Repete a cada 30 min, após terminar a consulta anterior
SIGAA_GRADE_SOURCE=consolidated python -m sigaansioso --dry-run # Só o relatório direto
SIGAA_GRADE_SOURCE=classrooms python -m sigaansioso --dry-run   # Força os detalhes por matéria
```

Também existe o comando `sigaansioso`, equivalente a `python -m sigaansioso`.
Use `--config /caminho/settings.toml` para outro arquivo de configuração.
O caminho de `state_file` é relativo ao diretório de execução; use um caminho absoluto
se iniciar o programa de lugares diferentes.

Na primeira execução normal, cria uma referência silenciosa. Depois, manda apenas notas
novas ou alteradas. Para receber também as notas que já existem no primeiro uso, configure
`notify_existing = true` em `[monitor]`, ou `MONITOR_NOTIFY_EXISTING=true` no ambiente.
O estado de `--dry-run` é apenas simulado: ele não substitui a primeira execução normal.
Use `grade_source = "auto"` para a alternância padrão, `"consolidated"` para só o relatório
direto ou `"classrooms"` para sempre consultar cada matéria. `detail_interval_seconds = 21600`
define as seis horas no modo automático. Provas e trabalhos que apareçam apenas dentro das
matérias podem demorar até esse intervalo para gerar aviso, além de eventuais atrasos do runner.

O semestre vazio escolhe o maior período **encontrado no SIGAA**, sem adivinhar o calendário
acadêmico. Para fixá-lo, informe `semester = "2026.2"`. Isso também permite consultar turmas
anteriores que ainda estejam acessíveis. Se houver múltiplos vínculos, preencha
`registration` com a matrícula exata; o programa não escolhe um vínculo por posição.

## Telegram

1. Crie um bot no [@BotFather](https://t.me/BotFather) e copie seu token.
2. Abra uma conversa com seu novo bot e envie `/start`.
3. Obtenha seu chat ID, por exemplo com [@userinfobot](https://t.me/userinfobot).
4. Preencha `telegram.bot_token` e `telegram.chat_id`, e rode `--test-telegram`.

Exemplo de mensagem:

```text
Nota alterada no SIGAA
MAT101 — CÁLCULO A
Período: 2026.2
Unidade 1 / Primeira prova: 8 → 9.5
```

## GitHub Actions

1. Publique estes arquivos em um **repositório privado**. O workflow verifica isso porque
   os artefatos de estado contêm notas e ficam acessíveis a quem pode ler o repositório.
2. Em **Settings → Secrets and variables → Actions**, cadastre os secrets:

   | Secret | Conteúdo |
   | --- | --- |
   | `SIGAA_USERNAME` | Seu login do SIGAA |
   | `SIGAA_PASSWORD` | Sua senha do SIGAA |
   | `TELEGRAM_BOT_TOKEN` | Token do bot |
   | `TELEGRAM_CHAT_ID` | Seu chat ID |
   | `SIGAA_REGISTRATION` | Matrícula, se houver seleção de vínculo |

3. Opcionalmente, crie as **Variables** `SIGAA_BASE_URL`, `SIGAA_SEMESTER`, `SIGAA_TRANSPORT`,
   `SIGAA_GRADE_SOURCE`, `SIGAA_DETAIL_INTERVAL_SECONDS` e `MONITOR_NOTIFY_EXISTING`.
   A URL padrão é `https://sigaa.ufba.br/sigaa`.
4. Habilite o Actions e execute **Actions → Monitorar notas → Run workflow** na branch padrão.
   Deixe `reset_state` desmarcado no uso normal.

Para conferir o envio com uma nota que já foi publicada, marque **notify_current** em
**Run workflow**. Essa execução envia as notas atuais do período como "Nota consultada";
os agendamentos seguintes continuam avisando apenas as mudanças. O histórico é preservado.
Para conferir também as matérias sem notas, marque **send_summary**. O resumo vem da coleta
atual e entra na mesma fila persistente do Telegram; não repete automaticamente nos agendamentos.
Se **send_summary** e **notify_current** forem marcados juntos, prevalece o resumo.
Em **grade_source**, deixe `auto` para respeitar as seis horas, selecione `consolidated`
para testar apenas a consulta rápida ou `classrooms` para antecipar os detalhes.
O transporte padrão é `http`; a variável `SIGAA_TRANSPORT=browser` ativa a compatibilidade
anterior com Chromium. O runner só instala o navegador nesse modo.
Marque **check_general_access** para também verificar o atalho **Minhas Notas** da versão
móvel (HTTP) ou **Ensino → Consultar Minhas Notas** (browser), com o resultado no log da execução.
Para investigar mudanças de layout, **debug_layout** permite salvar, no diagnóstico móvel ou
em caso de falha no navegador, uma
cópia da tela em um artefato privado retido por um dia. Remove scripts, campos de formulário
e parâmetros de URL; o conteúdo visível da tela pode conter dados acadêmicos. Essa opção
fica desativada por padrão.

Enquanto algum dos quatro Secrets obrigatórios não estiver preenchido, o workflow informa
o que falta no resumo da execução e não tenta fazer login nem consultar notas. Depois de
preenchê-los, execute **Run workflow** ou aguarde o próximo agendamento. `SIGAA_USERNAME`
é o login que você usa no portal; use seu e-mail se esse for o seu login do SIGAA.

O arquivo [monitor.yml](.github/workflows/monitor.yml) agenda consultas a cada **30 minutos**
(minutos 17 e 47). Altere o cron se desejar outra frequência. O GitHub executa agendamentos
na branch padrão e pode atrasar ou descartar execuções em períodos de carga; não há garantia
de entrega no minuto exato. Consulte também a franquia de minutos e armazenamento do seu plano.
[Regras de agendamento do GitHub](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

O monitor não executa com secrets em pull requests. O workflow separado de CI testa o código
com dados fictícios. As permissões do token são apenas leitura de conteúdo e de Actions;
nenhum commit de notas, token pessoal ou branch de estado é necessário.

### Estado entre os runners

Cada execução restaura o artefato mais recente `sigaansioso-state`, originado deste workflow
na branch padrão, e salva `data/state.json` ao terminar. A fila pendente também é salva quando
o Telegram falha. O upload solicita retenção de 90 dias, sujeita à política do repositório.
A seleção pagina a lista e compara a **data de criação**; os IDs e a ordem devolvida pela API
não são usados como indicação de qual estado é o mais novo. O log identifica a execução restaurada.

Se a restauração falhar, a coleta não começa. Se o último estado estiver expirado ou houver
execuções anteriores bem-sucedidas sem artefato disponível, o programa pede recuperação em vez
de assumir silenciosamente um primeiro uso. Para reiniciar de propósito, execute manualmente
com **reset_state=true**: isso cria outra referência e não recupera avisos de notas publicados
durante a perda do estado. Baixe o artefato mais recente para manter um backup ou mover o
monitor para outra máquina. Use só um monitor ativo por conta/estado para evitar avisos duplicados.

## Comportamento e limites

- Compara disciplinas pelo ID da turma e período. Quando o seletor usa identificadores opacos
  do front end, usa código da disciplina e período, com migração do histórico quando a associação
  é única. Códigos repetidos nesse seletor interrompem a coleta para evitar misturar turmas.
  Avaliações usam o ID disponibilizado pelo SIGAA; médias sem ID usam o nome do cabeçalho.
- Faz uma coleta completa antes de alterar a referência. Sessão expirada, disciplina errada,
  tabela desconhecida ou coleta vazia interrompem a execução e preservam a referência.
- Persiste mensagens antes de enviar e confirma cada entrega individualmente. Após falhas,
  tenta a fila pendente novamente, inclusive se o SIGAA estiver fora do ar.
- O Telegram não oferece uma chave de idempotência para `sendMessage`: se aceitar a mensagem
  e a conexão cair antes da resposta, ou o processo parar antes de salvar a confirmação,
  a próxima execução pode repetir esse aviso. Cancelar um runner antes do upload, ou uma falha
  ao persistir o artefato, tem limite semelhante.
- O estado usa escrita atômica e permissão `0600`, com trava para execuções locais simultâneas.
  Trocar conta, instância ou matrícula exige outro arquivo de estado.
- Por padrão não salva cookies, capturas ou HTML da sessão. Logs normais mostram contagens, sem notas,
  senhas ou tokens. O estado guarda disciplinas, notas e mensagens pendentes.
- Suporte inicial ao login direto do SIGAA e tabelas numéricas. SSO, CAPTCHA, autenticação em
  duas etapas, primeiro acesso, confirmações obrigatórias, notas por conceito ou layouts
  diferentes precisam de adaptação. O programa não tenta resolver essas etapas automaticamente.

Para acompanhar a navegação localmente, defina `transport = "browser"` e `headless = false`
no TOML, ou `SIGAA_TRANSPORT=browser SIGAA_HEADLESS=false` no ambiente.

## Desenvolvimento

```bash
python -m pip install '.[dev]'
python -m playwright install chromium
ruff check .
ruff format --check .
python -m pytest -q
```

Os testes incluem navegação HTTP com formulários JSF e estado de tela renovado, cinco matérias
com e sem notas, bloqueio de formulários/redirecionamentos externos, tabelas fictícias com
cabeçalhos agrupados, navegação real no Chromium com
requisições interceptadas, login recusado, relatório geral, publicação/correção de notas,
deduplicação, falhas do Telegram e recuperação de estado no GitHub. Não acessam contas reais.

O [sigaa-api](https://github.com/GeovaneSchmitz/sigaa-api) também foi consultado para entender
as estruturas usuais de turmas e avaliações de outras instalações do SIGAA. Os fixtures são
sintéticos. Mudanças de layout da instituição podem exigir ajustes nos coletores.
