"""Carrega o cadastro de uma casa e resolve um nome para um id da lista fechada.

O resto do sistema depende deste módulo para uma pergunta: a que pessoa do
cadastro corresponde este texto reconhecido? A resposta é sempre um id do YAML
da casa ou `None`, nunca texto livre; é essa restrição que impede o sistema de
publicar nome inventado.

Lê `dados/cidades/<casa>.yaml`; nenhum nome de casa aparece no código.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

log = logging.getLogger(__name__)

# Orçamento real do initial_prompt, lido do código do faster-whisper, não
# estimado: em `get_prompt`, o prompt anterior entra como
#     prompt.extend(previous_tokens[-(self.max_length // 2 - 1):])
# com `max_length = 448`. Logo 223 tokens, e o corte preserva a cauda.
# Daí a regra de montagem deste módulo: o que mais importa vai por último.
#
# Cuidado ao migrar pra `hotwords`: lá o corte é `[: max_length // 2 - 1]`,
# preserva a cabeça, e a ordem da string tem de inverter.
LIMITE_PROMPT_TOKENS = 223
MODELO_TOKENIZER = "Systran/faster-whisper-large-v3"


class ErroCadastro(Exception):
    """Cadastro inválido ou consulta a id inexistente."""


# ---------------------------------------------------------------------------
# Normalização
#
# O ASR escreve sem acento confiável, com caixa aleatória e com pontuação
# inventada. Comparar nomes exige achatar tudo isso antes.
# ---------------------------------------------------------------------------

# Títulos e patentes. Aparecem no nome parlamentar ("<nome>") E como
# tratamento na fala ("o nobre vereador Fulano"). Removê-los dos dois lados
# torna as duas formas comparáveis: as formas completas continuam indexadas.
HONORIFICOS = frozenset("""
vereador vereadora nobre ilustre excelentissimo excelentissima excelentissimos
senhor senhora sr sra srs sras exmo exma dr dra doutor doutora
professor professora prof profa mestre
cabo sargento subtenente tenente capitao major coronel delegado delegada
gcm pm bombeiro soldado inspetor
pastor pastora padre bispo missionario missionaria irmao irma
deputado deputada senador senadora prefeito prefeita
""".split())

# Partículas e artigos. Removidos dos dois lados pela mesma razão.
PARTICULAS = frozenset("de da do das dos e o a os as ao aos à".split())

# Sufixos de geração ("Filho", "Neto", "Júnior") são marca de identidade e
# não podem ser descartados com título e partícula.
#
# Quando eram descartados, "Fulano de Tal Filho" resolvia para o pai com score
# 1,0, sem ambiguidade a vetar, porque só uma pessoa casava. Em política
# municipal, pai e filho com o mesmo nome são comuns, e o filho ser citado em
# sessão também; o sistema creditava o pai.
#
# A regra de hoje: o sufixo só casa se a forma com ele estiver declarada no
# cadastro (`nome_parlamentar`, `nome_civil` ou `variacoes`). O casador pode
# abreviar uma forma declarada: é o que já faz com título, partícula e
# sobrenome, mas não pode acrescentar marca de parentesco que ninguém
# declarou.
SUFIXOS = frozenset("jr junior filho neto sobrinho".split())

# Grafia do mesmo marco, unificada. "Jr" e "Júnior" são a mesma palavra dita de
# dois jeitos: variação de escrita, não de pessoa, e era essa variação que
# a lista de descarte servia para absorver. Unificar a grafia preserva isso sem
# devolver o buraco: `filho`, `neto` e `sobrinho` continuam marcos distintos
# entre si e nenhum deles se confunde com a ausência de marco.
_SUFIXO_CANONICO = {"jr": "junior"}

_NAO_ALFANUM = re.compile(r"[^0-9a-z]+")


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento, sem pontuação, espaço único."""
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return _NAO_ALFANUM.sub(" ", sem_acento.lower()).strip()


def tokens_uteis(texto: str) -> tuple[str, ...]:
    """Tokens que carregam identidade: sem título e sem partícula.

    O sufixo de parentesco fica: ver `SUFIXOS`. Só a grafia dele é unificada
    ("Jr" → "junior"), porque duas grafias do mesmo marco são a mesma pessoa e
    dois marcos diferentes não são.
    """
    descartaveis = HONORIFICOS | PARTICULAS
    return tuple(
        _SUFIXO_CANONICO.get(t, t)
        for t in normalizar(texto).split()
        if t not in descartaveis
    )


def sufixos_de(tokens: Sequence[str]) -> frozenset[str]:
    """Marcos de parentesco presentes nestes tokens, já canonizados."""
    return frozenset(t for t in tokens if t in SUFIXOS)


def marca_de_parentesco(palavra: str) -> bool:
    """Esta palavra solta é marca de parentesco?

    Existe para quem varre sequência de palavras, e não uma forma isolada. O
    veto do sufixo de geração mora em `resolver_*`, e um varredor de n-gramas passa por
    fora dele sem esforço: "<nome>" é subcadeia de "Beltrano
    Exemplo Filho", casa sozinha com 1,0, e o pai leva a fala do filho de
    novo: agora por causa do recorte, não do casador.

    Quem varre sequência tem de olhar adiante. Ver `marca_pendurada`.
    """
    return bool(sufixos_de(tokens_uteis(palavra)))


def marca_pendurada(
    resolver: Callable[[str], Any],
    palavras: Sequence[str],
    i: int,
    n: int,
    pid: str,
    alcance: int = 4,
) -> bool:
    """O trecho `palavras[i:i+n]`, que casou com `pid`, é recorte de um nome
    com marca de parentesco?

    Olha até `alcance` palavras depois do fim do trecho. Achada uma marca,
    estende o trecho até ela e pergunta de novo: se o estendido não resolve
    para o mesmo `pid`, ninguém declarou aquela forma e o casamento curto é
    recorte.

    O alcance é depois do fim e não do início porque o recorte pode ser curto:
    em "João da Silva Filho" o varredor casa "João" sozinho e a marca está três
    palavras adiante. É também por isso que ele não é 1, e é 4, e não mais,
    porque a partir daí a marca já é outra frase ("falou do filho dele"), e o
    custo vira cobertura perdida sem risco correspondente.

    Devolve `False` quando não há marca ao alcance ou quando a forma com a
    marca é declarada: "<nome> Filho" resolve estendido para o mesmo id.
    """
    for j in range(i + n, min(len(palavras), i + n + alcance)):
        if not marca_de_parentesco(palavras[j]):
            continue
        r = resolver(" ".join(palavras[i:j + 1]))
        return r is None or r[0] != pid
    return False


