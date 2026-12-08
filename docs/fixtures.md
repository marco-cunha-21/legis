# Inventário das fixtures

Decisão de 28/11/2026, para a v0.1: o repositório público não tem nenhuma fixture derivada de documento real que toque
pessoa individual. Transformar documento real (cifrar nome, deslocar data, trocar palavra) não funciona: sempre sobra
um campo, uma combinação ou uma relação que leva de volta à pessoa, e editar texto real é pôr na boca de alguém o que
ele não disse.

A única fixture é da classe A, conferida por `tests/test_fixtures_inventario.py`: gerada do zero por
`scripts/gerar_fixtures.py`, que o teste roda numa pasta vazia para comparar o sha256.

O código de teste (`tests/*.py`) também é conferido por `tests/test_fixtures_inventario.py`: nenhum nome dos cadastros
reais (`dados/cidades/*.yaml`) a até duas linhas de licença, afastamento, ausência, falta, presença, justificativa,
saúde, família, morte, código de licença ou código de pessoa. Essa conferência é a de contexto sensível; a de nome em
qualquer contexto é a regra de nomes, abaixo, e vale para teste também: nenhum nome real, de parlamentar ou não.

| fixture | classe | gerador ou justificativa |
|---|---|---|
| `pessoais/casos.json` | A | gerada por `scripts/gerar_fixtures.py` |

## Testes que dependem de documento real ficam no repositório de trabalho

Decisão de 30/11/2026: todo teste ou fixture cujo texto tenha origem num documento real (ata, tramitação, resposta de
API, página, planilha, PDF, nota taquigráfica, fala) saiu do repositório público, junto com o teste. Trocar nome,
número ou data não basta: a forma do documento continua sendo a do documento. Esses testes ficam no repositório de
trabalho, onde rodam contra os documentos reais. Um teste só volta ao público se for reescrito do zero, sem olhar o
original, e se isso for trivial.

Saíram, inteiros, os arquivos `tests/test_<nome>.py` abaixo (os leitores de documento das fontes federais, estaduais e
municipais, e os testes de regra que usavam registros dessas fontes):

pec, tramitacao_camara_objeto, tramitacao_municipal, indices_camara, indices_camara_extra, indices_senado,
indices_senado_extra, indices_api_estaduais, indices_assembleias_api, indices_assembleias_html, indices_assembleias_sp,
indices_documentos_ma, indices_documentos_ms, indices_documentos_mt, indices_documentos_pa, portal_api_estadual, senado,
congresso, portal, benchmark_senado, atribuicao_senado, discursos_orador, ceap_privacidade, fidelidade, historico,
fontes_federais_tse, fontes_federais_emendas, fontes_federais_senado, cadastros, ordem_do_dia, lei_viral,
complementar_proposicoes, portal_mudou_municipal, portal_mudou_federal, causa_pessoal, derivar_perfil_extra,
derivar_indices_leves, amostra_senado, eco_vies, vocabulario_sessao, votos_municipais_coleta, mandato_vereadores,
pautas, portal_fidelidade_partidos, cadeiras_suplente, senado_votos_dedup, voto_secreto, uruguaiana_ritual,
correcao_lexica, gabarito, novo_cadastro, temas_federais, indices_sapl, sapl, cobertura, comissoes_portal.

Saíram também as fixtures reais sem pessoa individual que restavam (`cobertura_senado.json`, `comissoes/`,
`fidelidade/`), as fixtures geradas da Câmara (`indices_camara/`), que só serviam a testes que saíram, e, dentro de
arquivos que ficaram, testes isolados: em `test_procedencia.py` (entrega por cargo, rótulo de referência humana,
vocativos, preposição engolida pelo reconhecimento), `test_escopos.py` (topônimo com primeiro nome), `test_partido_atual.py` (status e histórico discordando),
`test_indices_documentos_comum.py` (robots da ALMT) e `test_scripts_sem_efeito_na_importacao.py` (o script do portal
antigo).

