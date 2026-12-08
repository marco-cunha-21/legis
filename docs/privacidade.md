# Dado pessoal

O Legis publica o que as casas legislativas já publicam. Parte disso é texto livre (ementas, discursos, tramitação) e às vezes traz dado de particular: CPF de microempreendedor dentro do nome empresarial numa ementa, telefone de gabinete num discurso, data de nascimento numa moção. Republicar o documento oficial não torna esse dado necessário para o leitor, então ele sai.

## O que é mascarado

`portal/gerador/limpar_pessoais.py` passa sobre todos os arquivos de dados do portal. As regras são as mesmas para todo arquivo:

| dado | regra | vira |
|---|---|---|
| CPF | 3-3-3-2 dígitos com ponto, espaço, hífen ou nada, só com dígito verificador válido | `[CPF omitido]` |
| RG | "RG" ou "R.G." seguido de 7 a 10 dígitos; RG funcional de policial (5 ou 6 dígitos) em moção oficial fica | `[RG omitido]` |
| telefone | com DDD em qualquer grafia comum; sem DDD só depois de palavra de contato (fone, tel., celular, whatsapp), porque sem ela a mesma grafia é número de processo | `[telefone omitido]` |
| e-mail | qualquer endereço | `[e-mail omitido]` |
| nascimento | "nascido em", "nasceu em", "no dia" seguido de data com dia: só a data sai; data anterior a 1900 e sujeito que é instituição ficam; na dúvida, mascara | `[data omitida]` |

Valor que é endereço web não é tocado. CNPJ não é dado pessoal e fica. Endereço residencial não tem regra segura (nome de rua é também o assunto de lei de denominação) e não é mascarado: com `--conferir`, os candidatos são listados para revisão humana.

`portal/api/src/pessoais.js` aplica as mesmas regras no serviço de correções. Os casos de teste ficam num lugar só (`tests/fixtures/pessoais/casos.json`, todos inventados) e `tests/test_pessoais_js.py` confere que Python e JavaScript dão a mesma saída para cada um.

## O portão antes de publicar

```bash
python portal/gerador/limpar_pessoais.py <pasta de dados do portal> --conferir
```

Não grava; conta o que acharia e sai com erro se achar algo mascarável. A atualização semanal roda essa conferência e não publica se ela falhar.

## O que não é publicado

Saúde, idade e nascimento de pessoa nomeada, matrícula funcional e número de casa de particular são tratados por uma camada de regras e por uma lista manual. Os dados que dependem delas não estão no repositório público: não há a lista de arquivos fora da publicação nem o teste que varre o dado real.

O tipo de licença ou de afastamento ligado à saúde ou à família (saúde, gestante, maternidade, paternidade, adoção) não sai por pessoa. A regra é uma só, em `legis/causa_pessoal.py`, e vale para o municipal (a ficha do vereador diz que o tipo foi omitido), para o Senado e para o pacote de dados. No Senado, a causa de saída do titular (cadeiras e `motivo_saida_titular` no pacote), os exercícios e as licenças da carreira dizem só "Licença" (ou "Afastamento", quando não é licença), e no voto de cada senador os códigos LS, LP, LG e LAP saem como LIC, licença sem o tipo. A licença particular entra junto porque as licenças do Senado são uma lista fechada: mantida, ela deixaria deduzir por exclusão o tipo das outras. Missão, representação, renúncia, falecimento e cargo no Executivo ficam como o Senado publica. As contagens por código oficial em `meta.codigos` são totais, sem pessoa.

Algumas câmaras lançam no SAPL o voto de cada vereador numa votação marcada como secreta (`tipo_votacao` 3): na coleta de 17/11/2026, 3 votações de uma câmara. A montagem da coleta, a cópia para o portal e o pacote de dados tiram esses votos: a votação secreta sai com o resultado e os totais publicados, sem nenhum voto individual.

## Opções desligadas por padrão

No coletor do TSE (`coleta/fontes_federais/tse.py`), duas ligações entre candidatura e parlamentar só acontecem quando pedidas na linha de comando:

- `--aceitar-troca-de-partido`: liga a candidatura de um parlamentar que concorreu por outro partido. Sem ela, partido diferente (fora a tabela de sucessores por fusão ou incorporação) não casa e vai para o relatório.
- `--aceitar-nome-civil-unico`: em ano sem CPF publicado (o TSE deixou de publicá-lo em 2024), liga pelo nome civil completo quando ele aparece uma única vez no arquivo nacional daquele ano, na mesma UF. Sem ela, esse ano não liga.

Doador e fornecedor pessoa física aparecem só em total: valor, número de doações e número de doadores distintos, sem nome nem CPF. Não há opção para publicar o nome. O CPF do candidato é lido só em memória para ligar as eleições e não é gravado em nenhum arquivo.

No coletor administrativo do Senado (`coleta/fontes_federais/senado_adm.py`), a remuneração individual de servidor não é baixada, embora a API a publique. A lista de servidores da lotação de cada gabinete é baixada só para contar: o arquivo gerado traz a quantidade e os cargos, sem nome de servidor, e a lista fica no cache da máquina de coleta, fora do pacote de dados e do portal.

## Limites

As regras usam padrões e listas de termos e podem deixar passar formas que não conhecem. Por isso existe o pedido de retirada, descrito em [../SECURITY.md](../SECURITY.md): o trecho sai do portal e do pacote seguinte, e a regra que falhou ganha um teste com um caso inventado do mesmo tipo.

Este repositório não contém dado pessoal real de particular. Ele contém nomes de agentes públicos: `dados/cidades/` é o cadastro de parlamentares com mandato (vereadores de algumas câmaras, deputados federais e senadores: nome parlamentar, nome civil e cargo), porque atribuir fala exige a lista fechada de quem pode falar. Os testes usam valores inventados: os CPFs de exemplo listados em `scripts/verificar_publico.py` (`CPF_EXEMPLO`) e endereços em domínios de exemplo. `tests/test_verificar_publico.py` falha se aparecer CPF com dígito verificador válido fora dessa lista, ou e-mail fora desses domínios.