def _distancia(a: str, b: str) -> int:
    """Levenshtein. Curto o bastante pra não valer uma dependência."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    anterior = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        atual = [i]
        for j, cb in enumerate(b, 1):
            atual.append(min(
                anterior[j] + 1,        # remoção
                atual[j - 1] + 1,       # inserção
                anterior[j - 1] + (ca != cb),  # substituição
            ))
        anterior = atual
    return anterior[-1]


def similaridade(a: str, b: str) -> float:
    """1.0 = idêntico. Tolerante a troca de letra, que é o erro típico do ASR."""
    if not a or not b:
        return 0.0
    return 1.0 - _distancia(a, b) / max(len(a), len(b))


# ---------------------------------------------------------------------------
# Esquema do YAML
# ---------------------------------------------------------------------------

_ID_VALIDO = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class Cargo(BaseModel):
    """Cargo datado. Nunca perguntar 'qual o cargo dele' sem dizer quando."""

    model_config = ConfigDict(extra="forbid")

    cargo: str = Field(min_length=1)
    inicio: dt.date
    fim: dt.date | None = None  # None = vigente por prazo indeterminado

    def vigente_em(self, data: dt.date) -> bool:
        return self.inicio <= data and (self.fim is None or data <= self.fim)


# De onde um campo do cadastro pode vir. Mesma disciplina de `FONTES_TOPONIMO`,
# e pela mesma razão: sem o campo, em duas semanas ninguém distingue o que foi
# lido de documento oficial do que alguém digitou de memória.
#
# A ordem muda por campo (o `ativo` do SAPL não quer dizer legislatura atual,
# por isso o SAPL perde para a ata e o site na composição):
#   nome de urna ↔ nome civil : tse > sapl > site
#   quem está na Casa hoje    : ata > site > sapl > tse
# "senado" e "camara-deputados": dados abertos das duas Casas do Congresso, para
# os cadastros de benchmark (as notas taquigráficas são a referência humana).
FONTES_CADASTRO = ("tse", "sapl", "site", "ata", "plaquinha", "ibge", "manual",
                   "senado", "camara-deputados")


class Procedencia(BaseModel):
    """De onde saiu um campo de um vereador, e o que aquela fonte afirmou.

    `valor` não é redundante com o campo: quando duas fontes discordam, a
    vencedora vira o valor do campo e a perdedora continua aqui, com o que ela
    dizia. Apagar a perdedora custaria cobertura sem que ninguém visse: o ASR pode
    escrever qualquer uma das duas formas.
    """

    model_config = ConfigDict(extra="forbid")

    fonte: str
    valor: str
    url: str | None = None
    # Artefato em disco que sustenta a afirmação, com o sha256 do conteúdo.
    # `sha256` de artefato é procedência legítima (docs/invariantes.md); hash de commit
    # não é, e não entra aqui.
    arquivo: str | None = None
    sha256: str | None = None
    coletado_em: str | None = None
    detalhe: str | None = None

    @field_validator("fonte")
    @classmethod
    def _fonte_ok(cls, v: str) -> str:
        if v not in FONTES_CADASTRO:
            raise ValueError(f"fonte {v!r} desconhecida; use uma de {FONTES_CADASTRO}")
        return v


# Campos de `Vereador` que, num cadastro com `procedencia_obrigatoria`, não
# podem existir sem fonte declarada. `id` fica de fora: é derivado do nome, não
# afirmado por ninguém. `grafia_dificil` também: recebe resultado de medição.
CAMPOS_COM_PROCEDENCIA = (
    "nome_parlamentar", "nome_civil", "partido", "variacoes", "cargos", "mandato",
)


class Vereador(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    nome_parlamentar: str = Field(min_length=1)
    nome_civil: str | None = None
    partido: str | None = None
    cargos: list[Cargo] = Field(default_factory=list)
    # Mandato próprio, quando difere da legislatura: suplente que assume no
    # meio do período, titular que se licencia. Ausente = o da legislatura.
    mandato: "Periodo | None" = None
    # Como o ASR provavelmente escreve. Apelido, grafia alternativa, sobrenome
    # isolado. Sobrenome só entra aqui: o código não gera sozinho, pra não
    # transformar cada "Silva" dito em plenário numa atribuição.
    variacoes: list[str] = Field(default_factory=list)
    # Nome cuja grafia o ASR provavelmente não alcança sozinho (grafia
    # irregular, sobrenome estrangeiro). Quais são, só medindo: este campo
    # existe pra receber o resultado da medição, não um palpite.
    grafia_dificil: bool = False

    # Procedência por campo, e uma lista por campo: conflito entre fontes não
    # se resolve apagando a perdedora (invariante 6). Duas entradas no mesmo campo
    # significa que duas fontes falaram; `conflito` diz se elas discordaram.
    fontes: dict[str, list[Procedencia]] = Field(default_factory=dict)
    # Campos em que as fontes discordam e nenhuma é claramente mais confiável
    # para aquele campo. Registro, não resolução: quem decide é humano.
    conflito: list[str] = Field(default_factory=list)
    # Por que esta entrada está na fila humana. Vazio = entrou sem tocar em
    # ninguém, que é o ponto do cadastro automático.
    revisao_humana: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _id_kebab(cls, v: str) -> str:
        if not _ID_VALIDO.match(v):
            raise ValueError(f"id deve ser kebab-case ascii, recebido {v!r}")
        return v

    @field_validator("fontes")
    @classmethod
    def _fontes_de_campos_reais(
        cls, v: dict[str, list[Procedencia]]
    ) -> dict[str, list[Procedencia]]:
        for campo in v:
            if campo not in CAMPOS_COM_PROCEDENCIA:
                raise ValueError(
                    f"fontes declara {campo!r}, que não é campo com procedência; "
                    f"use um de {CAMPOS_COM_PROCEDENCIA}"
                )
        return v

    @model_validator(mode="after")
    def _conflito_aponta_para_campo_com_fonte(self) -> "Vereador":
        for campo in self.conflito:
            if campo not in self.fontes:
                raise ValueError(
                    f"{self.id}: conflito em {campo!r} sem fonte declarada — "
                    "conflito é discordância ENTRE fontes; sem elas não há o que "
                    "conferir"
                )
        return self

    def campos_sem_fonte(self) -> list[str]:
        """Campos preenchidos que não declaram de onde vieram.

        Campo vazio não precisa de fonte: ausência não é afirmação.
        """
        faltando = []
        for campo in CAMPOS_COM_PROCEDENCIA:
            valor = getattr(self, campo)
            if valor in (None, [], "") or campo in self.fontes:
                continue
            faltando.append(campo)
        return faltando

    @field_validator("cargos")
    @classmethod
    def _datas_coerentes(cls, v: list[Cargo]) -> list[Cargo]:
        for c in v:
            if c.fim is not None and c.fim < c.inicio:
                raise ValueError(f"cargo {c.cargo!r} termina antes de começar")
        return v

    @property
    def nomes(self) -> list[str]:
        """Todas as formas escritas conhecidas desta pessoa."""
        formas = [self.nome_parlamentar, *self.variacoes]
        if self.nome_civil:
            formas.append(self.nome_civil)
        return formas


class Legislatura(BaseModel):
    """Período da legislatura vigente. `vereadores:` são sempre desta."""

    model_config = ConfigDict(extra="forbid")

    numero: int = Field(ge=1)
    inicio: dt.date
    fim: dt.date

    def vigente_em(self, data: dt.date) -> bool:
        return self.inicio <= data <= self.fim


class Periodo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inicio: dt.date | None = None
    fim: dt.date | None = None

    def vigente_em(self, data: dt.date) -> bool:
        if self.inicio is not None and data < self.inicio:
            return False
        return self.fim is None or data <= self.fim


TIPOS_ENTIDADE = ("vereador_anterior", "executivo", "servidor", "outro")


class Entidade(BaseModel):
    """Quem pode ser citado sem poder falar.

    Ex-vereador cujo projeto ainda tramita, prefeito, secretário, presidente de
    autarquia. Separá-los de `vereadores:` impede
    que alguém sem mandato vire orador possível.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    nome: str = Field(min_length=1)
    tipo: str
    cargo: str | None = None
    legislaturas: list[int] = Field(default_factory=list)
    periodo: Periodo | None = None
    variacoes: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _id_kebab(cls, v: str) -> str:
        if not _ID_VALIDO.match(v):
            raise ValueError(f"id deve ser kebab-case ascii, recebido {v!r}")
        return v

    @field_validator("tipo")
    @classmethod
    def _tipo_conhecido(cls, v: str) -> str:
        if v not in TIPOS_ENTIDADE:
            raise ValueError(f"tipo {v!r} desconhecido; use um de {TIPOS_ENTIDADE}")
        return v

    @property
    def nomes(self) -> list[str]:
        return [self.nome, *self.variacoes]


