"""Lê a API pública do SAPL, o sistema legislativo do Interlegis.

Na atribuição por voz, o gargalo deixou de ser a voz e passou a ser o nome: na
R2, com diarização igual ao teto, 4 de 7 falantes ficaram sem nome, e um deles
porque foi anunciado por um apelido que o cadastro não conhecia. O apelido de plenário é exatamente o que o SAPL guarda:
`nome_parlamentar` ("Apelido", "<nome>", "<nome>") ao lado
de `nome_completo`, mantido pela própria câmara.

O código-fonte do SAPL (`sapl/rules/map_rules.py`) declara leitura pública,
sem login, para parlamentar, mandato, sessão, presença, oradores e votos.

## O que este módulo não faz

Não escreve no YAML da cidade. O cadastro carrega procedência por campo, e
nome que entra lá vira nome que o site pode afirmar. Este módulo produz um
relatório de divergências com a fonte de cada dado; quem decide é uma pessoa.

Não contorna nada. Robots.txt que proíbe o caminho levanta
`ProibidoPorRobots` antes de qualquer requisição. Certificado inválido levanta
(Goiânia serve SAPL com certificado autoassinado, não se desliga verificação
para ler). O intervalo é o maior entre o `Crawl-delay` declarado e
`ESPERA_MINIMA_S`.

Não confunde "não consegui olhar" com "olhei e não tinha".
Proibição, erro de rede, HTTP != 200 e JSON inválido levantam. Lista vazia só
sai de resposta 200 válida com `results` vazio.

## Paginação

`StandardPagination` do SAPL (`sapl/api/pagination.py`): até 50 por
página (`max_page_size`), resposta `{"pagination": {"next_page": ...},
"results": [...]}`. Pedir mais de 50 é cortado pelo servidor, sem aviso:
foi o que fez uma busca de teste mostrar "12 de 34". `get_all=true` existe e
não é usado: devolve a tabela inteira numa requisição só, que é o tipo de
carga que derruba portal pequeno.
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from legis.rede import agente as _agente

AGENTE = _agente()   # com o contato de LEGIS_CONTATO, quando definido
ESPERA_MINIMA_S = 60.0
POR_PAGINA = 50  # max_page_size do servidor
MAX_PAGINAS = 40  # trava: 2000 registros. Câmara municipal não tem isso de vereador.
TIMEOUT_S = 30.0


class ErroSapl(Exception):
    """Não consegui olhar. Nunca vira lista vazia."""


class ProibidoPorRobots(ErroSapl):
    pass


Abrir = Callable[[urllib.request.Request, float], Any]


def _abrir_padrao(req: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(req, timeout=timeout)


@dataclass
class ClienteSapl:
    """Cliente educado: um robots.txt por instância, intervalo entre pedidos."""

    base: str
    agente: str = AGENTE
    espera_minima_s: float = ESPERA_MINIMA_S
    abrir: Abrir = _abrir_padrao
    relogio: Callable[[], float] = time.monotonic
    dormir: Callable[[float], None] = time.sleep
    _robots: urllib.robotparser.RobotFileParser | None = field(default=None, repr=False)
    _ultimo: float | None = field(default=None, repr=False)
    requisicoes: int = 0

    def __post_init__(self):
        self.base = self.base.rstrip("/")
        if not self.base.startswith("https://"):
            raise ErroSapl(f"só HTTPS: {self.base}")

    # -- infraestrutura ----------------------------------------------------

    def _esperar(self) -> None:
        if self._ultimo is not None:
            falta = self.intervalo_s - (self.relogio() - self._ultimo)
            if falta > 0:
                self.dormir(falta)
        self._ultimo = self.relogio()

    def _baixar(self, url: str) -> tuple[int, bytes]:
        self._esperar()
        self.requisicoes += 1
        req = urllib.request.Request(url, headers={
            "User-Agent": self.agente, "Accept": "application/json"})
        try:
            with self.abrir(req, TIMEOUT_S) as r:
                return getattr(r, "status", 200), r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
            # HTTPException: resposta cortada no meio (IncompleteRead), visto no
            # Senado em 27/10/2026: é falha de rede, não erro do programa
            raise ErroSapl(f"sem resposta de {url}: {e!r}"[:400]) from e

    def _carregar_robots(self) -> urllib.robotparser.RobotFileParser:
        if self._robots is not None:
            return self._robots
        url = f"{self.base}/robots.txt"
        status, corpo = self._baixar(url)
        rp = urllib.robotparser.RobotFileParser(url)
        if status == 200:
            rp.parse(corpo.decode("utf-8", errors="replace").splitlines())
        elif status in (401, 403):
            # Convenção do próprio robotparser: robots.txt negado = tudo
            # proibido. Não é "não tem regra".
            rp.disallow_all = True
        elif 400 <= status < 500:
            rp.allow_all = True   # sem robots.txt: sem regra declarada
        else:
            raise ErroSapl(f"robots.txt respondeu {status}: não sei as regras")
        self._robots = rp
        return rp

    @property
    def intervalo_s(self) -> float:
        rp = self._robots
        declarado = rp.crawl_delay(self.agente) if rp is not None else None
        return max(self.espera_minima_s, float(declarado or 0))

    # -- API ---------------------------------------------------------------

    def get(self, caminho: str, **params: Any) -> dict[str, Any]:
        url = f"{self.base}/{caminho.lstrip('/')}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        rp = self._carregar_robots()
        if not rp.can_fetch(self.agente, url):
            raise ProibidoPorRobots(f"robots.txt proíbe {url}")
        status, corpo = self._baixar(url)
        if status != 200:
            raise ErroSapl(f"HTTP {status} em {url}")
        try:
            return json.loads(corpo)
        except json.JSONDecodeError as e:
            raise ErroSapl(f"resposta não é JSON em {url}: {e}") from e

    def listar(self, caminho: str, **filtros: Any) -> Iterator[dict[str, Any]]:
        pagina = 1
        while True:
            if pagina > MAX_PAGINAS:
                raise ErroSapl(f"mais de {MAX_PAGINAS} páginas em {caminho} — "
                               "parar é mais seguro que seguir sem fim")
            d = self.get(caminho, page=pagina, page_size=POR_PAGINA, **filtros)
            if "results" not in d or "pagination" not in d:
                raise ErroSapl(f"formato inesperado em {caminho}: "
                               f"chaves {sorted(d)[:6]}")
            yield from d["results"]
            prox = d["pagination"].get("next_page")
            if not prox:
                return
            pagina = int(prox)


# --------------------------------------------------------------------------
# vereadores vigentes numa data
# --------------------------------------------------------------------------

def _data(x: Any) -> dt.date | None:
    if not x:
        return None
    return dt.date.fromisoformat(str(x)[:10])


@dataclass(frozen=True)
class VereadorSapl:
    id: int
    nome_parlamentar: str
    nome_completo: str
    titular: bool
    inicio: dt.date | None
    fim: dt.date | None
    fonte: str  # URL do registro do parlamentar: procedência do dado


def vereadores_em(cliente: ClienteSapl, data: dt.date | str) -> list[VereadorSapl]:
    """Quem tinha mandato vigente em `data`, pelos mandatos do SAPL.

    Vigente = início <= data <= fim (fim ausente = aberto). Mandato com
    afastamento registrado continua aparecendo, com `titular` como o SAPL diz:
    quem decide se suplente fala é o plenário, não este filtro.
    """
    d = _data(data)
    mandatos = [m for m in cliente.listar("api/parlamentares/mandato/")
                if (_data(m.get("data_inicio_mandato")) or dt.date.min) <= d
                and d <= (_data(m.get("data_fim_mandato")) or dt.date.max)]
    if not mandatos:
        # 200 válido e vazio é possível, mas para a data de uma sessão é
        # suspeito o bastante para não seguir como se fosse resposta.
        raise ErroSapl(f"nenhum mandato vigente em {d} — dado ausente no SAPL "
                       "ou data errada; não é 'a câmara não tem vereador'")
    parl = {p["id"]: p for p in cliente.listar("api/parlamentares/parlamentar/")}
    saida = []
    for m in mandatos:
        p = parl.get(m["parlamentar"])
        if p is None:
            raise ErroSapl(f"mandato {m.get('id')} aponta parlamentar "
                           f"{m['parlamentar']} que a listagem não trouxe")
        saida.append(VereadorSapl(
            p["id"], (p.get("nome_parlamentar") or "").strip(),
            (p.get("nome_completo") or "").strip(), bool(m.get("titular")),
            _data(m.get("data_inicio_mandato")), _data(m.get("data_fim_mandato")),
            f"{cliente.base}/api/parlamentares/parlamentar/{p['id']}/"))
    return sorted(saida, key=lambda v: v.nome_parlamentar.lower())


# --------------------------------------------------------------------------
# comparar com o cadastro: relatório, nunca escrita
# --------------------------------------------------------------------------

ESTADOS = ("ok", "so_apelido_resolve", "apelido_ausente", "fora_do_cadastro",
           "CONFLITO")


def comparar_com_cadastro(cad, vereadores: list[VereadorSapl],
                          data: dt.date | str) -> list[dict[str, Any]]:
    """Classifica cada vereador do SAPL contra o cadastro da cidade.

      ok                o nome de plenário resolve para o mesmo id que o
                        nome completo
      so_apelido_resolve o de plenário resolve, o completo não: não
                        verificável: nada confirma que o apelido aponta para
                        a mesma pessoa do registro do SAPL
      apelido_ausente   o completo resolve, o de plenário não: o anúncio
                        "com a palavra o vereador <apelido>" vira tipo 3
      fora_do_cadastro  nenhum dos dois resolve
      conflito          os dois resolvem para ids diferentes: o cadastro
                        poria a fala de uma pessoa na boca de outra. É o
                        único estado que é risco de tipo 1, e por isso é o
                        único em caixa alta.
    """
    out = []
    for v in vereadores:
        rp = cad.resolver_falante(v.nome_parlamentar, data) if v.nome_parlamentar else None
        rc = cad.resolver_falante(v.nome_completo, data) if v.nome_completo else None
        ip, ic = (rp[0] if rp else None), (rc[0] if rc else None)
        if ip and ic and ip != ic:
            estado = "CONFLITO"
        elif ip and ic:
            estado = "ok"
        elif ip:
            estado = "so_apelido_resolve"
        elif ic:
            estado = "apelido_ausente"
        else:
            estado = "fora_do_cadastro"
        out.append({"estado": estado, "nome_parlamentar": v.nome_parlamentar,
                    "nome_completo": v.nome_completo, "titular": v.titular,
                    "id_pelo_apelido": ip, "id_pelo_completo": ic,
                    "fonte": v.fonte})
    return out
