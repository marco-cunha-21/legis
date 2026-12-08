"""Calcula índices de pessoa (presença, autoria, relatoria, votos) a partir da API pública do SAPL.

Genérico por base URL: serve às assembleias que usam SAPL (AC, AM, PB, PI, RO, AL, TO) e, depois, às câmaras
municipais com SAPL. A saída é um arquivo por casa, no mesmo formato dos índices da Câmara e do Senado.

## Coleta

`Fonte` embrulha `legis.sapl.ClienteSapl` (robots.txt, Crawl-delay, só HTTPS) e grava cada resposta em cache no disco,
uma URL por arquivo, com o instante da coleta e o sha256 do corpo. Rodar de novo não repete pedido já respondido: a
coleta é retomável e o orçamento de pedidos (1 por minuto por casa) vai só para o que falta. Um arquivo de trava por
host impede dois processos deste módulo contra a mesma casa.

Campos pessoais não entram no cache: cada endpoint tem lista branca (`CAMPOS`); o resto é descartado antes de gravar
(e-mail, telefone, endereço, CPF, `user` e `ip` de quem operou o painel, observação de justificativa de ausência, e o
texto de `observacao` do mandato, que pode trazer motivo de saúde: dele só saem as datas e o tipo genérico do evento).

Filtro do SAPL que o servidor ignora sem avisar é detectado: todo registro de uma listagem filtrada é conferido contra
o filtro pedido; um registro fora levanta `FiltroIgnorado` e o chamador cai para o caminho sem filtro.

## Índices

Regras em `REGRAS` (vão no JSON de saída). Resumo:
- presença: sessões de plenário da janela cujo tipo não é excluído pelo nome (`e_deliberativa`) e que tiveram, cada
  uma, item de Ordem do Dia ou votação nominal; só as que têm lista publicada em /api/sessao/sessaoplenariapresenca/.
  Para cada pessoa, só as sessões em que ela tinha mandato vigente e não estava fora de exercício por prova oficial
  (afastamento da API; datas de afastamento/retorno escritas em `observacao` do mandato, das quais só as datas são
  guardadas; mandato datado de suplente ligado a um único titular). Sem prova, a ausência conta como falta e a série
  longa (10+ sessões seguidas sem presença) não conta como falta: vai para `sem_presenca_longa_nao_verificada`, fora
  do denominador, com as datas e os indícios de afastamento (suplente em exercício, ata). Dizer que alguém faltou
  quando estava licenciado é o pior erro sobre uma pessoa; trocar esse erro por "não sabemos" é sempre bom negócio.
  Votar em votação nominal da sessão prova presença (`presente_por_voto`). Falta justificada só quando há
  /api/sessao/justificativaausencia/ de sessão contada; casa sem nenhum registro em sessão contada da janela sai com
  `justificativa_publicada: false`.
- autoria: matérias apresentadas na janela com Autoria cujo autor é o parlamentar: autor ligado ao parlamentar pelo
  par (content_type do modelo Parlamentar, object_id = id do parlamentar), nunca por nome.
- relatoria: relatorias com data de designação na janela.
- votos: votações nominais de plenário já coletadas (coleta/votos_municipais/coletar.py), classificadas por pessoa.

## Ids das pessoas

O portal (index.html) dá ao deputado estadual o id `${uf.toLowerCase()}-${slug(x.n)}` (slug = nome sem acento, em
minúsculas, não alfanumérico vira "-"), calculado do campo `n` de dados/estadual.json. O mesmo registro traz em `u` o
perfil no próprio SAPL, `https://<host>/parlamentar/<id>`, e esse número é o id do parlamentar na API do SAPL
(/api/parlamentares/parlamentar/<id>/): é por ele que a pessoa do SAPL vira pessoa do portal (`cadastro_portal`).
Conferido em 12/11/2026: AC 24/24, AM 24/24, PB 36/36 (host sapl3.al.pb.leg.br), PI 30/30, RO 24/24, AL 33/33.
Tocantins não liga: o `u` de lá é o perfil do site (www.al.to.leg.br/perfil/.../<id do site>) e o SAPL de TO não traz
partido, então não há segunda chave além do nome; os dados de TO saem em `sem_cadastro`, pelo id do SAPL.
Para as câmaras municipais o id da pessoa já é o do SAPL: `mapa` = identidade.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import time
import urllib.parse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from legis.rede import agente
from legis.sapl import ClienteSapl, ErroSapl, ProibidoPorRobots

AGENTE = agente()
POR_PAGINA = 100       # o servidor corta para o seu max_page_size; a paginação segue o que ele devolver
MAX_PAGINAS = 2000     # trava contra laço sem fim
VERSAO = 1

# --------------------------------------------------------------------------
# endpoints e listas brancas
# --------------------------------------------------------------------------

EP = {
    "tipos_sessao": "api/sessao/tiposessaoplenaria/",
    "sessoes": "api/sessao/sessaoplenaria/",
    "presenca": "api/sessao/sessaoplenariapresenca/",
    "justificativas": "api/sessao/justificativaausencia/",
    "tipos_justificativa": "api/sessao/tipojustificativa/",
    "parlamentares": "api/parlamentares/parlamentar/",
    "mandatos": "api/parlamentares/mandato/",
    "afastamentos": "api/parlamentares/afastamentoparlamentar/",
    "autores": "api/base/autor/",
    "tipos_autor": "api/base/tipoautor/",
    "autoria": "api/materia/autoria/",
    "materias": "api/materia/materialegislativa/",
    "tipos_materia": "api/materia/tipomaterialegislativa/",
    "relatoria": "api/materia/relatoria/",
    "comissoes": "api/comissoes/comissao/",
    "ordem_dia": "api/sessao/ordemdia/",
    "mandatos_obs": "api/parlamentares/mandato/",
    "registros_votacao": "api/sessao/registrovotacao/",
    "expediente": "api/sessao/expedientemateria/",
}
VARIANTES = frozenset({"mandatos_obs"})
LOTE_IDS = 50          # ids por pedido em ?id__in= (o máximo de página do SAPL é 50)

CAMPOS: dict[str, frozenset[str]] = {
    "tipos_sessao": frozenset({"id", "nome", "__str__"}),
    "sessoes": frozenset({"id", "data_inicio", "data_fim", "tipo", "numero", "legislatura", "sessao_legislativa",
                          "finalizada", "iniciada", "__str__"}),
    "presenca": frozenset({"id", "sessao_plenaria", "parlamentar", "data_sessao"}),
    # observacao e anexo ficam de fora: podem trazer motivo de saúde
    "justificativas": frozenset({"id", "sessao_plenaria", "parlamentar", "tipo_ausencia", "ausencia", "data",
                                 "__str__"}),
    "tipos_justificativa": frozenset({"id", "descricao", "__str__"}),
    "parlamentares": frozenset({"id", "nome_parlamentar", "ativo", "__str__"}),
    "mandatos": frozenset({"id", "parlamentar", "legislatura", "data_inicio_mandato", "data_fim_mandato", "titular",
                           "__str__"}),
    # mesmo endpoint, por legislatura: o texto livre de `observacao` nunca é gravado; só os eventos datados que
    # `eventos_afastamento` tira dele (data + saída/entrada/renúncia) e se os campos de tipo estavam preenchidos
    "mandatos_obs": frozenset({"id", "parlamentar", "legislatura", "data_inicio_mandato", "data_fim_mandato",
                               "titular", "obs_eventos", "obs_preenchida", "obs_linhas_sem_tipo",
                               "tipo_afastamento_preenchido", "causa_fim_preenchida", "__str__"}),
    "afastamentos": frozenset({"id", "parlamentar", "mandato", "data_inicio", "data_fim", "tipo_afastamento",
                               "__str__"}),
    "autores": frozenset({"id", "nome", "tipo", "content_type", "object_id", "__str__"}),
    "tipos_autor": frozenset({"id", "descricao", "content_type", "__str__"}),
    "autoria": frozenset({"id", "autor", "materia", "primeiro_autor", "__str__"}),
    "materias": frozenset({"id", "tipo", "numero", "ano", "data_apresentacao", "__str__"}),
    "tipos_materia": frozenset({"id", "sigla", "descricao", "__str__"}),
    "relatoria": frozenset({"id", "materia", "parlamentar", "comissao", "composicao", "data_designacao_relator",
                            "data_destituicao_relator", "tipo_fim_relatoria", "__str__"}),
    "comissoes": frozenset({"id", "nome", "sigla", "__str__"}),
    "ordem_dia": frozenset({"id", "sessao_plenaria", "materia", "numero_ordem", "tipo_votacao", "data_ordem"}),
    # user e ip (quem operou o painel) ficam de fora
    "registros_votacao": frozenset({"id", "ordem", "expediente", "materia", "data_hora", "tipo_resultado_votacao"}),
    "expediente": frozenset({"id", "sessao_plenaria", "materia", "data_ordem", "numero_ordem", "tipo_votacao"}),
}


def sanitizar(nome: str, reg: Any) -> Any:
    if not isinstance(reg, dict):
        return reg
    if nome == "mandatos_obs":
        # o texto livre de `observacao` pode trazer motivo de saúde: só as datas e o tipo genérico saem dele
        reg = {**reg, **eventos_afastamento(reg.get("observacao")),
               "tipo_afastamento_preenchido": reg.get("tipo_afastamento") is not None,
               "causa_fim_preenchida": reg.get("tipo_causa_fim_mandato") is not None}
    keep = CAMPOS[nome]
    return {k: v for k, v in reg.items() if k in keep}


# --------------------------------------------------------------------------
# afastamento oficial lido do campo `observacao` do mandato (ALEPI e outras)
# --------------------------------------------------------------------------
# A ALEPI escreve no mandato, linha a linha, "Afastamento - 10/03/27 (SECRETARIA X)", "Retorno - 15/07/27",
# "08/03/27 - Saída (dep. suplente) para retorno do dep. X", "Renúncia - 30-11-2027 (...)". Uma linha com data vira
# um evento: saída, entrada ou renúncia, decidido pela primeira palavra-chave da linha ("Afastamento para retorno do
# dep. X" é saída; "Retorno após afastamento do dep. X" é entrada). Nada do resto da linha é guardado.

RE_DATA_OBS = re.compile(r"(?<!\d)(\d{1,2})\s*[°º]?\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{4}|\d{2})(?!\d)")
CHAVES_OBS = (
    ("ignorar", re.compile(r"n[aã]o\s+tomou\s+posse", re.I)),
    ("entrada", re.compile(r"suspens[aã]o|\bretorn\w*|\bassum\w*|\breassum\w*|\bposse\b|\bvolta\w*", re.I)),
    ("renuncia", re.compile(r"ren[uú]ncia|\brenunci\w*", re.I)),
    ("saida", re.compile(r"afast\w*|sa[ií]da\b|\bsai\b|\blicen[cç]a|\bdeixa\w*", re.I)),
)


def _data_obs(m: re.Match) -> str | None:
    d, mth, a = int(m.group(1)), int(m.group(2)), m.group(3)
    ano = int(a) + 2000 if len(a) == 2 else int(a)
    try:
        return dt.date(ano, mth, d).isoformat()
    except ValueError:
        return None


def eventos_afastamento(texto: str | None) -> dict[str, Any]:
    """Eventos datados do texto de `observacao` do mandato, na ordem do texto: [[data, saida|entrada|renuncia]].

    Devolve também quantas linhas com data não tinham palavra-chave (`obs_linhas_sem_tipo`) e se o texto existia.
    O texto em si nunca é devolvido."""
    out = {"obs_eventos": [], "obs_preenchida": bool((texto or "").strip()), "obs_linhas_sem_tipo": 0}
    for linha in re.split(r"[\r\n]+", texto or ""):
        datas = [x for x in (_data_obs(m) for m in RE_DATA_OBS.finditer(linha)) if x]
        if not datas:
            continue
        # palavra-chave que aparece primeiro na linha; "não tomou posse" anula a linha
        achadas = []
        for tipo, rx in CHAVES_OBS:
            m = rx.search(linha)
            if m:
                achadas.append((m.start() if tipo != "ignorar" else -1, tipo))
        if not achadas:
            out["obs_linhas_sem_tipo"] += 1
            continue
        tipo = min(achadas)[1]
        if tipo == "ignorar":
            continue
        out["obs_eventos"].append([datas[0], tipo])
        if tipo == "saida" and len(datas) >= 2 and datas[1] > datas[0]:
            # "Afastamento - 05/05/2027 - 20/10/2027": o intervalo vem inteiro na linha
            out["obs_eventos"].append([datas[1], "entrada"])
    return out


def _dia_antes(d: str) -> str:
    return (dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat()


def intervalos_fora(eventos: list[list[str]], presencas: Iterable[str] = ()) -> tuple[list[tuple[str, str]], list[str]]:
    """Intervalos fora de exercício (datas inclusivas) a partir dos eventos na ordem do texto oficial.

    - saída em d: fora a partir de d, até a véspera da próxima entrada do texto com data >= d;
    - entrada com data anterior à saída que a precede (erro de digitação na fonte) não fecha nada;
    - saída sem entrada antes da próxima saída: fecha na véspera da primeira presença em lista depois dela (a lista
      oficial prova o retorno), ou na véspera da próxima saída;
    - renúncia: fora dali em diante; sem evento depois, saída também vale até o fim;
    - antes do primeiro evento, o estado é o contrário dele (primeiro evento "entrada" = estava fora antes).
    Devolve (intervalos, avisos)."""
    ev = [(d, t) for d, t in eventos if t in ("saida", "entrada", "renuncia")]
    pres = sorted(set(presencas))
    out: list[tuple[str, str]] = []
    avisos: list[str] = []
    if not ev:
        return out, avisos
    if ev[0][1] == "entrada":
        out.append(("0000-01-01", _dia_antes(ev[0][0])))
    for i, (d, t) in enumerate(ev):
        if t == "entrada":
            continue
        fim = "9999-12-31"
        if t in ("saida", "renuncia"):
            for d2, t2 in ev[i + 1:]:
                if t2 == "entrada" and d2 >= d:
                    fim = _dia_antes(d2) if d2 > d else d
                    break
                if t2 == "entrada":
                    avisos.append(f"entrada em {d2} anterior à saída em {d} na ordem do texto")
                    continue
                # outra saída (ou renúncia) antes de uma entrada: a saída em d não tem retorno escrito
                prox = [p for p in pres if d < p]
                fim = _dia_antes(prox[0]) if prox and prox[0] <= d2 else _dia_antes(d2) if d2 > d else d
                avisos.append(f"saída em {d} sem retorno escrito antes da saída em {d2}")
                break
        out.append((d, fim))
    return out, avisos


class FiltroIgnorado(ErroSapl):
    """O servidor devolveu registro fora do filtro pedido: o filtro não foi aplicado."""


class EndpointAusente(ErroSapl):
    pass


def _agora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def host_de(base: str) -> str:
    return urllib.parse.urlparse(base).netloc


# --------------------------------------------------------------------------
# fonte com cache
# --------------------------------------------------------------------------

@dataclass
class Fonte:
    """Uma casa SAPL: pedidos educados (ClienteSapl) com cache em disco por URL.

    `offline=True` só lê o cache: pedido que não está lá levanta `SemCache` (para gerar índices sem rede).
    `prazo` (time.monotonic) faz `obter` levantar `PrazoEsgotado` antes de um pedido novo depois do prazo.
    """

    base: str
    cache_dir: Path
    cliente: ClienteSapl | None = None
    offline: bool = False
    prazo: float | None = None
    renovar_ultima_h: float = 12.0
    pedidos: int = 0
    _trava: Any = field(default=None, repr=False)

    def __post_init__(self):
        self.base = self.base.rstrip("/")
        self.cache_dir = Path(self.cache_dir) / host_de(self.base)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if self.cliente is None and not self.offline:
            self.cliente = ClienteSapl(self.base, agente=AGENTE)

    # -- trava por host ---------------------------------------------------
    def travar(self) -> None:
        f = open(self.cache_dir / ".trava", "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise ErroSapl(f"outro processo já coleta {self.base} (trava {self.cache_dir / '.trava'})")
        f.write(str(os.getpid()))
        f.flush()
        self._trava = f

    # -- cache --------------------------------------------------------------
    def url(self, caminho: str, params: dict[str, Any] | None = None) -> str:
        u = f"{self.base}/{caminho.lstrip('/')}"
        if params:
            u += "?" + urllib.parse.urlencode(params)
        return u

    def _arq(self, url: str, nome: str | None = None) -> Path:
        # etapa com lista branca própria sobre um endpoint já usado (mandatos_obs) tem cache separado
        chave = url + ("#" + nome if nome in VARIANTES else "")
        return self.cache_dir / (hashlib.sha1(chave.encode()).hexdigest() + ".json")

    def em_cache(self, url: str, nome: str | None = None) -> dict[str, Any] | None:
        a = self._arq(url, nome)
        if a.exists():
            return json.loads(a.read_text(encoding="utf-8"))
        return None

    def obter(self, nome: str, params: dict[str, Any] | None = None, renovar: bool = False) -> dict[str, Any]:
        """Resposta JSON sanitizada (envelope com `results`), do cache ou da rede."""
        caminho = EP[nome]
        url = self.url(caminho, params)
        c = self.em_cache(url, nome)
        if c is not None and not renovar:
            if c.get("status") == 404:
                raise EndpointAusente(f"HTTP 404 em {url} (em cache, {c.get('coletado_em')})")
            return c
        if self.offline:
            if c is not None:
                return c
            raise SemCache(url)
        if self.prazo is not None and time.monotonic() >= self.prazo:
            raise PrazoEsgotado(url)
        self.pedidos += 1
        try:
            d = self.cliente.get(caminho, **(params or {}))
        except ProibidoPorRobots:
            raise
        except ErroSapl as e:
            if "HTTP 404" in str(e):
                self._gravar(url, {"url": url, "status": 404, "coletado_em": _agora()}, nome)
                raise EndpointAusente(str(e)) from e
            raise
        d = normalizar_envelope(d, params)
        d["results"] = [sanitizar(nome, r) for r in d["results"]]
        corpo = json.dumps(d, ensure_ascii=False, sort_keys=True)
        reg = {"url": url, "status": 200, "coletado_em": _agora(),
               "sha256": hashlib.sha256(corpo.encode()).hexdigest(), **d}
        self._gravar(url, reg, nome)
        return reg

    def _gravar(self, url: str, reg: dict[str, Any], nome: str | None = None) -> None:
        a = self._arq(url, nome)
        tmp = a.with_suffix(".parcial")
        tmp.write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
        tmp.replace(a)

    # -- paginação ------------------------------------------------------------
    def listar(self, nome: str, filtros: dict[str, Any] | None = None,
               confere: Callable[[dict[str, Any]], bool] | None = None,
               ordem: str = "id") -> "Listagem":
        """Todas as páginas de uma listagem, em ordem de id. `confere` testa cada registro contra o filtro."""
        filtros = dict(filtros or {})
        out = Listagem(nome=nome, filtros=filtros)
        pagina = 1
        while True:
            if pagina > MAX_PAGINAS:
                raise ErroSapl(f"mais de {MAX_PAGINAS} páginas em {nome}")
            params = {**filtros, "o": ordem, "page": pagina, "page_size": POR_PAGINA}
            url = self.url(EP[nome], params)
            c = self.em_cache(url, nome)
            # a última página cresce com registro novo: relida se o cache dela é velho
            velho = (c is not None and c.get("status") == 200 and not c["pagination"].get("next_page")
                     and _idade_h(c.get("coletado_em")) > self.renovar_ultima_h and not self.offline)
            d = self.obter(nome, params, renovar=velho)
            if velho:
                out.relidas += 1
            res = d["results"]
            if confere is not None:
                fora = [r for r in res if not confere(r)]
                if fora:
                    raise FiltroIgnorado(f"{nome}: {len(fora)} registro(s) fora do filtro {filtros} em {url} "
                                         f"(ex.: id {fora[0].get('id')})")
            ids = [r.get("id") for r in res]
            if ordem == "id" and ids != sorted(ids):
                raise ErroSapl(f"{nome}: ordem por id não respeitada em {url}")
            out.registros.extend(res)
            out.urls.append(url)
            out.total = d["pagination"].get("total_entries", out.total)
            prox = d["pagination"].get("next_page")
            if not prox or d.get("_lista_inteira"):
                break
            pagina = int(prox)
        vistos = {r["id"] for r in out.registros}
        out.completo = out.total is None or len(vistos) == out.total
        return out


class SemCache(ErroSapl):
    pass


class PrazoEsgotado(ErroSapl):
    pass


def _idade_h(iso: str | None) -> float:
    if not iso:
        return 1e9
    t = dt.datetime.fromisoformat(iso)
    return (dt.datetime.now(dt.timezone.utc) - t).total_seconds() / 3600


def normalizar_envelope(d: Any, params: dict[str, Any] | None) -> dict[str, Any]:
    """StandardPagination do Interlegis, paginação padrão do DRF ou lista inteira -> {results, pagination}."""
    pagina = int((params or {}).get("page", 1))
    if isinstance(d, list):
        return {"results": sorted(d, key=lambda r: r.get("id", 0)),
                "pagination": {"total_entries": len(d), "next_page": None, "page": 1}, "_lista_inteira": True}
    if isinstance(d, dict) and "results" in d and "pagination" not in d and "count" in d:
        return {"results": d["results"], "pagination": {"total_entries": d["count"],
                                                        "next_page": pagina + 1 if d.get("next") else None,
                                                        "page": pagina}}
    if isinstance(d, dict) and "results" in d and "pagination" in d:
        return {"results": d["results"], "pagination": d["pagination"]}
    raise ErroSapl(f"formato inesperado: {sorted(d)[:6] if isinstance(d, dict) else type(d).__name__}")


@dataclass
class Listagem:
    nome: str
    filtros: dict[str, Any]
    registros: list[dict[str, Any]] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    total: int | None = None
    completo: bool = False
    relidas: int = 0


# --------------------------------------------------------------------------
# leitura da cauda (registros mais novos) em páginas estáveis
# --------------------------------------------------------------------------

def listar_cauda(fonte: Fonte, nome: str, parar: Callable[[list[dict[str, Any]]], bool],
                 filtros: dict[str, Any] | None = None) -> Listagem:
    """Páginas em ordem crescente de id (estáveis: registro novo só entra no fim), lidas da última para a primeira.

    Para quando `parar(registros_da_pagina)` diz que a página inteira já é anterior à janela. Serve aos endpoints sem
    filtro de data utilizável (presença: `data_sessao` vem nulo nas casas; autoria: sem data própria).
    A página 1 é lida primeiro para saber o total (e fica no cache).
    """
    import math
    filtros = dict(filtros or {})
    out = Listagem(nome=nome, filtros={**filtros, "_cauda": True})

    tam = POR_PAGINA

    def ler(k: int, ultima: int | None = None) -> dict[str, Any]:
        params = {**filtros, "o": "id", "page": k, "page_size": POR_PAGINA}
        url = fonte.url(EP[nome], params)
        c = fonte.em_cache(url, nome)
        renovar = False
        if (c is not None and c.get("status") == 200 and not fonte.offline
                and (len(c["results"]) < tam or not c["pagination"].get("next_page"))):
            # página incompleta (ou sem seguinte) no cache: era a última. Relida se agora há páginas depois dela, ou
            # se é velha.
            renovar = (ultima is not None and k < ultima) or _idade_h(c.get("coletado_em")) > fonte.renovar_ultima_h
        d = fonte.obter(nome, params, renovar=renovar)
        out.urls.append(url)
        return d

    p1 = ler(1)
    total = p1["pagination"].get("total_entries") or 0
    if p1["pagination"].get("next_page"):
        tam = len(p1["results"])  # o servidor corta page_size ao seu máximo
    ultima = max(1, math.ceil(total / tam)) if tam else 1
    # O total vem da página 1, que fica no cache e envelhece; a última página é relida quando velha. Se ela diz que há
    # página seguinte, o total da página 1 ficou para trás: segue adiante até a página que é de fato a última
    # (em 12/11/2026, na ALPB, a página 1 de 08:24 dizia 15683 e a presença da sessão 1419 já ia até a página 158).
    lidas: dict[int, dict[str, Any]] = {}
    if ultima > 1:
        d = ler(ultima, ultima)
        while d["pagination"].get("next_page"):
            if ultima >= MAX_PAGINAS:
                raise ErroSapl(f"mais de {MAX_PAGINAS} páginas em {nome}")
            lidas[ultima] = d
            ultima += 1
            d = ler(ultima, ultima)
        lidas[ultima] = d
        total = max(total, d["pagination"].get("total_entries") or 0)
    out.total = total
    vistos: dict[int, dict[str, Any]] = {}
    k = ultima
    while k >= 1:
        d = p1 if k == 1 else lidas.pop(k, None) or ler(k, ultima)
        res = d["results"]
        ids = [r["id"] for r in res]
        if ids != sorted(ids):
            raise ErroSapl(f"{nome}: ordem por id não respeitada na página {k}")
        for r in res:
            vistos[r["id"]] = r
        if res and parar(res):
            break
        k -= 1
    out.registros = sorted(vistos.values(), key=lambda r: r["id"])
    out.completo = True  # completo para a janela: parou numa página inteira anterior a ela, ou chegou à página 1
    out.paginas_lidas = ultima - max(k, 1) + 1
    return out


# --------------------------------------------------------------------------
# regras
# --------------------------------------------------------------------------

# Mesma regra das câmaras (coleta/votos_municipais/coletar.py: NAO_PLENARIA, REUNIAO, REUNIAO_PLEN, SIGLA_COMISSAO):
# sessão "plenária" cadastrada que é de comissão, audiência, parlamento jovem etc. não é do plenário.
NAO_PLENARIA = re.compile(r"comiss|audi[eê]ncia|\bccj|\bcpi\b|semin[aá]rio|f[oó]rum|confer[eê]ncia|"
                          r"mirim|jovem|juvenil|estudantil|crian[cç]a|teste|treinamento|simula", re.I)
REUNIAO = re.compile(r"reuni[aã]o", re.I)
REUNIAO_PLEN = re.compile(r"ordin[aá]ria|extraordin|especial|solene|preparat|plen[aá]ri|itinerante|virtual|remota|h[ií]brida", re.I)
SIGLA_COMISSAO = re.compile(r"\bC[A-Z]{1,6}\b")
# Além do plenário, só as deliberativas: solene, especial, comemorativa, de homenagem, preparatória, de instalação e
# "não deliberativa" não têm ordem do dia para votar e não entram no denominador de presença. O nome só exclui: entre
# as sessões que sobram, conta a que teve item de Ordem do Dia ou votação nominal registrada (sessão por sessão).
NAO_DELIBERATIVA = re.compile(r"solene|especial|comemorativ|homenag|preparat|instala[cç]|posse|"
                              r"n[aã]o[- ]deliberativ|sem (o\.?\s?d|ordem do dia)|audi[eê]ncia|tribuna popular|"
                              r"cerim|grande expediente", re.I)


def e_plenaria(nome: str | None) -> bool:
    if nome is None:
        return True
    if NAO_PLENARIA.search(nome) or SIGLA_COMISSAO.search(nome):
        return False
    if REUNIAO.search(nome) and not REUNIAO_PLEN.search(nome):
        return False
    return True


def e_deliberativa(nome: str | None) -> bool:
    """Candidata a sessão deliberativa de plenário pelo nome do tipo. Tipo sem nome: fora (não dá para afirmar).

    O nome só exclui. Quem decide entre os que sobram é a Ordem do Dia publicada (`tipos_com_ordem_do_dia`).
    """
    if not nome or not nome.strip():
        return False
    return e_plenaria(nome) and not NAO_DELIBERATIVA.search(nome)


VOTOU = frozenset({"Sim", "Não", "Abstenção"})
# Série de ausências seguidas a partir da qual a série sai de Faltas e do denominador e vai para
# presenca.sem_presenca_longa_nao_verificada (regras["presenca"]): sem prova oficial, pode ser licença, cargo no
# Executivo ou falta, e o Legis não afirma nenhum dos três.
LIMIAR_SERIE_LONGA = 10
# Ligação suplente -> titular pela lista: o suplente só aparece nas listas em sessões da série do titular, e a
# primeira (última) presença dele fica a no máximo isto de sessões do começo (fim) da série
FOLGA_LIGACAO_SUPLENTE = 2
# Mandato "datado": começa depois ou termina antes da data comum da legislatura por mais que isto (dias)
FOLGA_MANDATO_DATADO = 7

REGRAS = {
    "presenca": ("Sessão = sessão de plenário da janela cujo tipo, pelo nome, não é de comissão, audiência, solene, "
                 "especial, comemorativa, preparatória, não deliberativa, sem ordem do dia ou parlamento jovem (mesma "
                 "regra de plenário das câmaras; o nome só exclui) e que teve, ela mesma, item de Ordem do Dia "
                 "publicado (/api/sessao/ordemdia/) ou votação registrada (voto nominal, ou registro de votação de "
                 "matéria do expediente em /api/sessao/registrovotacao/). Entra só a sessão com lista publicada em "
                 "/api/sessao/sessaoplenariapresenca/. A presença vem dessa lista eletrônica do SAPL; a ata da sessão "
                 "pode divergir dela, e o Legis não lê a ata. Conta para a pessoa a sessão em que ela tinha mandato "
                 "vigente no SAPL; sai por prova oficial de afastamento (afastamento_oficial): registro de afastamento "
                 "da API, datas de afastamento, saída, renúncia e retorno escritas no mandato (campo observacao de "
                 "/api/parlamentares/mandato/; o Legis guarda só as datas, nunca o texto) ou, para quem não tem nota no "
                 "mandato, mandato de suplente com data no meio da legislatura quando um único titular ficou fora de "
                 "todas as listas do período. presente = na lista, ou com voto Sim, Não ou Abstenção em votação "
                 "nominal da sessão (presente_por_voto: votar prova presença); justificada = fora da lista e com "
                 "justificativa de ausência da sessão publicada pela casa no SAPL; falta = fora da lista, sem voto e "
                 "sem justificativa publicada, fora de sequência longa; sem_registro é 0 por construção (sessão sem "
                 "lista vai em sessoes_sem_lista). Sequência longa: 10 ou mais ausências seguidas (sessão sem lista não "
                 "interrompe) sem prova oficial de afastamento NÃO conta como falta e sai do denominador: vai para "
                 "sem_presenca_longa_nao_verificada, com cada sequência, as datas de cada sessão, as marcas de borda "
                 "(sem_presenca_antes / sem_presenca_depois: a sequência abre ou fecha a linha da pessoa na janela) e "
                 "os indícios de afastamento, que não são prova: suplente em exercício ligado a esta pessoa pela lista "
                 "(o suplente só aparece em sessões da sequência e entra e sai a no máximo 2 sessões das pontas dela, "
                 "e nenhum outro titular nem outro suplente se encaixa) ou só em exercício no período, sem ligação "
                 "(presente em pelo menos metade das sessões da sequência), e "
                 "ata da casa que cita a pessoa em outro cargo. Pode ser licença, cargo no Executivo ou falta. "
                 "Identidade: presente + falta + justificada + sem_registro + sem_presenca_longa_nao_verificada + "
                 "afastamento_oficial = sessoes_do_mandato; sessoes (o denominador da taxa) = presente + falta + "
                 "justificada + sem_registro. maior_sequencia_de_faltas: a maior série que ficou em falta (menor que "
                 "10)."),
    "autoria": ("Matérias legislativas com data de apresentação na janela em que o parlamentar consta como autor em "
                "/api/materia/autoria/; o autor é ligado ao parlamentar pelo par (content_type do modelo Parlamentar, "
                "object_id = id do parlamentar no SAPL), nunca pelo nome; primeiro_autor = campo primeiro_autor da "
                "autoria; por_tipo pela sigla do tipo de matéria; ids = ids das matérias no SAPL. total 0 com "
                "verificado = a lista inteira foi lida e não há autoria da pessoa na janela (prova = a primeira "
                "página da consulta lida, paginas_lidas = quantas páginas)."),
    "relatoria": ("Relatorias de /api/materia/relatoria/ com data de designação do relator na janela; por_orgao pela "
                  "sigla (ou nome) da comissão; destituidas = com data de destituição; ids = ids das matérias. total 0 "
                  "com verificado = a lista inteira foi lida e não há relatoria da pessoa na janela."),
    "votos": ("Votações nominais de plenário (registro de votação com voto individual; sessão deliberativa de plenário) "
              "coletadas por coleta/votos_municipais/coletar.py, só no período de janela_votos (o que a coleta alcançou; "
              "ver votos_coletados e votos_declarados); nominais_da_casa = as desse período em que a pessoa tinha "
              "mandato vigente e não estava fora de exercício por prova oficial (fora_por_afastamento_oficial) nem "
              "numa sequência longa sem presença (fora_por_ausencia_longa: a mesma da presença), ou tem voto "
              "registrado; sessoes_com_votacao = sessões distintas dessas votações; votou = Sim, Não ou "
              "Abstenção; nao_votou_presente = sem um desses votos (inclui o registro 'Não Votou') e presente na "
              "sessão (na lista, ou votou em outra votação nominal dela); ausente = sem voto e fora da lista; "
              "sem_lista_presenca = sem voto numa sessão sem lista publicada. Voto secreto: só participação. "
              "Placar publicado (totais do registro de votação) maior que os votos individuais Sim, Não e Abstenção: "
              "sem nenhum voto individual, a votação não entra para ninguém (votacoes_sem_voto_individual); com "
              "votos parciais, quem não tem voto registrado nela fica fora da conta "
              "(fora_por_placar_sem_voto_individual), e a lista com os dois números vai em "
              "janela_votos.votacoes_com_placar_maior_que_os_votos_individuais."),
}
REGRA_SEM_JUSTIFICATIVA = (" Esta casa não publica justificativa de ausência no SAPL para as sessões contadas (nenhum "
                           "registro em /api/sessao/justificativaausencia/ numa sessão contada da janela{fora}): aqui, "
                           "falta é ausência da lista sem justificativa publicada no SAPL; justificativa lida em "
                           "plenário, registrada na ata ou publicada em outro lugar não aparece, e justificada fica 0 "
                           "sem ser uma contagem de justificativas.")
NAO_PUBLICADO_TEXTO = {
    "presenca": "A casa não publica lista de presença em plenário no SAPL ({host}); outra fonte da casa não foi verificada.",
    "autoria": "A casa não publica autoria de proposições no SAPL ({host}); outra fonte da casa não foi verificada.",
    "relatoria": "A casa não publica relatoria no SAPL ({host}); outra fonte da casa não foi verificada.",
    "votos": "A casa não publica voto nominal no SAPL ({host}); outra fonte da casa não foi verificada.",
}


def series_de_faltas(linha: list[tuple], minimo: int = LIMIAR_SERIE_LONGA) -> list[dict[str, Any]]:
    """Séries de `minimo`+ ausências seguidas numa linha [(data, P|J|F|L[, id da sessão])] em ordem: L (sem lista) não
    interrompe nem conta; P e J interrompem. Cada série traz as datas das sessões; com o id da sessão na linha, traz
    também `_sids` (ids em ordem, para uso interno: sai antes de gravar)."""
    out, run = [], []
    com_lista = [x[0] for x in linha if x[1] != "L"]
    for item in list(linha) + [("", "P")]:
        d, st = item[0], item[1]
        if st == "F":
            run.append(item)
        elif st in ("P", "J"):
            if len(run) >= minimo:
                x = {"inicio": run[0][0], "fim": run[-1][0], "sessoes": len(run), "datas": [r[0] for r in run]}
                if len(run[0]) > 2:
                    x["_sids"] = [r[2] for r in run]
                # a série abre ou fecha a linha da pessoa na janela: nenhuma presença antes (ou depois) dela. É o
                # desenho de quem ainda não tinha entrado (ou já tinha saído) com mandato no SAPL cobrindo o período.
                if run[0][0] == com_lista[0]:
                    x["sem_presenca_antes"] = True
                if run[-1][0] == com_lista[-1]:
                    x["sem_presenca_depois"] = True
                out.append(x)
            run = []
    return out


def legislatura_comum(mandatos: list[dict[str, Any]]) -> dict[Any, tuple[str, str]]:
    """Por legislatura, a data de início e de fim mais comuns entre os mandatos (a da legislatura)."""
    por: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for m in mandatos:
        por[m.get("legislatura")].append(m)
    out = {}
    for leg, ms in por.items():
        ini = Counter(_d(m.get("data_inicio_mandato")) for m in ms).most_common(1)[0][0]
        fim = Counter(_d(m.get("data_fim_mandato")) for m in ms).most_common(1)[0][0]
        out[leg] = (ini, fim)
    return out


def mandatos_datados(mandatos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mandatos que começam depois ou terminam antes da data comum da legislatura: a entrada de um substituto."""
    comum = legislatura_comum(mandatos)
    out = []
    for m in mandatos:
        ini, fim = _d(m.get("data_inicio_mandato")), _d(m.get("data_fim_mandato"))
        ci, cf = comum.get(m.get("legislatura"), ("", ""))
        if not ini or not ci:
            continue
        di = (dt.date.fromisoformat(ini) - dt.date.fromisoformat(ci)).days
        df = (dt.date.fromisoformat(cf) - dt.date.fromisoformat(fim)).days if fim and cf else 0
        if di > FOLGA_MANDATO_DATADO or df > FOLGA_MANDATO_DATADO:
            out.append(m)
    return out