class ConfigIngestao(BaseModel):
    """Como falar com o YouTube. Descoberta empírica, logo configuração.

    Cliente, aba e idioma foram descobertos quebrando: `/videos` não tem
    sessão nenhuma (elas são transmissão ao vivo), o título vem traduzido se
    o idioma não for fixado, e o cliente que baixa muda sem aviso: em
    2026-08-17, `tv` funcionou de manhã e à tarde só `mweb` passava pela
    verificação de robô. Outra Casa pode precisar de outra combinação, e isso
    é configuração, não código.
    """

    model_config = ConfigDict(extra="forbid")

    # Tentados em ordem até um funcionar. O primeiro é o que funcionou por
    # último; os demais são a rede de segurança.
    clientes: list[str] = Field(default_factory=lambda: [
        "mweb", "tv", "ios", "web_safari", "android", "web",
    ], min_length=1)
    # O YouTube rejeita "pt-BR"; o código aceito é "pt".
    idioma: str = "pt"
    abas_canal: list[str] = Field(default_factory=lambda: ["streams", "videos"])
    # Ingestão histórica (acervo antigo, dezenas de vídeos de uma vez) contra
    # ingestão corrente (a sessão desta semana). São regimes diferentes: a
    # corrente é uma requisição e não incomoda ninguém; a histórica é uma
    # rajada, e foi uma rajada que derrubou o acesso ao YouTube e disparou
    # reCAPTCHA no site da Câmara de Goiânia. O padrão é lento de propósito:
    # quem tem pressa baixa menos vídeos, não mais rápido.
    pausa_historico_s: float = 300.0
    # Tentativas por vídeo antes de desistir dele e seguir. Não vale para
    # bloqueio de rede, que para o lote inteiro na primeira ocorrência.
    max_tentativas: int = 3
    # de onde vem o áudio. `youtube`: a plataforma, pelo yt-dlp
    # (`legis/ingestao.py`). `casa`: o arquivo que a própria Câmara publica no
    # site dela e declara no campo `url_audio` da sessão no SAPL
    # (`legis/ingestao_casa.py`). A segunda pega o registro na fonte: arquivo
    # público servido pelo órgão, sem termo de plataforma no meio.
    fonte: Literal["youtube", "casa"] = "youtube"
    # Pausa entre dois downloads do site da Casa. O servidor é de câmara
    # municipal, não CDN: uma sessão inteira são ~45 MB, e baixar o acervo
    # numa rajada seria custo pago por quem usa o site.
    pausa_casa_s: float = 120.0


class ConfigAtas(BaseModel):
    """Onde a Casa publica as atas. Padrão de URL é por cidade, não por código."""

    model_config = ConfigDict(extra="forbid")

    # Página que lista os PDFs de um ano.
    indice: str = ""
    # Prefixo dos arquivos, relativo ao índice.
    base_pdf: str = ""
    # O site também limita taxa: 56 requisições seguidas voltam como página
    # HTML de erro com cara de PDF. Pausa entre downloads, em segundos.
    pausa_s: float = 3.0


class TermoVocabulario(BaseModel):
    """Termo local, com a colisão que o torna irrecuperável (se houver).

    `colide_com` não descreve importância: descreve o modo de falha. Quando
    "Comurg" sai como "com urgência", o texto é português impecável: nenhum
    casamento aproximado desfaz isso depois, porque não há nada de errado com
    o resultado, ele só não é o que foi dito. É esse critério, e não relevância
    temática, que decide quem ocupa os 223 tokens.
    """

    model_config = ConfigDict(extra="forbid")

    termo: str = Field(min_length=1)
    colide_com: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _aceita_string_solta(cls, v: Any) -> Any:
        # `- Seplanh` continua valendo e significa "sem colisão conhecida".
        return {"termo": v} if isinstance(v, str) else v

    @property
    def critico(self) -> bool:
        return self.colide_com is not None


class Ritual(BaseModel):
    """Formulações da casa legislativa. Editável por cidade, sem código."""

    model_config = ConfigDict(extra="forbid")

    anuncio: list[str] = Field(default_factory=list)
    fim: list[str] = Field(default_factory=list)
    # Frases com que a presidência continua falando depois de anunciar o nome
    # ("V. Exa. dispõe de dez minutos"). Segmento curto que só tem isso ainda é
    # da presidência: o anunciado começa no seguinte. Vazio = comportamento
    # antigo (legis/procedencia.py, atribuir).
    continuacao: list[str] = Field(default_factory=list)

    @field_validator("anuncio", "fim", "continuacao")
    @classmethod
    def _compilam(cls, v: list[str]) -> list[str]:
        for padrao in v:
            try:
                re.compile(padrao)
            except re.error as e:
                raise ValueError(f"regex inválida {padrao!r}: {e}") from e
        return v


class LimiaresNome(BaseModel):
    """Quão parecido basta. Ajustável por cidade sem tocar no código."""

    model_config = ConfigDict(extra="forbid")

    # Abaixo disto, não é ninguém.
    limiar: float = Field(default=0.82, ge=0.0, le=1.0)
    # Vantagem mínima sobre o segundo colocado. Existe porque câmaras têm
    # nomes quase iguais (<nome> / <nome>). Empate
    # tem de virar `None` e ir pra revisão, não virar palpite.
    margem: float = Field(default=0.12, ge=0.0, le=1.0)


