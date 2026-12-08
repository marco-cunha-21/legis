# Recuperação de nomes depois da decodificação

Pesquisa de nomes, com protocolo próprio ([../../protocolos/nomes.md](../../protocolos/nomes.md)). É a sucessora do experimento 2b ([correcao-pelo-som](../correcao-pelo-som/README.md)), que morreu com 6 de 21 trocas erradas. O método foi desenvolvido em 27/11/2026, congelado em 28/11/2026 com os limiares X e Y, e o teste foi aberto uma vez, em 30/11/2026, 19:02:40 UTC. Passou na regra de decisão da análise principal.

Força: pré-registrado com desvio. O marcador da abertura foi commitado depois de o resultado existir; X e Y foram fixados em 28/11, antes da abertura (30/11 19:02 UTC), mas essa ordem não é conferível pelo histórico público. O histórico de trabalho que mostra a ordem não é publicado (os commits dele levam um e-mail privado); a data, a hora e o sha256 do conteúdo de cada evento estão em [../../PROVENANCE.md](../../PROVENANCE.md) e na tabela "Ordem entre critério e número", abaixo. Daqui se confere a coerência entre o marcador, o resultado e o protocolo, não a hora em que cada um foi escrito.

## O que mudou desde o 2b

O 2b trocava, na transcrição feita sem viés, um trecho por uma entrada da lista fechada (cadastro do Senado e siglas da pauta) quando os dois soavam igual, palavra a palavra. Morreu porque o prenome de uma convidada virou o nome de um senador com as mesmas consoantes: 6 de 21 trocas erradas, contra o limite de 5%. A ficha dele dizia que uma regra nova seria hipótese nova, desenhada vendo aquele teste, e só valeria se passasse numa amostra às cegas.

O método de nomes muda quatro coisas:

- **a base:** corrige a transcrição da configuração atual (lista de senadores no decodificador e recuperação de lacunas), não a transcrição sem viés;
- **a lista:** só os 81 nomes parlamentares do cadastro, sem siglas;
- **o casamento:** trecho de 1 a 4 palavras contra o nome inteiro, pela chave sonora com vogais e similaridade de Levenshtein de pelo menos 0,85; só troca se um único senador passar do limiar; alguma palavra trocada tem de ser incomum no português (frequência zipf abaixo de 3); o trecho não atravessa pontuação nem engole palavra comum;
- **nome de uma palavra só troca depois de tratamento** ("senador", "presidente" e afins). É a regra que o erro do 2b pedia: numa variante do desenvolvimento sem ela, 19 nomes inventados.

O critério também é novo, e foi fixado antes da abertura. O 2b morria só por troca errada acima de 5%. A pesquisa de nomes tem seis condições, todas exigidas: permutação de sinais por sessão com p < 0,05; ganho agregado de nomes certos de pelo menos X; limite superior do IC 95% do ΔWER agregado de no máximo Y; em toda sessão, nomes inventados do método no máximo iguais aos do controle; trocas erradas no máximo 5% das verificáveis (o limite do 2b); e substituições e remoções que não pioram, cada uma separada. X = 3 pontos percentuais e Y = 0,10 ponto percentual.

A herança do 2b no material: o desenvolvimento do método usou 9 sessões, 4 delas do teste do 2b, então o erro do 2b era conhecido no desenho. Na análise principal, 3 das 15 sessões (574592, 574665 e 583371) também foram teste do 2b: os resultados daqueles métodos nelas já tinham sido vistos, mas nenhum método foi ajustado nelas. As outras 12 não serviram para desenvolver método nenhum: 2 não aparecem em nenhum experimento registrado e 10 são as sessões novas. As 3 não mudaram: nenhum nome a mais e nenhum a menos em cada uma.

## Pergunta e hipótese

Trocar, depois da decodificação, um trecho da transcrição pelo nome de um senador do cadastro quando os dois soam igual acerta mais nomes sem inventar senador e sem piorar o erro geral?

Hipótese direcional: o método acerta mais nomes. Ele não mexe, por construção, em nome já certo; o lado ruim é vigiado pelos vetos.

## Desenho

- **Unidade:** a sessão. Os quartos (trechos de cerca de 4 minutos) de uma sessão não são independentes.
- **Comparação pareada** na mesma transcrição de cada quarto: controle é a transcrição da configuração atual; método é o mesmo texto depois da recuperação. O trecho da referência é fixo por quarto, decidido pela transcrição sem viés, e o corte da transcrição corrigida vem da transcrição de base: a régua não depende do método medido.
- **Nome certo:** ocorrência de um nome parlamentar na referência cujas palavras caem todas em trecho igual do alinhamento. **Nome inventado:** nome parlamentar na transcrição fora de trecho igual.
- **Análise principal (decide):** 15 sessões do teste nunca usadas para desenvolver este método: 5 do sorteio e 10 sessões novas, escolhidas em 26/11/2026 pela continuação pré-registrada do sorteio de 11/11/2026 do Senado. O protocolo proibia consultar qualquer medida delas antes de X e Y estarem fixados.
- **Conferência (não decide):** as 10 sessões do teste do sorteio. Ela foi escrita no protocolo em 26/11/2026 e repete 5 das 15 sessões da principal (448189, 564647, 574592, 574665 e 583371).
- **Teste:** permutação exata de sinais, unilateral, sobre a diferença de nomes certos por sessão. IC 95% percentil por bootstrap de sessões, 10.000 réplicas, semente 20261127.