# --------------------------------------------------------------------------
# ligação com o cadastro do portal
# --------------------------------------------------------------------------

def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _cadastro_estadual():
    """coleta/indices/cadastro_estadual.py: o padrão comum de id do deputado estadual (paridade com o JS do portal
    garantida por tests/test_cadastro_estadual_id.py)."""
    import importlib.util
    arq = Path(__file__).resolve().parents[1] / "coleta" / "indices" / "cadastro_estadual.py"
    spec = importlib.util.spec_from_file_location("cadastro_estadual", arq)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def id_portal(uf: str, nome: str) -> str:
    """O id que o portal dá ao deputado estadual: `${uf.toLowerCase()}-${slug(x.n)}` (index.html, x._id)."""
    return _cadastro_estadual().id_portal(uf, nome)


def cadastro_portal(estadual: dict[str, Any], uf: str, host: str) -> tuple[dict[int, str], list[dict[str, Any]]]:
    """SAPL id -> id do portal, por `cadastro_estadual.mapa()` (id oficial = número do link `u` do perfil).

    Só entra o deputado cujo `u` aponta para o host SAPL consultado: em TO o `u` é o perfil do site
    (www.al.to.leg.br/perfil/.../<n>), cujo número não é id do SAPL, e usá-lo ligaria por coincidência de número.
    Quem fica de fora (sem link no SAPL, ou id repetido) volta em `sem_ligacao`: não é casado por nome.
    """
    import urllib.parse as up
    C = _cadastro_estadual()
    m = C.mapa(estadual, uf).get(uf, {"oficial": {}, "repetidos": [], "sem_link": []})
    mapa: dict[int, str] = {}
    sem: list[dict[str, Any]] = []
    for x in estadual["deputados"]:
        if x.get("uf") != uf:
            continue
        pid = C.id_portal(uf, x.get("n", ""))
        u = x.get("u") or ""
        o = C.id_oficial(u)
        no_host = up.urlsplit(u).netloc == host and "/parlamentar/" in u
        if no_host and o and o.isdigit() and m["oficial"].get(o) == pid:
            mapa[int(o)] = pid
        else:
            motivo = ("id repetido no cadastro" if o in m["repetidos"] else
                      "sem link de perfil" if not o else "link não é do SAPL consultado")
            sem.append({"id_portal": pid, "u": x.get("u"), "motivo": motivo})
    return mapa, sem


