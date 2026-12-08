# Diarização aberta

Protocolo com data de 07/10/2026 ([../../protocolos/diarizacao-aberta.md](../../protocolos/diarizacao-aberta.md)) e duas emendas. Que o protocolo e as emendas vieram antes dos números que decidem não se confere pelo que é publicado: não é pré-registro, no sentido da coluna força.

Força: exploratório. O protocolo e a emenda 1 foram escritos antes da medição, mas essa ordem só se confere pelo bundle do histórico anterior, que não é publicado; a emenda 2, além disso, teve o critério escolhido depois de a auditoria ler a janela de teste.

## Pergunta e hipótese

A atribuição de falante com diarização sem modelo de acesso restrito (`legis/diarizacao_aberta.py`) faz menos erro tipo 1 que a Fase 1 (só o rito) e nomeia mais palavras, na janela R2 de uma sessão de Itaperuna (RJ)?

Material: R1, desenvolvimento (2 vozes, leitura), só para calibrar o limiar; R2, teste (7 vozes, fala espontânea), lida uma vez. Mesmo áudio, janelas que não se sobrepõem. Limitação aceita no protocolo: desenvolvimento e teste são da mesma sessão e dos mesmos microfones, então o resultado é otimista e deve ser lido como teto do método nesta câmara.

Critério primário: tipo 1 menor ou igual ao da Fase 1. Secundário: cobertura maior que a da Fase 1 (emenda 1: palavras certas maior que a Fase 1). Resultado que sobe a cobertura e sobe o tipo 1 é fracasso.

## Resultado (R2, 07/10/2026, limiar congelado 0,229172)

| configuração | certas | tipo 1 | desconhecido | cobertura | precisão |
|---|---|---|---|---|---|
| Fase 1 re-rodada | 2116 | 705 | 781 | 0,783 | 0,750 |
| aberta, janela (regra do protocolo) | 1859 | 0 | 1743 | 0,516 | 1,000 |
| aberta, última fala (emenda 1) | 2116 | 0 | 1486 | 0,588 | 1,000 |

Regra do protocolo (janela): o primário passa (tipo 1 de 705 para 0), mas as palavras certas caem de 2.116 para 1.859 e a cobertura de 0,783 para 0,516, então o secundário falha.

Emenda 1 (última fala): o primário passa (705 para 0) e as palavras certas ficam em 2.116, iguais às da Fase 1; o secundário da emenda (mais certas que a Fase 1) falha por empate. Só nesta regra o ganho é tirar 705 palavras de nome errado sem perder palavra certa.

Em 07/10/2026 a medição foi refeita com leitura do código. A nova medição reproduziu os números e derrubou a interpretação: um agrupamento de voz fundia quem preside com outro vereador, e o tipo 1 = 0 só existia porque um anúncio não foi resolvido. Com ele resolvido, a aberta dava 726 palavras de tipo 1, pior que a Fase 1. A trava da presidência veio daí.

Emenda 2 (codificador mais forte, WeSpeaker contra GE2E), escrita antes do número dele e medida em 09/10/2026 na mesma janela R2, depois de a auditoria já ter lido a R2 por dentro e achado o agrupamento fundido; por isso não é teste às cegas: o critério P foi escolhido sabendo qual era o modo de falha na R2. A emenda é decidida pela pureza P (palavras fora da maioria do agrupamento): GE2E 222, WeSpeaker 229. P falha, e o WeSpeaker não entra, embora pareça melhor no resto (taxa de erro igual na R1 de 0% contra 16%, nenhum falante espalhado; exploratório, sem teste pareado). As duas vozes fundidas são de duas pessoas diferentes (a referência foi conferida e não foi alterada).

Estado: não validado. A defesa contra fusão de vozes parecidas tem de ser estrutural (a trava da presidência e a regra de última fala), não a força do codificador. A R2 está gasta: a próxima medida precisa de sessões novas rotuladas.

## Reprodução

| nível | comando | entradas | saída esperada |
|---|---|---|---|
| A | `python pesquisa/reproduzir.py` | `resultados/itaperuna/diarizacao-aberta-r2.json`, `comparacao-codificadores.json` | a coerência da tabela acima (cobertura refeita de certas, tipo 1 e palavras), os números da linha do README e P = 222 e 229, refeitos dos agrupamentos e procurados nesta ficha |
| B | `python pesquisa/scripts/medir_diarizacao_aberta.py medir --limiar 0.229172` | áudio original, referências R1 e R2, transcrição (depósito) | `diarizacao-aberta-r2.json` |
| B | `python pesquisa/scripts/reproduzir_diarizacao_aberta.py` | idem | compara com o JSON gravado; código 0 reproduziu, 2 não reproduziu |

A medição foi reproduzida em duas máquinas (Linux x86_64 e arm64) com o mesmo resultado: `resultados/itaperuna/reproducao-*.json`. Controles da régua de atribuição: `tests/test_avaliacao_atribuicao.py` (precisa da referência R2 do depósito) e `tests/test_diarizacao_aberta.py`.
