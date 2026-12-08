# Portal

Este repositório traz a geração dos dados do portal e o serviço de correções. A página do site não está aqui: a antiga era montada sobre uma página-base que nunca esteve no repositório, não se regerava a partir do clone e saiu, com os testes dela.

```
coleta/ ──> portal/gerador/atualizar-dados.sh ──> dados do portal (JSON) ──> limpar_pessoais.py --conferir

relato de erro ──> portal/api (Cloudflare Worker + D1)
```

## Gerar os dados

`portal/gerador/atualizar-dados.sh <coleta de votos municipais> <pasta de dados do portal> <teste de temas>` regera tudo na ordem certa: copia as votações municipais, aplica os temas depois da cópia (a cópia apaga o tema estimado), gera as pautas, complementa as proposições da Câmara pela API, reconta os temas federais, deriva os índices e normaliza as URLs do Senado para https. Cada passo é um script em `portal/gerador/` com teste em `tests/`.

Arquivos grandes são divididos em baldes (`fatiar.py`): a ficha de um deputado baixa só o balde dele, e o texto integral de discurso só vem quando o leitor abre a transcrição. `tests/test_fatiar_portal.py` confere que as fatias reconstituem o arquivo inteiro e recusa uma fatia com uma linha a menos.

## Serviço de correções

`portal/api/` é um Cloudflare Worker com banco D1 (`schema.sql`) que recebe relatos de erro. Não guarda IP nem navegador; o limite de 5 envios por minuto usa o endereço só na memória do limitador. E-mail, CPF e telefone escritos no relato são mascarados antes de gravar, pelas mesmas regras do portal (`src/pessoais.js`). Só aceita envio do domínio do portal, corpo de até 8 KB, link só `http` ou `https`. Vem desligado (`RELATOS_ATIVOS = "nao"`), respondendo 503.

```bash
cd portal/api && npm test
```

## Decisões

O que depende de quem mantém o portal, e por isso não está ligado: o domínio; abrir o portal ao público ou mantê-lo fechado; ligar o serviço de correções (criar o D1 e o Worker na conta, copiar `wrangler.toml.exemplo` para `wrangler.toml` e mudar `RELATOS_ATIVOS`); o contato público de segurança e correção.

## Pacote de dados

`coleta/dados_abertos/empacotar.py <dados do portal> <dados/cadastros> <saída> --versao 0.1.0` gera os CSV, o dicionário de campos e o manifesto com linhas, bytes e sha256 de cada arquivo. Só entra o que já está no portal, depois da limpeza. Ver [../dados/README.md](../dados/README.md).
