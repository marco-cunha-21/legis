# Protocolo: diarização aberta contra a R2

Texto do protocolo, com a data de 07/10/2026, e das duas emendas. Pelo que é publicado, a ordem entre o protocolo, as emendas e os números não é verificável: ela está só no histórico anterior, que não é publicado; por isso o experimento tem o rótulo exploratório. Os resultados estão em [../experimentos/diarizacao-aberta/README.md](../experimentos/diarizacao-aberta/README.md). O arquivo original e as datas de cada versão estão em [../PROVENANCE.md](../PROVENANCE.md).

## Pergunta

A Fase 4 com diarização sem modelo restrito (`legis/diarizacao_aberta.py`) faz menos erro tipo 1 que a Fase 1, e nomeia mais palavras, na janela R2 de Itaperuna?

## Material

| papel | referência | uso |
|---|---|---|
| desenvolvimento | R1 (2 vozes, leitura) | calibrar o limiar, e só isso |
| teste | R2 (7 vozes, fala espontânea em turno único) | reportar, uma vez |

Mesmo áudio, mesma sessão, janelas que não se sobrepõem. Limitação conhecida e aceita: desenvolvimento e teste são da mesma sessão e dos mesmos microfones. Um limiar calibrado assim está mais perto do teste do que estaria numa sessão de outro dia; o resultado é otimista e deve ser lido como teto do método nesta câmara.

## Método, fixado

1. Onde há fala: os segmentos do reconhecimento, como estão; nenhum é cortado, fundido ou descartado antes do codificador.
2. Codificador: Resemblyzer 0.1.4 (GE2E), pesos do pacote, volume normalizado a -30 dBFS, sem ajuste fino.
3. Segmento com menos de 1,0 s não recebe vetor e sai `desconhecido`.
4. Agrupamento aglomerativo, ligação média, distância de cosseno.
5. Limiar calibrado na R1 (ponto médio da faixa sem erro, ou o ponto de erro igual) e congelado num commit antes de a R2 ser lida.
6. Nomear: o núcleo da Fase 4 sem mudança (`atribuir_por_voz`, `TOLERANCIA_S = 5.0`, regra do não-evento, conflito explícito).
7. Comparação: a Fase 1 re-rodada sobre os mesmos segmentos da R2, no mesmo commit; pareada por janela, McNemar.

## Critério

Primário: tipo 1 da diarização aberta menor ou igual ao da Fase 1. Secundário: cobertura maior que a da Fase 1. Resultado que sobe a cobertura e sobe o tipo 1 é fracasso, qualquer que seja a precisão.

Nada disto é publicado; publicação depende de leitura humana do resultado.

## Emenda 1 (depois da R1, antes de qualquer leitura da R2)

Calibração na R1: limiar 0,229172, taxa de erro igual 15,9% (2 vozes, 605 pares mesma voz, 175 pares diferentes). O limiar fica congelado.

Na R1, os dois anúncios executados foram seguidos de 10,0 s e 5,1 s de silêncio (o orador andando até o microfone), e `TOLERANCIA_S = 5,0` perdia os dois. Regra nova, `ultima_fala`, desenhada a partir disso: o anúncio executado é a última coisa que quem anuncia diz antes de outra voz entrar. Ordem em vez de relógio. Os números da R1 com a regra nova são de desenvolvimento e não são resultado.

O que a R2 mede, congelado: Fase 1 re-rodada; aberta como pré-registrada (limiar 0,229172, regra `janela`); aberta com a emenda (limiar 0,229172, `ultima_fala`); teto (diarização perfeita) para as duas regras.

O secundário pré-registrado é reportado como foi escrito, mas não decide a emenda: cobertura conta palavra com nome errado como coberta. Critério da emenda 1: primário, tipo 1 de `ultima_fala` menor ou igual ao da Fase 1; secundário, palavras certas de `ultima_fala` maior que as da Fase 1. Se o primário falhar, a emenda fracassa.

## Emenda 2 (codificador mais forte, antes de qualquer número dele)

WeSpeaker contra GE2E, pelo mesmo caminho, com o limiar de cada um calculado só na R1. Regras de nomear congeladas: `ultima_fala`, trava da presidência (2 anúncios), anúncio em segmento curto é não-evento.

| sigla | medida | critério |
|---|---|---|
| P | palavras fora da maioria do agrupamento (pureza) | primário: WeSpeaker menor que GE2E |
| S | tipo 1 com a trava, nas duas réguas | segurança: igual a 0 |
| C | tipo 1 no contrafactual da auditoria, sem a trava | reportado |
| G | palavras certas | reportado |
| F | agrupamentos por falante | reportado |

Se P passa e S vale, o WeSpeaker vira o codificador padrão (que continua não publicado). Se P falha, o WeSpeaker não entra, e isso é registrado como resultado.
