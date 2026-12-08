# Viés de vocabulário dentro do decodificador

Força: exploratório no Senado e no experimento 0, que têm arquivo; sem arquivo no experimento 0b, em Goiânia e em Itaperuna.

Reúne as medidas sobre passar a lista de nomes da casa ao faster-whisper (`hotwords`) contra não passar nada (`semprompt`), em três casas. Os experimentos 0 e 0b do protocolo têm critério de morte próprio; a comparação de Goiânia foi definida antes como o teste que decide se o custo de CPU da lista se paga.

## Goiânia: recall de nome de vereador na leitura da ata

Toda sessão começa com a leitura em voz alta da ata anterior, publicada em PDF. `legis/gabarito.py` colhe dali um gabarito de nome sem ninguém ouvir o áudio, e `legis/suite.py` compara as configurações nas mesmas ocorrências com McNemar exato.

| | acertos | recall | IC95 (Wilson) |
|---|---|---|---|
| sem viés | 58/76 | 76,3% | 65,6 a 84,5 |
| `hotwords` | 70/76 | 92,1% | 83,8 a 96,3 |

Discordâncias: 20; `hotwords` ganha 16, sem viés ganha 4; p = 0,01182 (2 sessões, a partir de 30/08/2026; texto do registro, sem arquivo: as contagens são as do relatório da suíte daquela data, e `reproduzir.py` refaz só o p a partir delas). Com 1 sessão (17/08/2026) eram 14 discordâncias, 10 a 4, p = 0,180, e a conclusão não se sustentava.

Este resultado é exploratório. A segunda sessão entrou depois de se ver o p = 0,18 de uma sessão, sem um tamanho de amostra escrito antes, o que é parada opcional. O intervalo de Wilson trata as 76 ocorrências como independentes, e elas vêm de 2 sessões. As contagens são as do relatório da suíte; o arquivo da colheita não está neste repositório.

Duas afirmações que não se somam. A ordenação está medida: no recall de nome de vereador, a lista ganha. A magnitude não está: os 92,1% e 76,3% vêm da colheita automática, cuja heurística de "não lido" (o leitor pulou o trecho, então a ocorrência sai do denominador) não foi calibrada contra conferência humana e tem viés otimista. `suite rodar` emite `provisorio: true` por isso.

## Itaperuna: a lista é troca, não melhora

Fala espontânea, contra transcrição humana (medição de 02/09/2026; texto do registro, sem arquivo; exploratório, sem teste pareado):

| | sem viés | `hotwords` |
|---|---|---|
| sigla crítica | 0,167 | 0,667 |
| nome de vereador (grafia bruta) | 0,571 | 0,857 |
| WER global | 0,1335 | 0,1532 |
| nome próprio livre (rua, escola, autoridade) | 0,471 | 0,412 |

A lista compra o vocabulário que está nela e paga com o texto que não está. Para nome de vereador há um segundo estágio (o casamento aproximado contra o cadastro recuperou tudo o que o Whisper errou); para nome de rua não há lista nem segundo estágio, e o recall bruto é o final.

## Senado: benchmark contra a taquigrafia

`legis/benchmark_senado.py` mede contra as notas taquigráficas, por quarto (trecho de cerca de 4 minutos). A referência de cada quarto é recortada no trecho ancorado pela transcrição, e esse trecho muda com a configuração: em 30 dos 79 quartos medidos, as duas configurações são medidas sobre números diferentes de palavras da referência (até 295 palavras de diferença num quarto). A comparação pareada usa só os 49 quartos em que a referência tem o mesmo tamanho nas duas.

Medição de 22/11/2026, Whisper large-v3, 49 quartos, 22.585 palavras de referência nas duas configurações:

| | WER | substituição | remoção | inserção | nomes |
|---|---|---|---|---|---|
| sem viés | 8,09% | 4,02% | 1,98% | 2,09% | 49/73 |
| `hotwords` (81 senadores) | 11,17% | 4,12% | 4,74% | 2,31% | 66/73 |

Nos nomes, também por sessão, `hotwords` acerta mais em 10 das 19 sessões, menos em nenhuma e empata em 9 (teste do sinal sobre as 10 que diferem, p = 0,0020); quarto a quarto, acerta mais em 12 e menos em 1. Por sessão, que é a unidade da regra 5 do protocolo, `hotwords` tem WER maior em 16 das 19 sessões e menor em 3 (teste do sinal, p = 0,0044; `pesquisa/resultados/senado/benchmark-pareado.json`). Quarto a quarto, como teste secundário, é maior em 32 e menor em 12 (p = 0,0037). Os 49 quartos foram escolhidos em 23/11/2026, depois de ver os números, por terem o mesmo número de palavras de referência nas duas configurações; nos 30 excluídos `hotwords` também é pior na maioria (23 contra 7), então a exclusão não favorece a conclusão. A lista acerta mais nomes e apaga mais texto: as remoções passam de 1,98% para 4,74%.

