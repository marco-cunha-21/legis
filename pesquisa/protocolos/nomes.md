# Protocolo: acerto de nomes na transcrição sem piorar o erro geral

Texto do protocolo como estava na abertura do teste, em 30/11/2026. O original (`docs/PROTOCOLO-NOMES.md` no repositório de trabalho) tem o sha256 `e497d5155f1b54dec876c5da901bb23b31269a90a622b5fddfbf3da6fe20c075`, e não mudou depois de X e Y serem fixados. Esta cópia difere dele em seis pontos, todos de forma: este parágrafo e o seguinte; o prenome da convidada do experimento 2b, que é pessoa privada, saiu da seção 5.2; o caminho da trava de item pesado na máquina de trabalho saiu da seção 5.3; a referência às instruções internas do repositório de trabalho, na mesma seção, virou a regra que elas dizem; a marca do computador da rotina, nas seções 3, 3.1 e 5.3, virou "máquina de trabalho"; e os nomes de senador dos exemplos da seção 5.2 saíram, porque este repositório só traz nome de pessoa nas pastas de dados e de resultados. Nenhuma regra, número, data ou sha256 mudou. Os caminhos (`scripts/`, `src/`, `dados/`, `cidades/`) são os do repositório de trabalho; o cadastro do Senado está aqui em `dados/cidades/senado.yaml`.

O resultado está na [ficha](../experimentos/nomes-pos-decodificacao/README.md), e a data e o sha256 de cada versão, em [../PROVENANCE.md](../PROVENANCE.md). Força: pré-registrado com desvio (o marcador da abertura foi commitado depois de o resultado existir; ver a ficha).

Método congelado na seção 4; os limiares X e Y entram depois, em commit
próprio do pesquisador. O TESTE só é aberto depois de o pesquisador fixar X e Y num
commit.

## 1. Partição (fixada antes de qualquer resultado)

- Unidade: a sessão inteira. Todos os quartos de uma sessão ficam do mesmo
  lado.
- Sorteio com semente fixa, por `scripts/pesquisa-nomes-particao.py`. A lista
  está em `dados/pesquisa/nomes-particao.json`.
- Hoje são 19 sessões do Senado com referência dos taquígrafos: 10 no TESTE e
  9 no DESENVOLVIMENTO.
- Sessão nova que a rotina transcrever depois da partição entra no TESTE.

## 2. Que sessões do TESTE entram em cada análise

Decidido pelo pesquisador em 26/11, antes de qualquer resultado.

**Análise principal.** Só sessões do TESTE que nunca serviram para
desenvolver método. São duas partes:

- **As 5 sessões do sorteio que não estiveram no desenvolvimento de nenhum
  experimento anterior:** 448189, 564647, 574592, 574665 e 583371.
  - Três delas (574592, 574665 e 583371) foram TESTE dos experimentos 2b e 3 e
    da correção léxica. Os resultados daqueles métodos nelas já foram vistos,
    mas nenhum método foi ajustado nelas.
  - As outras duas (448189 e 564647) não aparecem em nenhum experimento
    registrado.
- **As sessões novas** que entrarem até 03/12 (seção 3).

**Conferência.** As 10 sessões do TESTE do sorteio, incluindo as 5 que foram
DESENVOLVIMENTO dos experimentos 2b e 3 e da correção léxica: 571568, 585266,
590399, 590401 e 591263. Ela vai no relatório ao lado da principal. A
conclusão (vive ou morre) sai só da análise principal.

## 3. Sessões novas até 03/12

- Meta: mais 8 a 10 sessões oficiais do Senado com referência dos
  taquígrafos.
- Como são escolhidas: pelo mesmo procedimento pré-registrado em
  `dados/senado/amostra-deliberativas.json` (`scripts/amostra-senado.py`).
  - Mesma ordem de sorteio, continuando depois da última sessão examinada.
  - Mesmo critério: sessão deliberativa, 4 quartos de pelo menos 120 palavras
    e quartos sorteados com a semente igual ao código da sessão.
  - Ficam excluídas todas as sessões já presentes em `dados/senado/referencia/`.
- Só áudio oficial do Senado. A transcrição é a da rotina da máquina de trabalho
  (faster-whisper large-v3).
- Prazo: entra no TESTE toda sessão nova com referência e transcrição completas
  até 03/12/2026, 23:59 (horário de Brasília). As que ficarem incompletas
  nessa data não entram, e o relatório diz quantas foram.

