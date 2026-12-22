# Segurança e privacidade

Para relatar uma vulnerabilidade, use o [relato privado de segurança do GitHub](https://github.com/andrewalkermo/SIGAAnsioso/security/advisories/new).
Descreva impacto e reprodução com dados fictícios. Não publique credenciais, notas,
cookies, tokens ou arquivos de estado em issues e pull requests.

Mantenha `settings.toml`, `.env`, `data/` e `diagnostics/` fora do Git. O monitor conversa
diretamente com o SIGAA e o Telegram. Não resolve CAPTCHA, autenticação em duas etapas
ou confirmações obrigatórias.

No Actions, use uma cópia privada. Estado e diagnósticos são dados acadêmicos pessoais,
mesmo sem senha. O código público não executa o coletor com credenciais. Pull requests
executam somente testes com dados fictícios.

Se um segredo for publicado, revogue-o no serviço correspondente e substitua-o nos Secrets.
Apagar um arquivo do último commit não remove o segredo do histórico.