# --------------------------------------------------------------------------
# etapas de coleta (as mesmas chamadas servem à coleta e, sem rede, à geração)
# --------------------------------------------------------------------------

RE_AUTORIA_STR = re.compile(r" - (?P<tipo>[^-]+?) n[ºo°]\s*(?P<numero>[\w./-]+) de (?P<ano>\d{4})\s*$")


def ano_da_autoria(r: dict[str, Any]) -> int | None:
    """Ano da matéria lido do `__str__` oficial da autoria ("Autoria: <autor> - <tipo> nº <n> de <ano>")."""
    m = RE_AUTORIA_STR.search(r.get("__str__") or "")
    return int(m.group("ano")) if m else None


def tipo_da_autoria(r: dict[str, Any]) -> str | None:
    m = RE_AUTORIA_STR.search(r.get("__str__") or "")
    return m.group("tipo").strip() if m else None


def _d(x: Any) -> str:
    return str(x)[:10] if x else ""


ORDEM_ETAPAS = ("tipos_sessao", "sessoes", "parlamentares", "mandatos", "mandatos_obs", "afastamentos",
                "tipos_justificativa", "justificativas", "tipos_autor", "autores", "comissoes", "tipos_materia",
                "relatoria", "presenca", "ordem_dia_janela", "registros_votacao", "expediente_votado",
                "prova_presenca", "autoria", "materias")


