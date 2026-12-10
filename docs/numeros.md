# Números do acervo

Cada número do README sai desta tabela. A coluna "data" diz quando ele foi contado e a última coluna diz de que arquivo de `dados/amostra/` ele saiu; `python pesquisa/reproduzir.py` e `tests/test_dados_publicos.py` conferem os dois.

## Contagens

| medida | valor | definição | data | arquivo |
|---|---|---|---|---|
| municípios sondados | 5.571 | todos os do IBGE, procurando o SAPL no endereço padrão | 10/11/2026 | `dados/amostra/painel.json` |
| câmaras com SAPL achado | 1.190 | responderam com a API do SAPL no endereço padrão | 10/11/2026 | idem |
| câmaras com acervo baixado | 131 | sessões, matérias e tramitação copiadas inteiras | 10/11/2026 | idem |
| câmaras com vereador na ficha | 652 | câmaras com lista de vereadores no portal: 648 publicam presença em sessão pela API, com ao menos um vereador em exercício, e 4 que não publicam presença pela API têm a lista tirada do acervo baixado (presença em sessão desde 01/02/2025); ver [docs/verificacoes.md](verificacoes.md) | 11/11/2026 | `dados/amostra/vereadores-resumo.json` |
| vereadores em exercício | 7.223 | nessas câmaras: 7.126 nas 648 pela presença em ao menos uma das 5 sessões mais recentes (API), e 97 nas outras 4 pela presença em sessão desde 01/02/2025 (acervo) | 11/11/2026 | idem |
| vereadores em exercício nas câmaras com acervo | 1.574 | vereadores com ficha nas 131 câmaras com acervo baixado, pela presença em sessão desde 01/02/2025 (não pela regra das 5 sessões mais recentes das duas linhas acima) | 10/11/2026 | `dados/amostra/painel.json` |
| câmaras consultadas para votação | 647 | as câmaras com lista na coleta de vereadores refeita antes da coleta de votos (a regra da API da linha "câmaras com vereador na ficha", seis dias depois) | 17/11/2026 | `dados/amostra/votos-municipais-indice-meta.json` |
| câmaras com votação nominal | 511 | ao menos uma votação nominal (tipo 2 no SAPL) com voto por vereador na janela; das outras, 73 só têm votação simbólica, 1 tem voto por vereador só em votação marcada com outro tipo (simbólica, leitura ou secreta), 44 não registram votação e 18 estavam inacessíveis | 17/11/2026 | idem |
| votações nominais municipais com voto individual | 129.304 | plenário, de 01/02/2025 a 17/11/2026: votações marcadas como nominais (tipo 2 no SAPL, ou sem tipo) com o voto de cada vereador; ficam fora 76 marcadas como simbólica e 42 como leitura, e 3 marcadas como secretas, publicadas só com o resultado | 17/11/2026 | `dados/amostra/votos-municipais-resumo.json`; o início do período, `desde` em `dados/amostra/votos-municipais-indice-meta.json` |
| registros de voto nessas votações | 1.433.794, dos quais 1.327.720 votos | um registro por vereador e votação; voto é Sim, Não ou Abstenção (uma câmara grafa "Abster"); os outros 106.074 registros são Não Votou ou Ausente | 17/11/2026 | idem |
| votações em que os votos não somam o placar | 135 (0,10%) | votos individuais Sim, Não e Abstenção comparados com os totais que a câmara publicou | 17/11/2026 | idem |
| Câmara dos Deputados | 195.121 votações e 1.927.219 registros de voto individual | votações de todos os órgãos, nominais e simbólicas, de 1935 a 2026; registros de voto individual de 2001 a 2026, dos quais 1.880.228 são votos válidos de plenário (Sim, Não, Obstrução, Abstenção) de 2003 a 2026; em 10/11/2026 faltava o arquivo de 2021 e o total era 1.604.982 | 15/11/2026 | `dados/amostra/painel.json` |
| Senado | 3.656 votações nominais, 98.386 discursos | sincronização em curso a partir de 1991: é o que tinha chegado até a data, não o total do período | 10/11/2026 | idem |

`dados/amostra/painel.json` traz `conferido_em` 10/11/2026, a data em que o painel foi conferido; as duas contagens da Câmara dos Deputados foram trocadas depois pelas dos arquivos anuais lidos em 15/11/2026, como dizem as unidades delas no próprio arquivo, e o campo não foi mudado porque o arquivo não diz se o resto foi conferido de novo nesse dia. A data de cada número é a da coluna "data".

## Site

Os números do site publicado saem de `numeros.json`, que o próprio site serve em https://legis-mog.pages.dev/numeros.json com a regra de contagem de cada um.

| medida | valor | definição | data |
|---|---|---|---|
| votações nominais da Câmara no site | 1.147 | Plenário, de 2023 a 03/12/2026: 1.145 com o voto de cada deputado e 2 secretas, só com o placar | 09/12/2026 |
| votações nominais do Senado no site | 438 | Plenário, de 2023 a 18/11/2026: 198 com o voto de cada senador e 240 secretas, só com o placar | 09/12/2026 |
| assembleias com o voto de cada deputado | 6 de 27 | Acre, Ceará, Paraíba, Piauí, Rio Grande do Norte e Rondônia; as 27 são as 26 assembleias e a Câmara Legislativa do Distrito Federal | 09/12/2026 |
| números conferidos pela recontagem | 73.121, com 0 diferença | cada número de `numeros.json` refeito a partir dos dados por um programa separado do gerador | 09/12/2026 |

## Recoleta dos votos municipais

A verificação dos votos municipais também recoleta 10 votações por outra URL e compara; o código de hoje conta à parte a recoleta que não conseguiu baixar. O resultado gravado (`dados/amostra/votos-municipais-resumo.json`: `recoleta_amostra` 10, `recoleta_igual` 0) foi contado em 18/11/2026 pela regra antiga, que somava a recoleta que não baixou com a diferente, e a separação não pode ser refeita: ele não diz quantas votações diferiram, e a recoleta não é uma garantia.
