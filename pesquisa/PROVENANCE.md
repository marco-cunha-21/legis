# Procedência

O histórico público deste repositório começa num commit único, com a data da publicação. O histórico de trabalho anterior, de 17/08/2026 a 23/11/2026, está no bundle descrito abaixo, que vai até essa data. O que mudou depois do fim do bundle e antes da publicação não tem histórico próprio publicado: está descrito em [../CHANGELOG.md](../CHANGELOG.md), na versão 0.1.0. Mudanças posteriores à publicação ficam no histórico do repositório e no CHANGELOG.

## O histórico anterior

O histórico anterior está guardado num arquivo `git bundle`:

| | |
|---|---|
| arquivo | `main.bundle` |
| sha256 | `2d891faf235549a87953ede22432c1e724e2eafcdea81325ab0234bb5c8b6c03` |
| tamanho | 14.159.225 bytes |
| criado em | 23/11/2026, 02:50 (horário de Brasília) |
| conteúdo | ramo `main` (534 commits), do primeiro commit em 17/08/2026 ao último em 23/11/2026 |

O bundle não é publicado: ele contém o histórico de trabalho inteiro, inclusive arquivos que ficaram de fora deste repositório por terem dado pessoal ou por serem notas internas. Ele pode ser mostrado a um avaliador que peça. Quem o receber confere assim:

```bash
sha256sum main.bundle                      # tem de dar o valor acima
git bundle verify main.bundle
git clone main.bundle antigo && cd antigo
git log --format='%ci %s' | grep '2026-11-10 19:09'   # o pré-registro do experimento 3, pela data e hora da tabela
# com o commit achado: git show <commit>:docs/PESQUISA.md | sha256sum   (tem de dar o sha256 da tabela)
```

O sha256 identifica este arquivo exato. Um bundle gerado de novo, mesmo do mesmo histórico, dá outro valor; por isso o arquivo original tem de ser guardado como está.

## Ordem entre pré-registro e resultado

Os protocolos de `protocolos/` existiam no histórico anterior como `docs/PESQUISA.md` e `docs/protocolo-diarizacao-aberta.md`. A tabela dá, para cada evento, a data e hora gravadas no commit e, quando o commit traz o texto do protocolo, o sha256 do arquivo naquele commit.

| evento | data e hora do commit | sha256 do arquivo no commit |
|---|---|---|
| diarização: protocolo pré-registrado | 07/10/2026 11:46:42 UTC | `c2a339c0d37d560e480a5363c5e512674e706e3b767dd6140e0dc8cec5b2a453` |
| diarização: emenda 1 e limiar 0,229172 congelado | 07/10/2026 11:53:51 UTC | |
| diarização: medição da R2 (campo `quando` do resultado) | 07/10/2026 11:54:31 UTC | `resultados/itaperuna/diarizacao-aberta-r2.json` |
| diarização: resultado da R2 | 07/10/2026 11:56:39 UTC | |
| diarização: auditoria | 07/10/2026 12:18:02 UTC | |
| diarização: emenda 2 pré-registrada | 08/10/2026 12:40:25 UTC | `2c901610457a2487c723f1d1e81e918a44f7abb8b0708d9782778e9484e46a81` |
| diarização: medição da emenda 2 (campo `quando`) | 09/10/2026 06:01:09 UTC | `resultados/itaperuna/comparacao-codificadores.json` |
| pesquisa: protocolo aberto, com o experimento 0 e o resultado dele | 06/11/2026 07:19:31 -03 | `7b8c973b3e136d9399cb6384fd80310841cf891b90f12e2965ea066512217f6a` |
| experimento 1 pré-registrado | 07/11/2026 10:35:55 -03 | `94a3df7695adb6c8bf00d4f7f02cceefd7e2be5a5663f6d6fef7b38083f17ed5` |
| experimento 0b: hipótese e resultado | 08/11/2026 21:05:54 -03 | |
| experimento 2: resultado | 08/11/2026 21:41:33 -03 | |
| experimento 2b pré-registrado, regra congelada | 08/11/2026 22:38:19 -03 | `5a9dcbca6c6f2ab967c5ebd97acde8356bc9fc5a6034def84c3b5f2695af0685` |
| experimento 2b: resultado | 09/11/2026 20:18:48 -03 | |
| experimento 3 pré-registrado | 10/11/2026 19:09:19 -03 | `a87eb192abd26f7e69adfddc82377e4d971ef0aa0fa991e2e124b96341cf5e26` |
| experimento 3: L congelado no desenvolvimento | 10/11/2026 19:10:22 -03 | |
| experimento 3: resultado do teste | 10/11/2026 19:10:58 -03 | |


## O que essa ordem prova e o que não prova

A ordem dos commits prova que o texto do protocolo estava no histórico antes do commit do resultado. Não prova quando o número foi calculado nem que ele não foi visto antes do commit do protocolo.

Onde há mais do que a ordem dos commits:

- Diarização: os arquivos de resultado gravam a hora da medição (`quando`). A R2 foi medida 40 segundos depois do commit que congelou o limiar e 8 minutos depois do protocolo; a emenda 2 foi medida 17 horas depois do commit dela.
- Experimento 2b: o resultado veio cerca de 22 horas depois do pré-registro, e o protocolo registra que a amostra ainda não tinha sido transcrita.

Onde há só a ordem:

- Experimento 3: pré-registro, desenvolvimento e teste foram commitados em menos de dois minutos. O commit mostra a sequência, não o intervalo entre escrever o critério e rodar o teste.
- Experimento 0 e 0b: hipótese e resultado entraram no mesmo commit. A ordem entre eles não pode ser mostrada pelo histórico, e esses resultados devem ser lidos como exploratórios.
- Experimento 2: medido no conjunto de teste com uma regra parcialmente escrita depois de ver esse conjunto, como está registrado na ficha do experimento. Não é resultado em dado não visto.