def legislaturas_da_janela(mandatos: list[dict[str, Any]], desde: str, ate: str) -> list[int]:
    """Legislaturas com algum mandato que cruza a janela (nada de número de legislatura fixo no código)."""
    return sorted({m["legislatura"] for m in mandatos if m.get("legislatura") is not None
                   and (_d(m.get("data_inicio_mandato")) or "0000") <= ate
                   and (_d(m.get("data_fim_mandato")) or "9999") >= desde})


def executar_etapas(fonte: Fonte, desde: str, ate: str, so: Iterable[str] | None = None) -> dict[str, Any]:
    """Roda as etapas na ordem de ORDEM_ETAPAS. Devolve {etapa: Listagem | {"erro": ...}}.

    Online: pede o que falta (respeitando o prazo da Fonte). Offline: só monta a partir do cache.
    Prazo esgotado interrompe as etapas seguintes (ficam {"erro": "prazo"}).
    """
    so = set(so or ORDEM_ETAPAS)
    out: dict[str, Any] = {}
    parou = False

    def rodar(nome: str, f: Callable[[], Listagem]) -> None:
        nonlocal parou
        if nome not in so:
            return
        if parou:
            out[nome] = {"erro": "prazo esgotado antes desta etapa"}
            return
        try:
            out[nome] = f()
        except PrazoEsgotado as e:
            parou = True
            out[nome] = {"erro": f"prazo esgotado: {e}"}
        except EndpointAusente as e:
            out[nome] = {"erro": "endpoint_ausente", "detalhe": str(e)[:300]}
        except SemCache as e:
            out[nome] = {"erro": "nao_coletado", "detalhe": str(e)[:300]}
        except ProibidoPorRobots as e:
            out[nome] = {"erro": "robots", "detalhe": str(e)[:300]}
        except ErroSapl as e:
            out[nome] = {"erro": "erro", "detalhe": str(e)[:300]}

    rodar("tipos_sessao", lambda: fonte.listar("tipos_sessao"))

    def sessoes() -> Listagem:
        try:
            return fonte.listar("sessoes", {"data_inicio__gte": desde}, confere=lambda r: _d(r.get("data_inicio")) >= desde)
        except FiltroIgnorado:
            return listar_cauda(fonte, "sessoes", lambda rs: all(_d(r.get("data_inicio")) < desde for r in rs))
    rodar("sessoes", sessoes)
    for nome in ("parlamentares", "mandatos"):
        rodar(nome, lambda nome=nome: fonte.listar(nome))

    def mandatos_obs() -> Listagem:
        # o mandato de cada legislatura da janela, com as datas de afastamento/retorno tiradas de `observacao`
        m = out.get("mandatos")
        if not isinstance(m, Listagem):
            raise SemCache("depende da lista de mandatos")
        lst = Listagem(nome="mandatos_obs", filtros={"_legislaturas": legislaturas_da_janela(m.registros, desde, ate)},
                       completo=True, total=0)
        for leg in lst.filtros["_legislaturas"]:
            x = fonte.listar("mandatos_obs", {"legislatura": leg}, confere=lambda r, leg=leg: r.get("legislatura") == leg)
            lst.registros.extend(x.registros)
            lst.urls.extend(x.urls)
            lst.total += x.total or 0
            lst.completo = lst.completo and x.completo
        return lst
    rodar("mandatos_obs", mandatos_obs)
    for nome in ("afastamentos", "tipos_justificativa"):
        rodar(nome, lambda nome=nome: fonte.listar(nome))

    def justificativas() -> Listagem:
        try:
            return fonte.listar("justificativas", {"data__gte": desde}, confere=lambda r: _d(r.get("data")) >= desde)
        except FiltroIgnorado:
            return listar_cauda(fonte, "justificativas", lambda rs: all(_d(r.get("data")) < desde for r in rs))
    rodar("justificativas", justificativas)
    for nome in ("tipos_autor", "autores", "comissoes", "tipos_materia"):
        rodar(nome, lambda nome=nome: fonte.listar(nome))

    def relatoria() -> Listagem:
        try:
            return fonte.listar("relatoria", {"data_designacao_relator__gte": desde},
                                confere=lambda r: _d(r.get("data_designacao_relator")) >= desde)
        except FiltroIgnorado:
            return listar_cauda(fonte, "relatoria",
                                lambda rs: all(_d(r.get("data_designacao_relator")) < desde for r in rs))
    rodar("relatoria", relatoria)


    def presenca() -> Listagem:
        s = out.get("sessoes")
        if not isinstance(s, Listagem):
            raise SemCache("presença depende da lista de sessões da janela")
        ids = [r["id"] for r in s.registros if desde <= _d(r.get("data_inicio")) <= ate]
        if not ids:
            # sem sessão na janela: só a página 1, para registrar o total do endpoint (prova)
            d = fonte.obter("presenca", {"o": "id", "page": 1, "page_size": POR_PAGINA})
            lst = Listagem(nome="presenca", filtros={}, registros=[], urls=[d["url"]],
                           total=d["pagination"].get("total_entries"), completo=True)
            return lst
        menor = min(ids)
        return listar_cauda(fonte, "presenca", lambda rs: all((r.get("sessao_plenaria") or 0) < menor for r in rs))
    rodar("presenca", presenca)
    def ordem_dia_janela() -> Listagem:
        # Ordem do Dia de todas as sessões da janela: a sessão é deliberativa quando tem item de pauta (ou votação
        # nominal registrada), sessão por sessão; o nome do tipo de sessão só exclui (regras["presenca"])
        pr = out.get("presenca")
        if isinstance(pr, Listagem) and pr.total == 0:
            # a casa não publica presença no SAPL: a pauta não decide nada e não é pedida
            return Listagem(nome="ordem_dia", filtros={"_dispensada": "presença não publicada"}, completo=True, total=0)
        import math
        ts, ss = out.get("tipos_sessao"), out.get("sessoes")
        if isinstance(pr, Listagem) and isinstance(ts, Listagem) and isinstance(ss, Listagem):
            # quando a pauta da janela inteira custa mais páginas do que há sessões candidatas com lista de presença
            # (as únicas em que a decisão muda o denominador), pergunta sessão por sessão
            tipos = {t["id"]: t.get("nome") for t in ts.registros}
            com_lista = {r["sessao_plenaria"] for r in pr.registros}
            cands = sorted(s["id"] for s in ss.registros if desde <= _d(s.get("data_inicio")) <= ate
                           and s["id"] in com_lista and e_deliberativa(tipos.get(s.get("tipo"))))
            p1 = fonte.obter("ordem_dia", {"data_ordem__gte": desde, "o": "id", "page": 1, "page_size": POR_PAGINA})
            tam = len(p1["results"]) if p1["pagination"].get("next_page") else POR_PAGINA
            paginas = math.ceil((p1["pagination"].get("total_entries") or 0) / max(tam, 1))
            if len(cands) < paginas:
                lst = Listagem(nome="ordem_dia", filtros={"_modo": "por_sessao_com_lista", "_sessoes": len(cands),
                                                          "_paginas_da_lista_inteira": paginas}, completo=True, total=0)
                for sid in cands:
                    d = fonte.obter("ordem_dia", {"sessao_plenaria": sid, "o": "id", "page": 1, "page_size": 1})
                    if any(r.get("sessao_plenaria") != sid for r in d["results"]):
                        raise FiltroIgnorado(f"ordem_dia: filtro sessao_plenaria ignorado em {d['url']}")
                    lst.urls.append(d["url"])
                    if (d["pagination"].get("total_entries") or 0) > 0:
                        lst.registros.append({"id": d["results"][0]["id"], "sessao_plenaria": sid,
                                              "itens": d["pagination"]["total_entries"]})
                lst.total = len(lst.registros)
                return lst
        try:
            return fonte.listar("ordem_dia", {"data_ordem__gte": desde},
                                confere=lambda r: _d(r.get("data_ordem")) >= desde)
        except FiltroIgnorado:
            ss = out.get("sessoes")
            if not isinstance(ss, Listagem):
                raise SemCache("depende da lista de sessões")
            ids = [r["id"] for r in ss.registros if desde <= _d(r.get("data_inicio")) <= ate]
            menor = min(ids) if ids else 0
            return listar_cauda(fonte, "ordem_dia", lambda rs: all((r.get("sessao_plenaria") or 0) < menor for r in rs))
    rodar("ordem_dia_janela", ordem_dia_janela)

    def dispensada() -> bool:
        pr = out.get("presenca")
        return isinstance(pr, Listagem) and pr.total == 0

    def registros_votacao() -> Listagem:
        # registro de votação (nominal ou simbólica) da janela: a votação do expediente também faz a sessão contar
        if dispensada():
            return Listagem(nome="registros_votacao", filtros={"_dispensada": "presença não publicada"}, completo=True, total=0)
        return fonte.listar("registros_votacao", {"data_hora__gte": desde},
                            confere=lambda r: _d(r.get("data_hora")) >= desde)
    rodar("registros_votacao", registros_votacao)

    def expediente_votado() -> Listagem:
        # sessão de cada matéria do expediente que teve registro de votação (pedido por lotes de ids)
        rv = out.get("registros_votacao")
        if not isinstance(rv, Listagem):
            raise SemCache("depende dos registros de votação")
        ids = sorted({r.get("expediente") for r in rv.registros} - {None})
        lst = Listagem(nome="expediente", filtros={"_ids": len(ids)}, completo=True, total=0)
        for k in range(0, len(ids), LOTE_IDS):
            lote = ids[k:k + LOTE_IDS]
            d = fonte.obter("expediente", {"id__in": ",".join(map(str, lote)), "page_size": LOTE_IDS})
            fora = [r for r in d["results"] if r.get("id") not in set(lote)]
            if fora:
                raise FiltroIgnorado(f"expediente: filtro id__in ignorado em {d['url']}")
            lst.registros.extend(d["results"])
            lst.urls.append(d["url"])
        lst.total = len(lst.registros)
        lst.completo = len({r["id"] for r in lst.registros}) == len(ids)
        return lst
    rodar("expediente_votado", expediente_votado)

    def prova_presenca() -> Listagem:
        # controle: a URL de prova (filtro por sessão) devolve exatamente a lista montada pela cauda
        pr, ss = out.get("presenca"), out.get("sessoes")
        if not isinstance(pr, Listagem) or not pr.registros:
            raise SemCache("sem presença lida")
        sid = max(r["sessao_plenaria"] for r in pr.registros)
        params = {"sessao_plenaria": sid, "o": "id", "page": 1, "page_size": POR_PAGINA}

        def conferir(lista: Listagem) -> tuple[Listagem, bool]:
            lst = fonte.listar("presenca", {"sessao_plenaria": sid}, confere=lambda r: r.get("sessao_plenaria") == sid)
            esperado = {r["parlamentar"] for r in lista.registros if r["sessao_plenaria"] == sid}
            return lst, {r["parlamentar"] for r in lst.registros} == esperado
        lst, ok = conferir(pr)
        if not ok and not fonte.offline:
            # A cauda e a prova ficam em cache e podem ter sido lidas em horas diferentes; a sessão mais recente recebe
            # presença enquanto é registrada (ALPB, 12-13/11/2026: sessão 1419 com 17 na cauda de 23:30 e 28 na prova
            # de 00:06). Relê agora, uma vez, a prova e as páginas da cauda que têm a sessão, e monta a lista de novo.
            fonte.obter("presenca", params, renovar=True)
            pags = sorted({int(m.group(1)) for u in pr.urls if (m := re.search(r"[?&]page=(\d+)", u))} - {1}, reverse=True)
            for k in pags:
                d = fonte.obter("presenca", {"o": "id", "page": k, "page_size": POR_PAGINA}, renovar=True)
                if d["results"] and all((r.get("sessao_plenaria") or 0) < sid for r in d["results"]):
                    break
            novo = presenca()
            if {r["sessao_plenaria"] for r in novo.registros} != {r["sessao_plenaria"] for r in pr.registros}:
                raise ErroSapl(f"presença mudou de sessões durante a coleta (prova da sessão {sid}); refazer a coleta")
            out["presenca"] = pr = novo
            lst, ok = conferir(pr)
            lst.filtros["_relida"] = True
        if not ok:
            raise ErroSapl(f"prova de presença da sessão {sid} difere da lista montada")
        lst.filtros["_sessao"] = sid
        return lst
    rodar("prova_presenca", prova_presenca)

    ano0 = int(desde[:4])

    def autoria() -> Listagem:
        # o filtro materia__data_apresentacao__gte é ignorado pelo servidor (sondado em 12/11/2026): cauda por ano
        return listar_cauda(fonte, "autoria", lambda rs: all((ano_da_autoria(r) or 0) < ano0 for r in rs))
    rodar("autoria", autoria)

    def materias() -> Listagem:
        # data de apresentação de cada matéria da janela: torna a janela da autoria exata (sem ela, vale o ano)
        return fonte.listar("materias", {"data_apresentacao__gte": desde, "data_apresentacao__lte": ate},
                            confere=lambda r: desde <= _d(r.get("data_apresentacao")) <= ate)
    rodar("materias", materias)
    return out


