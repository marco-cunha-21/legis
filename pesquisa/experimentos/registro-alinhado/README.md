# Registro alinhado ao áudio

Experimento 3 do protocolo. O protocolo foi escrito como pré-registro em 10/11/2026 ([../../protocolos/pergunta-e-hipoteses.md](../../protocolos/pergunta-e-hipoteses.md)), mas ele, o desenvolvimento e o teste entraram no histórico no mesmo minuto.

Força: exploratório. A ordem não mostra que o critério veio antes do número.

## Pergunta e hipótese

Alinhando o texto dos taquígrafos do Senado às palavras que o Whisper ouviu (com o tempo de cada palavra), dá para (a) pôr cada palavra do registro no segundo certo do áudio e (b) achar onde o registro e a fala divergem?

Mata se, no teste, com o L escolhido no desenvolvimento: recall menor que 0,90 em qualquer dos dois tipos de edição, ou mais de 50% das palavras do registro sem tempo.

## Método

`legis/registro_alinhado.py`, sem rodar modelo: usa as transcrições sem viés que já existem. Palavra do registro que cai num bloco de pelo menos 3 palavras iguais às ouvidas ganha o tempo da palavra ouvida. Trecho do registro sem correspondência é "escrito e não ouvido"; trecho ouvido sem correspondência é "falado e não registrado". Divergência é trecho de pelo menos L palavras, só dentro do trecho ancorado.

Controle positivo, com edição sintética em proporção conhecida e semente 20261110: inserção de uma frase de 15 a 40 palavras de outra sessão no meio do registro (texto que ninguém disse); remoção de uma frase de 15 a 40 palavras que o alinhamento ancorou (fala que o registro não tem). Detecção é uma divergência do tipo certo que cobre metade ou mais da edição.

Conjuntos: L escolhido nos 23 quartos do benchmark (desenvolvimento, já vistos); teste nos 31 quartos de setembro de 2026 do experimento da correção pelo som, nunca usados para alinhamento.

## Resultado

Desenvolvimento (23 quartos): 92,4% das palavras do registro com tempo; edições detectadas em 23/23 e 23/23 para qualquer L de 3 a 15. Divergências naturais por hora caem de 104 (L = 3) para 2,7 (L = 10). L congelado em 10.

Teste (31 quartos, rodado uma vez com L = 10): passou. 12.585 de 13.622 palavras com tempo (92,4%); 31/31 inserções e 31/31 remoções detectadas. Divergências naturais: 6 em 2,1 h de áudio, lidas uma a uma: 3 são o Whisper errando nome que o registro tem certo, 1 é fala cruzada que o registro tem e o Whisper não pegou, e 1, contada uma vez por lado, é edição do taquígrafo (falado no plural, escrito no singular).

Estado: passou num critério fácil. O pré-registro, o congelamento de L e o teste entraram no histórico no mesmo minuto (ver [../../PROVENANCE.md](../../PROVENANCE.md)), então a ordem não mostra quanto tempo separou o critério do teste. O critério era fácil: uma frase de 15 palavras ou mais de outra sessão quase não alinha, e apagar um bloco ancorado deixa a fala sobrando por construção. O teste mostra que o mecanismo funciona, não que ele pega a edição curta que o taquígrafo faz de verdade. `tests/test_pesquisa_nivel_a.py` fixa esse limite: uma edição de 5 palavras não é detectada com L = 10.

## Reprodução

| nível | comando | entradas | saída esperada |
|---|---|---|---|
| A | `python pesquisa/reproduzir.py` | `resultados/senado/registro-teste.json` | consistência dos números acima com as contagens gravadas |
| A | `python -m pytest tests/test_pesquisa_nivel_a.py -k controle` | texto inventado | controles positivo e negativo |
| B | `python pesquisa/scripts/registro.py --refs <referências do teste> --transcricoes <transcrições sem viés> --L 10 --saida registro-teste.json` | referências e transcrições do depósito | o mesmo JSON |
| B | `python pesquisa/scripts/registro.py --refs <referências do benchmark> --transcricoes <...> --varrer` | idem, desenvolvimento | a varredura de L de 3 a 15 |

## Próximos passos

Controles mais difíceis, a pré-registrar: edição curta (5 a 14 palavras) e paráfrase (troca de palavra, singular e plural, reordenação). Auditoria humana de uma amostra das divergências naturais.

Consequência para o portal: no Senado, o texto publicado pode ser o do registro (nomes certos, sem erro de escuta), com o segundo do vídeo vindo do alinhamento e o orador vindo do próprio registro.
