# Invariantes

Regras que valem para todo o código. Um pull request que quebra uma delas é recusado, mesmo que melhore um número.

## Atribuição

1. Lista fechada. O falante é sempre um id do cadastro da casa ou `desconhecido`. Nenhuma função devolve nome livre vindo do reconhecimento de fala.
2. Dois escopos. `resolver_falante(texto, data)` considera só quem tinha mandato vigente na data; `resolver_mencao(texto, data)` inclui ex-parlamentares, executivo e servidores. Ex-vereador citado é menção legítima e falante impossível.
3. Ambiguidade é vetada, não desempatada. Forma disputada por duas pessoas devolve `None`. O veto acontece no momento do casamento, não na construção do índice, porque o que sai do índice volta pela busca aproximada.
4. A transcrição é ponteiro, não verdade. Todo trecho publicado leva o link para o segundo do vídeo.
5. Procedência viaja com o dado. Cada segmento registra como o falante foi identificado (`ritual`, `voz`, `propagado` ou `desconhecido`), no JSON e não só na interface.
6. Conflito nunca se resolve em silêncio. Rito discordando de voz vira `conflito: true` e fila de revisão.
7. Nada de baixa confiança é descartado. Marca-se e mostra-se.
8. O original é preservado byte a byte, com sha256. O wav 16 kHz é derivado e descartável (`garantir_wav()` o regenera idêntico).

## Tipos de erro de atribuição

| tipo | o que é | alvo |
|---|---|---|
| 1 | fala de A atribuída a B | zero |
| 2 | fala atribuída a quem não estava na sessão | zero |
| 3 | `desconhecido` que poderia ser conhecido | tolerado |

Os tipos não se somam numa métrica só. A assimetria é de custo de reparo: cobertura perdida se recupera reprocessando o áudio guardado; atribuição errada já foi publicada e lida. Trocar tipo 1 por tipo 3 é sempre aceitável.

## O que não se faz

- Usar modelo de linguagem para limpar, reescrever ou corrigir transcrição antes de publicar. A reescrita fluente é onde a invenção entra sem deixar rastro.
- Comparar configurações de reconhecimento só pelo WER agregado. Remoções e substituições vão separadas, porque um viés pode subir as remoções de 17 para 96 e baixar as substituições, apagando palavras sem que o WER mostre.
- Publicar fala com procedência `propagado` ou `desconhecido`.
- Alterar a referência humana (o padrão-ouro) durante uma comparação. Correção é permitida antes, registrada com data e motivo.
- Combinar `initial_prompt` com `condition_on_previous_text=False` no faster-whisper: o prompt é zerado a cada janela de 30 s e só condiciona o começo do áudio.
- Gravar impressão vocal a partir de um único anúncio. Exige dois anúncios concordantes (`MINIMO_APOIOS`).
- Tratar como anunciado um nome que aparece antes da fórmula do rito.
- Comparar uma configuração re-rodada contra um número escrito em documento. A comparação é sempre entre duas rodadas no mesmo commit.

## Medição

- Separar o que foi medido, o que foi estimado e o que está sem evidência. "0 de 8" sem referência válida é sem evidência.
- Lista extraída da referência e medida contra ela é vazamento, mesmo sem tocar na referência. O ganho vira teto, nunca estimativa.
- Nenhum zero é aceito sem controle positivo. Um detector que nunca disparou não foi verificado. Antes de reportar zero, mostra-se o caso em que ele dispara.
- Documento aponta para a mudança, não para o hash de commit; sha256 de conteúdo, ao contrário, é procedência e deve ser citado.
- Nenhum processo automático tem acesso de escrita à referência humana.

## Replicação

Casa nova é um arquivo em `dados/cidades/<slug>.yaml`, com zero linhas em `legis/`. Se uma casa nova exigir mudança em `legis/`, é defeito de arquitetura a corrigir na origem. Tudo o que varia por casa (cadastro, fórmulas do rito, cliente de ingestão, vocabulário) vive no YAML.