O que o público ainda testa, e com quê: a lógica do sistema (cadastro, escopos, resolução de nome, procedência,
diarização, avaliação, alinhamento, site da pesquisa, rede, ingestão, limpeza de dado pessoal, verificadores), com
cadastros de exemplo gerados do zero (`scripts/gerar_cadastros_teste.py`) e dados montados dentro de cada teste.


## Regra de nomes (versão final, 28/11/2026)

**Proibido:** nome de pessoa real, em qualquer forma (nome completo, nome de uma palavra só, sobrenome, apelido
parlamentar, grafia variante, nome quebrado entre duas linhas), em código, comentário, docstring, teste, fixture,
`tests/cadastros/` e doc. Também proibido: o código real de uma pessoa real (`CodigoParlamentar`, id da Câmara, id de
assembleia ou de câmara municipal) por trás de um nome inventado, e combinação de campos (casa, código, cargo, datas,
partido) que aponte para alguém.

**Onde nome real pode aparecer, e só aí:**

1. em `dados/` (inclusive `dados/cidades/`, o cadastro de agentes públicos com mandato) e em `pesquisa/resultados/`,
   como saída não editada;
2. em topônimo: nome de logradouro, distrito ou equipamento público (rua, escola, praça) usado como lugar;
3. em lista de palavras sem contexto, como `coleta/ceap/prenomes.txt` (prenomes usados por cinco candidatos ou mais
   no TSE), sem apelido, prenome raro ou sobrenome que identifique a pessoa sozinho;
4. na citação de autoria do dono do repositório, no README, no `CITATION.cff`, na `LICENSE` e no `pyproject.toml`;
5. em citação bibliográfica (autor de artigo, livro ou projeto citado como fonte), em `pesquisa/relacionados.md` e nas
   referências das fichas de experimento; o projeto é citado pelo nome e pelo endereço dele, não pela conta de quem o
   mantém.

Contexto sensível (licença, ausência, presença, saúde, família, morte) nunca, nem em topônimo.

Onde um teste dependia de grafia real e não dava para trocar por nome inventado sem perder o que ele testa, o teste
sai; texto real não é editado para esconder nome. Os testes que usavam fala real ou texto oficial com o nome trocado
saíram (ver "Testes que dependem de documento real ficam no repositório de trabalho").

Os testes de atribuição, diarização, procedência, avaliação e sítio usam
cadastros fictícios em `tests/cadastros/`, de cinco casas inventadas (`vila-exemplo`, `porto-exemplo`, `colina-exemplo`,
`campo-exemplo` e `senado-exemplo`, UF `ZZ`). Eles são gerados do zero por `scripts/gerar_cadastros_teste.py` com
semente fixa: o gerador não lê arquivo nenhum, nem cadastro real nem base cifrada, e parte só de listas escritas nele
(sílabas, títulos, sufixos, partículas, cargos, regras de anúncio genéricas). Ele sorteia quantas pessoas cada casa tem,
os nomes (sílabas com final que nome brasileiro quase nunca tem), quem tem título e qual, os cargos da Mesa e as datas,
os partidos (`PARTIDO A`...), as fontes de procedência e, no Senado de exemplo, os códigos (a sequência fixa 990880,
990881...). Cada casa garante ao menos um caso de cada forma que os testes exercitam (prenome repetido, nome de uma
palavra só, partícula, sufixo, título abreviável, grafia difícil), mas quem cai em cada forma é sorteado; os testes
perguntam ao cadastro gerado (`tests/cadastro_gerado.py`) e não supõem nome nenhum. Os topônimos do cabeçalho são
inventados. `tests/test_cadastros_teste.py` roda o gerador numa pasta vazia e compara byte a byte.

Id inventado sai de uma sequência fixa e sem relação com id real (990880, 990881..., na ordem em que aparece no teste),
nunca de um id real com prefixo, deslocamento ou cifra.