## Resultado

### Análise principal: passou

| medida | controle | método |
|---|---|---|
| nomes certos | 151 de 181 (83,4%) | 166 de 181 (91,7%) |
| nomes inventados | 2, em 2 sessões | 2, nas mesmas 2 sessões |
| substituições | 1.105 | 1.090 |
| remoções | 890 | 890 |
| inserções | 688 | 688 |

Palavras de referência: 28.130. Nenhum quarto ficou sem âncora e nenhuma sessão ficou fora por prazo.

- **Nomes:** de 151 para 166 de 181 (83,4% para 91,7%; +8,29 pontos, IC 95% de 4,26 a 10,61, contra o mínimo X = 3). 7 sessões ganham e nenhuma perde; as outras 8 empatam (permutação de sinais unilateral, p = 0,0078, o menor p possível com 7 sessões que diferem: 1/128).
- **Erro geral:** ΔWER de -0,053 ponto (IC 95% de -0,101 a -0,018, contra o máximo Y = 0,10). Por tipo: substituições de 1.105 para 1.090, remoções iguais (890), inserções iguais (688). As 15 substituições a menos são o número de trocas certas.
- **Trocas:** 15 trocas, todas verificáveis pela posição no alinhamento: 15 certas e 0 trocas erradas em 15 (limite superior de 95% de 21,8%; ver abaixo). Nenhuma substituição dentro dos trechos trocados.
- **Inventados:** o método tem os mesmos 2 nomes inventados que o controle, nas mesmas 2 sessões; como todas as trocas dele são certas, nenhum vem dele.

As seis condições foram atendidas.

### O que o número não diz

- **0 trocas erradas em 15 não demonstra o limite de 5%.** O limite superior exato de 95% (Clopper-Pearson, bilateral) para 0 em 15 é de 21,8%; unilateral, 18,1%. Uma taxa real de 5% daria 0 erros em 15 trocas com probabilidade de 46%. O critério passou porque é escrito sobre a proporção observada, não sobre o limite do intervalo; para o limite superior ficar abaixo de 5% seriam precisas 59 trocas sem erro pelo limite unilateral, 72 pelo bilateral.
- **O ganho está concentrado.** 6 dos 15 nomes vêm de uma sessão, e sem ela o ganho é de +6,82 pontos (9 de 132), p = 0,0156, com 6 sessões que ganham e nenhuma que perde. A sessão é a 430896, que tem 49 dos 181 nomes da referência. Essa conta não é do protocolo; foi feita depois, para ver se uma sessão sozinha carregava a conclusão. Não carrega, mas o tamanho do efeito depende dela.
- **O denominador é pequeno.** 181 ocorrências de nome em 15 sessões, de 0 a 49 por sessão; o poder simulado no protocolo, com o efeito do desenvolvimento e 15 sessões, era de 87%, e com o efeito à metade, de 32%.
- **É uma casa só.** As 15 sessões são do Senado, com o microfone e a fala do plenário do Senado, contra a taquigrafia, que é texto editado. Para câmara municipal o número não vale sem nova medida.
- **É recall de nome de senador**, não de nome próprio em geral (rua, escola, autoridade), que não tem lista fechada.

### Conferência: não informativa

| medida | valor |
|---|---|
| sessões | 10, das quais 5 também estão na principal |
| nomes certos | de 51 para 55 de 60 (+6,67 pontos, IC 95% de 0,00 a 15,22) |
| sessões que diferem | 3, todas a favor |
| p unilateral | 0,125 |
| ΔWER | -0,023 ponto |
| trocas | 4 verificáveis, 0 erradas |

A conferência repete 5 das 15 sessões da principal, então não é uma segunda amostra. E com 3 sessões que diferem o menor p possível na permutação é 1/8 = 0,125: mesmo com as 3 a favor, ela não poderia passar de 0,05. Nas 5 sessões que só estão nela, 2 diferem, e o menor p possível é 0,25. O protocolo a chama de "não passa: sem evidência a favor"; a leitura certa é que ela não informa nem a favor nem contra.

## Ordem entre critério e número