### 3.1 As 10 sessões novas (TESTE da análise principal)

Escolhidas pelo procedimento pré-registrado, na continuação do sorteio de
11/11, no commit do main de 26/11 que trouxe "10 sessões deliberativas novas"
(`dados/senado/amostra-deliberativas-2.json`, 40 quartos com áudio e
referência): **442701, 558986, 451477, 581815, 436503, 558996, 418862,
583656, 577474 e 430896.** São TESTE da análise principal, junto com as 5 da
seção 2.

- **Quando a partição é re-rodada:** depois que a rotina da máquina de trabalho transcrever
  as 10 (sem viés e `hotwords-recuperado`), com o merge do main no ramo
  `nomes`. Só então `scripts/pesquisa-nomes-particao.py` acrescenta as 10 à
  lista `teste` de `dados/pesquisa/nomes-particao.json`, com os quartos. O
  script do TESTE recusa rodar se alguma das 15 não estiver em `teste`.
- **Ninguém consulta o `medir` delas antes de X e Y estarem fixados.** A
  rotina roda `scripts/benchmark-senado.py medir` sozinha e escreve
  `dados/senado/benchmark.json` com todos os quartos de referência, inclusive
  estes. Esse arquivo (e qualquer saída de medida destas sessões) não é aberto
  por ninguém, pessoa ou agente, até o commit de X e Y.

## 4. Método, métricas, teste estatístico, X e Y

Escrito depois do desenvolvimento (seção 5) e antes de abrir o TESTE.

### 4.1 Método congelado: recuperação do nome pela chave sonora, depois da decodificação

Comparação pareada de DUAS configurações sobre a MESMA transcrição de cada
quarto, re-rodadas no mesmo commit:

- **controle:** a configuração atual, `hotwords` (lista do cadastro como
  `Cadastro.gerar_hotwords()` monta) + recuperação de lacunas, transcrição
  da rotina `<quarto>_large-v3_hotwords-recuperado.json`;
- **método:** o mesmo texto passado por `pesquisa_nomes.corrigir_segmentos`
  com a lista dos 81 `nome_parlamentar` de `cidades/senado.yaml` e
  `Config(chave="som", limiar=0.85, prob_max=1.01, uma_palavra="tratamento",
  zipf_comum=3.0, min_chave=3)`.

O que isso quer dizer: um trecho de 1 a 4 palavras da transcrição vira um
nome do cadastro quando a chave sonora (`correcao_lexica.chave`, com vogais)
dos dois tem similaridade de Levenshtein ≥ 0,85, só um senador passa (senão
não troca), alguma palavra trocada não é palavra comum do português (zipf <
3), nome de uma palavra só troca depois de tratamento ("senador", "presidente"
etc.), o trecho não atravessa pontuação nem engole palavra comum. O original
fica registrado em cada troca.

Código: o commit que trouxe esta seção. Procedência pelo conteúdo, que
sobrevive a reescrita de histórico: sha256 de `src/pesquisa_nomes.py`
13f1e647d56c7073101c8b442b6cb37bb335bd327c053de7ea584909eed2304e e de
`scripts/pesquisa-nomes-dev.py`
ba8d045629c8f7ba69cb7d6ef46af1a8a22513f835b432e12ceb61236e24f3a2. Mudança
em qualquer um dos dois antes do TESTE exige novo commit deste protocolo.

Controle e método re-rodados juntos com a régua final (v4, quarto sem âncora
sai, faltante é erro), no commit do script do TESTE: os mesmos números da v3
(nenhum quarto do desenvolvimento ficou sem âncora).

**Por que este.** No desenvolvimento: +5 nomes certos (60 → 65 de 72), 0
inventados, S/D/I sem piora (767/1012/465 contra 772/1014/465). As
alternativas ou acertam menos, ou inventam senador (chaves mais frouxas), ou
pioram (confiança, lista por sessão), ou não têm matéria-prima (N-best), ou
custam erro geral (tirar o viés, viés da pauta). Ressalvas: o ganho vem de 5
trocas em 4 sessões; e a fonética quase empata com a grafia pura (4 de 5).

### 4.2 Métricas (régua v4, seção 5.1)

Por sessão, na mesma referência, para as duas configurações:

- **nomes certos** (posicional), com o denominador (ocorrências de
  `nome_parlamentar` na referência ancorada);
