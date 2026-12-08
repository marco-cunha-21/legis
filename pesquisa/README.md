# Pesquisa: onde gastar a escuta

Uma sessão legislativa não é áudio qualquer. Antes dela, a casa publica a pauta e a lista de inscritos; durante ela, o presidente anuncia quem fala; depois dela, no Senado e na Câmara, os taquígrafos publicam o registro oficial. A maior parte do que o reconhecimento de fala teria de descobrir já está escrita em algum lugar.

Pergunta: usando o que a casa já publicou, dá para gastar a computação de reconhecimento só onde o registro não responde, e com isso acertar mais do que transcrevendo tudo do mesmo jeito?

O experimento que testa essa pergunta diretamente (alinhamento forçado como sinal de onde decodificar, experimento 1) rodou em 26 e 27/11/2026 e morreu (exploratório: a ordem entre critério e teste não se confere pelo que é publicado): a pontuação do alinhamento não separa o registro editado do intacto com a confiança pedida (área sob a curva de 0,63 a 0,81 por tipo de edição, contra o mínimo de 0,90). Os resultados que levaram a ele: pôr vocabulário dentro do decodificador piora o texto, corrigir depois pelo som inventou nome, e o registro alinhado ao áudio funciona num critério fácil.

## Modo de trabalho

Valem para todo experimento:

1. Hipótese e critério de morte escritos antes do número. Se morrer, fica registrado.
2. Desenvolvimento e teste separados. Limiar, regra e escolha de política só mudam no desenvolvimento; o teste é aberto uma vez por hipótese.
3. Política não vê referência: recebe só o que a primeira passada produziu.
4. Oráculo é teto, nunca resultado.
5. Intervalo por sessão. Trechos da mesma sessão não são independentes; o bootstrap reamostra sessões e a comparação é sempre a diferença pareada.
6. Controle positivo antes de zero. Detector de divergência se valida com edição sintética injetada no registro.
7. Revisão para derrubar o número: antes de um número sair, o código e os números (não a conclusão) passam por uma revisão que tenta derrubá-los. Nada automático escreve na referência.
8. Remoção, substituição e inserção separadas, sempre.

## Experimentos

