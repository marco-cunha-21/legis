"""Monta `dados/cidades/<slug>.yaml` a partir do TSE, do SAPL e do site da Casa.

Responde se dá para montar o cadastro de uma Casa sem ninguém que a conheça.
Se dá, o registro alcança cidade sem parceiro local.

Três fontes, cada uma boa em um eixo diferente e ruim em outro:

| fonte | acerta | erra |
|---|---|---|
| TSE (`dados/tse/consulta_cand_2024_*.csv`) | o par nome de urna ↔ nome civil | o conjunto, não sabe de suplente que assumiu |
| SAPL (API do Interlegis) | o par, de novo, pela grafia da Casa | a composição: `ativo` não é "legislatura atual" (muitas Casas não desativam quem saiu) |
| site da Câmara | a composição do dia | formato varia por Casa; muitas vezes só há foto |

Três regras governam a montagem, e nenhuma é negociável:

1. Cada campo carrega procedência. `Vereador.fontes` guarda, por campo, o
   que cada fonte afirmou, com URL, arquivo em disco e sha256. Campo sem fonte
   reprova a validação: o YAML gerado nasce com
   `procedencia_obrigatoria: true`.
2. Conflito entre fontes nunca se resolve em silêncio. As duas grafias
   ficam: a que vence o campo e a que vai para `variacoes`, cada uma com a sua
   fonte. Quando nenhuma fonte é claramente melhor para aquele campo, o
   registro sai com `conflito` e entra na fila humana.
3. Ambiguidade se checa do lado do vereador, não do lado do candidato
   (uma pessoa do TSE não pode casar com dois vereadores, nem dois com um).
   O casamento usa `resolver_falante`, que já
   traz o veto do projeto, e depois conta quantas entradas caíram em cada
   vereador. Mais de uma é ambiguidade, e ambiguidade é revisão humana: nunca
   o primeiro da lista.

O que este módulo não tem: nada específico de cidade. Não há nome de
município, domínio nem formulação de ritual de nenhuma Casa no código. O que
varia por Casa é descoberto (censo, IBGE, DNS do Interlegis) ou vem por
argumento, e termina escrito no YAML, que continua sendo a unidade de
replicação.

Uso:

    python -m legis.novo_cadastro gerar Ipameri --uf GO
    python -m legis.novo_cadastro conferir ipameri --contra site

`conferir --contra site` mede o cadastro gerado contra a página de composição
da própria Casa. Só vale como medida se o site não tiver entrado na
geração: medir contra a própria entrada mediria a entrada contra ela mesma. Por isso
`gerar --sem-site` existe, e por isso `conferir` recusa a medição quando a
fonte `site` aparece no YAML.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import logging
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Sequence

from legis.cadastro import (
    Cadastro,
    ConfigCidade,
    ErroCadastro,
    Procedencia,
    normalizar,
    similaridade,
    tokens_uteis,
)
from legis.censo import BloqueioCenso, Fetcher, ua_de

log = logging.getLogger(__name__)

RAIZ_TSE = Path("dados/tse")
RAIZ_EVIDENCIAS = Path("dados/cadastro")
RAIZ_CIDADES = Path("dados/cidades")
RAIZ_CENSO = Path("dados/censo")
RAIZ_DESCOBERTA = Path("dados/sapl-nacional/descoberta.jsonl")

UA = ua_de("montagem de cadastro de camara municipal a partir de fonte publica")

# O TSE não usa um rótulo só para "elegeu-se": há quociente partidário e média.
ELEITO = ("ELEITO", "ELEITO POR QP", "ELEITO POR MÉDIA", "ELEITO POR MEDIA")

# Caminhos em que uma Câmara costuma publicar a composição. Isto não é
# configuração de cidade: é a convenção dos três CMS que dominam o setor
# (Portal Modelo/Plone do Interlegis, WordPress municipal e os portais
# proprietários). A Casa que não seguir nenhum deles sai com `site: None`, que
# é ausência de evidência e vira pendência: nunca palpite.
CAMINHOS_COMPOSICAO = (
    "/vereadores-em-exercicio/",
    "/vereadores",
    "/parlamentares",
    "/institucional/parlamentares",
    "/institucional/vereadores",
    "/vereadores/",
    "/parlamentares/",
)

# Página de composição do SAPL. Mesmo caminho em toda instalação.
CAMINHO_SAPL = "/api/parlamentares/parlamentar/?format=json&limit=200"

IBGE_DISTRITOS = ("https://servicodados.ibge.gov.br/api/v1/localidades/"
                  "municipios/{ibge}/distritos")
IBGE_MUNICIPIOS = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"


class ErroGeracao(Exception):
    """A geração não pode continuar sem inventar dado."""


def ponteiro_de(guardado: dict, raiz: Path) -> dict:
    """Saída de `Fetcher.guardar` -> campos de `Procedencia`.

    O censo chama de `evidencia` o caminho do artefato e guarda `bytes`;
    `Procedencia` chama de `arquivo` e não guarda tamanho. Traduzir aqui evita
    dois vocabulários para a mesma coisa espalhados pelo módulo.
    """
    return {"arquivo": str(raiz / guardado["evidencia"]),
            "sha256": guardado["sha256"],
            "coletado_em": guardado["coletado_em"]}


def agora() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def kebab(texto: str) -> str:
    s = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return re.sub(r"-{2,}", "-", s) or "sem-nome"


def _sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def titulo(nome: str) -> str:
    """Caixa alta do TSE -> forma legível, sem inventar acento.

    O TSE grava tudo em maiúscula. Publicar assim grita na página e atrapalha o
    casamento por substring; recapitalizar não acrescenta informação nenhuma,
    só devolve a que a caixa apagou. Partículas voltam minúsculas.
    """
    if nome != nome.upper():
        return nome                      # já veio com caixa própria: não mexer
    particulas = {"da", "de", "do", "das", "dos", "e", "di", "du", "del", "la"}
    saida = []
    for i, p in enumerate(nome.lower().split()):
        saida.append(p if (i and p in particulas) else p.capitalize())
    return " ".join(saida)


# ---------------------------------------------------------------------------
# Fonte 1: TSE
# ---------------------------------------------------------------------------

def arquivo_tse(uf: str, raiz: Path = RAIZ_TSE) -> Path:
    """Prefere o arquivo da UF; cai para o consolidado nacional.

    O da UF tem ~10 MB e o nacional 243 MB. Ler o nacional para um município é
    desperdício de minutos, mas ele é o que existe quando só ele foi baixado.
    """
    porta_uf = raiz / f"consulta_cand_2024_{uf.upper()}.csv"
    nacional = raiz / "consulta_cand_2024_BRASIL.csv"
    if porta_uf.exists():
        return porta_uf
    if nacional.exists():
        return nacional
    raise ErroGeracao(
        f"TSE ausente: nem {porta_uf} nem {nacional}. O acesso programático ao "
        "repositório do TSE é bloqueado por WAF; o "
        "arquivo é baixado pelo navegador e colocado em disco."
    )


def ler_tse(uf: str, municipio: str, raiz: Path = RAIZ_TSE) -> tuple[list[dict], dict]:
    """Candidatos a vereador do município, eleitos e suplentes.

    Suplente entra. O par nome de urna ↔ nome civil dele é tão válido quanto o
    de quem se elegeu: o par não muda com posse, licença ou cassação
    O que ele não decide é quem exerce hoje.

    O casamento do nome do município é exato primeiro e aproximado depois,
    dentro da mesma UF: IBGE e TSE divergem na grafia ("Espigão D'Oeste" contra
    "ESPIGÃO DO OESTE") e o exato perde a cidade inteira, devolvendo zero, que
    é indistinguível de "não há dado".
    """
    caminho = arquivo_tse(uf, raiz)
    alvo = normalizar(municipio)
    uf = uf.upper()
    linhas: list[dict] = []
    nomes_ue: set[str] = set()
    with caminho.open(encoding="latin-1", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if r.get("SG_UF", "").strip().upper() != uf:
                continue
            if "VEREADOR" not in r.get("DS_CARGO", "").upper():
                continue
            ue = normalizar(r["NM_UE"])
            nomes_ue.add(ue)
            if ue != alvo:
                continue
            linhas.append(r)

    aproximado = None
    if not linhas:
        melhor, score = None, 0.0
        for ue in nomes_ue:
            s = similaridade(ue, alvo)
            if s > score:
                melhor, score = ue, s
        if melhor is None or score < 0.90:
            raise ErroGeracao(
                f"{municipio}/{uf} não aparece no arquivo do TSE "
                f"({caminho}); melhor aproximação {melhor!r} com {score:.3f}"
            )
        aproximado = melhor
        with caminho.open(encoding="latin-1", newline="") as f:
            for r in csv.DictReader(f, delimiter=";"):
                if (r.get("SG_UF", "").strip().upper() == uf
                        and "VEREADOR" in r.get("DS_CARGO", "").upper()
                        and normalizar(r["NM_UE"]) == melhor):
                    linhas.append(r)

    saida = []
    for r in linhas:
        sit = r["DS_SIT_TOT_TURNO"].strip().upper()
        if sit not in ELEITO and not sit.startswith("SUPLENTE"):
            continue
        saida.append({
            "civil": r["NM_CANDIDATO"].strip(),
            "urna": r["NM_URNA_CANDIDATO"].strip(),
            "partido": r["SG_PARTIDO"].strip(),
            "situacao": sit,
            "eleito": sit in ELEITO,
        })

    proc = {
        "fonte": "tse",
        "url": "https://dadosabertos.tse.jus.br/dataset/candidatos-2024",
        "arquivo": str(caminho),
        "sha256": _sha256(caminho),
        "coletado_em": agora(),
        "detalhe": f"eleição 2024, NM_UE={aproximado or alvo}",
    }
    if not any(c["eleito"] for c in saida):
        nulos = sum(1 for r in linhas
                    if "NULO" in r["DS_SIT_TOT_TURNO"].upper())
        raise ErroGeracao(
            f"{municipio}/{uf}: o TSE tem {len(linhas)} candidatos a vereador e "
            f"NENHUM com situação de eleito ({nulos} com #NULO). Isto não é "
            "falha de casamento — é dado que o TSE não preencheu. Nenhum ajuste "
            "de nome recupera o que não existe."
        )
    return saida, proc


# ---------------------------------------------------------------------------
# Fonte 2: SAPL
# ---------------------------------------------------------------------------

def ler_sapl(host: str, fetch: Fetcher, ibge: str) -> tuple[list[dict], dict] | None:
    """Parlamentares do SAPL, com o par `nome_parlamentar` / `nome_completo`.

    Devolve todos, ativos e inativos, com a marca. Filtrar por `ativo` aqui
    seria confiar num campo que não significa legislatura atual: Rio das
    Ostras devolve 48 ativos para uma Casa de cerca de 15 cadeiras: `ativo`
    não quer dizer legislatura atual.
    """
    base = host if host.startswith("sapl.") else f"sapl.{host}"
    url = f"https://{base}{CAMINHO_SAPL}"
    pessoas: list[dict] = []
    bruto: list[bytes] = []
    for _ in range(40):                      # teto: SAPL pagina de 10 em 10
        try:
            r = fetch.get(url)
        except BloqueioCenso as e:
            log.warning("SAPL recusou: %s", e)
            return None
        if not r or r[0] != 200:
            return None
        bruto.append(r[1])
        try:
            d = json.loads(r[1])
        except json.JSONDecodeError:
            return None
        for p in d.get("results", []):
            pessoas.append({
                "urna": (p.get("nome_parlamentar") or "").strip(),
                "civil": (p.get("nome_completo") or "").strip(),
                "ativo": bool(p.get("ativo")),
                "id_sapl": p.get("id"),
            })
        prox = ((d.get("pagination") or {}).get("links") or {}).get("next")
        if not prox:
            break
        url = prox.replace("http://", "https://", 1)
    if not pessoas:
        return None
    corpo = b"\n".join(bruto)
    ponteiro = ponteiro_de(fetch.guardar(ibge, "sapl.json", corpo), fetch.raiz)
    return pessoas, {"fonte": "sapl", "url": f"https://{base}{CAMINHO_SAPL}",
                     **ponteiro, "detalhe": f"{len(pessoas)} registros"}


# ---------------------------------------------------------------------------
# Fonte 3: site da Câmara
# ---------------------------------------------------------------------------

_SCRIPT = re.compile(r"(?is)<(script|style)\b.*?</\1>")
_IMG_ALT = re.compile(r'(?i)<img[^>]*\balt="([^"]*)"[^>]*>')
# Tag que separa um bloco de texto do seguinte. Ela vira quebra de linha, não
# espaço, e isto não é detalhe de formatação: cada vereador mora no seu
# elemento, e achatar tudo em uma linha só cola os onze nomes num tijolo em que
# nenhum casa. Foi o primeiro resultado desta ferramenta: 1 de 11.
_BLOCO = re.compile(
    r"(?is)</?(?:div|p|li|ul|ol|h[1-6]|br|hr|tr|td|th|table|section|article"
    r"|header|footer|nav|figure|figcaption|dd|dt|dl|blockquote|a|span|strong"
    r"|b|em|i|title|option)\b[^>]*>")
_TAG = re.compile(r"(?s)<[^>]+>")

# Uma forma que pode ser nome de pessoa: duas a seis palavras, iniciais
# maiúsculas (partícula minúscula permitida no meio), sem dígito. É rede
# grossa de propósito: ela pesca também "Mesa Diretora" e "Galeria de
# Presidentes". Quem separa nome de ruído é o casamento contra o
# TSE do município, logo abaixo. Filtrar por regex fina perderia
# "<nome> Filho" e "<nome>" junto com o lixo.
#
# O separador é espaço, nunca `\s`: `\s` casa `\n`, e como `texto_de` marca a
# fronteira entre elementos com quebra de linha, `\s` desfaria justamente a
# separação que ela existe para criar.
_CANDIDATO_NOME = re.compile(
    r"\b([A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’]+"
    r"(?:[ ](?:d[aeoi]s?|e|del|la|[A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’]+)){1,5})"
)
# Nome de urna de uma palavra existe e é comum ("<apelido>").
# Exigir duas palavras perde essas pessoas; aceitar uma palavra transforma em
# candidato toda palavra maiúscula da página, inclusive menu e bairro. Os dois
# regimes rodam, e o resultado sai separado: somá-los esconderia qual metade
# do número é robusta.
_CANDIDATO_PALAVRA = re.compile(r"\b([A-ZÀ-ÖØ-Þ][\wÀ-ÖØ-öø-ÿ'’]{3,})")


def texto_de(corpo: bytes) -> str:
    """HTML -> texto corrido, preservando o `alt` das imagens.

    O `alt` importa: em boa parte das Casas o nome do vereador só existe como
    legenda da foto, e descartar a tag apaga exatamente o dado procurado.
    """
    t = corpo.decode("utf-8", "replace")
    t = _SCRIPT.sub("\n", t)
    t = _IMG_ALT.sub(r"\n\1\n", t)
    t = _BLOCO.sub("\n", t)
    t = _TAG.sub(" ", t)
    t = html.unescape(t)
    linhas = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in t.split("\n")]
    return "\n".join(ln for ln in linhas if ln)


def nomes_no_texto(texto: str, uma_palavra: bool = False) -> list[str]:
    padrao = _CANDIDATO_PALAVRA if uma_palavra else _CANDIDATO_NOME
    vistos, saida = set(), []
    for m in padrao.finditer(texto):
        n = m.group(1).strip()
        chave = normalizar(n)
        if chave and chave not in vistos:
            vistos.add(chave)
            saida.append(n)
    return saida


def ler_site(dominio: str, fetch: Fetcher, ibge: str,
             caminhos: Sequence[str] = CAMINHOS_COMPOSICAO
             ) -> tuple[str, dict] | None:
    """Primeira página de composição que responder com texto.

    Nenhuma tentativa de adivinhar a estrutura da página: o que sai daqui é
    texto corrido, e quem decide o que é nome é o casamento contra o TSE.
    """
    for hospedeiro in (dominio, f"www.{dominio}") if not dominio.startswith("www.") \
            else (dominio,):
        for caminho in caminhos:
            url = f"https://{hospedeiro}{caminho}"
            try:
                r = fetch.get(url)
            except BloqueioCenso as e:
                log.warning("site recusou: %s", e)
                return None
            if not r or r[0] != 200 or len(r[1]) < 2000:
                continue
            texto = texto_de(r[1])
            if len(texto) < 200:
                continue
            nome_arq = "site" + re.sub(r"[^a-z0-9]+", "-", caminho.lower()).strip("-")
            ponteiro = ponteiro_de(
                fetch.guardar(ibge, f"{nome_arq or 'site'}.html", r[1]), fetch.raiz)
            return texto, {"fonte": "site", "url": url, **ponteiro}
    return None


# ---------------------------------------------------------------------------
# Descoberta do município
# ---------------------------------------------------------------------------

def _censo_base(raiz: Path = RAIZ_CENSO) -> dict[str, Any]:
    p = raiz / "base.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _da_descoberta(alvo: str, uf: str | None,
                   arquivo: Path) -> dict[str, Any] | None:
    """Registro da descoberta nacional do SAPL, ou None.

    Só devolve quando o nome casa exato e a UF desambigua: dois municípios com
    o mesmo nome em UFs diferentes, sem --uf, é escolha que não se faz sozinho.
    """
    if not arquivo.exists():
        return None
    achados = []
    with arquivo.open(encoding="utf-8") as fh:
        for linha in fh:
            try:
                reg = json.loads(linha)
            except json.JSONDecodeError:
                continue
            if normalizar(reg.get("municipio") or "") != alvo:
                continue
            if uf and (reg.get("uf") or "").upper() != uf.upper():
                continue
            achados.append(reg)
    if len(achados) != 1:
        return None
    reg = achados[0]
    host = reg.get("host") or ""
    tem_sapl = bool(reg.get("presente"))
    dominio = host[len("sapl."):] if host.startswith("sapl.") else None
    return {"ibge": str(reg["ibge"]), "municipio": reg["municipio"],
            "uf": reg["uf"].upper(), "dominio": dominio,
            "sapl": host if tem_sapl else None, "youtube": None,
            "origem": "descoberta-sapl"}


def localizar(municipio: str, uf: str | None, fetch: Fetcher | None = None,
              raiz_censo: Path = RAIZ_CENSO,
              raiz_descoberta: Path = RAIZ_DESCOBERTA) -> dict[str, Any]:
    """Código IBGE, UF, domínio da Casa e canal, sem nada digitado à mão.

    O censo é consultado primeiro porque ele já tem domínio, SAPL e canal com
    evidência em disco. Fora dele, sobra o IBGE para o par código/UF e a
    convenção `<slug>.<uf>.leg.br` do Interlegis para o domínio, que o censo
    mediu: zero de 86 domínios fora de `.leg.br` rodavam SAPL.
    """
    alvo = normalizar(municipio)
    for reg in _censo_base(raiz_censo).values():
        if normalizar(reg["municipio"]) != alvo:
            continue
        if uf and reg["uf"].upper() != uf.upper():
            continue
        t = reg.get("transmissao") or {}
        canal = (t.get("youtube") or [None])[0]
        if canal and not canal.startswith("http"):
            canal = f"https://www.{canal}" if canal.startswith("youtube.") \
                else f"https://{canal}"
        return {
            "ibge": reg["ibge"],
            "municipio": reg["municipio"],
            "uf": reg["uf"].upper(),
            "dominio": (reg.get("dominio") or {}).get("valor"),
            "sapl": ((reg.get("sapl") or {}).get("host")
                     if (reg.get("sapl") or {}).get("presente") else None),
            "youtube": canal,
            "origem": "censo",
        }

    # Segunda fonte em disco: a descoberta nacional do SAPL
    # (`coleta/sapl_nacional.py`), que mediu, por DNS e pelo esquema da API,
    # o host SAPL de cada um dos 5.571 municípios. Ela cobre o país inteiro e
    # o censo não; consultar o IBGE pela rede quando o par código/UF já está
    # medido em disco é depender de rede à toa.
    achado = _da_descoberta(alvo, uf, raiz_descoberta)
    if achado:
        return achado

    if fetch is None:
        raise ErroGeracao(
            f"{municipio} não está no censo e nenhuma rede foi autorizada para "
            "descobrir o código IBGE"
        )
    r = fetch.get(IBGE_MUNICIPIOS)
    if not r or r[0] != 200:
        raise ErroGeracao("IBGE não respondeu a lista de municípios")
    achados = []
    for m in json.loads(r[1]):
        if normalizar(m["nome"]) != alvo:
            continue
        sigla = None
        for caminho in (("microrregiao", "mesorregiao", "UF"),
                        ("regiao-imediata", "regiao-intermediaria", "UF")):
            no = m
            for k in caminho:
                no = (no or {}).get(k) if isinstance(no, dict) else None
            if isinstance(no, dict):
                sigla = no.get("sigla")
                break
        if uf and (sigla or "").upper() != uf.upper():
            continue
        achados.append((str(m["id"]), m["nome"], (sigla or "").upper()))
    if not achados:
        raise ErroGeracao(f"município {municipio!r} não existe no IBGE")
    if len(achados) > 1:
        ufs = ", ".join(sorted(u for _, _, u in achados))
        raise ErroGeracao(
            f"{municipio!r} existe em mais de uma UF ({ufs}); passe --uf. "
            "Escolher sozinho seria adivinhar de que Casa é o cadastro."
        )
    ibge, nome, sigla = achados[0]
    from legis.censo import slug as slug_interlegis
    return {"ibge": ibge, "municipio": nome, "uf": sigla,
            "dominio": f"{slug_interlegis(nome)}.{sigla.lower()}.leg.br",
            "sapl": None, "youtube": None, "origem": "ibge"}


def distritos_ibge(ibge: str, fetch: Fetcher) -> list[str]:
    """Topônimos oficiais, de fonte independente de qualquer transcrição.

    É a única entrada de toponímia que produz número reportável: lista
    extraída da referência humana mede a si mesma. O ganho medido com o
    subconjunto IBGE foi zero; ele entra porque é barato e independente da
    referência, sem prometer melhora.
    """
    r = fetch.get(IBGE_DISTRITOS.format(ibge=ibge))
    if not r or r[0] != 200:
        return []
    try:
        return [d["nome"] for d in json.loads(r[1])]
    except (json.JSONDecodeError, KeyError, TypeError):
        return []


# ---------------------------------------------------------------------------
# Casamento, com o veto do lado do vereador
# ---------------------------------------------------------------------------

def agrupar_por_vereador(cad: Cadastro, entradas: Sequence[dict],
                         campos: Sequence[str] = ("civil", "urna"),
                         ) -> tuple[dict[str, list[dict]], list[dict], list[dict]]:
    """Resolve cada entrada contra o cadastro e agrupa pelo vereador.

    Devolve `(por_vereador, sem_par, ambiguas_na_entrada)`.

    A pergunta certa é "para este vereador, quantas entradas casam?", não
    "para esta entrada, quantos vereadores casam?". As duas parecem a mesma
    enquanto o conjunto é pequeno, e deixam de ser quando ele cresce: incluir
    suplentes multiplicou o conjunto de Goiânia por ~13× e duas pessoas
    diferentes passaram a casar com o mesmo vereador. Par trocado entre
    pessoas é erro tipo 1 na origem.
    """
    por_vereador: dict[str, list[dict]] = {}
    sem_par: list[dict] = []
    ambiguas: list[dict] = []
    for e in entradas:
        achados: set[str] = set()
        for campo in campos:
            valor = e.get(campo)
            if not valor:
                continue
            r = cad.resolver_falante(valor)
            if r:
                achados.add(r[0])
        if len(achados) == 1:
            por_vereador.setdefault(achados.pop(), []).append(e)
        elif len(achados) > 1:
            ambiguas.append({**e, "casou_com": sorted(achados)})
        else:
            sem_par.append(e)
    return por_vereador, sem_par, ambiguas


# ---------------------------------------------------------------------------
# Semente de ritual e de vocabulário
#
# Não é "código de cidade": nada aqui é lido em tempo de execução por
# `legis/cadastro.py`, que continua tirando ritual e vocabulário só do YAML. É um
# ponto de partida que o gerador escreve no YAML e que a Casa depois corrige.
#
# E entra desconfiado: casar bem na saída do reconhecimento
# não é evidência de que o rito existe: o modelo conhece as fórmulas e pode
# completá-las sozinho. Toda cidade gerada nasce com o ritual marcado como não
# verificado, e a primeira referência humana da Casa é que o confirma.
# ---------------------------------------------------------------------------

# União do que foi medido em duas Casas. Goiânia exige verbo; Itaperuna usa
# vocativo puro e narra em terceira pessoa no passado.
RITUAL_SEMENTE_ANUNCIO = [
    r"com a palavra,?\s+(?:o\s+|a\s+)?(?:nobre\s+)?vereador(?:a)?",
    r"(?:concedo|concedeu|concedida|passo|repasso) a palavra (?:ao|à|a) (?:nobre )?vereador(?:a)?",
    r"tem a palavra (?:o|a) (?:nobre )?vereador(?:a)?",
    r"(?:convido|solicito|solicitou) (?:ao|à|a) (?:nobre )?vereador(?:a)?",
    r"inscrito(?:a)? (?:o|a) vereador(?:a)?",
    r"^\s*vereador(?:a)?\s+([^,.!?]{2,40})",
]
RITUAL_SEMENTE_FIM = [
    r"devolvo a palavra",
    r"obrigad[oa],? (?:senhor|sr\.?) presidente",
    r"era o que (?:eu )?tinha a dizer",
    r"encerro (?:a )?minha fala",
]

# Vocabulário: o gerador não semeia, e isto é decisão, não esquecimento.
#
# Havia aqui uma lista de 17 termos descrita como "léxico do processo
# legislativo municipal brasileiro, que não varia por Casa". Dois deles:
# "Comissão de Constituição, Justiça e Redação" e "Comissão de Finanças e
# Tributação": são a grafia de uma Casa, copiada de `dados/cidades/goiania.yaml`,
# onde o comentário diz "é como a Casa escreve". Outra Câmara escreve CCJ.
# Eram strings de outra cidade entrando no YAML de toda cidade nova.
#
# E o defeito é maior do que a origem das duas linhas, porque
# `vocabulario_extra` alimenta `gerar_hotwords`: o viés que vai ao decoder.
# O custo disso foi medido: três topônimos que
# couberam com 53 tokens de folga, nada descartado, e o WER da leitura da ata
# subiu de 0,1195 para 0,2104 (76% relativo), com a saída encolhendo 82
# palavras em remoções silenciosas.
#
#     "Termo que não pertence à janela não ocupa espaço: degrada ativamente."
#
# O gerador não sabe o que pertence à janela de uma Casa que ninguém ouviu.
# Semear é inferência, e a regra do cadastro é a mesma de sempre: campo sem
# evidência fica vazio, nunca preenchido por palpite.
#
# Por que não a outra saída: semear marcando e segurando fora das hotwords
# até verificação humana: ela exigiria um campo novo em `TermoVocabulario` e
# um filtro novo em `_montar_vocabulario`, isto é, machinery nova no caminho
# do viés, que é o núcleo medido do projeto, para ganhar conveniência. O
# docs/invariantes.md proíbe justamente isso: nenhuma mudança de arquitetura antes de
# saber qual métrica está ruim.
#
# O custo da escolha é real e é humano: alguém digita a lista. Em troca,
# `gerar_hotwords` de uma cidade nova fica com os nomes de vereador e mais
# nada, que é exatamente a parte cujo ganho está medido (p = 0,01182).
VOCABULARIO_SEMENTE: list[str] = []

# O que a fila pede no lugar. Categoria, não termo: dizer "sigla de autarquia"
# não põe palavra nenhuma no decoder.
VOCABULARIO_A_PREENCHER = (
    "siglas de autarquia e empresa municipal (é onde o ASR erra de forma "
    "irrecuperável — quando 'Comurg' vira 'com urgência', o texto resultante é "
    "português perfeito e nenhum casamento aproximado conserta); o nome do "
    "plenário; as comissões como ESTA Casa as escreve; bairros e equipamentos "
    "citados com frequência"
)


# ---------------------------------------------------------------------------
# Montagem
# ---------------------------------------------------------------------------

def _proc(base: dict, valor: str, **extra: Any) -> Procedencia:
    return Procedencia(valor=valor, **{**base, **extra})


def montar(local: dict, tse: list[dict], proc_tse: dict,
           sapl: tuple[list[dict], dict] | None,
           site: tuple[str, dict] | None,
           distritos: Sequence[str] = (),
           legislatura: tuple[int, str, str] = (0, "2025-01-01", "2028-12-31"),
           ) -> tuple[ConfigCidade, list[str]]:
    """Cadastro + fila humana.

    A composição sai do TSE porque é a única fonte com significado definido
    ("elegeu-se em 2024"). Ata e site são mais atuais para esse campo, então o
    que o site disser e o TSE não confirmar entra na fila, em vez de ser
    descartado. O gerador nunca acrescenta sozinho um vereador que nenhuma
    fonte com nome civil sustenta.
    """
    fila: list[str] = []
    eleitos = [c for c in tse if c["eleito"]]
    suplentes = [c for c in tse if not c["eleito"]]

    # --- veto do lado do vereador, antes de existir vereador ---------------
    # Dois eleitos cujo nome de urna normaliza para a mesma forma não podem
    # virar duas entradas indistinguíveis no índice: o veto do `Cadastro`
    # devolveria `None` para os dois e ninguém saberia por quê.
    por_forma: dict[str, list[dict]] = {}
    for c in eleitos:
        por_forma.setdefault(normalizar(c["urna"]), []).append(c)
    colididos = {k: v for k, v in por_forma.items() if len(v) > 1}

    vereadores: list[dict] = []
    ids: set[str] = set()
    for c in eleitos:
        urna, civil = titulo(c["urna"]), titulo(c["civil"])
        vid = kebab(urna)
        if vid in ids:                      # id derivado colidiu
            vid = kebab(f"{urna}-{civil.split()[-1]}")
        ids.add(vid)
        fontes = {
            "nome_parlamentar": [_proc(proc_tse, urna,
                                       detalhe=f"NM_URNA_CANDIDATO, {c['situacao']}")],
            "nome_civil": [_proc(proc_tse, civil, detalhe="NM_CANDIDATO")],
            "partido": [_proc(proc_tse, c["partido"],
                              detalhe="SG_PARTIDO na eleição de 2024; "
                                      "filiação de hoje pode diferir")],
        }
        # Mandato, não legislatura: o número da legislatura varia por Casa e
        # nenhuma fonte usada aqui o traz (Goiânia está na 20ª, Itaperuna na
        # 19ª). O período não varia: quem se elegeu em 2024 toma posse em
        # 01/01/2025 e o mandato vai até 31/12/2028. Registrar o período sem
        # inventar o número é o que dá sentido a `mandato_vigente`.
        fontes["mandato"] = [_proc(
            proc_tse, f"{legislatura[1]}..{legislatura[2]}",
            detalhe="mandato da eleição de 2024; o NÚMERO da legislatura "
                    "nenhuma fonte usada aqui fornece")]
        v = {"id": vid, "nome_parlamentar": urna, "nome_civil": civil,
             "partido": c["partido"],
             "mandato": {"inicio": legislatura[1], "fim": legislatura[2]},
             "variacoes": [], "fontes": fontes,
             "conflito": [], "revisao_humana": []}
        if normalizar(urna) in colididos:
            v["revisao_humana"].append(
                f"nome de urna {urna!r} é idêntico ao de outro eleito: o índice "
                "não distingue os dois e o veto de ambiguidade devolverá None "
                "para ambos"
            )
        vereadores.append(v)

    por_id = {v["id"]: v for v in vereadores}

    # --- cadastro provisório, só para ter o casamento aproximado do projeto -
    #
    # Ele é reconstruído depois de cada fonte, e isso não é zelo: a fonte
    # seguinte casa contra o que a anterior acrescentou. Medido aqui, com o
    # índice congelado no TSE, a página da Casa "não confirmava" Fulano, porque
    # o site escreve "<nome> <sobrenome>" e o TSE grava só "FULANO"; a forma que
    # faltava tinha acabado de chegar pelo SAPL. O mesmo cadastro dava 10 de 11
    # ou 11 de 11 conforme a ordem em que as fontes entravam.
    def indice_atual() -> Cadastro:
        return Cadastro(ConfigCidade.model_validate({
            "cidade": local["municipio"], "uf": local["uf"],
            "canal_youtube": local.get("youtube") or "",
            "vereadores": [
                {"id": v["id"], "nome_parlamentar": v["nome_parlamentar"],
                 "nome_civil": v["nome_civil"],
                 "variacoes": list(v.get("variacoes") or [])}
                for v in vereadores],
        }))

    cad_prov = indice_atual()

    # --- SAPL: o par pela grafia da Casa -----------------------------------
    if sapl:
        pessoas, proc_sapl = sapl
        grupos, _sem, ambig = agrupar_por_vereador(cad_prov, pessoas)
        for e in ambig:
            fila.append(
                f"SAPL {e['urna'] or e['civil']!r} casa com mais de um vereador "
                f"({', '.join(e['casou_com'])}) — não resolvido"
            )
        for vid, cands in grupos.items():
            v = por_id[vid]
            if len(cands) > 1:
                v["revisao_humana"].append(
                    "mais de um registro do SAPL casa com esta pessoa: "
                    + "; ".join(f"{c['urna']} / {c['civil']}" for c in cands)
                )
                fila.append(f"{vid}: {v['revisao_humana'][-1]}")
                continue
            p = cands[0]
            forma = (p["urna"] or "").strip()
            if not forma:
                continue
            v["fontes"].setdefault("nome_parlamentar", []).append(
                _proc(proc_sapl, forma,
                      detalhe=f"nome_parlamentar, ativo={p['ativo']}"))
            if normalizar(forma) != normalizar(v["nome_parlamentar"]):
                # Nenhuma das duas é claramente melhor: o TSE guarda o registro
                # de 2024 e o SAPL, o nome de exibição da Casa. As duas ficam;
                # o campo principal segue o TSE, por ser a fonte medida para
                # nome de urna, e a divergência vai para a fila.
                v["variacoes"].append(forma)
                v["fontes"].setdefault("variacoes", []).append(
                    _proc(proc_sapl, forma, detalhe="forma divergente do TSE"))
                v["conflito"].append("nome_parlamentar")
                v["revisao_humana"].append(
                    f"nome de urna diverge: TSE {v['nome_parlamentar']!r}, "
                    f"SAPL {forma!r}. As duas estão indexadas; qual é a "
                    "principal é decisão da Casa."
                )
                fila.append(f"{vid}: {v['revisao_humana'][-1]}")
        # Ativo no SAPL que casa com suplente do TSE e não com nenhum eleito:
        # é o candidato natural a "suplente que assumiu".
        ativos = [p for p in pessoas if p["ativo"]]
        casados = {id(c) for cs in grupos.values() for c in cs}
        orfaos = [p for p in ativos if id(p) not in casados]
        if orfaos:
            prov_sup = _cadastro_de(local, suplentes, "sup")
            g2, _s2, _a2 = agrupar_por_vereador(prov_sup, orfaos)
            if g2:
                nomes = sorted(c["urna"] or c["civil"]
                               for cs in g2.values() for c in cs)
                fila.append(
                    f"{len(nomes)} registro(s) `ativo: true` no SAPL casam com "
                    f"SUPLENTE do TSE e com nenhum eleito: {', '.join(nomes)}. "
                    "Cada um é CANDIDATO a suplente exercendo, não achado: o "
                    "campo `ativo` do SAPL não significa legislatura atual "
                    "e a maioria costuma ser gente "
                    "de legislatura passada que a Casa não desativou. Nenhum foi "
                    "acrescentado ao cadastro."
                )

    # --- site: composição, que é onde ele ganha do TSE ---------------------
    if site:
        cad_prov = indice_atual()        # agora com o que o SAPL trouxe
        texto, proc_site = site
        formas = [{"civil": n, "urna": n} for n in nomes_no_texto(texto)]
        grupos, sem_par, ambig = agrupar_por_vereador(cad_prov, formas)
        for e in ambig:
            fila.append(
                f"a página da Casa traz {e['civil']!r}, que casa com mais de um "
                f"vereador ({', '.join(e['casou_com'])}) — não resolvido"
            )
        for vid, cands in grupos.items():
            v = por_id[vid]
            if len(cands) > 1:
                # Mesma regra do bloco do SAPL: com mais de um candidato, não
                # se escolhe o primeiro. `cands[0]` sozinho era escolha
                # silenciosa e arbitrária.
                v["revisao_humana"].append(
                    "mais de uma forma da página casa com esta pessoa: "
                    + "; ".join(repr(c["civil"]) for c in cands)
                    + ". Nenhuma foi indexada."
                )
                fila.append(f"{vid}: {v['revisao_humana'][-1]}")
                continue
            forma = cands[0]["civil"]
            conhecidas = [v["nome_parlamentar"], v["nome_civil"], *v["variacoes"]]
            if any(normalizar(forma) == normalizar(f) for f in conhecidas if f):
                v["fontes"].setdefault("nome_parlamentar", []).append(
                    _proc(proc_site, forma,
                          detalhe="a página da Casa confirma esta forma"))
                continue
            if not _e_recorte(forma, conhecidas):
                # Terceira forma escrita, e nenhuma fonte estruturada a
                # confirma. Entra indexada: o ASR pode escrevê-la, mas
                # entra com conflito e com fila, como a do SAPL.
                v["fontes"].setdefault("nome_parlamentar", []).append(
                    _proc(proc_site, forma, detalhe="forma divergente na página"))
                v["variacoes"].append(forma)
                v["fontes"].setdefault("variacoes", []).append(
                    _proc(proc_site, forma, detalhe="forma da página da Casa"))
                v["conflito"].append("nome_parlamentar")
                v["revisao_humana"].append(
                    f"a página da Casa escreve {forma!r}, que não é a forma do "
                    f"TSE ({v['nome_parlamentar']!r}) nem nome civil. Está "
                    "indexada; confirmar que é forma usada pela Casa."
                )
                fila.append(f"{vid}: {v['revisao_humana'][-1]}")
            else:
                v["fontes"].setdefault("nome_parlamentar", []).append(
                    _proc(proc_site, forma,
                          detalhe="forma da página RECUSADA como variação: "
                                  "traz palavra que nenhuma fonte conhece"))
                v["revisao_humana"].append(
                    f"a página da Casa casa este vereador em {forma!r}, que "
                    "traz palavra que nenhuma fonte conhece — provavelmente um "
                    "recorte do texto ao redor, não um nome. NÃO indexada."
                )
                fila.append(f"{vid}: {v['revisao_humana'][-1]}")
        ausentes = [v["id"] for v in vereadores if v["id"] not in grupos]
        if ausentes:
            fila.append(
                "eleitos do TSE que a página de composição da Casa NÃO confirma: "
                + ", ".join(ausentes)
            )
        # Nome no site que não é eleito mas é suplente do TSE: composição
        # divergente, o caso de 2% que o TSE não vê.
        if sem_par and suplentes:
            prov_sup = _cadastro_de(local, suplentes, "sup")
            g2, _s2, _a2 = agrupar_por_vereador(prov_sup, sem_par)
            for sid, cands in g2.items():
                fila.append(
                    f"a página da Casa traz {cands[0]['civil']!r}, que o TSE "
                    f"registra como SUPLENTE ({sid}) — possível suplente "
                    "exercendo. NÃO acrescentado ao cadastro."
                )

    for v in vereadores:
        v["variacoes"] = _sem_repetir(v["variacoes"])
        v["conflito"] = _sem_repetir(v["conflito"])
        if not v["variacoes"]:
            v.pop("variacoes")
            v["fontes"].pop("variacoes", None)

    numero, inicio, fim = legislatura
    bruto: dict[str, Any] = {
        "cidade": local["municipio"],
        "uf": local["uf"],
        "canal_youtube": local.get("youtube") or "",
        "site_camara": f"https://{local['dominio']}" if local.get("dominio") else "",
        "procedencia_obrigatoria": True,
        "ritual": {"anuncio": RITUAL_SEMENTE_ANUNCIO, "fim": RITUAL_SEMENTE_FIM},
        "vereadores": vereadores,
        # Vazio por decisão: ver o bloco de VOCABULARIO_SEMENTE.
        "vocabulario_extra": [{"termo": t} for t in VOCABULARIO_SEMENTE],
    }
    if numero:
        bruto["legislatura"] = {"numero": numero, "inicio": inicio, "fim": fim}
    if distritos:
        bruto["toponimos"] = [
            {"id": kebab(d), "nome": d, "tipo": "distrito", "fonte": "ibge"}
            for d in _sem_repetir(list(distritos))
        ]

    if not bruto["canal_youtube"]:
        fila.append(
            "canal de vídeo não descoberto: sem ele não há o que ingerir, e o "
            "campo fica vazio em vez de palpite"
        )
    fila.append(
        "ritual NÃO verificado nesta Casa: as formulações são as de Goiânia e "
        "Itaperuna, VERBATIM, unidas. Elas não vão ao decoder — são regex sobre "
        "a saída do ASR, por isso não degradam a transcrição; mas casar "
        "na saída do ASR não confirma que o rito existe, e a "
        "confirmação é contra referência humana desta Casa."
    )
    fila.append(
        "vocabulário VAZIO, de propósito: o gerador não semeia termo nenhum. "
        "Termo que não pertence à janela degrada a transcrição: o WER foi "
        "de 0,1195 para 0,2104 com três termos alheios que couberam com folga. "
        "Falta preencher, ouvindo uma sessão: " + VOCABULARIO_A_PREENCHER + "."
    )

    config = ConfigCidade.model_validate(bruto)
    cad = Cadastro(config)
    for aviso in cad.avisos:
        fila.append(f"índice: {aviso}")
    return config, fila


def _cadastro_de(local: dict, entradas: Sequence[dict], prefixo: str) -> Cadastro:
    """Cadastro descartável sobre uma lista qualquer, só para casar nomes."""
    vs, vistos = [], set()
    for i, c in enumerate(entradas):
        vid = f"{prefixo}-{i}"
        if not c["urna"] and not c["civil"]:
            continue
        vs.append({"id": vid, "nome_parlamentar": titulo(c["urna"] or c["civil"]),
                   "nome_civil": titulo(c["civil"]) or None})
        vistos.add(vid)
    if not vs:
        vs = [{"id": f"{prefixo}-vazio", "nome_parlamentar": "sem candidato"}]
    return Cadastro(ConfigCidade.model_validate({
        "cidade": local["municipio"], "uf": local["uf"], "canal_youtube": "",
        "vereadores": vs}))


def _e_recorte(forma: str, conhecidas: Sequence[str | None]) -> bool:
    """A forma traz palavra que nenhuma fonte estruturada conhece?

    O extrator da página é rede grossa de propósito: o comentário de
    `_CANDIDATO_NOME` diz isso, e pesca "Mesa Diretora", "Galeria de" e
    pedaços a cavalo entre o texto e o nome. Promover um desses a `variacoes`
    é plantar erro tipo 1 na origem, e o veto de ambiguidade não pega:

        variacoes: ['Galeria de <nome> Filho']
        resolver_falante('Galeria') -> ('sicrano-exemplo', 1.0)

    Ninguém disputa o token "galeria", então não há ambiguidade a vetar, e a
    palavra passa a atribuir fala a uma pessoa real, com procedência e link
    para o segundo do vídeo.

    O teste é o mais barato que separa os dois casos: toda palavra que
    carrega identidade na forma da página já tem de ser conhecida de alguma
    fonte estruturada. "<nome> <sobrenome>" passa contra "Fulano" +
    "<nome>"; "Galeria de <nome>" não passa,
    porque "galeria" não vem de lugar nenhum.

    Recusa demais de propósito: um apelido genuinamente novo que só a página
    traz é recusado junto e vai para a fila. É trocar tipo 1 por tipo 3, que o
    `docs/invariantes.md` chama de sempre bom negócio: cobertura perdida se recupera
    reprocessando; atribuição errada já foi publicada e já foi lida.
    """
    sabidas = {t for f in conhecidas if f for t in tokens_uteis(f)}
    palavras = tokens_uteis(forma)
    if not palavras:
        return True
    return any(p not in sabidas for p in palavras)


def _sem_repetir(itens: Iterable[str]) -> list[str]:
    visto, saida = set(), []
    for i in itens:
        k = normalizar(i)
        if k and k not in visto:
            visto.add(k)
            saida.append(i)
    return saida


# ---------------------------------------------------------------------------
# Escrita
# ---------------------------------------------------------------------------

CABECALHO = """\
# {cidade}/{uf} — cadastro GERADO por `python -m legis.novo_cadastro`.
#
# GERADO, não conferido. Cada campo diz de onde veio, em `fontes:`; o que
# nenhuma fonte sustenta não está aqui. O que este arquivo NÃO tem, e não pode
# ter sem alguém que conheça a Casa:
#
#   - cargos da Mesa Diretora (ata e site os trazem; nenhuma fonte usada aqui)
#   - o rito desta Casa. O bloco `ritual:` abaixo são as formulações de
#     Goiânia e Itaperuna copiadas e unidas, como semente, e não dizem nada
#     sobre esta Casa. Elas não vão ao decodificador; são regex sobre a saída
#     do ASR.
#   - `vocabulario_extra:` está vazio de propósito. Ele alimenta as hotwords,
#     e termo alheio à janela degrada a transcrição: três termos de outra Casa,
#     que couberam com folga e não expulsaram nada, levaram o WER de 0,1195
#     para 0,2104. Preencher exige ouvir uma sessão desta Casa.
#   - toponímia local além dos distritos do IBGE
#
# Gerado em {quando}. Fila humana: {fila} item(ns), em {arquivo_fila}.
# Enquanto a fila não estiver vazia, este cadastro não publica matéria.
"""


def escrever(config: ConfigCidade, destino: Path, fila: Sequence[str],
             arquivo_fila: Path) -> None:
    import yaml

    dados = config.model_dump(mode="json", exclude_defaults=True)
    # `exclude_defaults` tira o ruído, mas `procedencia_obrigatoria` é
    # afirmação, não default, e vai no topo, onde quem abre o arquivo a vê
    # antes das 600 linhas de procedência.
    dados = {"procedencia_obrigatoria": True,
             **{k: v for k, v in dados.items() if k != "procedencia_obrigatoria"}}
    # `exclude_defaults` sumiria com a lista vazia, e chave ausente lê-se como
    # esquecimento. Vazio declarado é a afirmação que o cabeçalho explica.
    dados.setdefault("vocabulario_extra", [])
    corpo = yaml.safe_dump(dados, allow_unicode=True, sort_keys=False,
                           default_flow_style=False, width=100)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        CABECALHO.format(cidade=config.cidade, uf=config.uf, quando=agora(),
                         fila=len(fila), arquivo_fila=arquivo_fila) + corpo,
        encoding="utf-8")

    arquivo_fila.parent.mkdir(parents=True, exist_ok=True)
    linhas = [f"# Fila humana — {config.cidade}/{config.uf}", "",
              f"Gerada em {agora()} por `python -m legis.novo_cadastro`.", "",
              "O humano entra **por exceção**, não como etapa. Cada linha aqui é",
              "uma decisão que o gerador se recusou a tomar sozinho.", ""]
    linhas += [f"{i}. {t}" for i, t in enumerate(fila, 1)] or ["*(vazia)*"]
    arquivo_fila.write_text("\n".join(linhas) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------

def caminho_fila(destino: Path, raiz: Path = RAIZ_EVIDENCIAS) -> Path:
    """A fila acompanha o arquivo gerado, não o município.

    Enquanto ela seguia o slug do município, uma rodada de experimento com
    `--saida /tmp/x.yaml` sobrescrevia, sem aviso, a fila do cadastro de
    verdade: o YAML ia para o descartável e a fila, para o lugar bom.
    Aconteceu aqui: a fila de 4 itens de Ipameri virou uma de 1 sem ninguém
    pedir, e só o `git status` acusou.
    """
    return raiz / destino.stem / "fila-humana.md"


def gerar(municipio: str, uf: str | None, *, com_sapl: bool = True,
          com_site: bool = True, raiz_tse: Path = RAIZ_TSE,
          destino: Path | None = None, raiz_evidencias: Path = RAIZ_EVIDENCIAS,
          legislatura: tuple[int, str, str] = (0, "2025-01-01", "2028-12-31"),
          ) -> dict[str, Any]:
    fetch = Fetcher(raiz=raiz_evidencias, ua=UA)
    local = localizar(municipio, uf, fetch)
    slug = kebab(local["municipio"])
    destino = destino or (RAIZ_CIDADES / f"{slug}.yaml")

    tse, proc_tse = ler_tse(local["uf"], local["municipio"], raiz_tse)

    sapl = None
    recusas: dict[str, str] = {}
    if com_sapl:
        host = local.get("sapl") or local.get("dominio")
        if host:
            sapl = ler_sapl(host, fetch, local["ibge"])
            if sapl is None:
                recusas["sapl"] = f"sem resposta útil em sapl.{host}"
        else:
            recusas["sapl"] = "domínio da Casa desconhecido"

    site = None
    if com_site:
        if local.get("dominio"):
            site = ler_site(local["dominio"], fetch, local["ibge"])
            if site is None:
                recusas["site"] = (
                    "nenhum dos caminhos de composição conhecidos respondeu com "
                    "texto")
        else:
            recusas["site"] = "domínio da Casa desconhecido"

    distritos = distritos_ibge(local["ibge"], fetch)

    config, fila = montar(local, tse, proc_tse, sapl, site, distritos, legislatura)
    for fonte, motivo in recusas.items():
        fila.append(f"fonte {fonte} não contribuiu: {motivo}")

    arquivo_fila = caminho_fila(destino, raiz_evidencias)
    escrever(config, destino, fila, arquivo_fila)
    return {"slug": slug, "destino": destino, "fila": fila, "local": local,
            "tse": tse, "sapl": sapl, "site": site, "recusas": recusas,
            "config": config, "requisicoes": fetch.requisicoes}


def fontes_usadas(config: ConfigCidade) -> set[str]:
    return {p.fonte for v in config.vereadores
            for ps in v.fontes.values() for p in ps}


def conferir_contra_site(slug: str, *, raiz_cidades: Path = RAIZ_CIDADES,
                         raiz_evidencias: Path = RAIZ_EVIDENCIAS,
                         raiz_tse: Path = RAIZ_TSE,
                         permitir_vazamento: bool = False) -> dict[str, Any]:
    """Mede o cadastro contra a página de composição da própria Casa.

    Independência, que é o ponto: o site não gerou nada deste cadastro, e o TSE
    não escreveu a página do site. Se o site tiver entrado na geração, isto
    deixaria de ser medida, porque compararia a entrada com ela mesma; daí a recusa.
    """
    caminho = Path(slug) if slug.endswith(".yaml") else raiz_cidades / f"{slug}.yaml"
    cad = Cadastro.carregar(caminho)
    usadas = fontes_usadas(cad.config)
    if "site" in usadas and not permitir_vazamento:
        raise ErroGeracao(
            f"{slug}: o cadastro declara a fonte `site`, que é justamente o que "
            "esta conferência usaria como padrão. Medir contra a própria entrada "
            "não é medida; gere com `--sem-site` para poder medir."
        )
    dominio = cad.config.site_camara.replace("https://", "").replace(
        "http://", "").strip("/")
    if not dominio:
        raise ErroGeracao(f"{slug}: cadastro sem `site_camara`, nada a conferir")

    fetch = Fetcher(raiz=raiz_evidencias, ua=UA)
    local = localizar(cad.cidade, cad.uf, fetch)
    site = ler_site(dominio, fetch, local["ibge"])
    if site is None:
        return {"estado": "sem_evidencia",
                "motivo": "nenhum caminho de composição respondeu com texto"}
    texto, proc = site
    formas = [{"civil": n, "urna": n} for n in nomes_no_texto(texto)]
    grupos, sem_par, ambig = agrupar_por_vereador(cad, formas)

    tse, _ = ler_tse(cad.uf, cad.cidade, raiz_tse)
    nao_eleitos = [c for c in tse if not c["eleito"]]
    prov = _cadastro_de(local, nao_eleitos, "sup")
    g_sup, _s, _a = agrupar_por_vereador(prov, sem_par)

    confirmados = sorted(grupos)
    faltantes = sorted(v.id for v in cad if v.id not in grupos)

    # Segunda passada, só sobre quem faltou, aceitando nome de uma palavra.
    # Reportada à parte porque é regime mais frouxo: "Machado" numa notícia
    # confirmaria `beltrano-exemplo` sem ser a lista de composição.
    uma = [{"civil": n, "urna": n}
           for n in nomes_no_texto(texto, uma_palavra=True)]
    g1, _s1, _a1 = agrupar_por_vereador(cad, uma)
    por_1palavra = {k: [c["civil"] for c in v]
                    for k, v in g1.items() if k in faltantes}

    return {
        "estado": "medido",
        "url": proc["url"], "sha256": proc["sha256"],
        "n_cadastro": len(cad),
        "formas_extraidas": len(formas),
        "confirmados": confirmados,
        "faltantes": faltantes,
        "confirmados_so_com_uma_palavra": por_1palavra,
        # decomposição, e ela existe porque o número agregado engana: quem
        # citar "10 de 11" como força do TSE erra, se parte das confirmações
        # só aconteceu por uma forma que o SAPL trouxe.
        "confirmado_por": {vid: _forma_que_confirmou(cad.vereador(vid),
                                                     cands[0]["civil"])
                           for vid, cands in grupos.items() if len(cands) == 1},
        "ambiguos": ambig,
        "duplicados": {k: [c["civil"] for c in v]
                       for k, v in grupos.items() if len(v) > 1},
        "no_site_e_suplente_no_tse": {
            k: [c["civil"] for c in v] for k, v in g_sup.items()},
        "formas_sem_par": len(sem_par),
    }


SUBCOMANDOS = ("gerar", "conferir")


def _com_subcomando_padrao(argv: Sequence[str] | None) -> list[str]:
    """`python -m legis.novo_cadastro Ipameri` tem de funcionar: `gerar` é o padrão.

    A inserção é antes de parsear. Deixar o argparse tentar primeiro não dá
    para consertar depois: ele encerra o processo com `error:` em vez de
    devolver "não reconheci".
    """
    bruto = list(argv if argv is not None else sys.argv[1:])
    if bruto and bruto[0] not in SUBCOMANDOS and not bruto[0].startswith("-"):
        return ["gerar", *bruto]
    return bruto


def _forma_que_confirmou(v: Any, forma: str) -> str:
    """Qual forma, de qual fonte, fez a página casar com este vereador.

    Sem isto o número principal vira uma frase que engana: "10 de 11
    confirmados" lido como força do TSE, quando parte das confirmações
    depende de uma grafia que só o SAPL trouxe. Retirar o SAPL muda o número,
    e quem lê tem direito de saber quanto.
    """
    n = normalizar(forma)
    if n == normalizar(v.nome_parlamentar):
        return "urna_tse"
    if v.nome_civil and n == normalizar(v.nome_civil):
        return "civil_tse"
    for var in v.variacoes:
        if n != normalizar(var):
            continue
        fontes = {p.fonte for p in v.fontes.get("variacoes", [])
                  if normalizar(p.valor) == n}
        return f"variacao_{'_'.join(sorted(fontes)) or 'sem_fonte'}"
    return "aproximado"


def registrar_medicao(slug: str, resultado: dict[str, Any],
                      raiz: Path = RAIZ_EVIDENCIAS) -> Path:
    """Grava o resultado, com o sha256 da página, em arquivo versionado.

    O HTML vive em `dados/cadastro/evidencias/`, que é gitignored como as
    evidências do censo, e isso estava deixando o padrão-ouro do número
    principal sem procedência nenhuma no repositório. Página web viva não é
    reconstruível: amanhã a Casa troca um nome e não há como saber contra o
    quê o 10 de 11 foi medido.

    `sha256` de conteúdo é procedência legítima e é o ponto do arquivamento
    (invariante 8). É o oposto de hash de commit, que o `docs/invariantes.md` proíbe
    citar: um nomeia objeto imutável, o outro um ponto num histórico que se
    reescreve.
    """
    destino = raiz / slug / "medicao-site.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        json.dumps({"medido_em": agora(), **resultado}, ensure_ascii=False,
                   indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return destino


def _cli(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m legis.novo_cadastro",
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    g = sub.add_parser("gerar", help="monta dados/cidades/<slug>.yaml")
    g.add_argument("municipio")
    g.add_argument("--uf")
    g.add_argument("--sem-sapl", action="store_true")
    g.add_argument("--sem-site", action="store_true")
    g.add_argument("--tse-dir", default=str(RAIZ_TSE))
    g.add_argument("--saida")
    g.add_argument("--legislatura-numero", type=int, default=0)
    g.add_argument("--legislatura-inicio", default="2025-01-01")
    g.add_argument("--legislatura-fim", default="2028-12-31")

    c = sub.add_parser("conferir", help="mede o cadastro contra fonte externa")
    c.add_argument("slug")
    c.add_argument("--contra", default="site", choices=["site"])
    c.add_argument("--tse-dir", default=str(RAIZ_TSE))

    a = ap.parse_args(_com_subcomando_padrao(argv))

    if a.cmd == "gerar":
        r = gerar(a.municipio, a.uf, com_sapl=not a.sem_sapl,
                  com_site=not a.sem_site, raiz_tse=Path(a.tse_dir),
                  destino=Path(a.saida) if a.saida else None,
                  legislatura=(a.legislatura_numero, a.legislatura_inicio,
                               a.legislatura_fim))
        print(f"escrito: {r['destino']}")
        print(f"vereadores: {len(r['config'].vereadores)}   "
              f"requisições: {r['requisicoes']}")
        print(f"fila humana: {len(r['fila'])}")
        for i, t in enumerate(r["fila"], 1):
            print(f"  {i}. {t}")
        return 0

    if a.cmd == "conferir":
        r = conferir_contra_site(a.slug, raiz_tse=Path(a.tse_dir))
        print(json.dumps(r, ensure_ascii=False, indent=2))
        if r.get("estado") == "medido":
            slug = Path(a.slug).stem
            print(f"\nregistrado em: {registrar_medicao(slug, r)}")
        return 0

    ap.print_help()
    return 2


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        raise SystemExit(_cli())
    except (ErroGeracao, ErroCadastro) as e:
        print(f"ERRO: {e}", file=sys.stderr)
        raise SystemExit(1)