def resumo_etapas(et: dict[str, Any]) -> dict[str, Any]:
    r = {}
    for k, v in et.items():
        if isinstance(v, Listagem):
            r[k] = {"registros": len(v.registros), "total_servidor": v.total, "completo": v.completo,
                    "paginas": len(v.urls), "modo": "cauda" if v.filtros.get("_cauda") else "lista"}
        else:
            r[k] = v
    return r


# --------------------------------------------------------------------------
# geração do índice
# --------------------------------------------------------------------------

def _vigente(intervalos: list[tuple[str, str]], d: str) -> bool:
    return any((a or "0000") <= d <= (b or "9999") for a, b in intervalos)


def _content_type_parlamentar(tipos_autor: list[dict[str, Any]], autores: list[dict[str, Any]],
                              parl_ids: set[int]) -> tuple[int | None, str]:
    """content_type do modelo Parlamentar: o do TipoAutor de descrição 'Parlamentar'. Conferido: os object_id dos
    autores desse content_type têm de ser ids de parlamentar existentes."""
    cands = [t for t in tipos_autor if _norm(t.get("descricao")) == "parlamentar"]
    if len(cands) != 1:
        return None, f"tipo de autor 'Parlamentar' não identificado sem ambiguidade ({len(cands)} candidatos)"
    ct = cands[0].get("content_type")
    if not ct:
        # a API não expõe o content_type do tipo: o dos autores desse tipo, se for um só
        cts = {a.get("content_type") for a in autores if a.get("tipo") == cands[0]["id"]} - {None}
        if len(cts) != 1:
            return None, f"content_type dos autores do tipo 'Parlamentar' não é único: {sorted(cts)}"
        ct = cts.pop()
    objs = [a.get("object_id") for a in autores if a.get("content_type") == ct]
    fora = [o for o in objs if o not in parl_ids]
    if not objs:
        return None, "nenhum autor com o content_type de Parlamentar"
    if fora:
        return None, f"{len(fora)} autor(es) com content_type de Parlamentar apontam para id inexistente"
    return ct, "ok"


