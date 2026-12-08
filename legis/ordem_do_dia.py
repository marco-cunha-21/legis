"""Lê da ata o que a Casa decidiu na Ordem do Dia.

### Por que este módulo existe, e por que ele não é mais do mesmo

Todo o resto do projeto responde quem falou o quê, a partir do áudio. Essa
pergunta é cara: depende de ASR, de diarização, de rótulo humano, e hoje o site
consegue afirmar um nome em 1,45% das palavras.

Esta é outra pergunta: o que foi proposto e o que foi decidido. Ela se
responde na ata, que é o documento oficial da própria Casa. E a diferença não é
de dificuldade: é de natureza da afirmação:

| de onde vem | o que o site está dizendo |
|---|---|
| áudio + ASR + atribuição | "nós inferimos que esta voz é de fulano" |
| ata | "a Casa registrou, no documento dela, que fulano propôs isto" |

A segunda não é um palpite nosso. É citação de ato oficial. Por isso ela não
entra no vocabulário de `Procedencia`, que existe para qualificar atribuição
de fala: não há falante a atribuir aqui, há documento a citar. Misturar os dois
apagaria justamente a distinção que dá valor a este caminho.

### O que isto destrava

Nada aqui depende do YouTube, do pyannote, nem de sessão rotulada. As 50 atas
de Goiânia já estão no disco. Medido em 2026-09-28: 397 deliberações, 355
aprovadas, 16 rejeitadas, 15 vetos mantidos, 5 sobrestados.

### A regra do trecho bruto

Toda deliberação carrega `bruto`, o trecho literal da ata de onde ela saiu. É o
mesmo princípio do clipe de áudio: a evidência viaja junto com a afirmação. Quem discordar do que o site diz não precisa acreditar no nosso
parser: lê o parágrafo.

### O que não está resolvido, e está medido

O padrão abaixo foi lido de uma câmara. Goiânia escreve a Ordem do Dia num
formato; Itaperuna vai escrever noutro. Quando a segunda cidade entrar, o
padrão tem de sair daqui e ir para o YAML da cidade, como `ritual.anuncio` já
faz: senão a tese de replicação (cidade nova entra com zero linha em `legis/`)
quebra neste módulo.

Escrever configuração para um formato visto uma vez seria generalizar a partir
de um caso só. O padrão fica aqui, marcado, até existir um segundo caso real.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence


class ErroOrdemDoDia(Exception):
    """Ata ilegível ou ferramenta ausente. Nunca vira 'nenhuma deliberação'."""


# --- padrão de uma cidade (Goiânia). Ver o docstring: isto vai para o YAML
# --- quando houver um segundo formato real com que comparar.

# Caixa alta, e sem IGNORECASE: a caixa é o discriminador que separa um
# item da Ordem do Dia de uma referência a outra matéria dentro do texto dele.
#
# Exemplo inventado: "o VETO Nº 7/2030 ... ao Autógrafo de Lei nº 12/2030,
#  que nasceu do Projeto de Lei nº 88/2029". O veto está em pauta; o projeto
#  é só citado dentro dele.
#
# Com IGNORECASE, aquele "Projeto de Lei nº 88/2029" abria um item novo e
# cortava o veto antes do resultado dele. Efeito medido: 50 itens saíam
# "indeterminados" e a contagem de PROJETO DE LEI inflava com referências que
# nunca estiveram em pauta. A ata escreve o que está em pauta em maiúscula e o
# que ela cita em caixa mista, e essa é a única diferença confiável entre os
# dois no texto corrido.
#
# É convenção de uma câmara, como todo o resto deste módulo.
_CABECALHO = re.compile(
    r"\b(?P<tipo>VETO"
    r"|PROJETO DE LEI ORDIN[ÁA]RIA"
    r"|PROJETO DE LEI COMPLEMENTAR"
    r"|PROJETO DE LEI"
    r"|PROJETO DE RESOLU[ÇC][ÃA]O"
    r"|PROJETO DE DECRETO LEGISLATIVO"
    r"|SUBSTITUTIVO"
    r"|MO[ÇC][ÃA]O"
    r"|REQUERIMENTO)"
    r"\s+N[ºo°]?\s*(?P<numero>\d+\s*/\s*\d{4})",
)

# Duas correções que saíram da medição, e as duas eram defeito meu:
#
# 1. O plural. `Vereador[a]?` não cobria "Vereadores", então "de autoria dos
#    Vereadores DR. X e Y" capturava cargo="Vereador" e deixava "es DR" como
#    nome. Apareceu 4x na medição como se fosse lacuna de cadastro.
#
# 2. O ponto da abreviação. `[^,.;]` parava no ponto de "DR.", devolvendo o
#    nome truncado em "DR". Agora o nome vai até a vírgula ou até o " que "
#    que abre a ementa, que é onde ele de fato termina neste formato.
# Sem IGNORECASE, e isso é necessário, não estilo. O nome termina no " que "
# que abre a ementa, e esse `que` é sempre minúsculo no texto. Com
# IGNORECASE, um nome em caixa alta que contenha "QUE" era cortado ali:
# "FULANA QUE NAO EXISTE" virava "FULANA". Um teste pegou; a ata não tinha
# esse caso, o que é sorte e não garantia.
#
# O preço de tirar o IGNORECASE é ter de soletrar as caixas que a ata usa:
# e é melhor assim, porque agora está escrito quais são.
_AUTORIA = re.compile(
    r"de\s+autoria\s+d[oa]s?\s+"
    r"(?P<cargo>Vereador(?:a|es|as)?|VEREADOR(?:A|ES|AS)?|"
    r"PREFEITO|Prefeito|Mesa\s+Diretora|MESA\s+DIRETORA|"
    r"Comiss[ãa]o[^,]{0,40}|COMISS[ÃA]O[^,]{0,40}|"
    r"Presid[êe]ncia|Presidente|PRESID[ÊE]NCIA|PRESIDENTE)?\s*"
    r"(?P<nome>[^,;]{0,70}?)(?=\s*,|\s+que\s|\s*;|$)",
)

# Autor que não é vereador nominado: o autor é um órgão, e a resolução não
# falhou. Contar isso junto com "não achei a pessoa" misturaria duas
# coisas e faria o número de falha parecer maior do que é.
_AUTOR_ORGAO = re.compile(
    r"^(PREFEITO|Prefeito|Mesa\s+Diretora|Comiss[ãa]o|Presid[êe]ncia|"
    r"Presidente)", re.IGNORECASE)

# "foi aprovado", "foi rejeitado e encaminhado a...", "foi mantido"
_RESULTADO = re.compile(
    r"\bfoi\s+(?P<resultado>aprovad[oa]|rejeitad[oa]|mantid[oa]|"
    r"sobrestad[oa]|retirad[oa]|adiad[oa]|prejudicad[oa])\b",
    re.IGNORECASE,
)

_FASE = re.compile(
    r"-\s*(?P<fase>\d\s*[ªa]\s*vota[çc][ãa]o|vota[çc][ãa]o\s+[úu]nica|"
    r"discuss[ãa]o\s+[úu]nica|redação\s+final)",
    re.IGNORECASE,
)

# Normalização de resultado: o site publica um vocabulário fechado, não a
# flexão que a ata usou. `aprovada` e `aprovado` são o mesmo fato.
RESULTADOS = ("aprovado", "rejeitado", "mantido", "sobrestado",
              "retirado", "adiado", "prejudicado")

_MARCA_ORDEM = re.compile(r"ordem\s+do\s+dia", re.IGNORECASE)


@dataclass(frozen=True)
class Deliberacao:
    """Um item da Ordem do Dia e o que aconteceu com ele."""

    tipo: str
    numero: str
    ementa: str
    resultado: str | None
    autor_texto: str
    autor_id: str | None
    autor_cargo: str
    fase: str | None
    bruto: str
    """O trecho literal da ata. A evidência viaja com a afirmação."""

    autores: tuple[tuple[str, str | None], ...] = ()
    """Todos os autores: `(nome como a ata escreveu, id ou None)`.

    Coautoria é comum ("<NOME> / <NOME>"), e guardar só o
    primeiro fazia a página publicar uma afirmação mais estreita que o
    documento que ela cita. O `bruto` salvava a auditoria, mas a manchete
    dizia menos que a fonte, e isso tira crédito de quem coassinou.

    `autor_id` continua sendo o primeiro, que é o proponente.
    """

    @property
    def decidido(self) -> bool:
        return self.resultado is not None

    @property
    def autor_e_orgao(self) -> bool:
        """Prefeito, Mesa, Comissão, Presidência: autor sem nome de pessoa.

        Separado de propósito: `autor_id is None` porque o autor é o Prefeito
        não é o mesmo estado que `autor_id is None` porque o nome não casou
        no cadastro. O segundo é lacuna a investigar; o primeiro é o fato.
        """
        return bool(_AUTOR_ORGAO.match(self.autor_cargo or self.autor_texto))

    def para_json(self) -> dict[str, Any]:
        return {
            "tipo": self.tipo, "numero": self.numero, "ementa": self.ementa,
            "resultado": self.resultado, "autor_texto": self.autor_texto,
            "autor_id": self.autor_id, "autor_cargo": self.autor_cargo,
            "autores": [{"texto": t, "id": i} for t, i in self.autores],
            "fase": self.fase, "bruto": self.bruto,
        }


@dataclass
class LeituraDaAta:
    """O que saiu de uma ata, com o que não saiu.

    `indeterminadas` é o número que impede o autoengano: item cujo cabeçalho
    casou mas cujo resultado não foi encontrado. Um extrator que descartasse
    esses sem contar reportaria 100% de sucesso sobre o que conseguiu ler,
    que é a definição de medir o próprio recorte.
    """

    arquivo: str
    deliberacoes: list[Deliberacao] = field(default_factory=list)
    indeterminadas: int = 0
    tem_ordem_do_dia: bool = True

    @property
    def decididas(self) -> list[Deliberacao]:
        return [d for d in self.deliberacoes if d.decidido]

    @property
    def nomes_sem_cadastro(self) -> list[str]:
        """Nomes de pessoa que a ata traz e o cadastro não resolve.

        Isto é achado, não erro: a ata é uma fonte de nomes independente do
        áudio, e ela expõe lacuna de cadastro que nenhuma sessão transcrita
        mostraria: nome com sobrenome a mais que o cadastro e nome fora do
        cadastro. Alimenta a fila humana.
        """
        return sorted({nome for d in self.deliberacoes
                       if not d.autor_e_orgao
                       for nome, alvo in (d.autores or
                                          ((d.autor_texto, d.autor_id),))
                       if alvo is None and nome})


def _limpar(texto: str) -> str:
    """Achata espaço e conserta as ligaduras que o extrator de PDF devolve.

    `retiﬁcação` chega com a ligadura `ﬁ` num caractere só. Sem normalizar,
    qualquer busca por "retificação" falha e o motivo não aparece em lugar
    nenhum: falha silenciosa, que é o pior tipo.
    """
    texto = unicodedata.normalize("NFKC", texto)
    return re.sub(r"\s+", " ", texto).strip()


def texto_da_ata(caminho: Path) -> str:
    """Texto do PDF, normalizado. Levanta se não der para ler."""
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover
        raise ErroOrdemDoDia(
            "pypdf ausente — sem ele não há leitura de ata. "
            "Ferramenta ausente é erro, não 'nenhuma deliberação'."
        ) from e
    if not caminho.exists():
        raise ErroOrdemDoDia(f"ata ausente: {caminho}")
    try:
        paginas = PdfReader(str(caminho)).pages
        return _limpar(" ".join((p.extract_text() or "") for p in paginas))
    except ErroOrdemDoDia:
        raise
    except Exception as e:
        raise ErroOrdemDoDia(f"PDF ilegível ({caminho.name}): {e}") from e


def secao_ordem_do_dia(texto: str) -> str | None:
    """A partir de 'Ordem do Dia'. `None` quando a seção não existe.

    `None` e string vazia são estados diferentes: a primeira é "esta ata não
    tem Ordem do Dia" (acontece: sessão sem deliberação), a segunda seria
    "tem e está vazia". Confundir as duas transforma ausência de seção em
    ausência de decisão.
    """
    m = _MARCA_ORDEM.search(texto)
    return texto[m.start():] if m else None


# "<NOME> / <NOME>" é coautoria. A ata separa com barra, e o
# cadastro resolve um nome por vez. Medido: ~10 itens em Goiânia.
# Barra E " e ": a ata usa as duas para coautoria. "<NOME> e FULANO
# EXEMPLO" entrava na fila de lacunas como se fosse um nome, ou seja, uma
# lacuna de parser se passando por lacuna de cadastro, que é exatamente o
# erro que a fila existe para não cometer, porque ela pede trabalho humano.
#
# `_E_OUTROS` roda antes disto, então "e outros" já saiu e não vira autor.
_COAUTORIA = re.compile(r"\s*/\s*|\s+e\s+", re.IGNORECASE)

# "Ex-Vereador <NOME>": o cargo entra colado no nome quando a pessoa
# não é mais vereadora. `resolver_mencao` já sabe lidar com ex-vereador; o que
# atrapalhava era o prefixo dentro da string. Medido: 8 itens.
_PREFIXO_CARGO = re.compile(
    r"^(?:Ex-?\s*)?(?:Vereador(?:a|es|as)?|Ver\.?|Dep\.?|Deputad[oa])\s+",
    re.IGNORECASE)

# "<NOME> e outros", "<NOME> E OUTROS": a ata marca autoria
# coletiva assim. O primeiro nome é o proponente; o resto não é nome.
_E_OUTROS = re.compile(r"\s+e\s+outr[oa]s?\s*$", re.IGNORECASE)


def autores_no_texto(nome: str) -> list[str]:
    """Um ou mais autores, limpos de prefixo de cargo.

    Devolve lista porque coautoria é comum e tratá-la como um nome só fazia
    `resolver_mencao` receber "FULANO / BELTRANO" e, corretamente, não casar
    nada: o que aparecia como lacuna de cadastro quando era lacuna de parser.
    """
    nome = _E_OUTROS.sub("", nome or "")
    partes = [_PREFIXO_CARGO.sub("", p).strip().strip(".")
              for p in _COAUTORIA.split(nome)]
    return [p for p in partes if len(p) > 2]


def resolver_autores(cad: Any, nome: str, data: Any,
                     memo: dict | None = None,
                     ) -> tuple[tuple[str, str | None], ...]:
    """Cada autor separadamente: `(nome da ata, id ou None)`.

    Resolver um por vez é o ponto: passar "FULANO / BELTRANO" inteiro ao
    `resolver_mencao` fazia ele, corretamente, não casar nada, e a lacuna
    de parser aparecia como lacuna de cadastro.
    """
    nomes = autores_no_texto(nome)
    if not nomes:
        return ()
    saida: list[tuple[str, str | None]] = []
    for n in nomes:
        alvo = _resolver_um(cad, n, data, memo)
        saida.append((n, alvo))
    return tuple(saida)


def _resolver_um(cad: Any, nome: str, data: Any,
                 memo: dict | None = None) -> str | None:
    """Resolve um nome, com memória opcional de tempo de vida do chamador.

    A memória é do chamador, de propósito. Medido em 2026-09-29: resolver os
    ~400 autores das 50 atas de Goiânia custava 2,70 s, contra 0,05 s para
    ler e parsear as mesmas atas: ~7 ms por chamada, e todo o resto de graça.
    Com memória por passada: 0,18 s, porque os mesmos ~30 nomes se repetem
    nas 400 assinaturas.

    Por que não dentro do `Cadastro`: tentei, e um teste de mutação do projeto
    pegou. `resolver_*` não é função pura dos argumentos: depende de constantes
    de módulo (`SUFIXOS`, limiares). Memória lá dentro serviria resposta velha
    depois de mudar qualquer uma delas, e o sintoma seria "mexi na regra e não
    fez efeito", que é o pior tipo de defeito. Aqui o dicionário nasce e morre
    com a passada, então não há estado velho possível.
    """
    if cad is None or not nome:
        return None
    chave = (id(cad), nome, str(data))
    if memo is not None and chave in memo:
        return memo[chave]
    try:
        r = cad.resolver_mencao(nome, data)
        alvo = r[0] if r else None
    except Exception:
        alvo = None
    if memo is not None:
        memo[chave] = alvo
    return alvo


def _resolver_autor(cad: Any, nome: str, data: Any,
                    memo: dict | None = None) -> str | None:
    """Id do autor, ou `None`. Mesma disciplina do resto: ambiguidade veta.

    O nome não é inventado quando não resolve: `autor_texto` guarda o que a
    ata escreveu, e `autor_id` fica vazio. Publicar id errado aqui é o mesmo
    defeito de sempre, só que com a assinatura de um documento oficial em
    cima, o que o torna pior e não melhor.
    """
    if cad is None or not nome:
        return None
    nomes = autores_no_texto(nome)
    if not nomes:
        return None
    # Coautoria: o primeiro autor é o proponente, e é ele que o id nomeia. Os
    # demais ficam em `autores`, resolvidos um a um.
    return _resolver_um(cad, nomes[0], data, memo)


def deliberacoes_de(texto: str, cad: Any = None, data: Any = None,
                    arquivo: str = "?",
                    memo: dict | None = None) -> LeituraDaAta:
    """Extrai a Ordem do Dia de uma ata já em texto."""
    secao = secao_ordem_do_dia(texto)
    if secao is None:
        return LeituraDaAta(arquivo=arquivo, tem_ordem_do_dia=False)

    leitura = LeituraDaAta(arquivo=arquivo)
    cabecalhos = list(_CABECALHO.finditer(secao))
    for i, m in enumerate(cabecalhos):
        fim = cabecalhos[i + 1].start() if i + 1 < len(cabecalhos) else len(secao)
        bruto = secao[m.start():fim].strip()

        mr = _RESULTADO.search(bruto)
        resultado = None
        if mr:
            bruta = mr.group("resultado").lower()
            # `aprovada` e `aprovado` são o mesmo fato; o site publica um
            # vocabulário fechado, não a flexão da ata.
            for r in RESULTADOS:
                if bruta.startswith(r[:-1]):
                    resultado = r
                    break
        if resultado is None:
            leitura.indeterminadas += 1

        ma = _AUTORIA.search(bruto)
        autor_texto = _limpar(ma.group("nome")) if ma else ""
        autor_cargo = _limpar(ma.group("cargo") or "") if ma else ""

        mf = _FASE.search(bruto)

        # A ementa é o que vem depois de "que ..." até o parecer: é a frase
        # que diz o que a matéria faz, e é ela que interessa ao leitor.
        me = re.search(r",\s*que\s+(?P<ementa>.{10,400}?)(?:,\s*com parecer|\.)",
                       bruto, re.IGNORECASE)
        ementa = _limpar(me.group("ementa")) if me else ""

        leitura.deliberacoes.append(Deliberacao(
            tipo=_limpar(m.group("tipo")).upper(),
            numero=re.sub(r"\s+", "", m.group("numero")),
            ementa=ementa,
            resultado=resultado,
            autor_texto=autor_texto,
            autor_id=(None if _AUTOR_ORGAO.match(autor_cargo or autor_texto)
                      else _resolver_autor(cad, autor_texto, data, memo)),
            autor_cargo=autor_cargo,
            autores=(() if _AUTOR_ORGAO.match(autor_cargo or autor_texto)
                     else resolver_autores(cad, autor_texto, data, memo)),
            fase=_limpar(mf.group("fase")) if mf else None,
            bruto=bruto[:1200],
        ))
    return leitura


# Cache do texto extraído, não da leitura. A extração de PDF é o passo caro
# (~50 atas por construção do site, e a suíte constrói várias vezes); casar os
# padrões em cima do texto já extraído é barato.
#
# A chave inclui mtime e tamanho: arquivo trocado no disco re-extrai. Cachear
# só pelo caminho faria uma ata corrigida continuar servindo o texto velho, e
# o sintoma seria "o conserto não fez efeito", que é o tipo de defeito que se
# perde horas para achar.
_CACHE_TEXTO: dict[tuple[str, int, int], str] = {}


# Cache em disco, além do de memória. Razão de escala, não de conforto: a
# extração custa ~0,3 s por ata, o ciclo constrói o site toda noite, e a
# ambição do projeto é nacional. Com 50 atas são 16 s por noite; com 500 são
# 2,5 min; com o acervo de muitas câmaras é trabalho proporcional ao arquivo
# inteiro, toda noite, para extrair texto de arquivos que nunca mudam.
#
# Fica em `dados/<cidade>/tmp/`, que o `.gitignore` já exclui: é derivado e
# reconstruível, então versioná-lo seria versionar cache.
#
# A chave é (mtime, tamanho) do PDF, no nome do arquivo de cache: ata trocada
# no disco gera chave nova e reextrai. Cachear por caminho só faria uma ata
# corrigida continuar servindo o texto velho, e o sintoma seria "o conserto
# não fez efeito": defeito que se perde horas para achar.
_VERSAO_CACHE = "v1"


def _caminho_do_cache(caminho: Path, st) -> Path | None:
    """Onde guardar o texto desta ata. `None` quando não há onde.

    Espera o formato `dados/<cidade>/atas/<arquivo>.pdf`. Fora dele (teste com
    `tmp_path`, por exemplo) devolve `None` e o cache de disco simplesmente
    não entra, sem erro, porque cache ausente nunca pode ser falha.
    """
    try:
        pasta_cidade = caminho.parent.parent
        if caminho.parent.name != "atas":
            return None
        alvo = pasta_cidade / "tmp" / "cache-atas"
        nome = f"{caminho.stem}-{int(st.st_mtime_ns)}-{int(st.st_size)}.txt"
        return alvo / nome
    except Exception:
        return None


def texto_da_ata_cache(caminho: Path) -> str:
    """`texto_da_ata` com memória em processo e em disco."""
    try:
        st = caminho.stat()
    except OSError as e:
        raise ErroOrdemDoDia(f"ata ausente: {caminho}") from e

    chave = (str(caminho), int(st.st_mtime_ns), int(st.st_size))
    if chave in _CACHE_TEXTO:
        return _CACHE_TEXTO[chave]

    em_disco = _caminho_do_cache(caminho, st)
    if em_disco is not None and em_disco.exists():
        try:
            texto = em_disco.read_text(encoding="utf-8")
            # Texto vazio no cache é suspeito, não resultado: extração que dá
            # vazio costuma ser PDF de imagem, e queremos reextrair para ver o
            # erro em vez de servir vazio para sempre.
            if texto.strip():
                _CACHE_TEXTO[chave] = texto
                return texto
        except OSError:
            pass

    texto = texto_da_ata(caminho)
    _CACHE_TEXTO[chave] = texto
    if em_disco is not None:
        try:
            em_disco.parent.mkdir(parents=True, exist_ok=True)
            # Escreve em temporário e renomeia: cache pela metade lido por
            # outro processo seria texto truncado passando por ata inteira.
            parcial = em_disco.with_suffix(".parcial")
            parcial.write_text(texto, encoding="utf-8")
            parcial.replace(em_disco)
        except OSError:
            # Não poder escrever cache não é falha da leitura.
            pass
    return texto


def limpar_cache() -> None:
    """Esvazia o cache de memória. Existe para teste que mexe no disco.

    Não apaga o cache de disco: ele é invalidado por chave (mtime e tamanho no
    nome do arquivo), então não há estado velho a limpar, e apagar arquivo do
    acervo de alguém a partir de um helper de teste é risco sem ganho.
    """
    _CACHE_TEXTO.clear()


def ler_ata(caminho: Path, cad: Any = None, data: Any = None,
            memo: dict | None = None) -> LeituraDaAta:
    """PDF -> deliberações. Atalho para o caminho inteiro.

    `memo` é opcional e pertence ao chamador: quem lê várias atas da mesma
    cidade passa o mesmo dicionário e paga a resolução de cada nome uma vez.
    """
    return deliberacoes_de(texto_da_ata_cache(caminho), cad, data,
                           caminho.name, memo)
