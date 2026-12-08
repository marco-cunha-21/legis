# Benchmarks

## Senado

As notas taquigráficas do Senado são publicadas por quarto, trechos de cerca de 4 minutos, cada um com o texto e o intervalo de tempo da sessão. Elas servem de referência sem que ninguém precise transcrever à mão. `legis/benchmark_senado.py` separa o texto falado dos cabeçalhos de orador e das rubricas, sorteia quartos com pelo menos 120 palavras faladas, transcreve com o faster-whisper e mede.

Medidas por quarto: WER com substituição, remoção e inserção separadas; WER com formas equivalentes ("V. Exa." e "Vossa Excelência"); nomes de senador com a grafia certa; resolução dos parlamentares citados contra o cadastro. O quarto em que há áudio sem taquigrafia (vídeo exibido em plenário, por exemplo) sai do agregado principal e fica no agregado "todos".

A referência de cada quarto é recortada no trecho ancorado pela transcrição, e o trecho muda com a configuração. A comparação entre configurações usa os quartos em que as duas são medidas sobre o mesmo número de palavras da referência.

Medição de 22/11/2026, Whisper large-v3, 49 quartos e 22.585 palavras de referência: sem viés, WER 8,09%, 49 de 73 nomes; com a lista dos 81 senadores, WER 11,17%, 66 de 73 nomes. Nos 79 quartos medidos, cada configuração na própria referência, o arquivo grava 9,59% e 11,31%. A data é a da medição (`medido_em` de `benchmark.json`, 22/11/2026, 20:27 UTC); a comparação pareada nos 49 quartos, em `resultados/senado/benchmark-pareado.json`, foi calculada em 23/11/2026 (`calculado_em`). Arquivo: `resultados/senado/benchmark.json`; conferência: `python pesquisa/reproduzir.py`. Os oradores que não são parlamentares aparecem como "CONVIDADO n"; ver a [ficha](experimentos/vies-no-decodificador/README.md).

O que este número vale: a taquigrafia é texto editado, então o WER mede a distância até o registro oficial, não o erro puro de escuta. O microfone do Senado é melhor e a fala mais formal que numa câmara municipal; para câmara municipal o número é teto, não estimativa.

## Câmara dos Deputados

Mesmo desenho, outra casa, outro microfone, outros nomes. O Escriba publica as notas taquigráficas do Plenário em trechos de 4 minutos, cada um com o link do áudio oficial do mesmo trecho, então o áudio de referência não depende do YouTube.

Regras escritas antes de qualquer transcrição (11/11/2026): janela de 01/02/2025 a 10/11/2026, 456 sessões deliberativas encerradas elegíveis; sorteio único com semente 20261111 de 10 sessões de teste e 10 de desenvolvimento, disjuntas; no teste, 3 trechos por sessão com pelo menos 120 palavras faladas; o rito só pode ser escrito e ajustado no desenvolvimento (só texto), e é congelado antes de qualquer medida no teste; a lista de nomes vem do cadastro de dados abertos (594 deputados), nunca do texto da referência.

Desvios registrados: 7 das 20 sessões sorteadas não têm notas no Escriba e ficaram de fora sem novo sorteio (restam 21 trechos de teste de 7 sessões); uma sessão do teste foi lida antes do sorteio, na exploração que descobriu o Escriba, e toda medida de rito no teste sai com e sem ela.

Rito, medido no desenvolvimento sobre 1.058 passagens da presidência para um deputado: acerta quem fala a seguir em 469 (44%), aponta outro deputado em 47 (4,4%), não reconhece ninguém em 542 (51%). Dos 47 "outro", 35 são anúncios seguidos de "(Pausa.)": o chamado não estava, e outro falou sem novo anúncio. O áudio não tem a rubrica, então nenhuma regra de texto pode usá-la; é por isso que a fala só sai com procedência `ritual` no segmento seguinte ao anúncio. A medida no teste espera a transcrição dos 21 trechos.

Scripts: `pesquisa/scripts/benchmark_camara.py` e `pesquisa/scripts/avaliar_rito_camara.py`.
