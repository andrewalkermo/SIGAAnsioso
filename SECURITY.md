# Segurança e privacidade

Para relatar uma vulnerabilidade, use o [relato privado de segurança do GitHub](https://github.com/andrewalkermo/SIGAAnsioso/security/advisories/new).
Descreva impacto e reprodução com dados fictícios. Não publique credenciais, notas,
cookies, tokens ou arquivos de estado em issues e pull requests.

Mantenha `settings.toml`, `.env`, `data/` e `diagnostics/` fora do Git. O monitor conversa
diretamente com o SIGAA e o Telegram. Não resolve CAPTCHA, autenticação em duas etapas
ou confirmações obrigatórias.

No Actions, o estado e os diagnósticos são criptografados antes do upload, inclusive em
repositórios públicos. Guarde `MONITOR_STATE_KEY` nos Secrets e em um backup seguro; nunca
publique essa chave. Arquivos `state.json` e logs acadêmicos não devem ser enviados como artefatos.
Os logs normais do runner omitem dados acadêmicos. Pull requests executam somente testes
com dados fictícios, sem acesso aos Secrets.

Se um segredo for publicado, revogue-o no serviço correspondente e substitua-o nos Secrets.
Apagar um arquivo do último commit não remove o segredo do histórico.
