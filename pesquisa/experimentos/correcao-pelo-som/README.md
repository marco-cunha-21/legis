# Correção pelo som, depois da decodificação

Experimentos 2 e 2b do protocolo. O protocolo do 2b tem data de 08/11/2026; que ele veio antes da transcrição da amostra não se confere pelo que é publicado, então não é pré-registro no sentido da coluna força.

Força: o 2 é exploratório (a regra de sigla foi escrita vendo o conjunto de teste); o 2b é sem arquivo: o protocolo tem data anterior ao resultado, mas o número só existe no relatório escrito na época, sem os dados que o produziram.

## Pergunta e hipótese

O Whisper transcreve sem viés; depois, um trecho da transcrição é trocado por uma entrada da lista fechada (cadastro do Senado e siglas da pauta publicada antes da sessão) quando os dois soam igual. Isso acerta nome e sigla sem tirar palavra e sem inventar.

Mata se (2b, hipótese principal): houver troca errada em mais de 5% das trocas verificáveis, conferidas pela posição no alinhamento com a referência. Medidas secundárias: nomes de senador certos sobem (contagem pareada); o WER não piora (teste do sinal por sessão).

## Método

`legis/correcao_lexica.py`: chave sonora do português do Brasil (R inicial soa como H, consoantes equivalentes), casamento palavra a palavra, palavra comum do português nunca é trocada (frequência do `wordfreq`, corte 3,0), sigla só troca o que não é palavra, entrada ambígua não troca. O original fica no segmento e cada troca registra a fonte.

## Resultado

Experimento 2 (23 quartos do benchmark, 6 sessões): WER de 8,15% para 7,94%, nomes de 31 para 35 de 38, 29 trocas. Os nomes não têm teste pareado (o arquivo não traz os nomes por sessão), e a subida é exploratória. Uma revisão feita para derrubar o resultado mudou a leitura: a regra de sigla foi escrita depois de ver estes quartos (vazamento de desenho), 17 dos 20 erros a menos vêm de uma sessão só, e o intervalo que excluía zero era artefato do bootstrap com 6 sessões (teste do sinal: 3 melhoram, 0 pioram, p = 0,25). Não é resultado em dado não visto.

Experimento 2b (31 quartos novos de 7 sessões de setembro de 2026, regra intocada desde o protocolo): morreu na hipótese principal. O protocolo previa 4 quartos de cada uma de 9 sessões (36), mas só 7 das 9 têm referência; a lista dos 31 é a do teste do experimento 1 (`resultados/senado/experimento1-teste.json`, que registra como foi deduzida); o registro do resultado diz 32 sorteados e 31 transcritos, sem explicar a diferença, e não relata quantos quartos ficaram sem troca, como o protocolo pedia. 21 palavras trocadas, 15 certas e 6 erradas (29%, contra o limite de 5%). As 6 são a mesma troca: numa audiência pública, o prenome de uma convidada foi trocado pelo nome de um senador com as mesmas consoantes, logo abaixo do corte de frequência. É o erro que o projeto considera o pior: nome de parlamentar posto onde ele não estava. Nomes subiram de 19 para 24 de 37, sem teste pareado e sem arquivo: é exploratório e não sustenta melhoria. O WER não piorou: 3 sessões melhoram e 0 pioram (teste do sinal, p = 0,25, que não distingue melhoria de acaso).

Estado: morreu. A correção como está não vai para o portal. Entrada de uma palavra só do cadastro casa com prenome de qualquer pessoa; uma regra nova (por exemplo, nome de uma palavra só exige "senador" ou "senadora" logo antes) é hipótese nova, desenhada vendo este teste, e só vale se passar numa terceira amostra às cegas.

## Reprodução

| nível | comando | entradas | saída esperada |
|---|---|---|---|
| A | `python pesquisa/reproduzir.py` | `resultados/senado/correcao-pelo-som-exp2-dev.json` e `correcao-pelo-som-exp2-teste.json` | os números do experimento 2 |
| B | `python pesquisa/scripts/correcao.py --conjunto dev` e `--conjunto teste` | referências e transcrições do depósito | os mesmos JSON |

O 2b não tem arquivo de resultado neste repositório, nem no histórico anterior: os números do 2b vêm do texto do registro, e conferi-los exige rodar `correcao.py` de novo sobre a amostra de setembro (nível B). Os dois arquivos congelados são do experimento 2, não do 2b.

Controle positivo da regra: o teste está no repositório de trabalho.
