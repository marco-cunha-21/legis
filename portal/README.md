# Portal

`gerador/` transforma as coletas nos arquivos JSON que o portal lê e aplica a limpeza de dado pessoal (`limpar_pessoais.py`). `api/` é o serviço de correções, um Cloudflare Worker com testes em Node (`cd api && npm test`). O site publicado é [legis-mog.pages.dev](https://legis-mog.pages.dev); o código que gera as páginas dele ainda não está neste repositório.

Como gerar os dados: [../docs/portal.md](../docs/portal.md).
