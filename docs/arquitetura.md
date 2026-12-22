# Arquitetura e limites

```mermaid
flowchart LR
    SIGAA[SIGAA UFBA] --> Coleta[Coleta completa do período]
    Estado[Estado anterior privado] --> Comparacao[Comparação de notas]
    Coleta --> Comparacao
    Comparacao -->|Nova ou alterada| Fila[Fila persistente]
    Fila --> Telegram[Telegram]
    Comparacao -->|Sem mudança| Silencio[Sem mensagem]
```

## Componentes

| Arquivo | Responsabilidade |
| --- | --- |
| `config.py` | TOML, ambiente e validação |
| `http_crawler.py` | Sessão HTTP, login, formulários JSF e navegação de leitura |
| `crawler.py` | Seleção de transporte e compatibilidade com Playwright |
| `parsing.py` | Identificação de período, disciplinas, avaliações e valores |
| `state.py` | Comparação, migração de identidades, escrita atômica e fila |
| `protected_state.py` | Criptografia autenticada de estado e diagnóstico com Fernet |
| `telegram.py` | Entrega e erros redigidos, sem expor tokens |
| `cli.py` | Consulta única, simulação, diagnóstico e repetição |
| `scripts/github_state.py` | Recuperação do estado privado no Actions |

## Fontes de notas

O login móvel publica os campos e o estado JSF necessários para autenticar. O link
`lnkMinhasNotas` do menu abre **Relatório de Notas do Aluno(a)**, com uma tabela por semestre.
O parser seleciona a tabela pela legenda e compara disciplinas por código e período.
Não mistura uma disciplina repetida em semestres diferentes.

Na coleta detalhada, **Trocar de Turma** complementa o resumo do portal clássico.
Identificadores recebidos para navegação são encaminhados sem interpretação; no estado,
usa código/período quando eles não são IDs numéricos. A sessão é navegada em sequência,
com o formulário da página atual, para preservar o estado JSF e a turma ativa.

O consolidado é a fonte do **resultado oficial**. A sala pode calcular `Resultado` e uma
situação de aprovação usando notas parciais; esses campos derivados não geram outro aviso.
A sala fornece unidades e avaliações individuais, identificadas por seus IDs quando disponíveis.
Rótulos equivalentes de unidade/recuperação são associados ao alternar as fontes, preservando
a referência e o histórico dos detalhes.

## Entrega e falhas

Só uma coleta reconhecida e completa atualiza a referência. Sessão expirada, tabela
desconhecida, relatório de outra disciplina ou lista vazia interrompem a execução.
No modo automático, a indisponibilidade de um relatório reconhecível pode levar à coleta detalhada.

A primeira referência é silenciosa. Avisos de mudanças entram na fila antes do envio;
cada confirmação é salva individualmente. A fila pode ser entregue mesmo se o SIGAA estiver
indisponível. Resumos e mensagens de rotina de versões antigas são removidos.

No Actions, apenas `state.enc` é persistido. A chave `MONITOR_STATE_KEY` fica nos Secrets;
o conteúdo é autenticado e decriptado somente no runner. A produção recusa artefatos sem
criptografia e não volta a um estado antigo se a autenticação falhar. Os logs acadêmicos
são suprimidos; em caso de erro, um diagnóstico criptografado separado pode ser preservado.
Não há criptografia própria: são usadas as operações Fernet da biblioteca `cryptography`.

O Telegram não oferece idempotência para `sendMessage`. Se aceitar um aviso e a resposta se
perder, ou o runner parar antes de persistir a confirmação, esse aviso pode ser repetido.
Não há reenvio automático de um POST com senha ou de uma entrega ambígua ao Telegram.

Notas por conceito, SSO, CAPTCHA, autenticação em duas etapas, primeiro acesso e mudanças
de layout precisam de adaptação. A integração foi validada em um vínculo da UFBA; isso não
garante compatibilidade com todos os perfis ou outras instalações do SIGAA.