A conferência é `tests/test_sem_nome_real.py`. Ele lê, do arquivo em `LEGIS_NOMES_REAIS`, uma lista de sha256 com
oito partes, montada a partir de todos os campos de nome dos cadastros reais do repositório de trabalho (nome
parlamentar, nome civil, variações, apelidos, valores das fontes; Câmara, Senado, assembleias, câmaras municipais,
eleitos de 2024 no TSE e quem votou na Câmara e no Senado):

- nomes completos, com as subsequências de duas a seis palavras e o par prenome + sobrenome;
- palavras de nome com quatro letras ou mais que não são palavra comum do português, prenome muito comum nem
  sobrenome muito comum (Silva, Santos, Costa...). Prenome muito comum sozinho fica de fora; o par com o sobrenome entra;
- códigos reais de quatro dígitos ou mais (o de quatro dígitos só conta em linha com palavra de pessoa, e ano de 1900
  a 2099 fica de fora);
- prenomes em uso, os únicos que lista de palavras pode ter.
- ids reais por casa, curtos inclusive;
- a chave sonora de cada palavra de nome, para a grafia próxima;
- prenomes raros (1 a 299 candidatos), que junto de cargo são nome de gente;
- palavras comuns, que a conferência de grafia próxima não acusa.

O texto é normalizado antes da busca (caixa, acento, quebra de linha, camelCase e escape de URL), e o teste roda tanto
sobre `git ls-files` quanto sobre a árvore de `git archive`, fora de um repositório git. Ele só pula quando a
variável não existe; com a variável apontando para arquivo que não existe, falha. As exceções (topônimo, palavra de
código que coincide com nome, número que coincide com código) ficam no próprio teste, uma por arquivo, em sha256 e
com o motivo escrito. A lista não vai para o público, porque sha256 sem sal de nome se reverte por dicionário.

Também entra na lista a forma colada sem espaço de cada nome de duas ou três palavras (`fulanoexemplo`, como em handle
ou URL), e um suplemento escrito à mão com figuras públicas que não estão em cadastro de casa legislativa (presidentes e
vice-presidentes da República desde 1985, ministros recentes do STF, presidentes das duas casas) e com deputados
estaduais de casas sem cadastro achados na leitura.

A segunda conferência do mesmo teste é a de id curto: em teste e fixture, um id em posição de id de pessoa (`"id": n`,
`P(n, ...)`, `/parlamentar/n`, `CodigoParlamentar`) na mesma linha de um nome de pessoa não pode existir na fonte real
que o arquivo usa (o SAPL e o cadastro da assembleia que ele cita, a câmara municipal cujo código IBGE está na linha, o
Senado quando a linha fala de senador). A lista guarda, por casa, o sha256 de todos os ids reais, curtos inclusive.

A terceira conferência é a de grafia variante: prenome em uso por poucos (1 a 299 candidatos no TSE) logo antes ou
logo depois de vereador(a), senador(a) ou deputado(a), mesmo fora do cadastro; e palavra com maiúscula cuja chave
sonora (`legis/correcao_lexica.chave`) é a de uma palavra de nome do cadastro, ou, em chave de oito letras ou mais,
difere dela por uma letra. A quarta é a de id em link de perfil de assembleia, em qualquer arquivo. A quinta é a de id derivado: número que,
trocado só o primeiro dígito, cai num código da Câmara ou do Senado (em qualquer linha quando começa por 9; em linha
de pessoa ou de id nos outros casos), e número de 4 ou 5 dígitos começado por 9 cujo resto é código real.

O texto é normalizado antes de cada conferência: escape de URL, entidade HTML e escape JSON decodificados, forma de
compatibilidade (NFKC: largura cheia, ligaduras), caractere invisível (largura zero, hífen invisível) tirado,
homóglifo cirílico e grego trocado pela letra latina, letras soltas separadas por ponto ("F.u.l.a.n.o") juntadas,
palavra hifenizada na quebra de linha juntada. Arquivo em UTF-16
(pelo BOM ou pelo padrão de NUL) é lido; arquivo com NUL no meio é lido sem os NUL; só imagem, fonte, áudio, PDF e
compactado ficam de fora, e deles se confere o nome. O nome de todo arquivo é conferido também. Cada disfarce tem
controle positivo em `tests/test_sem_nome_real.py`.