- **nomes inventados**, ao lado;
- **erro geral**: S, D e I separados, e WER = (S+D+I)/N.

O trecho da referência é fixo por quarto (âncora: a transcrição sem viés da
rotina) e o corte da hipótese corrigida vem da transcrição de base.

### 4.3 Unidade, teste e regra de decisão

A régua do TESTE está congelada em código. O script confere estes dois
valores antes de abrir e recusa se não baterem:

- sha256 de `scripts/pesquisa-nomes-teste.py`: 44b8ff829d4d51d84fddc921e4b2dbd4753a35b4e0254f45f8009867441a40fd
- sha256 de `src/pesquisa_nomes.py`: 13f1e647d56c7073101c8b442b6cb37bb335bd327c053de7ea584909eed2304e

Mudança em qualquer um antes da abertura exige novo commit deste protocolo.

- **Unidade: a sessão.** Quartos da mesma sessão não são independentes.
- **Nomes:** diferença pareada por sessão em nomes certos; **permutação
  exata de sinais, unilateral** (H1: o método acerta mais), α = 0,05
  (`permutacao_sinal_unilateral`). Unilateral porque a hipótese é direcional
  e o método, por construção, não mexe em nome já certo; o lado ruim é
  vigiado pelos vetos abaixo. Permutação e não Wilcoxon: as diferenças são
  contagens pequenas, com muitos zeros e empates.
- **Ganho de nomes:** diferença na taxa AGREGADA de nomes certos (soma dos
  nomes a mais sobre a soma do denominador), em pontos percentuais
  (`ganho_nomes_agregado`).
- **ΔWER: AGREGADO** — soma dos erros a mais (S+D+I) sobre a soma das
  palavras da referência, em pontos percentuais (`delta_wer_agregado`). É a
  mesma conta no resultado, no bootstrap e no poder simulado. IC95% percentil
  por bootstrap de SESSÕES, 10.000 reamostragens, semente 20261127.
- **Conferência posicional das trocas** (como o H1 do experimento 2b,
  `docs/PESQUISA.md`): todo nome que a troca pôs na transcrição é conferido
  pela posição no alinhamento com a referência (`conferir_trocas`): certa,
  errada, ou sem verificação (fora do trecho medido, relatada à parte). As
  substituições dentro dos trechos trocados são relatadas à parte.
- **Quarto faltante:** nas 5 sessões do sorteio, é ERRO (o script para).
  Nas 10 novas, sessão com quarto sem transcrição completa até o prazo da
  seção 3 sai inteira e é relatada. Nada é pulado em silêncio.
- **Quarto não ancorado** (nenhum bloco de 5 palavras iguais entre a
  transcrição fixa e a referência): sai das DUAS configurações e é contado.

**Regra de decisão (análise principal; todos os itens):**

1. p unilateral da permutação < 0,05;
2. ganho agregado de taxa de nomes certos ≥ X;
3. limite superior do IC95% do ΔWER agregado ≤ Y;
4. **veto de inventados:** em TODA sessão, nomes inventados do método ≤
   nomes inventados do controle;
5. **trocas erradas ≤ 5% das trocas verificáveis** (mesmo limite do 2b);
6. **S não piora e D não piora**, cada um separado, no agregado
   (Σ S do método ≤ Σ S do controle; idem D). I é relatado.

**"Não passa" quer dizer "sem evidência a favor do método", não "método
refutado".** Com poucas sessões, o teste pode não ter poder para ver um
efeito real (abaixo).

**Abertura única.** O script só roda com X e Y escritos neste protocolo como
número, com a flag `--sim-abrir-o-teste`, e grava antes de ler qualquer coisa
o marcador `dados/pesquisa/nomes-teste-aberto.json` (criação exclusiva: a
segunda rodada falha). A guarda de `src/pesquisa_nomes.py` continua recusando
o TESTE sem uma `Abertura`, que exige esse marcador. Resultado em
`dados/pesquisa/nomes-teste-resultado.json`; a conferência (10 sessões do
sorteio) vai ao lado e não decide.

**O marcador é commitado logo depois da abertura**, antes de qualquer leitura
do resultado: `git add dados/pesquisa/nomes-teste-aberto.json` e commit só
dele ("TESTE de nomes aberto"). Assim a abertura fica no histórico com data,
X, Y e os sha256 que rodaram.

