# Verificações

Cada conjunto publicado passa por uma conferência que refaz as contas a partir do que foi baixado. Abaixo, o que foi conferido, como e o resultado, com a data. Os relatórios completos são gerados pelos `conferir.py` de cada coletor.

## Votos nominais municipais (SAPL)

`coleta/votos_municipais/conferir.py`, 11/11/2026 (relatório da época, sem arquivo publicado), 648 câmaras, 50.557 votações, 520.727 votos. As 648 são as câmaras com lista de vereadores pela API na coleta do mesmo dia; as 652 de [numeros.md](numeros.md) são essas 648 mais 4 com a lista tirada do acervo (ver "Vereadores em exercício", abaixo). Para cada votação, os votos individuais Sim, Não e Abstenção são somados e comparados com os totais do próprio registro: 50.424 batem nos três números (99,7%); 133 divergem, em 7 de 526 câmaras. A verificação também recoleta 10 votações por outra URL, roda os controles positivos de cada regra e mede a cobertura. Na coleta de 17/11/2026, a de [numeros.md](numeros.md), são 129.304 votações nominais com voto individual, e em 135 os votos não somam o placar (`dados/amostra/votos-municipais-resumo.json`). A conferência rodada em 18/11/2026 sobre essa coleta contava 129.425 votações, porque ainda juntava às nominais as votações com voto lançado marcadas com outro tipo no SAPL: 76 simbólicas, 42 de leitura e 3 secretas (129.304 + 76 + 42 + 3 = 129.425). Recalculado com a regra de tipo de votação, o placar foi conferido nas 129.304 e as divergências continuam 135. As divergências ficam marcadas no dado (`placar_bate = 0`), não são corrigidas.

## Vereadores em exercício

`coleta/vereadores_api/conferir.py`, 11/11/2026. Regra: presença em ao menos uma das 5 sessões mais recentes entre 01/02/2025 e 10/11/2026. De 1.190 câmaras tentadas, a conferência contou 648 com lista (7.126 vereadores); 385 não têm sessão recente, 154 não registram presença, 1 só tinha registros excluídos e 2 estavam inacessíveis. O arquivo do portal gerado na mesma volta (`gerado_em` 11/11/2026, 02:06:59 UTC) tem 652 câmaras e 7.223 vereadores, que são os números de [numeros.md](numeros.md). A diferença é a fonte de cada lista, que o arquivo do portal grava por vereador: 7.126 vereadores de 648 câmaras vêm da API, e 97 vereadores de 4 câmaras vêm do acervo baixado, pela regra do acervo (presença em sessão desde 01/02/2025). As 4 são câmaras do acervo que a conferência pôs entre as que não registram presença pela API (uma na Paraíba, uma no Ceará, uma em Minas Gerais e uma em São Paulo). 648 + 4 = 652 e 7.126 + 97 = 7.223. Conferido em 04/12/2026 contra o arquivo do portal daquela volta, no repositório de trabalho; esse arquivo não é publicado aqui, e `dados/amostra/vereadores-resumo.json` guarda só os dois totais. A amostra de conferência faz 5 pedidos novos e compara com o arquivo.

## Votações do Senado

`coleta/senado_votos/conferir.py`, 10/11/2026. Amostra com semente fixa (5 senadores, 3 votações cada) conferida em três caminhos: o serviço de votações dos dados abertos, o serviço antigo de plenário e a página oficial da matéria. As três vêm do mesmo Senado, então isto confirma que o conjunto reproduz o que o Senado publica, não que o Senado esteja certo.

## Cota parlamentar (CEAP)

`coleta/ceap/conferir.py`, 11/11/2026, a partir dos arquivos anuais oficiais da Câmara. Totais de 2023 a 2026 por deputado e por liderança, conferidos contra a soma dos lançamentos; 2026 é parcial. O nome de fornecedor pessoa física passa pela mesma limpeza de CPF das ementas (o teste está no repositório de trabalho).

## Fidelidade à orientação partidária

`coleta/fidelidade_camara.py`, 2003 a 2026. Uma segunda implementação, escrita só a partir do texto das regras e sem reaproveitar o código, recontou 2024 pela API v2 da Câmara (2.122 votações de plenário, 110.462 votos): 100 de 100 números iguais em 20 deputados sorteados, e o universo de 2024 idêntico entre API e arquivo anual. `coleta/fidelidade_conferir_ano.py` repete a conferência para um ano inteiro. Limite publicado: orientação de bloco e de federação não é desmontada por partido.

## PECs

`coleta/pec/trilha.py` marca as etapas de cada PEC a partir da tramitação oficial, com a regra escrita antes de rodar sobre o conjunto: a data de cada etapa é a do primeiro registro que casa com a regra, e o texto oficial do registro vai junto como prova.

## Temas estimados

As câmaras municipais não classificam matéria por tema. `coleta/temas/temas.py` estima o tema por lista de palavras, com a regra do protocolo escrita antes da lista (a ordem não é conferível pelo que é publicado), e `coleta/temas/avaliar.py` mede a regra contra os temas oficiais da Câmara dos Deputados. O portal mostra o tema como estimado.

## Cadeiras e mandatos

`coleta/cadastros/atualizar.py` grava, a cada coleta, quem ocupa cada cadeira e o que mudou desde a anterior (posse de suplente, renúncia, morte, cassação, troca de partido). Para Câmara e Senado a mudança é detectada a partir da fonte oficial; para assembleias e câmaras municipais, a cobertura é parcial.

## Par nome de urna e nome civil

`coleta/parear_tse.py` mede o par contra o TSE em cadastros conferidos por pessoa: 50 vereadores de 2 cidades, 100% de casamento e nenhum par trocado.
