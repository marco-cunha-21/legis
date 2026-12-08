# Trabalhos relacionados

Busca feita em 06/11/2026, atualizada nos experimentos seguintes. O que existe e o que este trabalho acrescenta:

| peça | o mais próximo | situação |
|---|---|---|
| alocar uma segunda passada por janela | Malard et al. 2023 (por enunciado, modelo pequeno e grande); Xu et al. e Harding et al., Interspeech 2023 (ligar e desligar viés em transducer treinado) | parcial: nenhum por janela em áudio longo, com viés por prompt do Whisper, nem usando a remoção causada pelo viés como sinal |
| reusar o encoder na segunda passada | documentação do CTranslate2; o faster-whisper já faz isso entre temperaturas | já existe; serve para contar o custo, não é contribuição |
| garantia sobre a taxa de erro do que se publica | Ernez et al., COPA 2023 (conjuntos com WER controlado); Damri e Laufer-Goldshtein, ICLR 2026 | para texto, parcial; para atribuição de falante com taxa de erro garantida, não achado |
| registro oficial como rótulo fraco | FalAR (2026), ParlaSpeech (2024), Rask (2025, Whisper casado com o registro dinamarquês para rotular falante) | parcial: usam o registro para construir corpus, descartando trechos por faixa de CER, não para decidir onde escutar |
| benchmark parlamentar em português do Brasil, áudio longo, com atribuição | FalAR é europeu, por enunciado, com falantes anonimizados; CORAA e MuPe não têm parlamento | não achado |
| corrigir depois da decodificação contra vocabulário do cliente | SpellMapper (Antonova et al., Interspeech 2023); correção contextual (Wang et al., Interspeech 2020 e 2021) | existe para inglês e com modelo neural |

O que este trabalho acrescenta, se os experimentos se sustentarem: a comparação, no mesmo áudio, entre pôr o vocabulário dentro do decodificador (piora o texto, apaga janela e pode imprimir a lista como fala) e depois dele; vocabulário tirado de documento público anterior à sessão; regra sonora do português determinística e auditável; um benchmark de fala parlamentar longa contra a taquigrafia, com atribuição e erros separados por tipo; e a medida do quanto o registro oficial difere do que foi dito.

Do lado do produto, os vizinhos são o Querido Diário (diários oficiais municipais), o TheyWorkForYou e o openparliament (parlamentos com registro escrito). O que o Legis acrescenta é a cobertura das câmaras municipais pelo SAPL, com a conferência de placar, e a ligação de cada fala ao segundo do vídeo.

Motivação externa, a conferir no documento original: a apresentação da Câmara dos Deputados na ParlAmericas (abril de 2026) relata Whisper large-v3 em uso interno com WER médio de 25%.

## Fontes

- Johnson et al., Efficient SQA from Long Audio Contexts, Interspeech 2024: https://www.isca-archive.org/interspeech_2024/johnson24_interspeech.html
- Malard, Zaiem, Algayres, Big model only for hard audios: https://arxiv.org/pdf/2309.12712
- Xu et al., Adaptive Contextual Biasing, Interspeech 2023: https://www.isca-archive.org/interspeech_2023/xu23d_interspeech.pdf
- Harding et al., Selective Biasing with Trie-based Contextual Adapters, Interspeech 2023: https://www.isca-archive.org/interspeech_2023/harding23_interspeech.html
- CTranslate2 Whisper: https://opennmt.net/CTranslate2/python/ctranslate2.models.Whisper.html
- Ernez et al., COPA 2023: https://proceedings.mlr.press/v204/ernez23a.html
- Damri, Laufer-Goldshtein, ICLR 2026: https://iclr.cc/virtual/2026/poster/10008472
- FalAR: https://arxiv.org/html/2605.27062
- ParlaSpeech: https://arxiv.org/abs/2409.15397
- Rask, Automated Annotation of Political Speech Recordings: https://mraskj.github.io/workingpapers/annote.pdf
- PublicHearingBR: https://arxiv.org/abs/2410.07495
- CORAA e MuPe, COLING 2025: https://aclanthology.org/2025.coling-main.407.pdf
- Câmara dos Deputados na ParlAmericas: https://parlamericas.org/uploads/documents/Presentation-BRASILApresentacao-2026-04-17-en.pdf
- Querido Diário: https://github.com/okfn-brasil/querido-diario
- TheyWorkForYou: https://github.com/mysociety/theyworkforyou
- openparliament.ca: https://openparliament.ca