**Se a rodada cair no meio** (erro, máquina desligada, sono): o marcador fica
e a segunda abertura falha, de propósito. Não se apaga o marcador nem se roda
de novo em silêncio. O que fazer:

1. commitar o marcador e o que houver de `nomes-teste-resultado.json`, com a
   mensagem dizendo onde caiu e o erro;
2. registrar a queda neste protocolo, com data, antes de qualquer nova
   tentativa;
3. só então rodar de novo com o MESMO código (mesmos sha256), apagando o
   marcador num commit próprio que cite o registro do item 2. Se o código
   precisar mudar para a rodada terminar, a mudança é descrita no protocolo e
   o resultado é relatado como de segunda abertura.

**Poder** (registrado no `.jsonl`, tentativa `poder-simulado`; sorteio com
reposição das 9 sessões do desenvolvimento do método congelado, com X = 3 pp
e Y = 0,1 pp como na proposta; "metade" = `efeito_a_metade`, cada nome a mais
sobrevive com probabilidade 1/2). Otimista: o efeito foi escolhido no
desenvolvimento, e os vetos 4 a 6 não entram (no desenvolvimento não
dispararam).

| sessões | efeito do desenvolvimento | efeito à metade |
|---|---|---|
| 5 | 1% | 0% |
| 10 | 49% | 7% |
| 13 | 76% | 21% |
| 15 | 87% | 32% |

Com as 5 de hoje, p < 0,05 exige as 5 sessões com ganho: a análise principal
praticamente não pode passar sem as sessões novas.

Fixados pelo pesquisador (Marco) em 28/11, com as condições deste protocolo, antes de qualquer
leitura do TESTE:

- **X = 3 pontos percentuais**
- **Y = 0,10 pontos percentuais**

## 5. Desenvolvimento (27/11)

Só as 9 sessões do DESENVOLVIMENTO (40 quartos). Nada do TESTE foi lido nem
rodado: `src/pesquisa_nomes.py` recusa a sessão de teste antes de abrir
qualquer arquivo (há teste com o arquivo de teste inexistente, para provar que
a recusa vem antes da leitura). Toda tentativa, inclusive as que falharam e as
medidas com régua errada, está em `dados/pesquisa/nomes-dev-tentativas.jsonl`
(uma linha por tentativa, com os números por sessão, as trocas feitas e o
estado do código). Nenhum modelo de linguagem reescreve texto em nenhuma
tentativa: toda troca é regra fonética ou de grafia, determinística, com o
original guardado.

### 5.1 A medida (definida antes do primeiro número)

- **Denominador de nomes:** ocorrência, na referência ancorada, de um
  `nome_parlamentar` do cadastro `cidades/senado.yaml` (81 senadores,
  normalizado, 4+ letras, do mais longo para o mais curto sem sobreposição).
  No desenvolvimento: **72 ocorrências** em 9 sessões (de 0 a 19 por sessão).
- **Nome certo:** ocorrência cujas palavras caem TODAS em trecho igual do
  alinhamento referência × hipótese. É posicional: a contagem antiga do
  benchmark (mínimo de ocorrências no quarto) aceitava o nome escrito em
  outro lugar.
- **Nome inventado:** `nome_parlamentar` na hipótese fora de trecho igual do
  alinhamento. É o candidato a erro tipo 1 criado pelo método; vai ao lado.
- **Erro geral:** S, D e I do alinhamento, separados; N = palavras da
  referência ancorada (19.577 palavras no desenvolvimento, régua v3).

**A régua foi consertada duas vezes no desenvolvimento, antes de escolher
método, e as duas grades antigas ficaram no registro (`medida` ausente = v1;
`v2-trecho-fixo`; `v3-corte-pela-base` é a que vale):**

1. *v1 → v2.* O recorte do benchmark é por hipótese: as âncoras saem da
   própria transcrição medida. Trocar um nome perto da borda movia a última
   âncora e o trecho da referência encolhia — num quarto, 450 palavras —
   e o WER "melhorava" 1 ponto sem mudar a escuta. Agora o trecho da
   referência é fixo por quarto, decidido pela transcrição sem viés da rotina,
   igual para todo método.
2. *v2 → v3.* Mesmo com o trecho da referência fixo, o corte da HIPÓTESE ainda
   saía dos blocos dela; num quarto com áudio e registro pouco alinhados
   (q3801434) uma troca de nome mudava o corte em 170 palavras. Para método de
   pós-processamento, o corte é decidido na transcrição de base e levado para
   a corrigida.