Limites, que o teste não pega e a leitura humana tem de pegar:

- figura pública ou pessoa privada fora de qualquer cadastro e fora do suplemento (deputado estadual de casa sem
  cadastro, secretário, ministro de Estado, juiz, servidor, cidadão citado em ata);
- eleito do TSE cujo nome só tem prenome e sobrenome comuns ("José da Silva"): o nome inteiro de cadastro entra, mas
  as subsequências genéricas e os nomes só do TSE com todas as palavras comuns ficam de fora, para não acusar todo nome
  inventado no formato;
- nome parlamentar curto feito de título mais uma palavra comum ou de prenome comum ("Dr. Paulo", "Pastor João"):
  título e prenome muito comum não são palavra de nome, então a forma curta só é achada se a outra palavra for rara;
- nome colado em URL ou handle quando tem mais de três palavras, ou quando é abreviado ou misturado com outra coisa
  (`@fulanoex2026`); a forma colada só existe para nomes inteiros de duas ou três palavras;
- grafia variante de chave curta (menos de oito letras) com uma letra de diferença (a grafia com a mesma chave sonora é
  achada; a com uma letra a mais ou a menos, não): a regra com uma letra de diferença em chave curta dava mais de mil falsos
  positivos em nomes inventados e verbos, e as ocorrências foram lidas à mão uma vez, não ficam conferidas;
- prenome comum junto de cargo ou de tratamento ("vereador" ou "senador" seguido de um prenome muito comum): prenome
  usado por 300 candidatos ou mais não identifica sozinho e não é conferido; "presidente" e "ministro" não contam como
  cargo;
- id derivado por deslocamento constante qualquer: toda sequência fixa (990880, 990881...) cai em algum id real
  denso da Câmara com algum deslocamento, então só a troca do primeiro dígito e o prefixo 9 são conferidos; e id curto
  de assembleia ou de câmara municipal derivado de id real (quase todo número pequeno é id de alguma casa) não é
  conferido fora da regra de id junto de nome;
- homóglifo fora do mapa (só os cirílicos e gregos mais comuns) e nome escrito com letra trocada por número;
- nome codificado (Base64, hexadecimal, ROT13, compactado dentro de texto) ou cifrado de qualquer forma: só os escapes
  listados acima são decodificados;
- nome escrito de trás para frente, com as letras embaralhadas ou separadas por outro caractere que não o ponto;
- combinação de campos que aponta para alguém sem nome nenhum (cargo, partido, UF, data e número de documento
  verdadeiros juntos): nada disso é conferido, e a leitura humana é a única barreira;
- código de quatro dígitos sem palavra de pessoa na linha e código de menos de quatro dígitos fora da conferência de id
  curto (id sem nome na linha, ou de casa que o arquivo não cita).

## Fixtures que saíram em 28/11/2026

216 arquivos de fixture derivados de documento real com pessoa individual, por pasta:

| pasta | arquivos que saíram |
|---|---|
| `assembleias_api/` | 15 |
| `ceap_privacidade/` | 10 |
| `comissoes/` | 5 |
| `discursos_orador/` | 4 |
| `fontes_federais/` | 27 |
| `indices_api/` | 26 |
| `indices_assembleias/` | 14 |
| `indices_camara/` | 7 |
| `indices_camara_extra/` | 16 |
| `indices_documentos/` | 1 |
| `indices_sapl/` | 8 |
| `indices_senado/` | 23 |
| `indices_senado_extra/` | 26 |
| `mandato_vereadores/` | 4 |
| `pec_estado_final/` | 2 |
| `perfil_extra/` | 11 |
| `perguntas_pec/` | 1 |
| `portal_mandatos/` | 2 |
| `senado_exercicio/` | 3 |
| `senado_votos_dedup/` | 3 |
| `sexo_parlamentar/` | 2 |
| `situacao_camara/` | 3 |
| `tramitacao_camara/` | 3 |
