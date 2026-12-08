# Glossário

Casa. Qualquer casa legislativa coberta: câmara municipal, assembleia, Câmara dos Deputados ou Senado. Cada uma tem um arquivo em `dados/cidades/`.

Cadastro. A lista fechada de quem pode falar numa casa, com nome parlamentar, nome civil, variações de grafia, mandato e cargos datados. Editar o cadastro é ato editorial.

Rito (ritual). As fórmulas com que a presidência passa a palavra ("com a palavra o nobre vereador X", "tem a palavra o Deputado X"). São expressões regulares no YAML, aplicadas sobre o texto reconhecido; não vão ao decodificador.

Procedência. Como um dado foi obtido. Para fala: `ritual` (o nome veio de um anúncio), `voz` (impressão vocal confirmada por dois anúncios), `propagado` (herdado de segmento vizinho) ou `desconhecido`. Para dado coletado: a URL oficial e, quando houver, o sha256 do arquivo.

Referência, padrão-ouro. Texto conferido por pessoa contra o qual o sistema é medido. Fica congelado durante uma comparação.

Gabarito da ata. Toda sessão de Goiânia começa com a leitura em voz alta da ata da sessão anterior, publicada em PDF. O trecho dá um gabarito de nome próprio sem ninguém ouvir o áudio.

Quarto. Trecho de cerca de 4 minutos em que o Senado reparte as notas taquigráficas de uma sessão. É a unidade do benchmark do Senado.

Registro alinhado. O texto dos taquígrafos posto no tempo do áudio, palavra a palavra, usando a transcrição sem viés como régua de tempo.

Divergência. Trecho de pelo menos L palavras que só existe de um lado: "escrito e não ouvido" (no registro, sem correspondência na fala) ou "falado e não registrado".

`hotwords`, sem viés (`semprompt`). Configurações do faster-whisper: com a lista de nomes da casa passada a cada janela, ou sem lista nenhuma.

Tipo 1, tipo 2, tipo 3. Os erros de atribuição definidos em [invariantes.md](invariantes.md).

Fase 1, Fase 3, Fase 4. Nomes de etapa que aparecem em `pesquisa/` e nos arquivos de resultado. Fase 1 é a atribuição só pelo rito: o anúncio diz quem fala, e o falante vale até o próximo anúncio. Fase 3 é a medição da transcrição contra referência humana. Fase 4 é a atribuição por voz: a diarização segmenta os turnos e o rito só dá o nome (`legis/diarizacao.py`).

R1, R2. As duas janelas rotuladas de uma sessão de Itaperuna (RJ) usadas na diarização: R1, de 0 a 532 s, duas vozes e leitura, serve só para calibrar; R2, de 627 a 2093 s, sete vozes e fala espontânea, é o teste, lido uma vez.

Emenda. Mudança num protocolo pré-registrado, escrita antes do número que ela decide e registrada como tal.

Controle positivo. Caso construído em que um detector precisa disparar. Todo zero reportado vem com um.

Critério de morte ("mata se"). A condição, escrita antes de rodar, em que uma hipótese é dada como falsa.

SAPL. Sistema de Apoio ao Processo Legislativo, mantido pelo Interlegis e usado por boa parte das câmaras e algumas assembleias, com API REST pública.

Placar. Os totais de Sim, Não e Abstenção que a casa publica para uma votação; `placar_bate` diz se os votos individuais somam esses totais.