Os dois defeitos apareceram como ganho grande e barato de WER, que é
exatamente o sintoma de régua mexendo com o método. A lição vale para a
análise principal: **o trecho da referência e o corte não podem depender do
método medido.**

### 5.2 O que foi tentado (régua v3, mesmo código, todas re-rodadas juntas)

Linha de base (a): a configuração atual, `hotwords` com a lista que o YAML
monta (cabem 43 dos 81 nomes nos 223 tokens; o corte é alfabético) +
recuperação de lacunas sem viés. A resolução de nome do sistema
(`resolver_nome`, casamento aproximado) não reescreve o texto, então não muda
nome certo na transcrição.

Totais nas 9 sessões (72 nomes; S/D/I em palavras; Δ pareado contra (a), por
sessão; p = permutação de sinais exata bilateral sobre as sessões):

| tentativa | certos | inventados | WER | S | D | I | trocas | Δ certos por sessão | p | ΔWER médio (pp) |
|---|---|---|---|---|---|---|---|---|---|---|
| (a) hotwords + recuperação | 60/72 | 0 | 11,50% | 772 | 1014 | 465 | — | — | — | — |
| sem viés | 43/72 | 1 | 11,13% | 733 | 1046 | 400 | — | 0,−3,−3,−2,−2,0,−2,−5,0 | 0,031 | −0,87 |
| hotwords sem recuperação | 59/72 | 0 | 12,66% | 782 | 1234 | 463 | — | só −1 numa | 1,0 | +1,23 |
| hotwords da pauta + recuperação | 50/72 | 1 | 12,58% | 728 | 1301 | 433 | — | 0,−1,−2,−2,−2,0,−2,−1,0 | 0,031 | +1,36 |
| (b) chave sonora c/ vogais, lim. 0,85 | **65/72** | **0** | 11,46% | 767 | 1012 | 465 | 5 | 0,1,2,1,0,0,0,1,0 | 0,125 | −0,04 |
| (b) só grafia (Levenshtein), lim. 0,85 | 64/72 | 0 | 11,47% | 768 | 1012 | 465 | 4 | 0,1,2,1,0,0,0,0,0 | 0,25 | −0,04 |
| (b) Metaphone-pt_BR, lim. 0,75 | 65/72 | 4 | 11,50% | 771 | 1013 | 467 | 10 | igual à chave sonora | 0,125 | 0,00 |
| (b) esqueleto consonantal, lim. 0,75 | 67/72 | **26** | 11,68% | 799 | 1010 | 478 | 34 | +3 numa sessão | 0,125 | +0,22 |
| (b) Metaphone 0,75, nome de 1 palavra sem exigir tratamento | 65/72 | 19 | 11,57% | 785 | 1013 | 467 | 26 | — | 0,125 | +0,08 |
| (f) chave sonora 0,75, só troca com confiança < 0,9 | 62/72 | 0 | 11,49% | 770 | 1014 | 465 | 2 | — | 0,5 | −0,01 |
| (e) chave sonora 0,75, lista = oradores da sessão | 61/72 | 0 | 11,49% | 771 | 1014 | 465 | 1 | — | 1,0 | −0,01 |
| (e) chave sonora 0,75, lista = inscritos antes da sessão | 64/72 | 0 | 11,47% | 768 | 1013 | 465 | 4 | — | 0,25 | −0,03 |
| sem viés + chave sonora 0,85 | 55/72 | 1 | 11,06% | 721 | 1044 | 400 | 13 | — | 0,375 | −0,94 |

As grades completas (4 chaves × 3 limiares × 2 bases, confiança 0,5/0,7/0,9,
nome de uma palavra sempre/nunca/com tratamento, listas) estão no registro.

**Leitura.**

- **O viés dentro do decodificador é a alavanca grande, e cobra em erro geral.**
  Sem viés perde 17 nomes (p = 0,031, as 6 sessões com nome pioram) e ganha
  0,87 ponto de WER — com mais remoção (+32) e menos inserção (−65) e
  substituição (−39). A recuperação de lacunas é o que segura o `hotwords`:
  sem ela, +220 remoções. Repete o que `docs/PESQUISA.md` (0, 0b) já tinha.
