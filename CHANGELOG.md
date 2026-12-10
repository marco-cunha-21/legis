# Changelog

O formato segue o [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) e o projeto usa [versionamento semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

### Changed

- README: endereço do site e dos conjuntos de dados, resumo em inglês, a seção "No ar" com o que o site mostra, e o resultado da lista de nomes na seção de pesquisa. Os números do site entram em `docs/numeros.md`.

## [0.1.0] - 2026-12-07

Primeira versão pública, publicada como um commit único; a data da versão é a desse commit. O histórico de trabalho anterior (17/08 a 23/11/2026) está num bundle privado; ver `pesquisa/PROVENANCE.md`. As seções Changed e Fixed descrevem o que mudou entre o fim desse histórico, em 23/11/2026, e a publicação.

### Added

- Pacote `legis`: cadastro por casa com lista fechada de falantes e dois escopos de resolução, ingestão com arquivamento do original e sha256, transcrição, alinhamento do registro taquigráfico ao áudio, avaliação com remoções e substituições separadas, gerador do portal.
- Coletores em `coleta/` para SAPL municipal, Câmara dos Deputados, Senado, assembleias, TSE e cota parlamentar, com verificadores de placar e de cobertura.
- `portal/`: gerador dos dados do portal e API de correções.
- `pesquisa/`: protocolos com data, fichas de seis experimentos (a força de cada número está na tabela de `pesquisa/RESULTADOS.md`: a recuperação de nomes é pré-registrada com desvio, e nenhum dos outros é pré-registrado no sentido conferível), resultados congelados com sha256 e `pesquisa/reproduzir.py` (nível A).
- Resultado do experimento 1 (alinhamento forçado como sinal de roteamento), rodado em 26 e 27/11/2026 com o critério fixado antes do teste: morreu. O rótulo é exploratório, porque a ordem entre critério e teste não se confere pelo que é publicado. Os arquivos de número estão em `pesquisa/resultados/senado/experimento1-*.json`, sem o texto do registro taquigráfico, e `pesquisa/reproduzir.py` refaz as curvas a partir das pontuações por janela.
- Resultado da recuperação de nomes depois da decodificação, sucessora do experimento 2b: método congelado e limiares X e Y fixados em 28/11/2026, teste aberto uma vez em 30/11/2026, e passou na análise principal (15 sessões). O rótulo é pré-registrado com desvio: o marcador da abertura foi commitado em 03/12/2026, depois de o resultado existir, e a ordem entre X e Y e a abertura não se confere pelo histórico público. A conferência repete 5 das 15 sessões e não é informativa. Protocolo em `pesquisa/protocolos/nomes.md`, ficha em `pesquisa/experimentos/nomes-pos-decodificacao/`, marcador e resultado byte a byte em `pesquisa/resultados/senado/nomes-teste-*.json`; `pesquisa/reproduzir.py` refaz a decisão a partir das linhas por sessão.
- `dados/`: dicionário, manifesto e amostra agregada.
- `scripts/verificar_publico.py`, que varre o repositório atrás de e-mail, CPF válido, token, caminho de usuário, log e dado fora da amostra, com controle positivo para cada regra.
- CI com pytest em Python 3.11, 3.12 e 3.13, sem rede, e os testes da API de correções em Node.

### Changed

- Pastas e arquivos de `coleta/` renomeados pelo que fazem (`fontes_federais/`, `indices/assembleias/`, `senado_votos/`, `vereadores_api/`, `votos_municipais/`; `montar.py`, `conferir.py`, `coletar.py`). As pastas de dados correspondentes passam a `dados/fontes-federais` e `dados/indices/assembleias`; ver `docs/operacao.md`.
- Cliente HTTP comum em `coleta/_http.py`, com o mesmo User-Agent do projeto em todos os coletores.
- Todo script de `coleta/`, `portal/gerador/` e `pesquisa/scripts/` responde a `--help` antes de ler dado.

### Fixed

- O resumo da verificação dos votos municipais conta à parte a recoleta que não conseguiu baixar (`recoleta_erro`), em vez de contá-la como diferença.
- O clipe de áudio publicado não leva mais o metadado nem os capítulos do vídeo de origem (título, descrição), só o som.
- A CSP do `_headers` do site das sessões libera `media-src 'self'`: sem a diretiva, o `default-src 'none'` fazia o navegador recusar o `<audio>` do clipe no site hospedado.
- O caminho do Senado não publica mais, por senador, o tipo de licença ou de afastamento ligado à saúde ou à família: a causa de saída do titular, os exercícios e as licenças da carreira dizem "Licença" ou "Afastamento", e no voto de cada senador LS, LP, LG e LAP (os quatro que aparecem nos dados) saem como LIC. O verificador do público recusa os nove códigos de licença do Senado: LS, LG, LTS, LP, LAP, LAF, LSP, LPA e L2. A regra é a do municipal, num lugar só (`legis/causa_pessoal.py`, `docs/privacidade.md`). Os testes e as fixtures cujo texto vem de documento real saíram do repositório público e ficam no repositório de trabalho; a lista está em `docs/fixtures.md`.
