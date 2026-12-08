# Protocolo: pergunta e hipóteses

Este é o texto dos pré-registros, na forma em que foram escritos antes de cada número, sem os resultados. Os resultados estão nas fichas em `../experimentos/`. O arquivo original, com o histórico de cada seção, está no repositório de desenvolvimento; a data e o sha256 de cada versão estão em [../PROVENANCE.md](../PROVENANCE.md).

Aberto em 06/11/2026.

## A pergunta

Usando o que a Casa já publicou, dá para gastar a computação de reconhecimento só onde o registro não responde, e com isso acertar mais do que transcrevendo tudo do mesmo jeito?

## Modo de trabalho

1. Hipótese e critério de morte antes do número. Cada experimento tem uma linha "mata se" escrita antes de rodar.
2. Desenvolvimento e teste separados. O teste é um conjunto de sessões posteriores a novembro de 2023 (fora do treino do large-v3), sorteado com semente fixa, aberto uma vez por hipótese. Até ele existir, todo número é exploratório e diz isso.
3. Política não vê referência (`Regiao.sinais` em `legis/alocacao.py`; há teste).
4. Oráculo é teto, nunca resultado.
5. Intervalo por sessão: bootstrap reamostra sessões; comparação é sempre a diferença pareada.
6. Controle positivo antes de zero: detector de divergência se valida com edição sintética injetada no registro.
7. Revisão que tenta derrubar o número antes de ele sair; nada automático escreve na referência.
8. Remoção, substituição e inserção separadas, sempre.

## Experimento 0, teto da alocação de uma segunda passada (06/11/2026)

Hipótese: mandar só algumas regiões para a segunda passada com viés (`hotwords` dos 81 senadores, com ou sem recuperação de lacunas) dá o recall de nome do viés sem pagar o WER dele.

Mata se o teto do oráculo não melhorar WER e nomes ao mesmo tempo.

## Experimento 1, alinhamento forçado (07/11/2026)

Hipótese: uma pontuação por janela de 30 s, tirada do alinhamento forçado do texto taquigráfico ao áudio, separa janelas em que o registro corresponde à fala de janelas em que não corresponde.

Mata se a área sob a curva na separação das edições sintéticas ficar abaixo de 0,90, ou se o custo medido do alinhamento passar de metade do custo da decodificação completa.

Critério fixado em 26/11/2026, antes do desenvolvimento com o modelo e do teste: AUC mínima 0,90, valendo para cada tipo de edição, comparada pela estimativa pontual (o IC 95% por sessão vai no relatório, mas não decide); razão de custo máxima 0,5. Quartos de teste: os 31 de setembro de 2026 propostos pelo código. Edições sintéticas, regra do limiar de roteamento e regra de janela editada (basta a edição tocar a janela): confirmadas como estavam.

## Experimento 0b, vocabulário da sessão (08/11/2026)

Hipótese: trocar os 81 nomes pelo que o Senado publicou antes da sessão (inscritos e siglas da pauta) dá nome e sigla sem pagar WER.

Mata se a diferença pareada de WER contra o Whisper puro for positiva com intervalo acima de zero.

## Experimento 2b, correção pelo som às cegas (08/11/2026, antes de existir a transcrição)

Amostra nova: 4 quartos de cada uma de 9 sessões de setembro de 2026 que não estão no benchmark, no desenvolvimento do rito nem nos blocos de atribuição, sorteados com a semente de sempre (código da sessão).

Regra: `legis/correcao_lexica.py` como está no commit do pré-registro. Nada muda até o número sair; se mudar, o teste recomeça com outra amostra.

Medidas, decididas antes:
- H1 (principal): conferência posicional das palavras trocadas. Mata se houver troca errada em mais de 5% das trocas verificáveis.
- H2: nomes de senador certos sobem (contagem pareada).
- H3: WER não piora (teste do sinal por sessão). Ganho de WER não é hipótese.
- Relatar também quantos quartos não tiveram troca nenhuma.

## Experimento 3, registro alinhado ao áudio (10/11/2026)

Pergunta: alinhando o texto dos taquígrafos às palavras que o Whisper ouviu, dá para (a) pôr cada palavra do registro no segundo certo do áudio e (b) achar onde o registro e a fala divergem?

Controle positivo: inserção de uma frase de 15 a 40 palavras de outra sessão no meio do registro; remoção de uma frase de 15 a 40 palavras do registro que o alinhamento ancorou. Detecção é uma divergência do tipo certo que cobre metade ou mais da edição.

Conjuntos: L escolhido no desenvolvimento (os 23 quartos do benchmark); teste nos 31 quartos de setembro do experimento 2b. Semente das edições: 20261110.

Mata se, no teste, com o L do desenvolvimento: recall menor que 0,90 em qualquer dos dois tipos de edição, ou mais de 50% das palavras do registro sem tempo.

Relatar também, sem ser critério: divergências naturais por hora de áudio, dos dois tipos, para auditoria humana de uma amostra.