| evento | quando | sha256 do conteúdo |
|---|---|---|
| partição sorteada (sessões de desenvolvimento e de teste) | 26/11/2026, 11:35 (-03) | `50b64bb65ed635d9dc4a839f4c3aa58412fd50e1220009da8cc701a6a0698fd0` (partição) |
| protocolo: que sessões entram em cada análise | 26/11/2026, 12:24 (-03) | `350d21f1d1d90184a8f3abfb9218364e201caec34f0177b49c5310491332a4fe` (protocolo) |
| desenvolvimento, só nas 9 sessões de desenvolvimento | 27/11/2026, 14:23 a 15:03 (-03) | |
| método congelado no protocolo | 28/11/2026, 12:05 (-03) | `97762593b7788d5a3e15963a5cd9c9f93fb928967e13cc4f42c9f7f5644076cd` (protocolo) |
| regra de decisão com os vetos no protocolo; módulo com a guarda da abertura e as funções da regra (a troca e a medida não mudaram) | 28/11/2026, 12:13 (-03) | `b5d6d2c61c95e0c5966ed20f9dbb52b0b38449f65ab99ea291d60185af841dcb` (protocolo), `13f1e647d56c7073101c8b442b6cb37bb335bd327c053de7ea584909eed2304e` (módulo) |
| script do teste na versão que rodou | 28/11/2026, 12:16 (-03) | `44b8ff829d4d51d84fddc921e4b2dbd4753a35b4e0254f45f8009867441a40fd` (script) |
| X e Y fixados pelo pesquisador | 28/11/2026, 12:22 (-03) | `e497d5155f1b54dec876c5da901bb23b31269a90a622b5fddfbf3da6fe20c075` (protocolo) |
| partição re-rodada com as 10 sessões novas | 29/11/2026, 08:47 (-03) | `706a2c181cde3b25bbfabe22e444d7f9f8eef94dd323e47b178e022715cbddaa` (partição) |
| abertura única (`aberto_em` do marcador) | 30/11/2026, 19:02:40 UTC | `5fd47356167da18d7162069a88b1cfc92eae3caa5fa834372c47b9dcec793f66` (marcador) |
| marcador e resultado commitados | 03/12/2026, 13:05 (-03) | `9b80168c7b10892a6bf06efe3766ccba36accb4670245086ec664c9647cd7dc2` (resultado) |
| segunda tentativa de abertura, recusada pela criação exclusiva do marcador | 03/12/2026 | |

Datas e horas da tabela são as dos commits do histórico de trabalho, menos a abertura, que está no próprio marcador. O sha256 é o do arquivo naquele commit. O protocolo de hoje é o da linha "X e Y fixados": não mudou depois.

**O desvio.** O protocolo mandava commitar o marcador logo depois da abertura, antes de ler o resultado. A abertura foi feita fora da sessão de trabalho e o marcador só foi commitado em 03/12/2026, junto com o resultado, que já existia no disco. O conteúdo do marcador (hora, X, Y e o sha256 do script e do módulo) é o que a abertura gravou: o script o cria com criação exclusiva antes de ler qualquer coisa do teste, e a segunda tentativa, em 03/12, foi recusada por isso. Nada foi rodado de novo. A data de modificação dos dois arquivos no disco é 30/11/2026, 19:02:40 UTC (marcador) e 19:03:58 UTC (resultado), mas data de arquivo no disco não é prova.

O que o desvio custa: entre 30/11 e 03/12 não há registro externo de que o resultado não foi visto e o marcador refeito. O que limita o dano: o marcador tem o sha256 do script, e o script só abre se X e Y estiverem escritos no protocolo; refazer a abertura exigiria apagar o marcador, que é o que o protocolo proíbe fazer em silêncio.

## Os arquivos

| arquivo | o que é |
|---|---|
| `resultados/senado/nomes-teste-aberto.json` | o marcador da abertura: `aberto_em`, X, Y, sha256 do script e do módulo |
| `resultados/senado/nomes-teste-resultado.json` | o resultado: por sessão, controle e método (S, D, I, N, nomes certos e inventados), trocas e conferência delas; a decisão de cada análise |

Os dois são cópias byte a byte dos arquivos gravados pela abertura; o sha256 está em `resultados/SHA256SUMS`. Eles não têm texto da taquigrafia nem nome de pessoa, só números de sessão e contagens.

O código do teste não está neste repositório, como o do experimento 1: ele lê as transcrições e as referências por caminhos da máquina de trabalho e depende de um módulo com o nome do histórico de trabalho. O sha256 do script é `44b8ff829d4d51d84fddc921e4b2dbd4753a35b4e0254f45f8009867441a40fd` e o do módulo, `13f1e647d56c7073101c8b442b6cb37bb335bd327c053de7ea584909eed2304e`, os mesmos gravados no marcador e escritos no protocolo antes da abertura.

## Reprodução

| nível | comando | entradas | saída esperada |
|---|---|---|---|
| A | `python pesquisa/reproduzir.py` | `resultados/senado/nomes-teste-resultado.json` e `nomes-teste-aberto.json` | cada linha por sessão coerente; o p, os ganhos, os IC 95%, o ΔWER, as somas de S e D, os vetos e a decisão de cada análise refeitos das linhas por sessão; a sobreposição entre principal e conferência e o menor p possível; os números deste texto e da tabela do README |
| B | não disponível neste repositório | transcrições e referências do depósito | |

No nível A, a permutação é refeita enumerando os sinais, e o bootstrap com a mesma semente e o mesmo número de réplicas da medição, e bate até a quarta casa gravada. `tests/test_pesquisa_nivel_a.py` muda um número do resultado e confere que a linha correspondente falha.
