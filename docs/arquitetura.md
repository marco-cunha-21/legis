# Arquitetura

O Legis tem duas linhas que compartilham o cadastro e os coletores. A linha de registro lê o que as casas publicam por escrito (votações, votos, tramitação, discursos, atas) e publica fatos conferidos. A linha de fala transcreve e atribui o áudio das sessões; hoje ela é medida e não publica transcrição municipal.

```
                     dados/cidades/<casa>.yaml   (cadastro, cargos datados, rito, fonte de ingestão)
                               │
       ┌───────────────────────┴──────────────────────────┐
       │ registro escrito                                 │ fala
       ▼                                                  ▼
coleta/ + legis/sapl*.py, congresso.py, senado.py    legis/ingestao*.py   original + sha256
       │  resposta bruta, URL oficial, sha256              │
       ▼                                                  legis/asr.py         faster-whisper
legis/conferencia_sapl.py, coleta/*/conferir.py            │
       │  placar, recoleta por outra URL,                 legis/procedencia.py, diarizacao*.py
       │  controles positivos                             │  falante = id do cadastro ou desconhecido
       ▼                                                  ▼
portal/gerador/  ──>  limpar_pessoais.py  ──>  dados do portal, pacote de dados     pesquisa/ (medição)
```

## Pacote `legis`

| área | módulos |
|---|---|
| cadastro e nomes | `cadastro.py` (lista fechada, dois escopos, veto de ambiguidade), `novo_cadastro.py` (gera o YAML de uma casa a partir do TSE, do SAPL e do IBGE), `censo.py` (o que cada município publica) |
| registro escrito | `sapl.py`, `sapl_ingestao.py`, `sapl_indices.py`, `conferencia_sapl.py`, `assembleias.py`, `congresso.py`, `congresso_historico.py`, `senado.py`, `ordem_do_dia.py` (o que a casa decidiu, lido da ata) |
| áudio | `armazenamento.py` (o que é fonte e o que é derivado), `ingestao.py`, `ingestao_casa.py`, `clipes.py` |
| fala | `asr.py`, `vocabulario_sessao.py`, `correcao_lexica.py`, `eco_vies.py`, `diarizacao.py`, `diarizacao_aberta.py`, `procedencia.py`, `rotulagem.py`, `cobertura.py` |
| medição | `avaliacao.py` (WER com remoção, substituição e inserção separadas), `avaliacao_atribuicao.py`, `suite.py` (regressão pareada, McNemar exato), `gabarito.py`, `lote.py`, `benchmark_senado.py`, `benchmark_camara.py`, `atribuicao_senado.py`, `amostra_senado.py`, `alocacao.py`, `registro_alinhado.py` |
| publicação | `portal/` (modelo, páginas, construção do site), `sitio.py`, `sitio_nacional.py`, `pagina_*.py`, `estatistica.py`, `lei_viral.py` |

Cada módulo de medição tem o seu teste em `tests/`, e as regras que um detector aplica têm controle positivo.

## Fora do pacote

`coleta/` tem os coletores que rodam como script, um por fonte, cada um retomável e com orçamento de tempo. Os de votos têm `conferir.py`, que gera o relatório de verificação a partir do que foi baixado.

`portal/gerador/` transforma as coletas nos arquivos que o portal lê, aplica a limpeza de dado pessoal. A página do site não está neste repositório; `portal/api/` é o serviço de correções (Cloudflare Worker) com testes em Node.

`pesquisa/` tem os scripts de medição que leem as transcrições e as referências e gravam os resultados em `pesquisa/resultados/`.

## Decisões de desenho

O áudio original é o que a fonte serviu, sem reencode, com sha256. O motivo não é espaço: vídeo de câmara municipal some (canal reorganizado, vídeo tornado privado), e uma cópia reencodada não serve de arquivo.

O reconhecimento de fala é tratado como ponteiro: o texto publicado aponta para o segundo do vídeo, e onde a casa publica registro oficial (Senado, Câmara), o texto que vai ao leitor é o do registro, com o tempo vindo do alinhamento.

Quando a casa publica o registro, o problema muda de reconhecer para alinhar o registro ao áudio e achar onde ele diverge. É a linha principal da pesquisa ([../pesquisa/README.md](../pesquisa/README.md)).
