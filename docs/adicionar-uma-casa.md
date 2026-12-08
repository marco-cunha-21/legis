# Adicionar uma casa

Uma casa nova é um arquivo `dados/cidades/<slug>.yaml`. Nada muda em `legis/`.

## O que rodar

```bash
python -m legis.censo resumir                                   # o que o censo já sabe dos municípios
python -m legis.novo_cadastro gerar Ipameri --uf GO --sem-site   # gera dados/cidades/ipameri.yaml e a fila humana
python -m legis.novo_cadastro conferir ipameri --contra site     # mede contra a página da câmara
cat dados/cadastro/ipameri/fila-humana.md                        # o que o gerador se recusou a decidir
```

Pré-requisito: o arquivo de candidaturas do TSE em `dados/tse/consulta_cand_2024_<UF>.csv` (ou o consolidado `_BRASIL`). O portal do TSE bloqueia acesso programático, então o arquivo é baixado pelo navegador, uma vez por UF.

## De onde vem cada campo

| campo | fonte | motivo |
|---|---|---|
| `nome_parlamentar` (nome de urna) | TSE | registro de 2024; medido em 50 vereadores de 2 cidades, 100% de casamento e nenhum par trocado |
| `nome_civil` | TSE | a ata traz nome civil transcrito de ouvido e erra uma letra em 3 de 13 |
| `partido` | TSE | filiação do pleito; troca posterior não aparece |
| `variacoes` | SAPL e site da câmara, quando divergem do TSE | a grafia perdedora fica indexada, porque o reconhecimento de fala pode escrever qualquer uma |
| `mandato` | TSE | o período é lei; o número da legislatura nenhuma fonte traz |
| `toponimos` | IBGE (distritos) | única toponímia independente de qualquer transcrição |
| `ritual` | semente | união das fórmulas medidas em Goiânia e Itaperuna; não é afirmação sobre a casa nova |
| `vocabulario_extra` | nenhuma, fica vazio | semear termo alheio à sessão degrada a transcrição |
| `cargos` da Mesa | nenhuma, fica vazio | nenhuma fonte automática usada aqui os traz |

Cada campo sai com um bloco `fontes:` (URL, arquivo e sha256). O YAML gerado tem `procedencia_obrigatoria: true`: campo preenchido sem fonte reprova a validação e o arquivo não carrega.

## A fila humana

O gerador só manda para a fila o que se recusou a decidir: divergência de nome de urna entre fontes, registro ativo no SAPL que o TSE lista como suplente, eleito que a página da câmara não confirma, nome de urna repetido entre dois eleitos, forma da página que nenhuma fonte conhece, e sempre o rito não verificado e o vocabulário vazio. Em Ipameri (GO) foram 5 itens para 11 vereadores.

## Gerar sem o site

A página de composição da câmara é a melhor fonte de composição e a única independente para medir. Não dá para usar as duas coisas: gerar com o site e conferir contra o site mede a entrada contra ela mesma. Por isso `gerar --sem-site` produz o cadastro que pode ser medido, e `conferir --contra site` recusa rodar se o YAML declarar a fonte `site`. Depois de medir, gerar de novo com o site melhora o cadastro e gasta a medição.

## O que saiu em Ipameri

Gerado de TSE e SAPL, medido contra a página da própria câmara: 10 de 11 vereadores confirmados no regime estrito (teto, uma casa: o extrator foi ajustado olhando esta página), zero pares trocados, zero ambiguidades não resolvidas, zero campos sem fonte. Os zeros de par trocado e de ambiguidade não são teto: são propriedade do casamento por lista fechada com veto, e o detector de ambiguidade tem controle positivo em o teste do gerador (no repositório de trabalho).

## Rito e áudio

O bloco `ritual:` é expressão regular sobre o texto reconhecido. Casar bem na saída do reconhecimento não prova que o rito existe, porque o modelo conhece as fórmulas e pode completá-las. A confirmação é contra referência humana; até alguém ouvir uma sessão da casa, a linha "ritual não verificado" fica na fila.

`ingestao:` diz de onde vem o áudio: canal do YouTube ou arquivo publicado pela própria câmara (`fonte: casa`, baixado por `legis/ingestao_casa.py`, uma sessão por vez, com pausa e `robots.txt`).
