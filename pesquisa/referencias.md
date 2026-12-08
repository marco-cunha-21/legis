# Referências humanas

A referência é o texto contra o qual o sistema é medido, e por isso não pode ter passado pelo sistema. Há três tipos.

Taquigrafia oficial (Senado e Câmara). Publicada pela casa, produzida por taquígrafos, independente do reconhecimento de fala. É texto editado: corrige concordância, troca "Vossa Excelência" por "V. Exa.", omite vídeo exibido em plenário. As medidas contra ela separam essas diferenças por tipo em vez de chamá-las de erro de escuta.

Transcrição à mão (câmaras municipais). O transcritor recebe o link do trecho, um arquivo com marcas de tempo vazias (as pausas que o detector de voz achou, sem nenhuma palavra do sistema) e a lista de vereadores da legislatura para a grafia dos nomes, sem dizer quem fala. Regras de independência: não ler transcrição automática nem legenda do YouTube do trecho, não ler documento do projeto sobre a sessão, não conversar com o outro transcritor antes de os dois entregarem. Dois transcritores por trecho permitem medir a concordância entre eles.

Rótulo de falante sem transcrição. Para medir atribuição não é preciso o texto, só quem fala quando. O rotulador marca a troca de falante e o nome lido na placa do vídeo; `legis/rotulagem.py` lê esse formato e `legis/avaliacao_atribuicao.py` mede contra ele.

Congelamento. A referência é produzida sem consultar a saída do sistema e fica imutável durante a comparação das configurações. Correção é permitida antes, registrada com data e motivo. Quando um defeito da referência aparece ao conferir um resultado, ele é registrado e enfileirado, não corrigido no meio da comparação, porque o mecanismo é o mesmo do vazamento: roda o modelo, vê onde errou, corrige a referência, roda de novo, melhorou. Nenhum processo automático tem acesso de escrita às referências.

Gabarito da ata. Em Goiânia toda sessão começa com a leitura em voz alta da ata da sessão anterior, publicada em PDF assinado. `legis/gabarito.py` alinha os nomes da ata ao trecho lido e decide, sem ouvir, se um nome que o reconhecimento não achou é erro (`errou`) ou trecho que o leitor pulou (`nao_lido`); só `acertou` e `errou` entram no denominador. A decisão compara quanto texto a ata tem entre duas âncoras com quanto foi efetivamente falado (`nao_lido` se a proporção fica abaixo de 0,6). É heurística, ainda não conferida contra rótulo humano, e todo número derivado dela sai como provisório.

As referências não estão neste repositório. O registro de uma sessão pode citar particulares, e não houve revisão de dado pessoal delas; não há pasta de referências aqui.
