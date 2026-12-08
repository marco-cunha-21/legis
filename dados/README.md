# Dados

O Legis organiza dados que as casas legislativas já publicam. Este diretório traz a documentação dos dados e uma amostra agregada; o acervo completo fica fora do git.

| arquivo | o que é |
|---|---|
| [DICIONARIO.md](DICIONARIO.md) | campos de cada arquivo do pacote de dados abertos |
| [manifesto.json](manifesto.json) | cada arquivo, com bytes e sha256, e onde baixar o que não está no repositório |
| [LICENSE](LICENSE) | CC BY 4.0 para o que o projeto organiza |
| `amostra/` | quatro arquivos agregados (`painel.json`, `vereadores-resumo.json`, `votos-municipais-resumo.json`, `votos-municipais-indice-meta.json`), sem nome de pessoa; o único texto de ementa são as ementas das votações de teste do sistema que saíram da publicação (`exclusoes_teste` em `votos-municipais-indice-meta.json`) |

## O pacote de dados abertos

`coleta/dados_abertos/empacotar.py` gera, a partir dos dados do portal (já passados pela limpeza de dado pessoal):

| arquivo | de onde vem |
|---|---|
| `votacoes-municipais.csv` | API do SAPL de cada câmara, votações nominais desde 01/02/2025 |
| `votos-municipais.csv` | idem, um voto por linha |
| `vereadores.csv` | idem, regra de "em exercício" das 5 sessões mais recentes |
| `cadeiras-federais.csv` | Câmara e Senado, com titular, suplente e causa da saída do titular |
| `fidelidade-camara.csv` | votações nominais de plenário da Câmara, 2003 a 2026 |

As contagens de linhas da versão de 11/11/2026 não estão aqui porque nenhum arquivo publicado as sustenta; o manifesto do pacote, quando ele for depositado, traz as contagens com o sha256 de cada arquivo.

A coleta municipal de 17/11/2026 tem 129.304 votações nominais com voto individual e 1.433.794 registros de voto, dos quais 1.327.720 são votos Sim, Não ou Abstenção; os outros são Não Votou ou Ausente (`amostra/votos-municipais-resumo.json`); o pacote é regerado a cada versão.

Regras do pacote. Cada linha aponta para a fonte oficial (`url_sessao`, `url_materia`, `url_evento`), para quem usa conferir sem confiar no Legis. `placar_bate` é a verificação que o próprio pacote carrega: 1 quando os votos individuais somam o placar que a casa publicou. Versão semântica: muda o número do meio quando entra arquivo ou campo, o último quando só os dados são atualizados, e um campo nunca muda de significado dentro da mesma versão maior. Quem cita o pacote cita a versão e o sha256 do zip.

O que não entra: contato pessoal (as ementas chegam mascaradas do portal), `ip` e `user` da tramitação do SAPL, voto individual de votação secreta (a votação sai só com o resultado e os totais) e transcrição de sessão municipal.

## Onde fica o acervo

O acervo completo (respostas brutas das APIs, atas em PDF, transcrições, referências humanas) passa de 60 MB e muda a cada coleta, então não vai para o controle de versão. Ele não é publicado: fica com o autor. Não houve revisão de dado pessoal dele (ver [../docs/privacidade.md](../docs/privacidade.md)), e não há a lista de arquivos fora da publicação nem o teste que varre o dado real.

Para regerar localmente, rode os coletores ([../docs/fontes.md](../docs/fontes.md)); a saída vai para `dados/`, que o `.gitignore` deixa fora do git.

## Termos das fontes

Os documentos oficiais republicados continuam sob os termos de cada fonte. A licença CC BY 4.0 cobre o trabalho de organização do projeto (índices, cadastros, verificações, referências humanas, resultados), não o documento oficial em si.

| fonte | termos |
|---|---|
| SAPL das câmaras e assembleias (Interlegis) | dado público de órgão legislativo; conferir a página de cada casa |
| Câmara dos Deputados, dados abertos | política de dados abertos da Câmara |
| Senado Federal, dados abertos | política de dados abertos do Senado |
| TSE, dados abertos | termos do Portal de Dados Abertos do TSE |
| Portal da Transparência (CGU) | termos do Portal da Transparência |
| IBGE | termos do IBGE |