O agregado gravado no arquivo, cada configuração na própria referência (79 quartos), dava 9,59% sem viés (36.866 palavras, 83 de 132 nomes) e 11,31% com `hotwords` (36.503 palavras, 109 de 129 nomes). Esses números misturam réguas e não devem ser comparados entre si. A interseção palavra a palavra das duas referências exige as transcrições (nível B).

Experimento 0 (06/11/2026, 24 quartos, 229 regiões de 6 sessões; `resultados/senado/alocacao.json`). Hipótese: mandar só algumas regiões para uma segunda passada com a lista dá o recall de nome da lista sem pagar o WER dela. Mata se o teto do oráculo não melhorar WER e nomes ao mesmo tempo. Não morreu, mas o teto é pequeno: WER de 9,12% para 8,45% e 3 nomes a mais em 40, re-decodificando 16% do áudio, e parte disso é o oráculo escolhendo a favor do ruído. As políticas simples empatam com o Whisper puro. O que limita o teto é o cardápio da segunda passada, não a política. Achado lateral: as 10 piores regiões concentram 30% dos erros em 3% do tempo, e lidas uma a uma quase nenhuma é erro de escuta (vídeo institucional que a taquigrafia não transcreve, cabeçalho de aparte, edição do registro).

Experimento 0b (08/11/2026, 22 quartos, 6 sessões). Hipótese: trocar os 81 nomes pelo que o Senado publicou antes da sessão (inscritos e siglas da pauta) dá nome e sigla sem pagar WER. Mata se a diferença pareada de WER contra o Whisper puro for positiva com intervalo acima de zero. Morreu: +0,65 a +3,9 pontos (intervalo de bootstrap sobre 6 sessões; texto do registro, sem arquivo). A sigla que motivou a hipótese passou de 3 acertos para 33 ocorrências: deixou de errar e passou a inventar. Num quarto, o modelo escreveu a lista de inscritos, na ordem da lista, como se fosse fala; `legis/eco_vies.py` detecta esse eco e confirma pela passada sem viés.

No benchmark anterior, de 23 quartos e 6 sessões (08/11/2026), o teste do sinal por sessão já dava o resultado negativo como o mais firme: vocabulário dentro do decodificador piora as 6 sessões medidas (p = 0,031, que é 2/64 para 6 de 6), com ou sem recuperação de lacunas. Esse benchmark é texto do registro, sem arquivo.

## Estado

Medido, com a magnitude de Goiânia provisória. A consequência para o sistema: onde há vocabulário, ele entra depois da decodificação, como candidato com procedência, ou serve para conferir e ancorar a escuta contra o registro, não para empurrá-la.

## O arquivo publicado

`resultados/senado/benchmark.json` não é o arquivo da medição byte a byte. O campo `oradores` de cada quarto trazia o nome de seis convidados de audiências e sessões especiais, que são pessoas privadas; `pesquisa/scripts/derivar_oradores.py` troca quem não é parlamentar por "CONVIDADO n" e não mexe em mais nada. O sha256 do arquivo da medição era `0cfa4aa0059b728fc66d33de0f255704e82e77381fa0ea16d75d53de192dba27`; o da cópia publicada está em `resultados/SHA256SUMS`.

## Reprodução

| nível | comando | entradas | saída esperada |
|---|---|---|---|
| A | `python pesquisa/reproduzir.py` | `resultados/senado/benchmark.json`, `alocacao.json` | a tabela do Senado na mesma referência, o agregado gravado, o experimento 0 e o p de Goiânia a partir das discordâncias |
| B | `python pesquisa/scripts/benchmark_senado.py medir` | quartos, áudio e transcrições do depósito | `benchmark.json` |
| B | `python pesquisa/scripts/alocacao.py --transcricoes <dir> --saida alocacao.json` | idem | `alocacao.json` |
| B | `python -m legis.suite rodar goiania --vieses semprompt hotwords` | colheita de Goiânia | o McNemar acima |

Controles: `tests/test_alocacao.py` e `tests/test_estatistica.py`; os do eco do viés e do benchmark do Senado estão no repositório de trabalho.
