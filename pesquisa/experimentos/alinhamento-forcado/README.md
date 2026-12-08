# Alinhamento forçado como sinal de roteamento

Experimento 1 do protocolo. A hipótese e o critério de morte foram escritos em 07/11/2026; os parâmetros que o critério deixava em aberto foram fixados em 26/11/2026, antes do primeiro número com o modelo. O teste rodou uma vez, em 26 e 27/11/2026, e o experimento morreu.

Força: exploratório. O critério foi escrito antes do teste, mas isso não se confere pelo que é publicado: o texto de 07/11/2026 tem sha256 no bundle do histórico anterior, que não é publicado, e o critério numérico e o teste estão no histórico posterior, também não publicado (ver "Ordem entre critério e número", abaixo, e [../../PROVENANCE.md](../../PROVENANCE.md)). Pela regra do README, na dúvida vale o rótulo mais fraco. A conclusão não muda: morreu.

## Pergunta e hipótese

Uma pontuação por janela de 30 s, tirada do alinhamento forçado do texto taquigráfico ao áudio, separa janelas em que o registro corresponde à fala de janelas em que não corresponde. Se separa, a decodificação completa só precisa rodar nas janelas que a pontuação marca.

Mata se a área sob a curva na separação das edições sintéticas ficar abaixo de 0,90, ou se o custo medido do alinhamento passar de metade do custo da decodificação completa (aí não há economia que justifique).

## Critério fixado antes do teste (26/11/2026)

- AUC mínima 0,90, valendo para cada tipo de edição, comparada pela estimativa pontual; o IC 95% por sessão vai no relatório, mas não decide.
- Razão de custo máxima 0,5 (alinhamento sobre decodificação, em segundos de CPU por hora de áudio).
- Teste nos 31 quartos de setembro de 2026 propostos pelo código, os mesmos do teste do experimento 3. Desenvolvimento nos 23 quartos do benchmark.
- Edições sintéticas, regra do limiar de roteamento e regra de janela editada (basta a edição tocar a janela): confirmadas como estavam.

Os valores estão no campo `parametros` dos dois arquivos de resultado, e o critério aplicado está no campo `aplicado`.

## Método

Para cada quarto (trecho de cerca de 4 minutos), o registro dos taquígrafos, normalizado, é alinhado ao áudio janela a janela com o Whisper large-v3 (faster-whisper 1.2.1, CPU, int8, 8 threads): cada janela pede ao alinhador as próximas palavras do registro e recebe o log da probabilidade de cada uma. A pontuação da janela é a média desses logs. A primeira e a última janela de cada quarto ficam fora da curva e contam como mandadas ao reconhecimento.

Controle positivo: edições sintéticas aplicadas uma de cada vez ao registro, com semente 20261110 e no máximo 3 por quarto e tipo: uma frase do próprio quarto, de 15 a 40 palavras, apagada (fala que o registro não tem); uma frase de 15 a 40 palavras de outra sessão inserida (texto que ninguém disse); e o nome de um senador do cadastro trocado pelo de outro. A AUC compara as janelas editadas com as intactas (Mann-Whitney, empate conta meio). O IC 95% reamostra sessões, com 2.000 réplicas.

Custo: tempo de CPU do processo para a andança do registro intacto (encoder e alinhamento) e para a transcrição completa com os parâmetros do benchmark.

## Resultado

Morreu. As três áreas sob a curva ficam abaixo de 0,90.

| tipo de edição | desenvolvimento (23 quartos) | teste (31 quartos) | IC 95% no teste |
|---|---|---|---|
| frase apagada | 0,69 | 0,66 | 0,55 a 0,75 |
| frase inserida | 0,81 | 0,81 | 0,71 a 0,92 |
| nome trocado | 0,71 | 0,63 | 0,47 a 0,82 |
| todas juntas | 0,76 | 0,75 | 0,66 a 0,85 |

No teste, 207 janelas intactas e 161 editadas (50, 100 e 11 por tipo), de 7 sessões e 2,1 h de áudio. O nome trocado tem só 11 janelas editadas, e o intervalo dele é largo. 7 janelas editadas de frase apagada ficaram sem pontuação, e o bootstrap do nome trocado descartou 6 de 2.000 réplicas, por sortear um conjunto sem janela editada.

A razão de custo alinhamento/decodificação foi 0,17 no teste (0,25 no desenvolvimento), abaixo do limite de 0,5: o custo não mata, a separação mata. O limiar de roteamento (-0,778, fixado no desenvolvimento) mandaria 52% do áudio do teste ao reconhecimento.

