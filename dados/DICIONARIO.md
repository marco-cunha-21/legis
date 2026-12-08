# Dicionário de dados

Campos dos arquivos do pacote de dados abertos. A fonte deste texto é o dicionário do empacotador (`coleta/dados_abertos/empacotar.py`, `DIC`); depois de mudar o script, regere com `python scripts/gerar_dicionario.py`.

## votacoes-municipais.csv

Uma linha por votação nominal de plenário de câmara municipal, desde 01/02/2025 (até 150 por câmara).

| campo | descrição |
|---|---|
| `ibge` | código IBGE do município |
| `municipio` | nome do município |
| `uf` | estado |
| `votacao_id` | id da votação no SAPL da câmara (único só dentro da câmara) |
| `data` | data da sessão (AAAA-MM-DD) |
| `sessao_id` | id da sessão no SAPL |
| `tipo_sessao` | tipo de sessão como a câmara registra |
| `materia_sigla` | sigla do tipo de matéria |
| `materia_numero` | número |
| `materia_ano` | ano |
| `ementa` | ementa (contatos mascarados) |
| `resultado` | resultado como a câmara publica |
| `placar_sim` | total de Sim publicado |
| `placar_nao` | total de Não publicado |
| `placar_abstencoes` | total de abstenções publicado |
| `placar_bate` | 1 se os votos individuais somam o placar publicado |
| `temas_palavras` | temas do portal cujas palavras aparecem na ementa (busca por palavra, não classificação) |
| `url_sessao` | resumo da sessão no SAPL |
| `url_materia` | matéria no SAPL |

## votos-municipais.csv

Uma linha por voto de vereador em votação nominal municipal.

| campo | descrição |
|---|---|
| `ibge` | código IBGE |
| `votacao_id` | id da votação (junte com votacoes-municipais.csv por ibge+votacao_id) |
| `parlamentar_id` | id do vereador no SAPL da câmara |
| `nome` | nome parlamentar |
| `voto` | voto como a câmara publica (Sim, Não, Abstenção, Não Votou...) |

## vereadores.csv

Vereadores em exercício nas câmaras com SAPL aberto (regra: presença em ao menos uma das 5 sessões mais recentes).

| campo | descrição |
|---|---|
| `ibge` | código IBGE |
| `parlamentar_id` | id no SAPL |
| `nome` | nome parlamentar |
| `partido` | partido como a câmara publica |
| `url` | página do vereador no SAPL |
| `foto` | foto oficial publicada pela câmara (quando há) |

## cadeiras-federais.csv

Quem ocupa cada cadeira da Câmara e do Senado na data de coleta, e quem é suplente.

| campo | descrição |
|---|---|
| `casa` | camara ou senado |
| `id` | id oficial na Casa |
| `nome` | nome parlamentar |
| `partido` | sigla |
| `uf` | estado |
| `condicao` | Titular, 1º/2º Suplente, Efetivado, Suplente |
| `no_lugar_de` | titular substituído (Senado) |
| `motivo_saida_titular` | causa publicada pelo Senado (renúncia, falecimento, cargo no Executivo...); licença de saúde, de família ou particular sai só como Licença, e outro afastamento por saúde ou família como Afastamento (docs/privacidade.md) |
| `data_saida_titular` | data |
| `coletado_em` | data da coleta |

## fidelidade-camara.csv

Fidelidade à orientação do partido e do governo por deputado e ano, votações nominais de plenário 2003–2026 (regra em docs/verificacoes.md).

| campo | descrição |
|---|---|
| `deputado_id` | id na Câmara |
| `nome` | nome |
| `uf` | estado |
| `ano` | ano |
| `partido` | partido em que mais votou no ano |
| `votos` | votos válidos no ano |
| `com_orientacao_partido` | votos com orientação válida para o partido |
| `alinhados_partido` | votos iguais à orientação |
| `com_orientacao_governo` | votos com orientação do governo |
| `alinhados_governo` | votos iguais à orientação do governo |

## mudancas-federais.csv

Mudanças na lei federal registradas na tramitação da Câmara (escala de etapas em docs/portal.md).

| campo | descrição |
|---|---|
| `proposicao_id` | id na Câmara |
| `sigla` | tipo |
| `numero` | número |
| `ano` | ano |
| `data` | data do evento |
| `etapa` | etapa na escala única |
| `orgao` | órgão do evento |
| `evento_oficial` | descrição oficial do evento |
| `url_evento` | documento do evento |
| `ementa` | ementa |
| `temas` | temas oficiais da Câmara agrupados no portal |
