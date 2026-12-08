# Coletores

Um script ou uma pasta por fonte. Todos obedecem ao `robots.txt`, respeitam o intervalo entre pedidos que o servidor pede, guardam cache em disco e são retomáveis; quase todos escrevem uma linha de JSON com o resultado no fim. A lista de fontes e o que cada uma não publica estão em [../docs/fontes.md](../docs/fontes.md); a ordem em que rodam, em [../docs/operacao.md](../docs/operacao.md).

| caminho | fonte |
|---|---|
| `sapl_nacional.py`, `atas/`, `colher_atas.py` | SAPL de todas as câmaras: descoberta, sincronização, conferência, atas |
| `votos_municipais/`, `vereadores_api/`, `cadastros/` | votações nominais, vereadores em exercício, cadeiras e mandatos |
| `congresso.py`, `discursos/`, `pec/`, `tramitacao/`, `ceap/`, `fidelidade_*.py` | Câmara dos Deputados |
| `senado.py`, `senado_votos/` | Senado Federal |
| `assembleias.py`, `assembleias_api.py`, `estadual/`, `indices/` | assembleias legislativas e índices de pessoa (presença, autoria, relatoria, votos) |
| `tse/`, `parear_tse*.py`, `fontes_federais/` | TSE, emendas e serviços administrativos do Senado (fontes pesadas, que rodam de madrugada) |
| `temas/`, `pautas/` | tema estimado das votações municipais e pautas geradas dos dados |
| `dados_abertos/` | empacotador do pacote de dados abertos |
| `_http.py` | os clientes HTTP que os coletores usam: robots.txt, espera entre pedidos, cache em disco e identificação do projeto nos pedidos |

As pastas de trabalho vêm de variáveis de ambiente: `LEGIS_CACHE` (cache de download), `LEGIS_TRABALHO` (saída intermediária), `VOTOS_MUNICIPAIS_DIR`, `VEREADORES_DIR`, `MANDATOS_DIR`. `LEGIS_CONTATO` vai no User-Agent.