O que o número diz: a pontuação do alinhamento forçado, do jeito que foi construída, não separa o registro editado do intacto com a confiança pedida. A frase inserida é a que mais se separa: 0,81 pela estimativa pontual, que é o que o critério compara; o IC 95% dela chega a 0,92. Em 7 dos 31 quartos do teste o alinhamento esgota o registro antes do fim do áudio, o que sugere que ele espalha o texto pela janela quando não acha o áudio correspondente. É um candidato a explicação, sem teste.

Limites que o resultado carrega:

- Os 31 quartos do teste já tinham sido usados nos experimentos 2b e 3. São novos para esta pontuação, não para o projeto. Como o experimento morreu, a reutilização não pode ter favorecido o resultado.
- O desenvolvimento rodou duas vezes, porque a primeira, sem número de threads explícito, não permitia abrir o teste. As duas deram AUC, intervalos, limiar e fração roteada idênticos; o custo de CPU mudou (razão 0,31 na primeira, 0,25 na segunda), sem chegar perto do limite. O arquivo publicado é o da segunda.
- O teste rodou uma vez, do começo ao fim, sem interrupção.

## Ordem entre critério e número

| evento | quando |
|---|---|
| hipótese e "mata se" escritos | 07/11/2026 |
| código reconstruído; só o backend simulado rodou, sem número válido | 24/11/2026 |
| critério fixado: AUC mínima, razão de custo, escopo, lista de quartos | 26/11/2026, 11:27 (-03) |
| desenvolvimento com o modelo, segunda vez, com 8 threads | terminado em 26/11/2026, 19:37 (-03) |
| teste aberto: lista de quartos, limiar e sha256 de cada entrada gravados | 26/11/2026, 19:37 (-03); `aberto_em` 22:37 UTC |
| teste rodado, depois da abertura | primeiro quarto pronto em 26/11/2026, 19:55, último em 27/11/2026, 00:40 (-03); `gerado_em` 03:40 UTC |

As horas de abertura e de geração estão nos próprios arquivos (`aberto_em`, `gerado_em`). O arquivo do teste aberto guarda o sha256 do arquivo de parâmetros, e o do teste guarda o mesmo sha256 e os valores aplicados. A ordem dos commits que mostra o critério antes do número está no histórico de trabalho posterior ao bundle descrito em [../../PROVENANCE.md](../../PROVENANCE.md), e esse histórico não é publicado. Sem ele, o que se confere daqui é a coerência entre os arquivos, não a hora em que o critério foi escrito.

## Os arquivos

| arquivo | o que é | sha256 do arquivo gravado pela medição |
|---|---|---|
| `resultados/senado/experimento1-dev.json` | desenvolvimento, 23 quartos | `a519abdcf970140abad80b263c57647e910ed0eda4fa8cd92df488a0bc32762e` |
| `resultados/senado/experimento1-teste-aberto.json` | abertura do teste | `24b7f0c9cccbf0cb360e355f5f861661cc8c1964612a14c9a6dabe5970707008` |
| `resultados/senado/experimento1-teste.json` | teste, 31 quartos | `504361c5eb945d4192d45a60afdf673a69b357ab28869b795bc88e9a8b7b2173` |

Os arquivos publicados não são os gravados pela medição byte a byte. `pesquisa/scripts/derivar_experimento1.py` tira deles o texto do registro taquigráfico em cada edição sintética (o texto dos taquígrafos cita particulares e só entra pelo depósito de dados, depois da revisão de dado pessoal), tira a saída do `pmset` que a medição guardava como informação, e troca os caminhos absolutos da máquina por caminhos relativos. Nenhum número, chave ou ordem muda. O sha256 de cada arquivo publicado está em `resultados/SHA256SUMS`; o da coluna acima é o do original, que fica no repositório de desenvolvimento.

O código da medição (`experimento1.py`, com o modo teste que só roda uma vez) não está neste repositório, porque depende de módulos com os nomes do histórico de trabalho. O sha256 de cada arquivo de código usado está em `procedencia.entradas` dos arquivos de resultado.

## Reprodução

| nível | comando | entradas | saída esperada |
|---|---|---|---|
| A | `python pesquisa/reproduzir.py` | `resultados/senado/experimento1-dev.json`, `experimento1-teste.json` | as AUC, os IC 95%, a razão de custo, a fração roteada, o limiar e o veredito acima, refeitos das pontuações por janela gravadas |
| B | não disponível neste repositório | áudio, referências e transcrições do depósito, pesos do large-v3 | |

No nível A, a AUC e o bootstrap são refeitos com a mesma semente e o mesmo número de réplicas da medição, e batem até a última casa. `tests/test_pesquisa_nivel_a.py` muda uma pontuação, uma AUC gravada, o veredito e o limiar, e confere que a linha correspondente falha.