Depois do fim do bundle:

- Experimento 1: o critério numérico (26/11/2026), o desenvolvimento, a abertura do teste e o teste (26 e 27/11/2026) são posteriores a 23/11/2026, e o histórico que mostra a ordem entre eles não é publicado. Os arquivos de resultado gravam a hora da abertura (`aberto_em`) e da geração (`gerado_em`), o sha256 do arquivo de parâmetros e os valores aplicados; daqui se confere a coerência entre eles, não a hora em que o critério foi escrito. A tabela da ordem está na [ficha do experimento](experimentos/alinhamento-forcado/README.md).
- Recuperação de nomes depois da decodificação: protocolo, desenvolvimento, congelamento, abertura e resultado são todos posteriores a 23/11/2026, e o histórico que mostra a ordem entre eles não é publicado (os commits dele levam o e-mail privado do autor, e por isso nem ele nem um bundle dele vão a público). Abaixo, uma linha por evento, com a data e hora do commit nesse histórico e o sha256 do conteúdo do arquivo naquele commit. O sha256 identifica o conteúdo, e quem receber o histórico confere cada um com `git show <commit>:<arquivo> | sha256sum`; daqui se confere que o marcador e o resultado publicados são os da tabela e que o sha256 do script e do módulo gravado no marcador é o escrito no protocolo, não a hora em que cada coisa foi escrita.

| evento | data e hora | arquivo | sha256 do conteúdo |
|---|---|---|---|
| partição sorteada | 26/11/2026 11:35:41 -03 | partição das sessões | `50b64bb65ed635d9dc4a839f4c3aa58412fd50e1220009da8cc701a6a0698fd0` |
| protocolo aberto: que sessões entram em cada análise | 26/11/2026 12:24:35 -03 | protocolo | `350d21f1d1d90184a8f3abfb9218364e201caec34f0177b49c5310491332a4fe` |
| método congelado | 28/11/2026 12:05:18 -03 | protocolo | `97762593b7788d5a3e15963a5cd9c9f93fb928967e13cc4f42c9f7f5644076cd` |
| módulo do método, na versão que rodou: a troca, a medida e o alinhamento não mudaram desde o congelamento; entraram a guarda da abertura e as funções da regra de decisão | 28/11/2026 12:13:20 -03 | módulo | `13f1e647d56c7073101c8b442b6cb37bb335bd327c053de7ea584909eed2304e` |
| protocolo com a regra de decisão, os vetos e o sha256 do módulo novo | 28/11/2026 12:13:56 -03 | protocolo | `b5d6d2c61c95e0c5966ed20f9dbb52b0b38449f65ab99ea291d60185af841dcb` |
| script do teste, na versão que rodou | 28/11/2026 12:16:43 -03 | script | `44b8ff829d4d51d84fddc921e4b2dbd4753a35b4e0254f45f8009867441a40fd` |
| X = 3 pp e Y = 0,10 pp fixados | 28/11/2026 12:22:51 -03 | protocolo ([protocolos/nomes.md](protocolos/nomes.md) é cópia dele, com as diferenças de forma ditas no topo) | `e497d5155f1b54dec876c5da901bb23b31269a90a622b5fddfbf3da6fe20c075` |
| partição re-rodada com as 10 sessões novas | 29/11/2026 08:47:33 -03 | partição das sessões | `706a2c181cde3b25bbfabe22e444d7f9f8eef94dd323e47b178e022715cbddaa` |
| abertura única (`aberto_em`, gravado no marcador, não num commit) | 30/11/2026 19:02:40 UTC | `resultados/senado/nomes-teste-aberto.json` | `5fd47356167da18d7162069a88b1cfc92eae3caa5fa834372c47b9dcec793f66` |
| marcador commitado (desvio: o protocolo pedia logo depois da abertura) | 03/12/2026 13:05:39 -03 | `resultados/senado/nomes-teste-aberto.json` | `5fd47356167da18d7162069a88b1cfc92eae3caa5fa834372c47b9dcec793f66` |
| resultado commitado | 03/12/2026 13:05:39 -03 | `resultados/senado/nomes-teste-resultado.json` | `9b80168c7b10892a6bf06efe3766ccba36accb4670245086ec664c9647cd7dc2` |
| relatório do resultado | 03/12/2026 13:05:58 -03 | relatório | |
| relatório corrigido: a conferência repete 5 sessões da principal e não é informativa (correção do texto; o resultado não mudou) | 04/12/2026 | relatório | |

O que essa ordem não prova: entre a abertura (30/11) e o commit do marcador (03/12) não há registro externo, e o desvio está descrito na [ficha](experimentos/nomes-pos-decodificacao/README.md).

## Identificadores antigos que aparecem no código

`pesquisa/scripts/medir_diarizacao_aberta.py`, `pesquisa/scripts/reproduzir_diarizacao_aberta.py` e `resultados/itaperuna/diarizacao-aberta-r2.json` citam dois identificadores de commit, o do protocolo e o do limiar congelado, que não existem no bundle. A explicação mais provável é que sejam da cópia de trabalho onde a R2 foi medida, cujos commits entraram no repositório principal com outro identificador; essa cópia não foi guardada. No bundle, os commits equivalentes são o do protocolo pré-registrado da diarização e o da emenda 1 com o limiar congelado, as duas primeiras linhas da tabela acima. O resultado gravado não foi alterado para trocar o identificador, porque o arquivo é o que a medição produziu e o sha256 dele está em `resultados/SHA256SUMS`.