def indicios_das_series(series_de: dict[int, list[dict[str, Any]]], mand_regs: list[dict[str, Any]],
                        ordem_s: list[dict[str, Any]], lista_por_sessao: dict[int, set[int]], nomes: dict[int, str],
                        base: str, desde: str, ate: str, indicios: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Indícios de afastamento nas sequências longas (grava em cada série; não muda conta nenhuma).

    Suplente ligado pela lista: mandato de suplente (titular False) com data no meio da legislatura cujas presenças, no
    período do mandato, caem todas em sessões da sequência do titular, e a primeira e a última ficam a no máximo
    FOLGA_LIGACAO_SUPLENTE sessões das pontas dela; só liga se o par for único dos dois lados. Suplente só em
    exercício no período (presente em pelo menos metade das sessões da sequência) e não ligado a outro titular:
    indício sem ligação.
    Documento de fora do SAPL (`indicios`, ata da sessão) entra na sequência que cobre a data dele."""
    sess = [s for s in ordem_s if lista_por_sessao.get(s["id"])]
    datados = [m for m in mandatos_datados(mand_regs) if m.get("titular") is False]
    pres_m: dict[int, list[dict[str, Any]]] = {}
    for m in datados:
        a = max(_d(m.get("data_inicio_mandato")), desde)
        b = min(_d(m.get("data_fim_mandato")) or "9999-12-31", ate)
        pres_m[m["id"]] = [s for s in sess if a <= _d(s["data_inicio"]) <= b and m["parlamentar"] in lista_por_sessao[s["id"]]]
    encaixe: list[tuple[int, int, int]] = []          # (mandato, titular, índice da série)
    for m in datados:
        pm = pres_m[m["id"]]
        if not pm:
            continue
        for pid, series in series_de.items():
            if pid == m["parlamentar"]:
                continue
            for k, x in enumerate(series):
                ids = x["_sids"]
                pos = {sid: i for i, sid in enumerate(ids)}
                if all(s["id"] in pos for s in pm) and pos[pm[0]["id"]] <= FOLGA_LIGACAO_SUPLENTE \
                        and len(ids) - 1 - pos[pm[-1]["id"]] <= FOLGA_LIGACAO_SUPLENTE:
                    encaixe.append((m["id"], pid, k))
    por_m = Counter(e[0] for e in encaixe)
    por_s = Counter((e[1], e[2]) for e in encaixe)
    ligados = [e for e in encaixe if por_m[e[0]] == 1 and por_s[(e[1], e[2])] == 1]
    mids_ligados = {e[0] for e in ligados}
    md = {m["id"]: m for m in datados}

    def sup(m: dict[str, Any], dentro: list[dict[str, Any]]) -> dict[str, Any]:
        return {"parlamentar": m["parlamentar"], "nome": nomes.get(m["parlamentar"]), "mandato": m["id"],
                "mandato_inicio": _d(m.get("data_inicio_mandato")), "mandato_fim": _d(m.get("data_fim_mandato")) or None,
                "presencas_na_sequencia": len(dentro),
                "primeira_presenca": _d(dentro[0]["data_inicio"]) if dentro else None,
                "ultima_presenca": _d(dentro[-1]["data_inicio"]) if dentro else None,
                "prova": f"{base}/api/parlamentares/mandato/{m['id']}/",
                "prova_lista": f"{base}/api/sessao/sessaoplenariapresenca/?parlamentar={m['parlamentar']}"}
    for mid, pid, k in ligados:
        x = series_de[pid][k]
        x.setdefault("indicios", []).append({"tipo": "suplente_ligado_pela_lista", **sup(md[mid], pres_m[mid])})
        x["provavel_afastamento"] = True
    for pid, series in series_de.items():
        for x in series:
            ids = set(x["_sids"])
            if any(i["tipo"] == "suplente_ligado_pela_lista" for i in x.get("indicios", [])):
                continue
            for m in datados:
                if m["id"] in mids_ligados or m["parlamentar"] == pid:
                    continue
                dentro = [s for s in pres_m[m["id"]] if s["id"] in ids]
                # só quem esteve em pelo menos metade das sessões da sequência (presença esporádica não é indício)
                if dentro and 2 * len(dentro) >= x["sessoes"]:
                    x.setdefault("indicios", []).append({"tipo": "suplente_em_exercicio_sem_ligacao", **sup(m, dentro)})
    usados = 0
    for i in indicios or []:
        for x in series_de.get(i.get("parlamentar"), []):
            if x["inicio"] <= str(i.get("data")) <= x["fim"]:
                x.setdefault("indicios", []).append({k: i[k] for k in ("tipo", "data", "prova", "texto") if k in i})
                if i.get("tipo") == "outro_cargo":
                    x["provavel_afastamento"] = True
                usados += 1
    return {"suplentes_ligados": [{"titular": pid, "titular_nome": nomes.get(pid), "suplente": md[mid]["parlamentar"],
                                   "suplente_nome": nomes.get(md[mid]["parlamentar"]), "mandato": mid,
                                   "sequencia": [series_de[pid][k]["inicio"], series_de[pid][k]["fim"]]}
                                  for mid, pid, k in ligados],
            "encaixes_ambiguos": len(encaixe) - len(ligados), "documentos_usados": usados}


def gerar_indice(casa: str, nome_casa: str, base: str, et: dict[str, Any], mapa: dict[int, str],
                 desde: str, ate: str, votos: dict[str, Any] | None = None,
                 sem_ligacao_portal: list[dict[str, Any]] | None = None,
                 indicios: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Monta o JSON do índice de pessoa a partir das etapas (Listagem por etapa) e dos votos já coletados.

    `indicios`: documentos oficiais lidos fora do SAPL (ata da sessão) sobre uma pessoa numa data, cada um
    {"parlamentar": id do SAPL, "data": AAAA-MM-DD, "tipo": "outro_cargo" | "presente_na_ata", "prova": URL,
    "texto": frase curta do documento}. Não mudam nenhuma conta: entram na sequência longa que cobre a data."""
    host = host_de(base)
    L = {k: v for k, v in et.items() if isinstance(v, Listagem)}
    pp = et.get("prova_presenca")
    if isinstance(pp, dict) and "difere" in str(pp.get("detalhe", "")) and "presenca" in L:
        # a URL de prova de uma sessão não devolve a lista montada: a presença lida está velha ou incompleta, e contar
        # falta com ela poria ausência em quem esteve. Sai como não coletada até a próxima leitura passar na prova.
        et = {**et, "presenca": {"erro": "nao_coletado", "detalhe": "presença não confere com a URL de prova: " + pp["detalhe"]}}
        L.pop("presenca")
    faltando = {k: v for k, v in et.items() if not isinstance(v, Listagem)}
    pessoas: dict[str, dict[str, Any]] = defaultdict(dict)
    sem_cad: dict[str, dict[str, Any]] = defaultdict(dict)
    nao_pub: list[str] = []
    provas_np: dict[str, str] = {}
    fontes: dict[str, str] = {}
    diag: dict[str, Any] = {}
    regras = dict(REGRAS)
    extra: dict[str, Any] = {}

    nomes = {r["id"]: (r.get("nome_parlamentar") or "").strip() for r in L["parlamentares"].registros} \
        if "parlamentares" in L else {}

    def destino(pid: int) -> dict[str, Any]:
        if pid in mapa:
            return pessoas[mapa[pid]]
        d = sem_cad[str(pid)]
        d.setdefault("nome_sapl", nomes.get(pid))
        d.setdefault("perfil", f"{base}/parlamentar/{pid}")
        return d

    # ------------------------------------------------------------- mandatos
    mand: dict[int, list[tuple[str, str]]] = defaultdict(list)
    mand_regs = L["mandatos"].registros if "mandatos" in L else []
    for m in mand_regs:
        mand[m["parlamentar"]].append((_d(m.get("data_inicio_mandato")), _d(m.get("data_fim_mandato"))))
    # pessoas a considerar para blocos zerados: ligadas ao portal ou com mandato que cruza a janela
    na_janela = {p for p, ivs in mand.items() if any((a or "0000") <= ate and (b or "9999") >= desde for a, b in ivs)}

    # ------------------------------------------------------------- votos: sessão -> quem votou (prova de presença)
    votos_ok = votos is not None and votos.get("status") in ("ok", "so_simbolicas", "sem_nominal_na_janela")
    sel: dict[int, dict[str, Any]] = {}
    reg: dict[int, dict[int, str]] = defaultdict(dict)
    janela_votos = None
    placar_incompleto: dict[int, dict[str, Any]] = {}
    sem_individual: set[int] = set()
    if votos_ok:
        vs = [v for v in votos.get("votacoes") or [] if v.get("data") and desde <= v["data"] <= ate]
        dv = desde
        if votos.get("limite_paginas") or votos.get("votos_incompleto") or votos.get("cap_atingido"):
            # coleta parou antes do começo da janela: o dia mais antigo pode estar incompleto e sai
            d0 = min((v["data"] for v in vs), default=None)
            if d0:
                dv = (dt.date.fromisoformat(d0) + dt.timedelta(days=1)).isoformat()
                vs = [v for v in vs if v["data"] >= dv]
        sel = {v["id"]: v for v in vs}
        for vid, pid, x in votos.get("votos") or []:
            if vid in sel:
                reg[vid][pid] = x
        av = min(ate, str(votos.get("ate") or ate)[:10])
        sem_reg = len(votos.get("sem_registro") or [])
        incompleta = bool(votos.get("limite_paginas") or votos.get("votos_incompleto") or votos.get("cap_atingido")
                          or sem_reg)
        motivos = list(votos.get("notas") or []) if incompleta else []
        if sem_reg:
            motivos.append(f"{sem_reg} votação(ões) com voto individual sem o registro de votação lido (sessão "
                           "desconhecida): ficaram fora")
        # placar publicado x votos individuais (caso visto: placar publicado com mais Sim do que votos
        # individuais lançados): sem nenhum voto individual, a votação não é nominal para ninguém; com votos parciais, quem
        # não tem voto registrado nela fica fora da conta (não é ausente nem "presente sem votar")
        for vid, v in sel.items():
            t = v.get("totais") if isinstance(v.get("totais"), dict) else {}
            pub = sum(int(t.get(k) or 0) for k in ("sim", "nao", "abstencoes")) if t else 0
            ind_n = sum(1 for x in reg.get(vid, {}).values() if x in VOTOU)
            if pub and ind_n < pub:
                mt = v.get("materia") or {}
                placar_incompleto[vid] = {"id": vid, "data": v["data"], "publicados": pub, "individuais": ind_n,
                                          "materia": " ".join(str(x) for x in (mt.get("sigla"), mt.get("numero")) if x)
                                          + (f"/{mt['ano']}" if mt.get("ano") else ""), "prova": v.get("u")}
                if ind_n == 0:
                    sem_individual.add(vid)
        nominais_pessoa = {vid: v for vid, v in sel.items() if vid not in sem_individual}
        janela_votos = {"desde": dv, "ate": av, "completa": not incompleta and dv == desde,
                        "votacoes_nominais": len(nominais_pessoa),
                        "sessoes_com_votacao": len({v.get("s") for v in nominais_pessoa.values()}),
                        "votacoes_sem_voto_individual": len(sem_individual),
                        "votacoes_com_placar_maior_que_os_votos_individuais": sorted(placar_incompleto.values(), key=lambda x: (x["data"], x["id"])),
                        "votacoes_sem_registro_lido": sem_reg,
                        "votacoes_fora_da_janela_pela_data_da_sessao": len(votos.get("fora_da_janela_por_data_da_sessao") or []),
                        "votos_coletados": sum(len(d) for d in reg.values()),
                        "votos_coletados_desde_o_inicio_da_coleta": len(votos.get("votos") or []),
                        # votoparlamentar com data_hora >= começo da janela, como a API declara (inclui votos de
                        # votações cuja sessão cai fora da janela)
                        "votos_declarados": votos.get("votos_total_api"),
                        "motivo": "; ".join(motivos) or None}
    votou_em: dict[int, set[int]] = defaultdict(set)      # sessão -> parlamentares com Sim/Não/Abstenção
    for vid, d in reg.items():
        for pid, x in d.items():
            if x in VOTOU:
                votou_em[sel[vid].get("s")].add(pid)

    # ------------------------------------------------------------- sessões deliberativas (sessão por sessão)
    lista_por_sessao: dict[int, set[int]] = defaultdict(set)
    deliberativas: list[dict[str, Any]] = []
    if "presenca" in L:
        for r in L["presenca"].registros:
            lista_por_sessao[r["sessao_plenaria"]].add(r["parlamentar"])
        fontes["presenca"] = f"{base}/api/sessao/sessaoplenariapresenca/"
    if "tipos_sessao" in L and "sessoes" in L:
        tipos = {t["id"]: t.get("nome") for t in L["tipos_sessao"].registros}
        janela = [s for s in L["sessoes"].registros if desde <= _d(s.get("data_inicio")) <= ate]
        com_od = {r.get("sessao_plenaria") for r in L["ordem_dia_janela"].registros} if "ordem_dia_janela" in L else set()
        com_voto = {v.get("s") for v in sel.values()}
        # votação registrada (nominal ou simbólica) em matéria do expediente da sessão
        exp_sessao = {r["id"]: r.get("sessao_plenaria") for r in L["expediente_votado"].registros} \
            if "expediente_votado" in L else {}
        if "registros_votacao" in L:
            com_voto |= {exp_sessao.get(r.get("expediente")) for r in L["registros_votacao"].registros} - {None}
        diag["criterio_sessao"] = {"ordem_do_dia_lida": ("só nas sessões com lista de presença"
                                                         if "ordem_dia_janela" in L and L["ordem_dia_janela"].filtros.get("_modo")
                                                         else "ordem_dia_janela" in L),
                                   "votacao_nominal_lida": bool(sel),
                                   "votacao_do_expediente_lida": "registros_votacao" in L and "expediente_votado" in L,
                                   "registros_de_votacao_na_janela": len(L["registros_votacao"].registros)
                                   if "registros_votacao" in L else None}
        if "ordem_dia_janela" in L:
            deliberativas = [s for s in janela if e_deliberativa(tipos.get(s.get("tipo")))
                             and (s["id"] in com_od or s["id"] in com_voto)]
        por_tipo: dict[str, dict[str, int]] = defaultdict(lambda: {"sessoes": 0, "com_ordem_do_dia": 0,
                                                                   "com_votacao_registrada": 0, "contadas": 0,
                                                                   "com_lista": 0})
        ids_delib = {s["id"] for s in deliberativas}
        for s in janela:
            t = por_tipo[str(tipos.get(s.get("tipo")))]
            t["sessoes"] += 1
            t["com_ordem_do_dia"] += s["id"] in com_od
            t["com_votacao_registrada"] += s["id"] in com_voto
            t["contadas"] += s["id"] in ids_delib
            t["com_lista"] += bool(lista_por_sessao.get(s["id"]))
        diag["sessoes_janela_por_tipo"] = {k: dict(v) for k, v in sorted(por_tipo.items())}
        diag["tipos_deliberativos"] = sorted({str(tipos.get(s.get("tipo"))) for s in deliberativas})
    ordem_s = sorted(deliberativas, key=lambda s: (_d(s["data_inicio"]), s["id"]))

    # ------------------------------------------------------------- fora de exercício por prova oficial
    # (pid) -> [(inicio, fim, origem, prova)]
    fora: dict[int, list[tuple[str, str, str, str]]] = defaultdict(list)
    if "afastamentos" in L:
        for a in L["afastamentos"].registros:
            fora[a["parlamentar"]].append((_d(a.get("data_inicio")) or "0000-01-01", _d(a.get("data_fim")) or "9999-12-31",
                                           "afastamento", f"{base}/api/parlamentares/afastamentoparlamentar/{a['id']}/"))
    presencas_de: dict[int, set[str]] = defaultdict(set)   # datas em que a pessoa está numa lista (ou votou)
    for s in L["sessoes"].registros if "sessoes" in L else []:
        d = _d(s.get("data_inicio"))
        for p in lista_por_sessao.get(s["id"], ()):
            presencas_de[p].add(d)
        for p in votou_em.get(s["id"], ()):
            presencas_de[p].add(d)
    com_nota: set[int] = set()
    avisos_obs: dict[str, list[str]] = {}
    if "mandatos_obs" in L:
        diag_obs = {"mandatos_lidos": len(L["mandatos_obs"].registros), "com_observacao": 0, "com_evento_datado": 0,
                    "linhas_com_data_sem_tipo": 0}
        for m in L["mandatos_obs"].registros:
            pid = m["parlamentar"]
            diag_obs["com_observacao"] += bool(m.get("obs_preenchida"))
            diag_obs["linhas_com_data_sem_tipo"] += m.get("obs_linhas_sem_tipo") or 0
            ev = m.get("obs_eventos") or []
            if not ev:
                continue
            diag_obs["com_evento_datado"] += 1
            com_nota.add(pid)
            ivs, av = intervalos_fora(ev, presencas_de.get(pid, ()))
            ini_m, fim_m = _d(m.get("data_inicio_mandato")) or "0000-01-01", _d(m.get("data_fim_mandato")) or "9999-12-31"
            for a, b in ivs:
                a, b = max(a, ini_m), min(b, fim_m)     # o intervalo vale dentro do mandato que o escreveu
                if a <= b:
                    fora[pid].append((a, b, "observacao_do_mandato", f"{base}/api/parlamentares/mandato/{m['id']}/"))
            if av:
                avisos_obs[str(pid)] = av
        diag["afastamento_no_mandato"] = diag_obs
        if avisos_obs:
            diag["afastamento_no_mandato"]["avisos"] = avisos_obs

    def em_exercicio(pid: int, d: str) -> bool:
        return _vigente(mand.get(pid, []), d) and not any(a <= d <= b for a, b, _, _ in fora.get(pid, ()))

    def situacao(pid: int, s: dict[str, Any]) -> str | None:
        """P | J | F | L (sem lista) na sessão, ou None se a pessoa não estava em exercício (e não está na lista)."""
        lista = lista_por_sessao.get(s["id"])
        votou = pid in votou_em.get(s["id"], ())
        presente = (bool(lista) and pid in lista) or (bool(lista) and votou)
        if not em_exercicio(pid, _d(s["data_inicio"])) and not presente:
            return None
        return "L" if not lista else "P" if presente else "J" if (s["id"], pid) in just else "F"

    just: set[tuple[int, int]] = set()
    if "justificativas" in L:
        for j in L["justificativas"].registros:
            # ausencia: 1 = matéria, 2 = sessão (sapl/sessao/models.py); sem o campo, vale para a sessão
            if j.get("ausencia") in (None, 2, "2"):
                just.add((j["sessao_plenaria"], j["parlamentar"]))

    # suplência datada: mandato que começa/termina no meio da legislatura = alguém saiu da cadeira. Vale como prova
    # para o titular sem nota no mandato que ficou fora de todas as listas do período, se for um só.
    supl_diag: list[dict[str, Any]] = []
    if mand_regs and ordem_s and "mandatos_obs" in L:
        alvo: dict[int, list[tuple[str, str, int]]] = defaultdict(list)
        for m in mandatos_datados([x for x in mand_regs if x.get("legislatura") in set(L["mandatos_obs"].filtros.get("_legislaturas") or [])]):
            a = max(_d(m.get("data_inicio_mandato")), desde)
            b = min(_d(m.get("data_fim_mandato")) or "9999-12-31", ate)
            if a > b:
                continue
            sess = [s for s in ordem_s if a <= _d(s["data_inicio"]) <= b and lista_por_sessao.get(s["id"])]
            if not sess:
                continue
            cands = []
            for pid in mand:
                if pid == m["parlamentar"] or pid in com_nota or not all(_vigente(mand[pid], _d(s["data_inicio"])) for s in sess):
                    continue
                st = [situacao(pid, s) for s in sess]
                if all(x == "F" for x in st):
                    cands.append(pid)
            supl_diag.append({"mandato": m["id"], "parlamentar": m["parlamentar"], "de": a, "ate": b,
                              "sessoes_com_lista": len(sess), "titulares_fora_de_todas": len(cands),
                              "ligado": cands[0] if len(cands) == 1 else None})
            if len(cands) == 1:
                alvo[cands[0]].append((a, b, m["id"]))
        for pid, ivs in alvo.items():
            # o mesmo titular "substituído" por dois mandatos ao mesmo tempo é contradição: nenhum vale
            sobre = any(x[0] <= y[1] and y[0] <= x[1] for i, x in enumerate(ivs) for y in ivs[i + 1:])
            if sobre:
                for x in supl_diag:
                    if x["ligado"] == pid:
                        x["ligado"], x["vetado"] = None, "dois mandatos datados sobrepostos apontam o mesmo titular"
                continue
            for a, b, mid in ivs:
                fora[pid].append((a, b, "suplencia_datada", f"{base}/api/parlamentares/mandato/{mid}/"))
        if supl_diag:
            diag["suplencia_datada"] = supl_diag

    # ------------------------------------------------------------- presença
    tem_mandatos = "mandatos" in L and "mandatos_obs" in L and (
        "afastamentos" in L or (et.get("afastamentos") or {}).get("erro") == "endpoint_ausente")
    sess_ok = all(k in L for k in ("tipos_sessao", "sessoes", "presenca", "justificativas", "ordem_dia_janela")) \
        and tem_mandatos
    # justificativa publicada = algum registro numa sessão contada (PB, 12/11/2026: 14 registros, todos em sessões de
    # 2026 sem lista de presença; nenhuma ausência contada tem justificativa, e "0 justificadas" seria falso)
    ids_contadas = {s["id"] for s in deliberativas if lista_por_sessao.get(s["id"])}
    just_contadas = sum(1 for sid, _ in just if sid in ids_contadas)
    just_pub = "justificativas" in L and just_contadas > 0
    longa_sids: dict[int, set[int]] = {}
    series_de: dict[int, list[dict[str, Any]]] = {}
    if "presenca" in L and L["presenca"].total == 0:
        # o endpoint de presença não tem nenhum registro: a casa não publica presença no SAPL
        nao_pub.append("presenca")
        provas_np["presenca"] = L["presenca"].urls[0] if L["presenca"].urls else fontes["presenca"]
        diag["presenca"] = {"total_presenca_servidor": 0}
    elif sess_ok:
        diag["justificativas_de_ausencia_na_janela"] = len(L["justificativas"].registros)
        diag["justificativas_em_sessoes_contadas"] = just_contadas
        extra["justificativa_publicada"] = just_pub
        if not just_pub:
            nj = len(L["justificativas"].registros)
            regras["presenca"] = REGRAS["presenca"] + REGRA_SEM_JUSTIFICATIVA.format(
                fora=f"; os {nj} registros da janela são de sessões sem lista de presença ou fora da conta" if nj else "")
        com_lista = [s for s in deliberativas if lista_por_sessao.get(s["id"])]
        sem_lista = [s for s in deliberativas if not lista_por_sessao.get(s["id"])]
        diag["presenca"] = {"sessoes_deliberativas_janela": len(deliberativas), "com_lista": len(com_lista),
                            "sem_lista": len(sem_lista), "registros_presenca_lidos": len(L["presenca"].registros),
                            "total_presenca_servidor": L["presenca"].total}
        if deliberativas and not com_lista:
            nao_pub.append("presenca")
            provas_np["presenca"] = L["presenca"].urls[0] if L["presenca"].urls else fontes["presenca"]
        else:
            pids = set(mand) | {p for s in com_lista for p in lista_por_sessao[s["id"]]}
            fora_mandato = presente_em_afast = 0
            por_voto_total = 0
            for pid in sorted(pids):
                linha: list[tuple[str, str]] = []
                b = {"sessoes": 0, "presente": 0, "falta": 0, "justificada": 0, "sem_registro": 0,
                     "sessoes_sem_lista": 0, "presente_por_voto": 0}
                afast_sess: list[str] = []
                ultima_prova = None
                seq = maior_seq = 0
                for s in ordem_s:
                    d = _d(s["data_inicio"])
                    st = situacao(pid, s)
                    if st is None:
                        if _vigente(mand.get(pid, []), d) and lista_por_sessao.get(s["id"]):
                            afast_sess.append(d)     # mandato vigente, fora por prova oficial
                        continue
                    if not _vigente(mand.get(pid, []), d):
                        fora_mandato += 1
                    elif not em_exercicio(pid, d):
                        presente_em_afast += 1
                    linha.append((d, st, s["id"]))
                    if st == "L":
                        b["sessoes_sem_lista"] += 1
                        continue
                    b["sessoes"] += 1
                    b[{"P": "presente", "J": "justificada", "F": "falta"}[st]] += 1
                    if st == "P" and pid not in lista_por_sessao[s["id"]]:
                        b["presente_por_voto"] += 1
                    seq = seq + 1 if st == "F" else 0
                    maior_seq = max(maior_seq, seq)
                    if ultima_prova is None or d >= ultima_prova[0]:
                        ultima_prova = (d, s["id"])
                if b["sessoes"] == 0 and b["sessoes_sem_lista"] == 0 and not afast_sess:
                    continue
                por_voto_total += b["presente_por_voto"]
                # sequência longa sem prova oficial: sai de Faltas e do denominador (regras["presenca"])
                series = series_de_faltas(linha)
                fora_longa = {sid for x in series for sid in x["_sids"]}
                n_longa = len(fora_longa)
                b["falta"] -= n_longa
                b["sessoes"] -= n_longa
                seq = maior_seq = 0
                for d, st, sid in linha:
                    if st == "L":
                        continue
                    seq = seq + 1 if (st == "F" and sid not in fora_longa) else 0
                    maior_seq = max(maior_seq, seq)
                b["maior_sequencia_de_faltas"] = maior_seq
                b["sessoes_do_mandato"] = b["sessoes"] + n_longa + len(afast_sess)
                if series:
                    b["sem_presenca_longa_nao_verificada"] = {"sessoes": n_longa, "series": series}
                    longa_sids[pid] = fora_longa
                    series_de[pid] = series
                if afast_sess or fora.get(pid):
                    ivs = sorted({(max(a, desde), min(b2, ate), o, pr) for a, b2, o, pr in fora.get(pid, ())
                                  if max(a, desde) <= min(b2, ate)})
                    b["afastamento_oficial"] = {"sessoes": len(afast_sess),
                                                "periodos": [{"inicio": a, "fim": b2, "origem": o, "prova": pr}
                                                             for a, b2, o, pr in ivs]}
                if not just_pub:
                    b["justificativa_publicada"] = False
                if ultima_prova:
                    b["prova"] = f"{base}/api/sessao/sessaoplenariapresenca/?sessao_plenaria={ultima_prova[1]}"
                destino(pid)["presenca"] = b
            # pessoa do portal com mandato na janela e nenhuma sessão contada: zero lido da fonte (as listas foram lidas)
            for pid in (set(mapa) & na_janela):
                if "presenca" not in destino(pid):
                    destino(pid)["presenca"] = {"sessoes": 0, "presente": 0, "falta": 0, "justificada": 0,
                                                "sem_registro": 0, "sessoes_sem_lista": 0, "presente_por_voto": 0,
                                                "verificado": True, "sem_sessao_contada_no_mandato": True,
                                                "prova": L["presenca"].urls[0] if L["presenca"].urls else fontes["presenca"]}
            # M4 (12/11/2026): a lista do portal vem dos ativos da casa; os próprios dados mostram quando ela erra:
            # mandato vigente e presença nas últimas sessões com lista, sem estar na lista (sem_cadastro); ou na lista
            # com todos os mandatos já encerrados no fim da janela
            ult = [s for s in ordem_s if lista_por_sessao.get(s["id"])][-10:]
            if ult:
                d_ult = _d(ult[-1]["data_inicio"])
                # suplente de mandato datado (entra e sai no meio da legislatura) só conta se está na última lista: o
                # SAPL não fecha o mandato de quem devolve a cadeira, e ele não é erro da lista
                datado = {m["parlamentar"] for m in mandatos_datados(mand_regs)
                          if (_d(m.get("data_inicio_mandato")) or "0000") <= d_ult <= (_d(m.get("data_fim_mandato")) or "9999")}
                fora_lista = sorted(p for p in set().union(*[lista_por_sessao[s["id"]] for s in ult])
                                    if p not in mapa and em_exercicio(p, d_ult)
                                    and (p not in datado or p in lista_por_sessao[ult[-1]["id"]]))
                sem_mand = sorted(p for p in mapa if mand.get(p) and not _vigente(mand[p], ate))
                diag["composicao"] = {
                    "ultimas_sessoes_com_lista": [_d(ult[0]["data_inicio"]), d_ult, len(ult)],
                    "fora_da_lista_do_portal_com_presenca_recente": [
                        {"parlamentar": p, "nome": nomes.get(p), "ultima_presenca": max(_d(s["data_inicio"]) for s in ult
                                                                                        if p in lista_por_sessao[s["id"]])}
                        for p in fora_lista],
                    "na_lista_do_portal_com_mandato_encerrado": [
                        {"id_portal": mapa[p], "nome": nomes.get(p), "fim_do_mandato": max(b2 or "" for _, b2 in mand[p])}
                        for p in sem_mand]}
            diag["presenca"]["indicios_de_afastamento"] = indicios_das_series(
                series_de, mand_regs, ordem_s, lista_por_sessao, nomes, base, desde, ate, indicios)
            for ss_ in series_de.values():
                for x in ss_:
                    x.pop("_sids", None)
            diag["presenca"]["presente_sem_mandato_vigente_no_sapl"] = fora_mandato
            diag["presenca"]["presente_em_afastamento_oficial"] = presente_em_afast
            diag["presenca"]["presente_por_voto"] = por_voto_total
            if "prova_presenca" in L:
                diag["presenca"]["url_de_prova_conferida"] = L["prova_presenca"].urls[0]

    # ------------------------------------------------------------- autoria
    if all(k in L for k in ("autoria", "autores", "tipos_autor", "parlamentares")):
        fontes["autoria"] = f"{base}/api/materia/autoria/"
        if L["autoria"].total == 0:
            nao_pub.append("autoria")
            provas_np["autoria"] = L["autoria"].urls[0]
        else:
            parl_ids = {r["id"] for r in L["parlamentares"].registros}
            ct, motivo = _content_type_parlamentar(L["tipos_autor"].registros, L["autores"].registros, parl_ids)
            diag["autor_para_parlamentar"] = motivo
            if ct is not None:
                autor_parl = {a["id"]: a["object_id"] for a in L["autores"].registros if a.get("content_type") == ct}
                # conferência (não é a ligação): nome do autor x nome parlamentar do registro apontado
                diverge = sum(1 for a in L["autores"].registros if a.get("content_type") == ct
                              and _norm(a.get("nome")) != _norm(nomes.get(a["object_id"])))
                diag["autores_parlamentares"] = len(autor_parl)
                diag["autores_nome_difere_do_parlamentar"] = diverge
                sig = {_norm(t.get("descricao")): t.get("sigla") for t in L.get("tipos_materia", Listagem("", {})).registros}
                ano0 = int(desde[:4])
                sem_ano = 0
                exata = "materias" in L
                mats_jan = {m["id"]: m for m in L["materias"].registros} if exata else {}
                sig_id = {t["id"]: t.get("sigla") for t in L.get("tipos_materia", Listagem("", {})).registros}
                diag["janela_autoria"] = ("data de apresentação da matéria na janela" if exata else
                                          f"ano da matéria (numeração) de {ano0} a {ate[:4]}: a lista de matérias "
                                          "com data de apresentação ainda não foi lida inteira")
                por: dict[int, dict[int, tuple[bool, str]]] = defaultdict(dict)
                for r in L["autoria"].registros:
                    ano = ano_da_autoria(r)
                    if exata:
                        if r.get("materia") not in mats_jan or r.get("autor") not in autor_parl:
                            continue
                        tipo = sig_id.get(mats_jan[r["materia"]].get("tipo")) or tipo_da_autoria(r) or "?"
                    else:
                        if ano is None:
                            sem_ano += 1
                            continue
                        if not (ano0 <= ano <= int(ate[:4])) or r.get("autor") not in autor_parl:
                            continue
                        tipo = tipo_da_autoria(r) or "?"
                    if exata and ano is not None and ano < ano0:
                        diag["autoria_materia_na_janela_com_ano_anterior"] = diag.get(
                            "autoria_materia_na_janela_com_ano_anterior", 0) + 1
                    pid = autor_parl[r["autor"]]
                    prev = por[pid].get(r["materia"])
                    por[pid][r["materia"]] = (bool(r.get("primeiro_autor")) or bool(prev and prev[0]),
                                              sig.get(_norm(tipo)) or tipo)
                diag["autorias_sem_ano_legivel"] = sem_ano
                for pid, mats in por.items():
                    destino(pid)["autoria"] = {
                        "total": len(mats), "primeiro_autor": sum(1 for p, _ in mats.values() if p),
                        "por_tipo": dict(Counter(t for _, t in mats.values()).most_common()),
                        "ids": [str(m) for m in sorted(mats)]}
                # zero lido da fonte: a lista inteira foi lida e a pessoa não tem autoria na janela
                for pid in (set(mapa) | na_janela) - set(por):
                    destino(pid)["autoria"] = {"total": 0, "primeiro_autor": 0, "por_tipo": {}, "ids": [],
                                               "verificado": True, "prova": L["autoria"].urls[0],
                                               "paginas_lidas": len(L["autoria"].urls)}
            else:
                faltando["autoria"] = {"erro": "ligacao_autor_parlamentar", "detalhe": motivo}

    # ------------------------------------------------------------- relatoria
    if "relatoria" in L:
        fontes["relatoria"] = f"{base}/api/materia/relatoria/"
        if L["relatoria"].total == 0:
            nao_pub.append("relatoria")
            provas_np["relatoria"] = L["relatoria"].urls[0]
        else:
            com = {c["id"]: (c.get("sigla") or c.get("nome") or str(c["id"])) for c in
                   (L["comissoes"].registros if "comissoes" in L else [])}
            por_r: dict[int, list[dict[str, Any]]] = defaultdict(list)
            data_fora = 0
            for r in L["relatoria"].registros:
                d = _d(r.get("data_designacao_relator"))
                if not (desde <= d <= ate):
                    data_fora += 1
                    continue
                por_r[r["parlamentar"]].append(r)
            diag["relatorias_data_fora_da_janela"] = data_fora
            for pid, rs in por_r.items():
                destino(pid)["relatoria"] = {
                    "total": len(rs),
                    "por_orgao": dict(Counter(com.get(r.get("comissao"), f"comissão {r.get('comissao')}")
                                              for r in rs).most_common()),
                    "destituidas": sum(1 for r in rs if r.get("data_destituicao_relator")),
                    "ids": [str(m) for m in sorted({r["materia"] for r in rs})]}
            if L["relatoria"].completo:
                for pid in (set(mapa) | na_janela) - set(por_r):
                    destino(pid)["relatoria"] = {"total": 0, "por_orgao": {}, "destituidas": 0, "ids": [],
                                                 "verificado": True, "prova": L["relatoria"].urls[0],
                                                 "paginas_lidas": len(L["relatoria"].urls)}

    # ------------------------------------------------------------- votos
    if votos is not None and "presenca" not in L:
        faltando.setdefault("votos", {"erro": "depende_da_presenca",
                                      "detalhe": "sem a presença coletada não dá para separar ausente de presente"})
    elif votos is not None:
        fontes["votos"] = f"{base}/api/sessao/votoparlamentar/"
        st = votos.get("status")
        if st == "sem_votacao_registrada":
            nao_pub.append("votos")
            provas_np["votos"] = (votos.get("urls") or {}).get("contagem_registros") or fontes["votos"]
        elif votos_ok:
            secreta = {v["id"] for v in sel.values() if v.get("tipo_votacao") == 3 and v["id"] not in sem_individual}
            pids = set(mand) | set(mapa) | {p for d in reg.values() for p in d}
            nv_sem_pres = 0
            jv0, jv1 = janela_votos["desde"], janela_votos["ate"]
            for pid in sorted(pids):
                b = {"nominais_da_casa": 0, "votou": 0, "nao_votou_presente": 0, "ausente": 0, "sem_lista_presenca": 0}
                sess_p: set[int] = set()
                for vid, v in sel.items():
                    if vid in sem_individual:
                        continue
                    x = reg[vid].get(pid)
                    if x is None and vid in placar_incompleto:
                        b["fora_por_placar_sem_voto_individual"] = b.get("fora_por_placar_sem_voto_individual", 0) + 1
                        continue
                    if x is None and not em_exercicio(pid, v["data"]):
                        if _vigente(mand.get(pid, []), v["data"]):
                            b["fora_por_afastamento_oficial"] = b.get("fora_por_afastamento_oficial", 0) + 1
                        continue
                    if x not in VOTOU and v.get("s") in longa_sids.get(pid, ()):
                        # sessão de sequência longa sem presença: a mesma regra da presença (não é ausência afirmada)
                        b["fora_por_ausencia_longa"] = b.get("fora_por_ausencia_longa", 0) + 1
                        continue
                    b["nominais_da_casa"] += 1
                    sess_p.add(v.get("s"))
                    if x in VOTOU:
                        b["votou"] += 1
                        continue
                    lista = lista_por_sessao.get(v.get("s"))
                    if not lista:
                        b["sem_lista_presenca"] += 1
                    elif pid in lista or pid in votou_em.get(v.get("s"), ()):
                        b["nao_votou_presente"] += 1
                    else:
                        b["ausente"] += 1
                        nv_sem_pres += (x is not None)
                b["sessoes_com_votacao"] = len(sess_p)
                # zero lido da fonte (mandato no período dos votos, ou pessoa do portal) também sai, com verificado
                exerceu = any((a or "0000") <= jv1 and (bb or "9999") >= jv0 for a, bb in mand.get(pid, []))
                if (b["nominais_da_casa"] or b.get("fora_por_afastamento_oficial") or b.get("fora_por_ausencia_longa")
                        or pid in mapa or exerceu):
                    if b["nominais_da_casa"] == 0:
                        b["verificado"] = True
                        b["prova"] = ((votos.get("urls") or {}).get("votos") or [fontes["votos"]])[0]
                    if secreta:
                        b["secretas_so_participacao"] = len(secreta)
                    destino(pid)["votos"] = b
            diag["votos"] = {"nominais_na_janela": len(sel) - len(sem_individual), "registro_nao_votou_fora_da_lista_de_presenca": nv_sem_pres,
                             "presenca_lida": "presenca" in L}

    # ------------------------------------------------------------- saída
    ordem = ("presenca", "autoria", "relatoria", "votos")
    nao_coletado = [k for k in ordem if k not in fontes and k not in nao_pub]
    out = {
        "casa": casa, "nome_casa": nome_casa, "gerado_em": _agora().replace("+00:00", "Z"),
        "janela": {"desde": desde, "ate": ate},
        "fontes": fontes, "regras": regras,
        "nao_publicado": sorted(set(nao_pub)),
        "nao_publicado_onde": {k: f"SAPL ({host})" for k in sorted(set(nao_pub))},
        "nao_publicado_texto": {k: NAO_PUBLICADO_TEXTO[k].format(host=host) for k in sorted(set(nao_pub))},
        "provas_nao_publicado": provas_np,
        **extra,
        "pessoas": {k: pessoas[k] for k in sorted(pessoas)},
        "sem_cadastro": {"contagem": len(sem_cad), "por_id_sapl": {k: sem_cad[k] for k in sorted(sem_cad, key=int)}},
        "ligacao_ids": ("id da pessoa = id do estadual.json do portal (`uf-slug(nome)`); ligado ao parlamentar do SAPL "
                        "pelo campo `u` do estadual.json, que é o perfil no próprio SAPL (" + base + "/parlamentar/<id>): "
                        "o número no fim é o id do parlamentar na API. Sem casamento por nome."),
        "sem_ligacao_no_portal": sem_ligacao_portal or [],
        "diagnostico": diag,
        "nao_coletado": nao_coletado,
        "endpoints_ausentes": sorted(k for k, v in faltando.items() if v.get("erro") == "endpoint_ausente"),
        "etapas_incompletas": {k: v for k, v in faltando.items() if v.get("erro") != "endpoint_ausente"
                               and not (k == "prova_presenca" and "sem presença lida" in v.get("detalhe", ""))},
    }
    if janela_votos:
        out["janela_votos"] = janela_votos
    # bloco sem coleta completa não sai (bloco ausente = não coletado)
    for k in ordem:
        if k in nao_pub:
            continue
        if k in faltando or (k == "presenca" and not sess_ok):
            for p in list(out["pessoas"].values()) + list(sem_cad.values()):
                p.pop(k, None)
            if k not in out["nao_coletado"] and k not in nao_pub:
                out["nao_coletado"].append(k)
    # coletado, mas ninguém do portal ligado (TO): o dado está em sem_cadastro, não "não coletado"
    out["coletado_sem_ligacao"] = sorted(k for k in ordem if k not in out["nao_coletado"] and k not in nao_pub
                                         and not any(k in p for p in out["pessoas"].values())
                                         and any(k in p for p in sem_cad.values()))
    return out