- **(b) A recuperação pela chave acerta 5 nomes a mais sem inventar nenhum e
  sem mexer no erro geral.** As 5 trocas são de quatro senadores, um deles duas
  vezes. Todas certas na posição.
- **A fonética quase não acrescenta sobre a grafia.** Levenshtein na grafia
  pega 4 das 5; a chave sonora pega a quinta (um sobrenome com "n" no lugar de "ll"). Chave mais
  frouxa (esqueleto só de consoantes, Metaphone com limiar 0,75) acha mais
  nome certo (até 67) mas inventa senador: um prenome, "trazê-lo" e "Baitará"
  viraram, cada um, o nome de um senador. O esqueleto inventa 26. É o mesmo
  erro do experimento 2b (o prenome de uma convidada trocado pelo nome de um senador), em outra forma.
- **Exigir tratamento antes de nome de uma palavra continua necessário:** sem
  ele, 19 inventados.
- **(f) Limiar de confiança do decodificador piora.** Os nomes errados vêm com
  confiança alta (Marcos Duval a 0,998): o modelo erra seguro. Cortar por
  confiança < 0,9 tira 3 dos 5 acertos e não evita nada (não havia erro a
  evitar no limiar escolhido).
- **(e) Lista por sessão piora a recuperação.** Os oradores oficiais da sessão
  (pronunciamentos, publicados depois) e os inscritos antes da sessão (só 2
  das 9 sessões têm) deixam de fora quem é CITADO sem discursar. Presença
  oficial em dado aberto já baixado não existe para estas sessões (não há
  votação nominal nelas em `sf_votacoes.jsonl`).
- **Lista extraída da referência não foi usada em nenhuma tentativa.**

(c) e (d): ver 5.3.

### 5.3 Viés no decodificador: N melhores e peso

- **O faster-whisper 1.2.1 não devolve as N melhores hipóteses**, e nem o
  `hotwords` nem o `initial_prompt` têm peso: não existe parâmetro de
  intensidade do viés na API (nem no CTranslate2 por baixo, que só oferece
  `suppress_tokens`). O que dá para variar é o CONTEÚDO da lista. E
  `initial_prompt` com `condition_on_previous_text=False` não foi tentado: se
  anulam (o prompt é zerado a cada janela).
- O CTranslate2 devolve N hipóteses com `num_hypotheses`.
  `scripts/pesquisa-nomes-decodificar.py` embrulha o objeto dele para pedir
  5 hipóteses nas janelas de beam sem mudar a escolhida, e guarda as 5 de cada
  janela; `pesquisa_nomes.reordenar_nbest` troca só o trecho em que uma
  alternativa, a no máximo δ de pontuação da melhor, traz um nome da lista que
  a melhor não traz (ambíguo não troca). Teste de fumaça com o modelo `tiny`:
  funciona (janelas, N-best e janela de cada segmento gravados).
- **Resultado parcial (10 de 40 quartos re-decodificados).** A 1-melhor
  reproduz a transcrição da rotina palavra a palavra: pedir 5 hipóteses não
  muda a escolhida. Em 102 janelas, **nenhuma** alternativa traz nome do
  cadastro que a melhor não traga, e a reordenação (folga 0,02 a 0,3) fez 0
  trocas. O detector dispara em dado inventado (teste), então o zero é falta
  de diversidade do beam 5, não detector inerte. Com este decodificador, (c)
  não tem matéria-prima; os 30 quartos restantes não mudariam isso a menos
  que algum quarto tenha alternativas bem diferentes, e ficam pendentes.
- **Por que só 10 quartos.** A re-decodificação parecia travar (3 h num quarto
  de 245 s). Era a máquina dormindo na bateria: o processo congela e o relógio
  monotônico para, e por isso o primeiro tempo limite (`Popen.wait`) também
  não disparou. Agora o script só roda na tomada, sob `caffeinate -i`, com
  prazo e parada do ciclo em relógio de parede, e respeita a trava de item
  pesado da máquina. Tudo no registro.
- **(d) e (e) dentro do decodificador** (hotwords só com os oradores da
  sessão) **não foram rodados**: a máquina não esteve livre na tomada. O
  script já tem a configuração (`hotwords-oradores`). Pela medida de (e) na
  recuperação, a lista de oradores deixa de fora quem é citado sem discursar,
  e o esperado é perda de nome; fica sem evidência.
