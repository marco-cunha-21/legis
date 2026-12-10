# Legis

[![testes](https://github.com/marco-cunha-21/legis/actions/workflows/testes.yml/badge.svg)](https://github.com/marco-cunha-21/legis/actions/workflows/testes.yml)
[![licença: MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue.svg)](LICENSE)

Site: [legis-mog.pages.dev](https://legis-mog.pages.dev). Dados: [legis-votacoes](https://huggingface.co/datasets/Marco12collav/legis-votacoes) e [legis-asr-senado](https://huggingface.co/datasets/Marco12collav/legis-asr-senado). Pesquisa: [pesquisa/RESULTADOS.md](pesquisa/RESULTADOS.md).

O Legis reúne as votações das casas legislativas brasileiras: Câmara dos Deputados, Senado, assembleias estaduais e câmaras municipais. Cada registro guarda o link da página oficial de onde saiu, para que qualquer pessoa possa conferir.

A ideia é atender quem quer saber como votou a câmara de uma cidade que nenhum jornal acompanha. Pode ser um jornalista local, alguém que pesquisa o legislativo ou um morador.

Este repositório tem o código de coleta, conferência e limpeza, os testes, uma amostra agregada dos dados e a pesquisa sobre transcrição de sessões.

## In English

Legis is a public record of how Brazilian legislators voted, built from each chamber's open data. The [site](https://legis-mog.pages.dev) covers roll-call votes from 2023 to 2026: over a thousand in the Chamber of Deputies, 438 in the Senate, and those of the six state assemblies that publish each member's vote in a readable form. Every vote page links to the official record, and every figure on the site is recomputed from the data by a second, independent program before publication.

This repository holds the collectors, the checks, the personal-data cleaning, the tests, and a study on transcribing legislative sessions with Whisper. The main finding of the study is a trade-off: giving the model the list of senators' names gets more names right (49 to 66 of 73) but makes it skip speech, and the words it leaves out more than double. Re-transcribing the skipped stretches without the list recovers part of that loss. A name-recovery step applied after transcription then gets more names right, 151 to 166 of 181 on 15 held-out sessions, without raising the overall error of that pipeline. The experiments that failed are documented alongside the ones that worked, in [pesquisa/RESULTADOS.md](pesquisa/RESULTADOS.md). The documentation is in Portuguese.

## No ar

O [site](https://legis-mog.pages.dev) mostra as votações nominais do Plenário de 2023 a 2026: 1.147 da Câmara dos Deputados, 438 do Senado e as de 6 das 27 assembleias. Nas votações abertas aparece o voto de cada parlamentar; nas secretas, só o placar. Cada página de votação leva ao registro oficial.

Os números que o site mostra estão no arquivo [numeros.json](https://legis-mog.pages.dev/numeros.json), cada um com a regra de contagem. Antes de publicar, um segundo programa refaz todos a partir dos dados. Na versão de 09/12/2026 foram 73.121 números, sem nenhuma diferença.

As votações municipais da seção seguinte estão na coleta e ainda não estão no site. O código que gera o site entra neste repositório na próxima versão.

## Números

Muitas câmaras municipais usam o SAPL, o sistema legislativo do Interlegis. O Legis procurou o SAPL no endereço padrão dos 5.571 municípios do IBGE e achou 1.190 câmaras. Na coleta de votos de novembro de 2026, 511 das 647 câmaras consultadas tinham votação nominal com o voto de cada vereador. Ao todo são 129.304 votações desde fevereiro de 2025. Em 135 delas, os votos individuais não somam o placar que a própria câmara publicou.

Da Câmara dos Deputados vieram 195.121 votações, desde 1935, e 1.927.219 registros de voto individual, desde 2001. A coleta do Senado ainda estava em andamento em 10/11/2026, com 3.656 votações nominais.

A definição, a data e o arquivo de origem de cada número estão em [docs/numeros.md](docs/numeros.md).

## Como funciona

Os coletores leem o `robots.txt` de cada servidor antes do primeiro pedido e esperam entre um pedido e outro (no acervo do SAPL, 60 segundos). Se o servidor responde 401, 403 ou 429, o coletor para naquele servidor. Cada casa é descrita num arquivo YAML em `dados/cidades/`, e a lista de fontes está em [docs/fontes.md](docs/fontes.md).

Depois da coleta vem a conferência, que refaz as contas: os votos de cada votação precisam somar o placar oficial. Quando não somam, a votação entra na lista de erros conhecidos e fica marcada no dado, sem correção. Cada regra tem um caso inventado em que ela precisa disparar, para provar que funciona. Os relatórios estão em [docs/verificacoes.md](docs/verificacoes.md).

Por último, a limpeza troca CPF, RG, telefone, e-mail e data de nascimento por marcas como `[CPF omitido]`. Se sobrar algum desses dados, a publicação é barrada. Detalhes em [docs/privacidade.md](docs/privacidade.md).

## Para rodar

É preciso ter Python 3.11 ou mais novo. Os testes não usam GPU nem rede.

```bash
git clone https://github.com/marco-cunha-21/legis.git && cd legis
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
python pesquisa/reproduzir.py
```

Os testes que dependem de um pacote ou de um dado ausente são pulados, e o motivo aparece na saída.

Para ver como um nome é ligado a um vereador do cadastro, com o ranking que explica a escolha:

```bash
python -m legis.cadastro dados/cidades/goiania.yaml --resolver "Nome de Um Vereador"
```

Para descobrir e baixar câmaras com SAPL (usa a rede):

```bash
python coleta/sapl_nacional.py descobrir
python coleta/sapl_nacional.py sincronizar
python coleta/sapl_nacional.py conferir
```

`make` lista os outros alvos.

## Pesquisa

As sessões legislativas têm uma vantagem sobre o áudio comum: muito do que é dito já foi publicado de alguma forma. A pauta e os inscritos saem antes, e no Senado e na Câmara as notas taquigráficas saem depois. A pesquisa testa se dá para usar esse material para transcrever melhor.

O resultado que mais mudou o projeto foi sobre a lista de nomes. Dar ao modelo os nomes dos senadores fez os nomes certos subirem de 49 para 66 em 73, mas as palavras que ele deixa de transcrever foram de 448 para 1.070 nos mesmos 49 trechos. A lista faz o modelo pular fala, e o erro total esconde isso se as palavras perdidas não forem contadas à parte.

O experimento principal usava o alinhamento forçado para decidir em que trechos vale rodar o reconhecimento de fala, e não passou no critério fixado para ele. Já a recuperação de nomes de senador depois da transcrição funcionou: em 15 sessões que não serviram para desenvolver o método, os nomes certos passaram de 151 para 166 de 181, sem aumentar o erro geral. Esse teste foi pré-registrado, com um desvio que a [ficha do experimento](pesquisa/experimentos/nomes-pos-decodificacao/README.md) explica.

Os experimentos, inclusive os que falharam, estão em [pesquisa/](pesquisa/README.md). Em [pesquisa/RESULTADOS.md](pesquisa/RESULTADOS.md) há um resumo de cada resultado, com o quanto o desenho do experimento sustenta o número. O script `pesquisa/reproduzir.py` refaz as contas a partir dos arquivos congelados.

## Limites

Só entram as câmaras que usam o SAPL com a API aberta no endereço padrão. Uma câmara com SAPL em outro endereço fica de fora, e ainda não medimos quantas são.

Votação simbólica é contada, mas não aparece votação por votação. Na Câmara dos Deputados, a orientação de bloco e de federação não é separada por partido.

A limpeza de dados pessoais funciona com regras e listas de termos, então pode deixar passar alguma forma que não conhece. Pedidos de retirada podem ser feitos pelo canal descrito em [SECURITY.md](SECURITY.md).

Nenhuma transcrição de sessão municipal é publicada, porque identificar quem fala só pelo áudio ainda erra demais.

Os leitores de documento oficial (as atas, as notas taquigráficas e as respostas das APIs) não têm teste neste repositório, porque os testes deles usam documentos reais. Eles rodam no repositório de trabalho, e a lista está em [docs/fixtures.md](docs/fixtures.md).

## Estrutura

```
legis/          pacote Python: cadastro, resolução de nomes, transcrição, alinhamento, avaliação
coleta/         coletores por fonte (SAPL, Câmara, Senado, assembleias, TSE) e seus verificadores
portal/         gerador dos dados do portal e API de correções
pesquisa/       protocolos, experimentos, resultados congelados e scripts de medição
dados/cidades/  um YAML por casa
dados/          dicionário dos campos, manifesto e amostra
docs/           arquitetura, fontes, operação, privacidade e verificações
tests/          testes (pytest)
scripts/        verificação do que vai a público e geradores dos datasets
```

O dicionário dos campos está em [dados/DICIONARIO.md](dados/DICIONARIO.md). O índice do benchmark de transcrição do Senado está no Hugging Face como [legis-asr-senado](https://huggingface.co/datasets/Marco12collav/legis-asr-senado), com os links oficiais do áudio, os sha256 e os tempos (o áudio em si não vai junto).

## Como citar

O [CITATION.cff](CITATION.cff) gera o botão "Cite this repository" no GitHub.

```bibtex
@software{legis_2026,
  author  = {Cunha, Marco},
  title   = {Legis},
  year    = {2026},
  version = {0.1.0},
  url     = {https://github.com/marco-cunha-21/legis}
}
```

## Licença

O código está sob a licença MIT ([LICENSE](LICENSE)). Os dados organizados pelo projeto (índices, cadastros, referências e resultados) estão sob CC BY 4.0 ([dados/LICENSE](dados/LICENSE)). Os documentos oficiais republicados seguem os termos de cada fonte, listados em [dados/README.md](dados/README.md).

Para corrigir uma atribuição ou pedir a retirada de um dado pessoal, veja [SECURITY.md](SECURITY.md). Para contribuir, veja [CONTRIBUTING.md](CONTRIBUTING.md).