class ConfigCidade(BaseModel):
    """O YAML inteiro. `extra=forbid`: campo com typo falha alto, não silencia."""

    model_config = ConfigDict(extra="forbid")

    cidade: str = Field(min_length=1)
    uf: str = Field(min_length=2, max_length=2)
    canal_youtube: str
    site_camara: str = ""
    # Raiz da instância SAPL da câmara (https://sapl.<cidade>.<uf>.leg.br),
    # quando ela usa o sistema do Interlegis. Vazio = sem SAPL conhecido.
    # Só é lida por `coleta/sapl_cadastro.py`, que produz relatório: nada
    # entra no cadastro por esta chave sem decisão humana.
    sapl: str = ""
    fuso: str = "America/Sao_Paulo"
    ritual: Ritual = Field(default_factory=Ritual)
    ingestao: ConfigIngestao = Field(default_factory=ConfigIngestao)
    atas: ConfigAtas = Field(default_factory=ConfigAtas)
    legislatura: Legislatura | None = None
    toponimos: list[Toponimo] = Field(default_factory=list)
    vereadores: list[Vereador] = Field(min_length=1)
    # Citáveis que não podem falar. Escopo separado por construção: ver
    # `resolver_falante` vs `resolver_mencao`.
    entidades: list[Entidade] = Field(default_factory=list)
    vocabulario_extra: list[TermoVocabulario] = Field(default_factory=list)
    nomes: LimiaresNome = Field(default_factory=LimiaresNome)
    # Liga a regra "campo sem fonte declarada reprova a validação". Fica
    # opcional porque os dois
    # cadastros que existiam antes dela, Goiânia e Itaperuna, carregam a
    # procedência em comentário, que é prosa para humano e não é legível por
    # máquina. Ligá-la retroativamente apagaria essa prosa ou reprovaria os
    # dois arquivos; nenhuma das duas coisas melhora o dado. Todo cadastro
    # gerado nasce com ela ligada.
    procedencia_obrigatoria: bool = False

    @field_validator("uf")
    @classmethod
    def _uf_maiuscula(cls, v: str) -> str:
        if not v.isalpha():
            raise ValueError(f"uf inválida: {v!r}")
        return v.upper()

    @field_validator("fuso")
    @classmethod
    def _fuso_existe(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError(f"fuso desconhecido: {v!r}") from e
        return v

    @field_validator("vereadores")
    @classmethod
    def _ids_unicos(cls, v: list[Vereador]) -> list[Vereador]:
        vistos: set[str] = set()
        for ver in v:
            if ver.id in vistos:
                raise ValueError(f"id duplicado: {ver.id!r}")
            vistos.add(ver.id)
        return v

    @model_validator(mode="after")
    def _id_nao_colide_entre_escopos(self) -> "ConfigCidade":
        ids = {v.id for v in self.vereadores}
        for e in self.entidades:
            if e.id in ids:
                raise ValueError(
                    f"id {e.id!r} está em vereadores E em entidades; "
                    "um id designa uma pessoa em um escopo só"
                )
            ids.add(e.id)
        return self

    @model_validator(mode="after")
    def _procedencia_quando_exigida(self) -> "ConfigCidade":
        if not self.procedencia_obrigatoria:
            return self
        faltas = [
            f"{v.id}: {', '.join(v.campos_sem_fonte())}"
            for v in self.vereadores
            if v.campos_sem_fonte()
        ]
        if faltas:
            raise ValueError(
                "procedencia_obrigatoria está ligada e há campo sem fonte "
                "declarada — campo sem fonte é bug, não campo:\n  "
                + "\n  ".join(faltas)
            )
        return self


# ---------------------------------------------------------------------------
# Cadastro
# ---------------------------------------------------------------------------

# Peso da cobertura: casar 2 de 2 tokens vale mais que casar 1 de 2. Sem isso,
# "<prenome> <sobrenome A>" casaria igualmente bem com "<prenome> <sobrenome B>" (pelo
# primeiro nome) e com "<nome>" (inteiro), e o desempate cairia na
# sorte.
_PISO_COBERTURA = 0.6
# Chave curta demais casa com qualquer coisa por acidente.
_MIN_CHARS_CHAVE = 4
# Não vale comparar janela com chave de tamanho muito diferente.
_MAX_TOKENS_JANELA = 6


TIPOS_TOPONIMO = ("distrito", "bairro", "logradouro", "equipamento", "orgao")

# De onde veio cada entrada. Não é metadado decorativo: lista extraída de
# transcrição não pode ser usada para medir a transcrição de onde saiu, e sem
# este campo a distinção some depois de duas semanas.
FONTES_TOPONIMO = ("ibge", "prefeitura", "ata_oficial", "referencia_humana")


class Toponimo(BaseModel):
    """Lugar, equipamento ou órgão. É coisa, não pessoa.

    Escopo separado de `vereadores` e `entidades` de propósito: topônimo não
    tem mandato, não tem cargo, não pode falar, e confundi-lo com falante seria
    o erro tipo 2 aplicado a lugar. Um sistema que atribui fala à "rua Arlete
    Lichote Tinoco" está tão errado quanto um que a atribui a quem não estava
    na sessão.

    Existe porque o nome livre é a população sem rede: o casamento aproximado
    recupera 100% dos nomes de vereador (há lista fechada) e nada dos nomes de
    rua (não havia). Medido em Itaperuna: 0,41–0,47 de recall bruto, que era o
    recall final.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    nome: str = Field(min_length=2)
    tipo: str
    fonte: str
    variacoes: list[str] = Field(default_factory=list)
    # Topônimo que a pós-correção não recupera. Mesmo critério de
    # `Vereador.grafia_dificil`: este campo recebe resultado de medição, não
    # palpite. Quem o marca é a comparação entre recall bruto e recall após
    # `resolver_toponimo` numa referência humana.
    grafia_dificil: bool = False

    @field_validator("id")
    @classmethod
    def _id_kebab(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", v):
            raise ValueError(f"id deve ser kebab-case: {v!r}")
        return v

    @field_validator("tipo")
    @classmethod
    def _tipo_ok(cls, v: str) -> str:
        if v not in TIPOS_TOPONIMO:
            raise ValueError(f"tipo {v!r} desconhecido; use um de {TIPOS_TOPONIMO}")
        return v

    @field_validator("fonte")
    @classmethod
    def _fonte_ok(cls, v: str) -> str:
        if v not in FONTES_TOPONIMO:
            raise ValueError(f"fonte {v!r} desconhecida; use uma de {FONTES_TOPONIMO}")
        return v

    @property
    def nomes(self) -> list[str]:
        return [self.nome, *self.variacoes]


class IndiceNomes:
    """Formas escritas → id, com veto de ambiguidade.

    Instanciado uma vez por escopo. Dois escopos existem porque "quem pode
    falar" e "quem pode ser citado" são listas diferentes: ex-vereador é
    citado (o projeto dele ainda tramita) e não ocupa a tribuna. Misturar os
    dois ou perde o vínculo da citação, ou abre a tribuna pra quem não tem
    mandato.

    Uma forma que aponta pra mais de uma pessoa é descartada, não desempatada,
    e continua competindo como veto, sem isso a busca aproximada ressuscita o
    empate que o descarte tinha desfeito.
    """

    def __init__(self, rotulo: str):
        self.rotulo = rotulo
        self.chaves: dict[str, str] = {}
        self.ambiguas: dict[str, list[str]] = {}
        self.avisos: list[str] = []
        self._candidatas: dict[str, set[str]] = {}
        # Quem reivindica a chave por uma forma declarada, e não por tolerância
        # a sufixo ausente. Ver `fechar`.
        self._declaradas: dict[str, set[str]] = {}

    def registrar(
        self,
        pid: str,
        formas: Sequence[str],
        sem_primeiro_nome: Sequence[str] = (),
    ) -> None:
        """Indexa as formas de uma pessoa.

        `sem_primeiro_nome` lista formas que não geram chave de primeiro nome
        é o caso do nome civil, que aparece em ato formal por inteiro e cuja
        abreviação geraria chaves como "maria".
        """
        nao_abrevia = {f for f in sem_primeiro_nome}
        for forma in formas:
            toks = tokens_uteis(forma)
            if not toks:
                self.avisos.append(
                    f"[{self.rotulo}] {pid}: forma {forma!r} é só título/partícula, ignorada"
                )
                continue
            self._por_chave(toks, pid)
            # Forma declarada com sufixo indexa também a variante sem ele: o
            # casador pode abreviar uma forma que o cadastro declara, como já
            # abrevia título e partícula: o nome parlamentar tem sufixo
            # e a presidência o diz sem ele.
            #
            # O caminho contrário: acrescentar um sufixo que nenhuma forma
            # declara: é o que `pontuar` veta.
            sem_sufixo = tuple(t for t in toks if t not in SUFIXOS)
            if sem_sufixo and sem_sufixo != toks:
                self._por_chave(sem_sufixo, pid, declarada=False)
            # Primeiro nome: é assim que a presidência chama na prática ("o
            # vereador Fulano"). Sobrenome isolado não entra automaticamente:
            # senão cada "Silva" dito em plenário vira atribuição.
            if forma not in nao_abrevia and toks[0] not in SUFIXOS:
                self._por_chave(toks[:1], pid)

    def _por_chave(self, toks: tuple[str, ...], pid: str,
                   declarada: bool = True) -> None:
        texto = " ".join(toks)
        if len(texto) < _MIN_CHARS_CHAVE:
            return
        self._candidatas.setdefault(texto, set()).add(pid)
        if declarada:
            self._declaradas.setdefault(texto, set()).add(pid)

    def fechar(self) -> "IndiceNomes":
        for chave, ids in self._candidatas.items():
            # Forma declarada ganha de tolerância a sufixo ausente, e ganha sem
            # virar empate. Cadastrado o parente: "João da Silva Filho" como
            # entidade ao lado do vereador "João da Silva", os dois passavam a
            # disputar a chave "joao silva", e o veto derrubava as duas: dizer o
            # nome exato do vereador deixava de resolver. A disputa era falsa.
            # Só um dos dois tem essa forma declarada; o outro só a alcança
            # porque o sistema tolera a marca ausente, e tolerância não vira
            # direito sobre a forma alheia.
            declaradas = self._declaradas.get(chave, set())
            donos = declaradas if declaradas else ids
            if len(ids) > len(donos):
                self.avisos.append(
                    f"[{self.rotulo}] {chave!r} fica com "
                    f"{', '.join(sorted(donos))}: é forma declarada. "
                    f"Perderam por só alcançá-la sem a marca de parentesco: "
                    f"{', '.join(sorted(ids - donos))}"
                )
            if len(donos) == 1:
                self.chaves[chave] = next(iter(donos))
            else:
                ordenados = sorted(donos)
                self.ambiguas[chave] = ordenados
                self.avisos.append(
                    f"[{self.rotulo}] forma ambígua {chave!r} descartada; "
                    f"disputada por {', '.join(ordenados)}"
                )
        return self

    def pontuar(
        self, janelas: Sequence[str], total_chars: int,
        sufixos_exigidos: frozenset[str] = frozenset(),
    ) -> tuple[dict[str, tuple[float, str]], float]:
        """Pontua as chaves do índice contra as janelas da entrada.

        `sufixos_exigidos` são os marcos de parentesco que a entrada traz.
        Quem não declara o marco não compete: dito "Fulano Filho", só casam as
        formas declaradas que também dizem "Filho". Sem isso o marco era
        silenciosamente descartado e o pai levava a fala do filho.

        O sufixo abre a porta; ele não ajuda a passar por ela. Quando a
        entrada traz o marco, as `janelas` já vêm sem ele e a chave é comparada
        pela sua parte sem o marco. O marco é idêntico nos dois lados por
        construção: foi ele que decidiu quem entra, e deixá-lo na conta de
        similaridade só diluiria a diferença entre as partes que importam.
        Medido numa ata: com o marco na conta, um nome terminado em "Júnior"
        casava com um ex-vereador de outro nome acima do limiar, porque
        " junior" respondia pela maior parte dos caracteres comparados. Sem ele,
        a comparação ficava abaixo do limiar.

        O filtro vale igual para as chaves ambíguas: elas competem como veto, e
        um veto que o sufixo já derrubou não tem por que derrubar mais nada.
        """
        def compativel(chave: str) -> bool:
            return sufixos_exigidos <= set(chave.split())

        def base(chave: str) -> str:
            if not sufixos_exigidos:
                return chave
            return " ".join(t for t in chave.split() if t not in SUFIXOS)

        melhor: dict[str, tuple[float, str]] = {}
        for chave, pid in self.chaves.items():
            if not compativel(chave) or not base(chave):
                continue
            score = _pontuar_chave(base(chave), janelas, total_chars)
            if score > melhor.get(pid, (0.0, ""))[0]:
                melhor[pid] = (score, chave)
        ambiguo = max(
            (_pontuar_chave(base(c), janelas, total_chars)
             for c in self.ambiguas if compativel(c) and base(c)),
            default=0.0,
        )
        return melhor, ambiguo


def _pontuar_chave(chave: str, janelas: Sequence[str], total_chars: int) -> float:
    melhor = 0.0
    lk = len(chave)
    for janela in janelas:
        # Corte exato, não heurístico: a distância de edição é pelo menos a
        # diferença de comprimento, então similaridade <= 1 - |dl|/max. Se
        # isso já fica abaixo do piso, nem vale computar Levenshtein.
        lj = len(janela)
        if abs(lj - lk) >= 0.5 * max(lj, lk):
            continue
        sim = similaridade(janela, chave)
        if sim < 0.5:
            continue
        # Cobertura: fração da entrada que a chave explica. Casar o nome
        # inteiro vale mais que casar só o primeiro nome.
        #
        # Medida em caracteres, não em tokens: um sobrenome extra que o ASR
        # captou ("<nome> <sobrenome> da Silva") tira menos do score do que
        # tiraria contando 1 token de 3.
        cobertura = len(janela) / total_chars
        melhor = max(melhor, sim * (_PISO_COBERTURA + (1 - _PISO_COBERTURA) * cobertura))
    return melhor


def _janelas(entrada: tuple[str, ...]) -> tuple[list[str], int]:
    n = len(entrada)
    return (
        [
            " ".join(entrada[i:i + tam])
            for tam in range(1, min(n, _MAX_TOKENS_JANELA) + 1)
            for i in range(n - tam + 1)
        ],
        len(" ".join(entrada)),
    )


class Cadastro:
    """Interface de consulta sobre o YAML de uma cidade."""

    def __init__(self, config: ConfigCidade, origem: Path | None = None):
        self.config = config
        self.origem = origem
        self._por_id: dict[str, Vereador] = {v.id: v for v in config.vereadores}
        # Avisos são coisas que não invalidam o cadastro mas que um humano
        # precisa ver: sobretudo chaves ambíguas, que são falantes que o
        # sistema deliberadamente deixará de identificar.
        self.avisos: list[str] = []
        self._por_entidade: dict[str, Entidade] = {e.id: e for e in config.entidades}
        self._anuncio = [re.compile(p, re.IGNORECASE) for p in config.ritual.anuncio]
        self._fim = [re.compile(p, re.IGNORECASE) for p in config.ritual.fim]
        self._continuacao = [re.compile(p, re.IGNORECASE) for p in config.ritual.continuacao]
        self._cache_falantes: dict[frozenset[str], IndiceNomes] = {}
        self._indexar()

    # -- carregamento -------------------------------------------------------

    @classmethod
    def carregar(cls, caminho: str | Path) -> "Cadastro":
        caminho = Path(caminho)
        if not caminho.exists():
            raise ErroCadastro(f"cadastro não encontrado: {caminho}")
        try:
            bruto = yaml.safe_load(caminho.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            raise ErroCadastro(f"YAML malformado em {caminho}: {e}") from e
        if not isinstance(bruto, dict):
            raise ErroCadastro(f"{caminho}: esperado um mapeamento no topo")
        try:
            config = ConfigCidade.model_validate(bruto)
        except ValidationError as e:
            raise ErroCadastro(f"cadastro inválido em {caminho}:\n{e}") from e
        return cls(config, origem=caminho)

    # -- acesso -------------------------------------------------------------

    @property
    def cidade(self) -> str:
        return self.config.cidade

    @property
    def uf(self) -> str:
        return self.config.uf

    @property
    def fuso(self) -> ZoneInfo:
        return ZoneInfo(self.config.fuso)

    @property
    def vereadores(self) -> list[Vereador]:
        return list(self.config.vereadores)

    @property
    def ids(self) -> list[str]:
        return list(self._por_id)

    def auditar_procedencia(self) -> dict[str, list[str]]:
        """Quais campos preenchidos não dizem de onde vieram.

        Roda em qualquer cadastro, com ou sem `procedencia_obrigatoria`. Num
        cadastro antigo o resultado é grande, e ele mede quanto da procedência
        está só em comentário.
        """
        return {
            v.id: faltas
            for v in self.config.vereadores
            if (faltas := v.campos_sem_fonte())
        }

    def fila_humana(self) -> dict[str, list[str]]:
        """Entradas que exigem decisão humana, e por quê."""
        return {
            v.id: list(v.revisao_humana)
            for v in self.config.vereadores
            if v.revisao_humana
        }

    def __contains__(self, vereador_id: object) -> bool:
        return vereador_id in self._por_id

    def __len__(self) -> int:
        return len(self._por_id)

    def __iter__(self) -> Iterator[Vereador]:
        return iter(self.config.vereadores)

    def vereador(self, vereador_id: str) -> Vereador:
        try:
            return self._por_id[vereador_id]
        except KeyError:
            raise ErroCadastro(f"id fora do cadastro: {vereador_id!r}") from None

    # -- cargos -------------------------------------------------------------

    def cargos_em(self, vereador_id: str, data: dt.date | dt.datetime | str) -> list[str]:
        """Todos os cargos vigentes na data. Acumular cargo é comum."""
        data = _como_data(data)
        return [c.cargo for c in self.vereador(vereador_id).cargos if c.vigente_em(data)]

    def cargo_em(self, vereador_id: str, data: dt.date | dt.datetime | str) -> str | None:
        """Cargo vigente na data, ou None.

        Havendo mais de um, vence a ordem de declaração no YAML: a casa
        legislativa é quem sabe qual cargo é o principal, não o código.
        """
        vigentes = self.cargos_em(vereador_id, data)
        return vigentes[0] if vigentes else None

    def quem_ocupa(self, cargo: str, data: dt.date | dt.datetime | str) -> str | None:
        """Id de quem ocupava o cargo na data. Útil pra achar a presidência."""
        data = _como_data(data)
        alvo = normalizar(cargo)
        for ver in self.config.vereadores:
            for c in ver.cargos:
                if normalizar(c.cargo) == alvo and c.vigente_em(data):
                    return ver.id
        return None

    # -- ritual -------------------------------------------------------------

    @property
    def padroes_anuncio(self) -> list[re.Pattern[str]]:
        return list(self._anuncio)

    @property
    def padroes_fim(self) -> list[re.Pattern[str]]:
        return list(self._fim)

    @property
    def padroes_continuacao(self) -> list[re.Pattern[str]]:
        return list(getattr(self, "_continuacao", []))

    def limpar_ritual(self, texto: str) -> str:
        """Tira a formulação do ritual, deixando só o que pode ser nome.

        Serve pra `resolver_nome` aceitar tanto o nome isolado quanto a frase
        inteira do anúncio, que é como a atribuição vai entregar quando o padrão
        não tiver grupo de captura. Sem isso, "com a palavra o nobre vereador
        Fulano" perderia por diluição: as palavras do rito contam como parte
        não explicada da entrada e derrubam o score abaixo do limiar.

        Padrão com grupo de captura: o grupo 1 é o nome. Padrão sem grupo: o
        nome é o que sobra em volta.
        """
        for padrao in (*self._anuncio, *self._fim):
            m = padrao.search(texto)
            if not m:
                continue
            if padrao.groups:
                return (m.group(1) or "").strip()
            return (texto[:m.start()] + " " + texto[m.end():]).strip()
        return texto

    # -- prompt do ASR ------------------------------------------------------

    def itens_prompt(
        self, apenas_ids: Sequence[str] | None = None
    ) -> list[tuple[int, str, str]]:
        """Candidatos ao prompt como `(prioridade, item, motivo)`, maior primeiro.

        A prioridade é por irrecuperabilidade, não por importância. A pergunta
        é: *o que a pós-correção não consegue desfazer?*

        4. Termo local que colide com palavra comum. "Comurg" → "com urgência"
           produz português legítimo; nada recupera depois.
        3. Topônimo que a pós-correção não recupera. Entrou na alocação depois
           de medido em Itaperuna: `resolver_toponimo` recupera até 25 de 28
           topônimos ditos. Esse 25/28 é teto, não estimativa: a lista de
           topônimos foi extraída da própria referência contra a qual se
           mediu (no único subconjunto de fonte independente, o do IBGE, o
           ganho foi zero). Os que sobram são irrecuperáveis pelo mesmo
           motivo das siglas, só se defendem antes da decodificação.
        2. Nome de grafia que o ASR não alcança sozinho (`grafia_dificil`).
        1. Demais nomes e termos sem colisão conhecida. `resolver_nome()` já
           conserta um sobrenome escrito com uma letra a mais a 0.944; gastar token aqui
           é pagar duas vezes pelo mesmo problema, e a medição de Itaperuna
           mostrou que o cadastro recupera 100% dos nomes de vereador, então
           este nível é o primeiro a cair quando falta espaço.
        0. Cabeçalho, só contexto de estilo.

        Partido fica de fora, em qualquer orçamento: filiação vem do cadastro e
        nunca precisa sair do áudio. Ainda por cima "Cidadania", "Avante" e
        "Republicanos" são palavras comuns, então enviesar o decoder pra elas
        piora o texto corrido em troca de nada.
        """
        alvos = self.config.vereadores
        if apenas_ids is not None:
            faltando = [i for i in apenas_ids if i not in self._por_id]
            if faltando:
                raise ErroCadastro(f"ids fora do cadastro: {faltando}")
            alvos = [v for v in alvos if v.id in set(apenas_ids)]

        itens: list[tuple[int, str, str]] = []
        for t in self.config.vocabulario_extra:
            if t.critico:
                itens.append((4, t.termo, f"colide com {t.colide_com!r}"))
        for top in self.config.toponimos:
            if top.grafia_dificil:
                itens.append((3, top.nome, "topônimo que a pós-correção não recupera"))
        for v in alvos:
            if v.grafia_dificil:
                itens.append((2, v.nome_parlamentar, "grafia difícil"))
        for v in alvos:
            if not v.grafia_dificil:
                itens.append((1, v.nome_parlamentar, "nome recuperável por resolver_nome"))
        for t in self.config.vocabulario_extra:
            if not t.critico:
                itens.append((1, t.termo, "termo sem colisão conhecida"))
        return itens

    def gerar_hotwords(
        self,
        max_tokens: int = LIMITE_PROMPT_TOKENS,
        apenas_ids: Sequence[str] | None = None,
        contador: Callable[[str], int] | None = None,
    ) -> str:
        """Mesmo vocabulário, montado para o parâmetro `hotwords`.

        Duas diferenças em relação ao `initial_prompt`, e as duas importam:

        1. Ordem invertida. O faster-whisper corta hotwords com
           `[: max_length // 2 - 1]`, preserva a cabeça. Então o mais
           irrecuperável vai primeiro, e não por último.
        2. Sem cabeçalho. `hotwords` é lista de viés, não contexto de
           estilo; a frase "Sessão da Câmara Municipal de..." só gastaria
           orçamento.

        Existe porque o `initial_prompt` é inerte neste pipeline: com
        `condition_on_previous_text=False`, o faster-whisper faz
        `prompt_reset_since = len(all_tokens)` depois de cada janela, e o
        prompt inicial deixa de ser visto a partir da segunda. `hotwords`
        entra em `get_prompt` a cada janela e não sofre esse reset.
        """
        return self._montar_vocabulario(
            max_tokens, apenas_ids, contador, cabecalho="", mais_importante_no_fim=False
        )

    def gerar_initial_prompt(
        self,
        max_tokens: int = LIMITE_PROMPT_TOKENS,
        apenas_ids: Sequence[str] | None = None,
        contador: Callable[[str], int] | None = None,
    ) -> str:
        """Viés de vocabulário pro Whisper, derivado do cadastro.

        Nunca escrever esta string à mão: cidade nova, prompt novo, de graça.

        A string sai montada na ordem inversa da prioridade, porque a truncagem
        do faster-whisper preserva a cauda (ver `LIMITE_PROMPT_TOKENS`). O que
        mais importa fica por último, onde o corte não alcança.

        `apenas_ids` estreita aos presentes de uma sessão e libera orçamento:
        é o que a lista de oradores da ata permite fazer em rotina.

        Aviso medido em 2026-08-17 (ver pesquisa/experimentos/vies-no-decodificador/README.md): neste pipeline
        o initial_prompt condiciona apenas a primeira janela de 30 s, porque
        `condition_on_previous_text=False` zera o prompt a cada janela. Para
        viés que valha na sessão inteira, use `gerar_hotwords()`.
        """
        return self._montar_vocabulario(
            max_tokens, apenas_ids, contador,
            cabecalho=f"Sessão da Câmara Municipal de {self.cidade}, {self.uf}.",
            mais_importante_no_fim=True,
        )

    def _montar_vocabulario(
        self,
        max_tokens: int,
        apenas_ids: Sequence[str] | None,
        contador: Callable[[str], int] | None,
        cabecalho: str,
        mais_importante_no_fim: bool,
    ) -> str:
        if contador is None:
            try:
                contador = contar_tokens
                contador("aquecendo o tokenizer")
            except ErroCadastro:
                log.warning(
                    "tokenizer indisponível; contando por estimativa. "
                    "A truncagem real pode não bater com a calculada aqui."
                )
                contador = _tokens_aprox

        candidatos = sorted(self.itens_prompt(apenas_ids), key=lambda c: -c[0])

        def montar(escolhidos: list[tuple[int, str, str]]) -> str:
            # A ponta que a truncagem preserva recebe o mais irrecuperável.
            corpo = [i[1] for i in sorted(
                escolhidos, key=lambda c: c[0] if mais_importante_no_fim else -c[0])]
            if not corpo:
                return cabecalho
            lista = ", ".join(corpo) + "."
            return f"{cabecalho} {lista}" if cabecalho else lista

        escolhidos: list[tuple[int, str, str]] = []
        descartados: list[tuple[int, str, str]] = []
        for cand in candidatos:
            if contador(montar([*escolhidos, cand])) <= max_tokens:
                escolhidos.append(cand)
            else:
                descartados.append(cand)

        if descartados:
            criticos = [d for d in descartados if d[0] == 3]
            log.warning(
                "initial_prompt: %d itens não couberam em %d tokens (%s...)",
                len(descartados), max_tokens,
                ", ".join(d[1] for d in descartados[:6]),
            )
            if criticos:
                # Aqui o prompt deixa de fazer a única coisa que só ele faz.
                log.error(
                    "initial_prompt: %d termos CRÍTICOS descartados (%s). "
                    "Use apenas_ids ou reduza o cadastro do prompt.",
                    len(criticos), ", ".join(c[1] for c in criticos),
                )
        return montar(escolhidos)

    # -- resolução de nome --------------------------------------------------

    def _indexar(self) -> None:
        """Constrói os dois índices. São deliberadamente distintos.

        `falantes` só tem vereadores da legislatura vigente: é o escopo
        estrito, onde o veto de ambiguidade protege a atribuição e não pode
        afrouxar. `mencoes` acrescenta ex-vereadores, executivo e servidores:
        projeto tramita mais que mandato, e "de autoria da vereadora Fulana"
        precisa achar a Fulana sem que ela vire oradora possível.
        """
        self.falantes = IndiceNomes("falante")
        self.mencoes = IndiceNomes("menção")
        self.toponimos_idx = IndiceNomes("topônimo")
        for ver in self.config.vereadores:
            civis = [ver.nome_civil] if ver.nome_civil else []
            for idx in (self.falantes, self.mencoes):
                idx.registrar(ver.id, ver.nomes, sem_primeiro_nome=civis)
        for ent in self.config.entidades:
            self.mencoes.registrar(ent.id, ent.nomes)
        for top in self.config.toponimos:
            self.toponimos_idx.registrar(top.id, top.nomes, sem_primeiro_nome=top.nomes)
        self.falantes.fechar()
        self.mencoes.fechar()
        self.toponimos_idx.fechar()
        self.avisos += (self.falantes.avisos + self.mencoes.avisos
                        + self.toponimos_idx.avisos)
        self._por_toponimo = {top.id: top for top in self.config.toponimos}

    # Compatibilidade: o escopo padrão continua sendo o de falante.
    @property
    def _chaves(self) -> dict[str, str]:
        return self.falantes.chaves

    @property
    def chaves_ambiguas(self) -> dict[str, list[str]]:
        return self.falantes.ambiguas

    def _pontuar(
        self, texto: str, indice: IndiceNomes
    ) -> tuple[dict[str, tuple[float, str]], float]:
        entrada = tokens_uteis(self.limpar_ritual(texto))
        if not entrada:
            return {}, 0.0
        exigidos = sufixos_de(entrada)
        # Com marco de parentesco na entrada, ele sai da conta de similaridade
        # e vira só o portão de quem compete: ver `IndiceNomes.pontuar`.
        # Entrada feita só de marco ("filho") não identifica ninguém.
        base = tuple(t for t in entrada if t not in SUFIXOS) if exigidos else entrada
        if not base:
            return {}, 0.0
        janelas, total = _janelas(base)
        return indice.pontuar(janelas, total, exigidos)

    def _decidir(
        self, texto: str, indice: IndiceNomes,
        limiar: float | None, margem: float | None,
    ) -> tuple[str, float] | None:
        """Regra de decisão, idêntica nos três escopos.

        `None` significa uma de quatro coisas, e todas viram `desconhecido` rio
        abaixo: não parece ninguém, parece duas pessoas igualmente, a forma
        dita é ambígua no próprio cadastro, ou o dito traz marca de parentesco
        que nenhuma forma declarada traz.

        A quarta vale nos três escopos, e isso é decisão, não herança de
        implementação. Menção errada é menos grave que atribuição errada, mas
        "Fulano Filho" creditado ao pai é afirmação falsa publicada do mesmo
        jeito, e é no escopo de menção que o parente pode existir de verdade,
        cadastrado como `Entidade`. Frouxar ali seria frouxar justamente onde a
        distinção tem para onde ir.
        """
        limiar = self.config.nomes.limiar if limiar is None else limiar
        margem = self.config.nomes.margem if margem is None else margem

        pontos, ambiguo = self._pontuar(texto, indice)
        if not pontos:
            return None
        ordenado = sorted(pontos.items(), key=lambda kv: -kv[1][0])
        pid, (score, _chave) = ordenado[0]
        if score < limiar:
            return None
        if len(ordenado) > 1 and score - ordenado[1][1][0] < margem:
            return None  # empate técnico: manda pra revisão, não chuta
        if score - ambiguo < margem:
            return None  # o dito serve igualmente a duas pessoas do cadastro
        return pid, round(score, 4)

    # -- escopo 1: quem pode falar -------------------------------------------

    def mandato_vigente(self, vereador_id: str, data: dt.date | dt.datetime | str) -> bool:
        """O vereador tinha mandato nesta data?

        Mandato próprio vence a legislatura (suplente que assume no meio).
        Sem nenhum dos dois declarados, assume vigente: cadastro antigo
        continua funcionando.
        """
        ver = self.vereador(vereador_id)
        d = _como_data(data)
        if ver.mandato is not None:
            return ver.mandato.vigente_em(d)
        if self.config.legislatura is not None:
            return self.config.legislatura.vigente_em(d)
        return True

    def _indice_falantes_em(self, data: dt.date | dt.datetime | str | None) -> IndiceNomes:
        if data is None:
            return self.falantes
        vigentes = frozenset(
            v.id for v in self.config.vereadores if self.mandato_vigente(v.id, data)
        )
        if vigentes == frozenset(self._por_id):
            return self.falantes
        if vigentes not in self._cache_falantes:
            # Reindexar, e não filtrar depois: um vereador fora de mandato não
            # pode nem vencer nem vetar. Filtrar o vencedor a posteriori deixa
            # ele derrubar o certo por margem.
            idx = IndiceNomes("falante")
            for ver in self.config.vereadores:
                if ver.id in vigentes:
                    civis = [ver.nome_civil] if ver.nome_civil else []
                    idx.registrar(ver.id, ver.nomes, sem_primeiro_nome=civis)
            self._cache_falantes[vigentes] = idx.fechar()
        return self._cache_falantes[vigentes]

    def resolver_falante(
        self,
        texto: str,
        data: dt.date | dt.datetime | str | None = None,
        limiar: float | None = None,
        margem: float | None = None,
    ) -> tuple[str, float] | None:
        """Casa uma string do ASR contra quem podia estar na tribuna.

        Escopo estrito: só vereador com mandato vigente em `data`. Devolve
        `(vereador_id, score)` ou `None`, nunca nome livre.

        É aqui que o veto de ambiguidade protege a atribuição, e ele não
        afrouxa: atribuir fala à pessoa errada é o pior defeito do sistema.
        """
        return self._decidir(texto, self._indice_falantes_em(data), limiar, margem)

    # Nome anterior, mantido: `resolver_nome` era o escopo de falante desde a
    # primeira versão e é assim que o resto do código e os testes o chamam.
    resolver_nome = resolver_falante

    # -- escopo 2: quem pode ser citado ---------------------------------------

    def tipo_de(self, pid: str, data: dt.date | dt.datetime | str | None = None) -> str:
        """`vereador` se tinha mandato na data; senão o tipo declarado."""
        if pid in self._por_id:
            if data is None or self.mandato_vigente(pid, data):
                return "vereador"
            return "vereador_anterior"
        return self._por_entidade[pid].tipo

    def resolver_mencao(
        self,
        texto: str,
        data: dt.date | dt.datetime | str | None = None,
        limiar: float | None = None,
        margem: float | None = None,
    ) -> tuple[str, str, float] | None:
        """Casa uma string do ASR contra quem pode ser citado.

        Escopo ampliado: vereadores, ex-vereadores, executivo, servidores.
        Devolve `(entidade_id, tipo, score)` ou `None`.

        `data` não filtra: citação fala do passado por natureza, um projeto
        de 2021 é citado em 2026 com o nome de quem já não tem mandato. A data
        serve pra dizer o `tipo`: a mesma pessoa é `vereador` na sessão em que
        estava em exercício e `vereador_anterior` depois.

        Ambiguidade continua vetada. Menção errada é menos grave que
        atribuição errada, mas ainda é afirmação falsa publicada.
        """
        r = self._decidir(texto, self.mencoes, limiar, margem)
        if r is None:
            return None
        pid, score = r
        return pid, self.tipo_de(pid, data), score

    # -- escopo 3: lugar, que não é pessoa -----------------------------------

    def resolver_toponimo(
        self, texto: str, limiar: float | None = None, margem: float | None = None,
    ) -> tuple[str, float] | None:
        """Casa uma string do ASR contra a toponímia da cidade.

        Mesma disciplina dos outros dois escopos: devolve id do cadastro ou
        `None`, nunca string livre, e a ambiguidade é vetada no momento do
        match: "rua José" com dois José indexados não resolve para nenhum.

        Escopo à parte porque lugar não é pessoa: um topônimo nunca pode virar
        falante, e resolver "Boa Sorte" para um vereador seria erro tipo 2
        com outra roupa. Os índices são separados e não se falam.

        Topônimo não gera chave de primeiro nome. "Rua Arlete Lichote Tinoco"
        não indexa "arlete": nome de rua é a coisa inteira, e abreviar produziria
        colisão com pessoa, que é exatamente o que este escopo existe para
        evitar.
        """
        return self._decidir(texto, self.toponimos_idx, limiar, margem)

    def toponimo(self, tid: str) -> Toponimo:
        if tid not in self._por_toponimo:
            raise ErroCadastro(f"topônimo fora do cadastro: {tid!r}")
        return self._por_toponimo[tid]

    @property
    def toponimos(self) -> list[Toponimo]:
        return list(self.config.toponimos)

    def nome_de(self, pid: str) -> str:
        """Nome de exibição de qualquer id, dos dois escopos."""
        if pid in self._por_id:
            return self._por_id[pid].nome_parlamentar
        if pid in self._por_entidade:
            return self._por_entidade[pid].nome
        if pid in self._por_toponimo:
            return self._por_toponimo[pid].nome
        raise ErroCadastro(f"id fora do cadastro: {pid!r}")

    def explicar_nome(
        self, texto: str, top: int = 5, escopo: str = "falante",
        data: dt.date | dt.datetime | str | None = None,
    ) -> list[tuple[str, float, str]]:
        """Ranking completo, pra depurar por que algo resolveu (ou não).

        `data` filtra o escopo de falante por mandato, igual a
        `resolver_falante`. Sem ela a explicação usava o índice sem filtro e
        contradizia o veredito: um nome sem mandato na data saía como `None`
        no veredito e como 1.000 no ranking, sem nada dizendo por quê, que é
        exatamente a pergunta que esta função existe para responder.

        A linha de veto por ambiguidade é acrescentada depois do corte por
        `top`, então ela nunca é perdida. Quem chama deve passar `top`, não
        fatiar o retorno.
        """
        indice = (self._indice_falantes_em(data) if escopo == "falante"
                  else self.toponimos_idx if escopo == "toponimo"
                  else self.mencoes)
        pontos, ambiguo = self._pontuar(texto, indice)
        ordenado = sorted(pontos.items(), key=lambda kv: -kv[1][0])[:top]
        linhas = [(vid, round(s, 4), chave) for vid, (s, chave) in ordenado]
        if ambiguo > 0:
            linhas.append(("(veto por ambiguidade)", round(ambiguo, 4), "—"))
        exigidos = sufixos_de(tokens_uteis(self.limpar_ritual(texto)))
        if exigidos:
            # Sem esta linha, "nenhum candidato" e "todos os candidatos foram
            # filtrados pelo sufixo" ficam com a mesma aparência, que é
            # exatamente a pergunta que `explicar_nome` existe para responder.
            linhas.append(
                (f"(só formas declaradas com {', '.join(sorted(exigidos))})",
                 0.0, "—"))
        return linhas


def _como_data(data: dt.date | dt.datetime | str) -> dt.date:
    if isinstance(data, dt.datetime):
        return data.date()
    if isinstance(data, dt.date):
        return data
    try:
        return dt.date.fromisoformat(str(data)[:10])
    except ValueError as e:
        raise ErroCadastro(f"data inválida: {data!r}") from e


def _tokens_aprox(texto: str) -> int:
    """Estimativa grosseira. Só como último recurso: ver `contar_tokens`."""
    return max(1, round(len(texto) / 3.3))


_tokenizers: dict[str, Any] = {}


def _obter_tokenizer(modelo: str = MODELO_TOKENIZER) -> Any:
    if modelo not in _tokenizers:
        try:
            from huggingface_hub import snapshot_download
            from tokenizers import Tokenizer
        except ImportError as e:  # pragma: no cover
            raise ErroCadastro(
                "contar_tokens exige o tokenizer do modelo: "
                "pip install -e '.[asr]'"
            ) from e
        dir_modelo = snapshot_download(modelo, allow_patterns=["tokenizer.json"])
        _tokenizers[modelo] = Tokenizer.from_file(
            str(Path(dir_modelo) / "tokenizer.json")
        )
    return _tokenizers[modelo]


def contar_tokens(texto: str, modelo: str = MODELO_TOKENIZER) -> int:
    """Conta tokens como o faster-whisper conta: tokenizer real, não regra de três.

    Inclui o espaço à esquerda que o `transcribe` prefixa
    (`" " + initial_prompt.strip()`); sem ele a contagem erra pra menos
    justamente na fronteira onde a truncagem decide o que sobrevive.
    """
    tok = _obter_tokenizer(modelo)
    return len(tok.encode(" " + texto.strip(), add_special_tokens=False).ids)


def truncar_como_whisper(texto: str, limite: int = LIMITE_PROMPT_TOKENS,
                         modelo: str = MODELO_TOKENIZER) -> str:
    """Aplica o corte que o faster-whisper aplicaria: mantém a cauda.

    Existe pra que o teste verifique o comportamento real em vez de confiar
    no comentário acima.
    """
    tok = _obter_tokenizer(modelo)
    ids = tok.encode(" " + texto.strip(), add_special_tokens=False).ids
    return tok.decode(ids[-limite:])


def carregar(caminho: str | Path) -> Cadastro:
    """Atalho: `cadastro.carregar("dados/cidades/goiania.yaml")`."""
    return Cadastro.carregar(caminho)


# ---------------------------------------------------------------------------
# CLI: valida o cadastro e testa resolução de nome sem abrir o Python.
# ---------------------------------------------------------------------------

def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cadastro", help="caminho do YAML da cidade")
    ap.add_argument("--resolver", metavar="TEXTO", action="append", default=[],
                    help="testa resolução de um nome nos dois escopos (pode repetir)")
    ap.add_argument("--data", metavar="AAAA-MM-DD", default=None,
                    help="data da sessão; filtra o escopo de falante por mandato")
    ap.add_argument("--prompt", action="store_true",
                    help="imprime o initial_prompt derivado")
    ap.add_argument("--cargos-em", metavar="AAAA-MM-DD",
                    help="lista quem ocupa cargo na data")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="aviso: %(message)s")
    try:
        cad = Cadastro.carregar(args.cadastro)
    except ErroCadastro as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1

    print(f"{cad.cidade}/{cad.uf} — {len(cad)} vereadores, fuso {cad.config.fuso}")
    print(f"{len(cad._chaves)} formas indexadas, "
          f"{len(cad.chaves_ambiguas)} descartadas por ambiguidade")
    for aviso in cad.avisos:
        print(f"  aviso: {aviso}")

    if args.cargos_em:
        data = _como_data(args.cargos_em)
        print(f"\ncargos vigentes em {data}:")
        for ver in cad:
            for cargo in cad.cargos_em(ver.id, data):
                print(f"  {cargo:<40} {ver.nome_parlamentar}")

    if args.prompt:
        p = cad.gerar_initial_prompt()
        print(f"\ninitial_prompt ({_tokens_aprox(p)} tokens aprox.):\n{p}")

    for texto in args.resolver:
        print(f"\n{texto!r}")
        f = cad.resolver_falante(texto, args.data)
        if f:
            print(f"  falante: {f[0]} ({cad.nome_de(f[0])}) score={f[1]}")
        else:
            print("  falante: None")
        m = cad.resolver_mencao(texto, args.data)
        if m:
            print(f"  menção:  {m[0]} ({cad.nome_de(m[0])}) tipo={m[1]} score={m[2]}")
        else:
            print("  menção:  None")
        for escopo in ("falante", "mencao"):
            # `top=3`, não `[:3]`: o veto por ambiguidade é a última linha, e
            # fatiar o retorno o descartava justamente quando havia candidatos
            # demais, ou seja, quando ele mais importa.
            for pid, score, chave in cad.explicar_nome(
                    texto, top=3, escopo=escopo, data=args.data):
                print(f"    [{escopo:<7}] {score:.3f}  {pid:<28} via {chave!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