| experimento | nº no protocolo | pergunta | critério de morte | resultado | estado | força |
|---|---|---|---|---|---|---|
| [vies-no-decodificador](experimentos/vies-no-decodificador/README.md) | 0, 0b | pôr a lista de nomes dentro do decodificador melhora o reconhecimento? | ver ficha (várias medidas) | Senado, mesma referência: WER 8,09% sem a lista e 11,17% com ela, mais nomes certos com ela (66 contra 49 de 73); Itaperuna: a lista piora o WER e o nome que não está nela (exploratório: uma sessão, sem teste pareado); Goiânia: p = 0,01182 a favor da lista no recall de nome de vereador (exploratório) | medido | exploratório (Senado e experimento 0, com arquivo); sem arquivo (0b, Goiânia e Itaperuna) |
| [correcao-pelo-som](experimentos/correcao-pelo-som/README.md) | 2, 2b | trocar depois da decodificação um trecho por um nome da lista fechada quando os dois soam igual acerta sem inventar? | troca errada em mais de 5% das verificáveis | 6 de 21 trocas erradas no teste às cegas (texto do registro, sem arquivo) | morreu (09/11/2026) | 2: exploratório (regra de sigla escrita vendo o teste); 2b: sem arquivo (regra do protocolo escrita antes do resultado, ordem não conferível) |
| [registro-alinhado](experimentos/registro-alinhado/README.md) | 3 | alinhar o registro taquigráfico às palavras ouvidas põe cada palavra no segundo certo e acha onde registro e fala divergem? | recall menor que 0,90 em qualquer tipo de edição, ou mais de 50% das palavras sem tempo | 92,4% com tempo; 31/31 inserções e 31/31 remoções | passou num critério fácil; pré-registro e teste no mesmo minuto (10/11/2026) | exploratório (critério, desenvolvimento e teste no histórico no mesmo minuto) |
| [diarizacao-aberta](experimentos/diarizacao-aberta/README.md) | protocolo próprio | diarização sem modelo de acesso restrito faz menos erro de atribuição que a atribuição só pelo rito e nomeia mais palavras? | tipo 1 maior que o da atribuição só pelo rito; cobertura não sobe | regra do protocolo: tipo 1 de 705 para 0, palavras certas de 2.116 para 1.859; emenda 1: tipo 1 para 0 com as 2.116 certas; a auditoria mostrou que o zero dependia de um anúncio não resolvido | não validado (07/10/2026) | exploratório: a ordem entre protocolo, emenda 1 e medição está só no bundle do histórico anterior, que não é publicado; a emenda 2 também, e escolhida sabendo o modo de falha |
| [alinhamento-forcado](experimentos/alinhamento-forcado/README.md) | 1 | uma pontuação por janela do alinhamento forçado separa registro intacto de registro editado, a menos de metade do custo da decodificação? | área sob a curva menor que 0,90, ou custo maior que metade da decodificação completa | teste em 31 trechos: AUC 0,66 (frase apagada), 0,81 (frase inserida) e 0,63 (nome trocado), todas abaixo de 0,90; custo 0,17 do da decodificação | morreu (27/11/2026) | exploratório: o critério de 07/11/2026 tem sha256 no bundle do histórico anterior, que não é publicado, e o critério numérico e o teste estão no histórico posterior, também não publicado; daqui não se confere a ordem entre critério e teste (ver [PROVENANCE.md](PROVENANCE.md)) |
| [nomes-pos-decodificacao](experimentos/nomes-pos-decodificacao/README.md) | protocolo próprio ([nomes](protocolos/nomes.md)), sucessor do 2b | trocar depois da decodificação um trecho da transcrição com a lista de senadores pelo nome de um senador quando os dois soam igual, com nome de uma palavra só depois de tratamento, acerta mais nomes sem inventar e sem piorar o erro geral? | seis condições, todas exigidas: p < 0,05 na permutação por sessão; ganho de nomes de pelo menos 3 pontos; IC 95% do ΔWER até 0,10 ponto; inventados por sessão não sobem; trocas erradas até 5%; substituições e remoções não pioram | análise principal, 15 sessões: nomes de 151 para 166 de 181, p = 0,0078, ΔWER negativo, 0 trocas erradas em 15 (o que não demonstra o limite de 5%); conferência repete 5 das 15 sessões e não é informativa (menor p possível de 0,125) | passou (30/11/2026) | pré-registrado com desvio: o marcador da abertura foi commitado depois de o resultado existir; X e Y foram fixados em 28/11, antes da abertura (30/11 19:02 UTC), mas essa ordem não é conferível pelo histórico público |

Força: **pré-registrado** quando hipótese, critério de morte e conjunto de teste foram escritos antes do primeiro número, o teste foi aberto uma vez e essa ordem se confere pelo que é publicado; **pré-registrado com desvio** quando o desenho é esse, mas um passo do protocolo não foi cumprido como escrito ou a ordem não se confere toda pelo que é publicado, e o desvio vai escrito junto do rótulo; **exploratório** quando há arquivo, mas a ordem entre critério e número não pode ser mostrada, ou o desenho foi feito vendo o dado de teste; **sem arquivo** quando o número só existe no relatório escrito na época, sem os dados que o produziram. Na dúvida entre dois rótulos, vale o mais fraco. A ordem entre protocolo e resultado de cada um está em [PROVENANCE.md](PROVENANCE.md).

## Reprodução em três níveis

Nível A, conferência dos resultados congelados. `reproduzir.py` confere o sha256 de cada arquivo de `resultados/` contra `resultados/SHA256SUMS` e faz três tipos de conferência, todas listadas na docstring do script, uma linha por número:

- refaz contas a partir das contagens gravadas (somas quarto a quarto, taxas, o p a partir das discordâncias, as curvas do experimento 1 a partir das pontuações por janela, e a decisão da recuperação de nomes a partir das linhas por sessão: o p da permutação, os ganhos, os IC 95%, o ΔWER, as somas de substituições e remoções e os vetos) e compara com o total gravado no mesmo arquivo, o que pega edição incoerente e não um número errado escrito de forma coerente;
- compara com outro arquivo congelado: o benchmark pareado (`senado/benchmark.json` contra `senado/benchmark-pareado.json`) e o limiar do teste do experimento 1 contra o do desenvolvimento;
- escreve os números a partir dos arquivos e os procura no texto: a tabela e a prosa de [RESULTADOS.md](RESULTADOS.md), a tabela de [docs/numeros.md](../docs/numeros.md), a tabela de experimentos deste arquivo, o "23 contra 7" da ficha do viés, a pureza P da ficha da diarização e os números da ficha de nomes (com o sha256 do script e do módulo gravados no marcador).

O `SHA256SUMS` está no mesmo repositório que os arquivos que ele lista: pega mudança acidental (um arquivo corrompido, editado por engano ou trocado na cópia), não adulteração, porque quem muda um arquivo de propósito muda a soma no mesmo commit. O mesmo vale para os sha256 escritos nas fichas e no PROVENANCE. Contra adulteração depois da publicação, o que vale é o histórico público e a tag da versão; antes dela, só o histórico de trabalho, que não é publicado.

Número que não está nessa lista não é conferido. O que é "texto do registro, sem arquivo" não tem conferência, salvo a conta do p de Goiânia a partir das discordâncias. Não retranscreve nem realinha. Roda em CPU, sem rede, em segundos, e é o que a CI roda:

```bash
python pesquisa/reproduzir.py
python -m pytest tests/test_pesquisa_nivel_a.py
```

Os arquivos congelados não mudam, e por isso alguns citam caminhos do histórico anterior: `src/benchmark_senado.py` (em `senado/benchmark.json`) é hoje `legis/benchmark_senado.py`, `scripts/avaliar-rito-senado.py` (em `senado/atribuicao-blocos.json`) é `pesquisa/scripts/avaliar_rito_senado.py`, e `docs/protocolo-diarizacao-aberta.md` (em `itaperuna/comparacao-codificadores.json`) é `protocolos/diarizacao-aberta.md`.

O teste inclui os controles do registro alinhado com texto inventado: uma inserção de 25 palavras tem de virar "escrito e não ouvido", uma remoção de 30 palavras tem de virar "falado e não registrado", o registro igual à fala não pode divergir, e uma edição de 5 palavras, abaixo de L = 10, não é detectada. O último fixa o limite em vez de escondê-lo.

Nível B, retranscrever. Regera as transcrições com o faster-whisper e as versões de `versoes-da-medicao.txt`, a partir do áudio e das referências do depósito de dados. Exige o extra `asr` e horas de CPU; o resultado pode variar levemente com o hardware (a diarização foi reproduzida em Linux x86_64 e em arm64, `resultados/itaperuna/reproducao-*.json`). Os comandos estão em cada ficha.

Nível C, recoletar. Baixa de novo da fonte (dados abertos do Senado, Escriba da Câmara, vídeo). Pode falhar por bloqueio ou mudança da fonte, e não há promessa de que dê o mesmo arquivo; o que for coletado entra no manifesto com sha256.

As referências humanas e as transcrições (entradas dos níveis B e C) entram pelo depósito de dados depois da revisão de dado pessoal: o registro taquigráfico é fala pública, mas cita particulares. Ver [../dados/README.md](../dados/README.md).

## Outros documentos

[RESULTADOS.md](RESULTADOS.md) resume cada resultado com a força dele. [benchmarks.md](benchmarks.md) descreve os benchmarks do Senado e da Câmara. [referencias.md](referencias.md) explica como as referências humanas são feitas e congeladas. [relacionados.md](relacionados.md) tem o que já existe na literatura e o que este trabalho acrescenta. [PROVENANCE.md](PROVENANCE.md) mostra a ordem entre protocolo e resultado no histórico anterior.

`scripts/` tem os scripts de medição; `protocolos/` tem o texto dos pré-registros.
