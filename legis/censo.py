"""Censo do que cada município publica sobre as sessões da câmara.

Responde se a infraestrutura de Goiânia é típica ou exceção: amostra cerca de
300 municípios estratificados e reporta a distribuição com intervalo de
confiança.

Nada entra na base sem artefato em disco. Todo campo preenchido aponta para o
arquivo que o sustenta, com sha256 e instante de coleta; campo sem evidência é
`None`, nunca preenchido por inferência.

Rede: pausa por domínio, `robots.txt` respeitado, User-Agent que identifica o
projeto e dá contato, backoff em 429 e 503. Domínio que devolve CAPTCHA sai da
fila automática e vira pendência.

A classificação é determinística: o que as regras não decidem sai como
`incerto`, contado à parte, em vez de virar palpite com aparência de dado.
"""

from __future__ import annotations

import os
import hashlib
import json
import logging
import random
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from legis.rede import agente

log = logging.getLogger(__name__)

RAIZ = Path("dados/censo")
UA = agente("censo de transmissao legislativa municipal")
# O `Fetcher` é reaproveitado por outras tarefas (cadastro automático, por
# exemplo). O User-Agent diz ao administrador do site qual tarefa está pedindo,
# então cada uma monta o seu com `ua_de`.


def ua_de(tarefa: str) -> str:
    return agente(tarefa)


PAUSA_DOMINIO_S = 2.0
TIMEOUT_S = 12.0
MAX_TENTATIVAS = 3
TETO_REQUISICOES = 4000
# Detector de não-progresso: se N lotes seguidos não resolverem nenhum
# município novo (resolver é sair com nível A, B, C ou D), para e reporta. Um
# município que só acumula tentativa e volta como `?` não conta. Sem isto, um
# alvo que passou a recusar tudo produziria 300 iterações de falha com
# aparência de execução normal.
RODADAS_SEM_PROGRESSO = 2
TAM_RODADA = 25

# Marcas de desafio anti-robô. Domínio com isto sai da fila automática.
MARCAS_CAPTCHA = ("recaptcha", "captcha", "cf-challenge", "cdn-cgi/challenge",
                  "hcaptcha", "just a moment", "checking your browser")

# Caminhos conhecidos da API do SAPL (Interlegis).
CAMINHOS_SAPL = ("/api/parlamentares/parlamentar/?format=json",
                 "/api/sessao/sessaoplenaria/?format=json",
                 "/api/materia/materialegislativa/?format=json")

NIVEIS = {"A": "SAPL", "B": "YouTube organizado", "C": "Facebook/player próprio",
          "D": "não transmite", "?": "indeterminado"}

REGIOES = {
    "N": {"AC", "AP", "AM", "PA", "RO", "RR", "TO"},
    "NE": {"AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"},
    "CO": {"DF", "GO", "MT", "MS"},
    "SE": {"ES", "MG", "RJ", "SP"},
    "S": {"PR", "RS", "SC"},
}

# Faixas do IBGE, adaptadas. Estratificar importa porque município de 5 mil e
# capital não têm a mesma infraestrutura, e amostra simples seria dominada
# pelos pequenos, que são a maioria esmagadora.
FAIXAS = [(0, 5_000, "ate5k"), (5_000, 20_000, "5k-20k"),
          (20_000, 100_000, "20k-100k"), (100_000, 500_000, "100k-500k"),
          (500_000, 10**9, "500k+")]


def _descomprimir(corpo: bytes, encoding: str | None) -> bytes:
    """Alguns servidores comprimem mesmo sem `Accept-Encoding`.

    Sem isto, o corpo chega como bytes de gzip e todo teste de conteúdo falha
    do jeito mais confuso possível: o JSON não parseia, o HTML não casa regex,
    e o município sai classificado como se o site não tivesse nada.
    """
    enc = (encoding or "").lower()
    try:
        if "gzip" in enc:
            import gzip
            return gzip.decompress(corpo)
        if "deflate" in enc:
            import zlib
            return zlib.decompress(corpo, -zlib.MAX_WBITS)
        if "br" in enc:
            import brotli  # type: ignore
            return brotli.decompress(corpo)
    except Exception:
        return corpo
    # servidor comprimiu sem declarar
    if corpo[:2] == b"\x1f\x8b":
        try:
            import gzip
            return gzip.decompress(corpo)
        except Exception:
            pass
    return corpo


class BloqueioCenso(Exception):
    """Desafio anti-robô. O domínio sai da fila; nunca se contorna."""


def regiao_de(uf: str) -> str:
    for r, ufs in REGIOES.items():
        if uf in ufs:
            return r
    return "?"


def faixa_de(pop: int | None) -> str:
    if pop is None:
        return "?"
    for lo, hi, nome in FAIXAS:
        if lo <= pop < hi:
            return nome
    return "?"


def slug(nome: str) -> str:
    """Nome de município -> rótulo de domínio, como o Interlegis o forma."""
    import unicodedata
    s = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


# ---------------------------------------------------------------------------
# Rede: uma porta só, com todas as regras dentro
# ---------------------------------------------------------------------------

@dataclass
class Fetcher:
    """Toda requisição do censo passa por aqui. É o único lugar com rede.

    Concentrar em um ponto é o que torna as regras verificáveis: pausa,
    robots, backoff e detecção de CAPTCHA não podem depender de cada chamador
    lembrar delas.
    """
    raiz: Path = RAIZ
    pausa_s: float = PAUSA_DOMINIO_S
    timeout_s: float = TIMEOUT_S
    teto: int = TETO_REQUISICOES
    requisicoes: int = 0
    _ultimo: dict[str, float] = field(default_factory=dict)
    _robots: dict[str, Any] = field(default_factory=dict)
    ua: str = UA
    dominios_bloqueados: set[str] = field(default_factory=set)
    robots_indisponivel: set[str] = field(default_factory=set)

    def _esperar(self, host: str) -> None:
        agora = time.monotonic()
        falta = self.pausa_s - (agora - self._ultimo.get(host, 0.0))
        if falta > 0:
            time.sleep(falta)
        self._ultimo[host] = time.monotonic()

    def _pode(self, url: str) -> bool:
        """Respeita `robots.txt`, distinguindo proibir de não responder.

        `RobotFileParser.can_fetch` devolve False quando `read()` falhou, porque
        `last_checked` fica zerado, então um robots.txt fora do ar vira
        "proibido tudo" sem que ninguém tenha proibido nada. Um 503 no
        `/robots.txt` de uma API pública de dados abertos é indisponibilidade,
        não diretiva, e tratá-lo como diretiva trava o censo por acidente.

        A regra fica explícita:
          200 com regras  -> obedece as regras
          401 / 403       -> proibido (o servidor recusa até o robots)
          outro 4xx       -> não há robots.txt; permitido
          5xx / rede      -> indisponível; permitido, e contado no relatório
        """
        host = urllib.parse.urlsplit(url).netloc
        if host not in self._robots:
            self._esperar(host)
            rp = urllib.robotparser.RobotFileParser()
            rp.set_url(f"https://{host}/robots.txt")
            try:
                req = urllib.request.Request(rp.url, headers={"User-Agent": self.ua})
                with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                    rp.parse(r.read(200_000).decode("utf-8", "replace").splitlines())
                self._robots[host] = rp
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    self._robots[host] = "proibido"
                elif 400 <= e.code < 500:
                    self._robots[host] = None       # não há robots.txt
                else:
                    self._robots[host] = None       # 5xx: fora do ar
                    self.robots_indisponivel.add(host)
            except Exception:
                self._robots[host] = None
                self.robots_indisponivel.add(host)
        rp = self._robots[host]
        if rp == "proibido":
            return False
        if rp is None:
            return True
        try:
            return rp.can_fetch(self.ua, url)
        except Exception:
            return True

    def get(self, url: str, tentativas: int = 2) -> tuple[int, bytes] | None:
        """(status, corpo) ou None. Levanta BloqueioCenso em desafio."""
        host = urllib.parse.urlsplit(url).netloc
        if host in self.dominios_bloqueados:
            raise BloqueioCenso(f"{host}: já marcado como bloqueado")
        if self.requisicoes >= self.teto:
            raise RuntimeError(f"teto de {self.teto} requisições atingido")
        if not self._pode(url):
            log.info("robots.txt proíbe: %s", url)
            return None

        for t in range(tentativas):
            self._esperar(host)
            self.requisicoes += 1
            req = urllib.request.Request(url, headers={
                "User-Agent": self.ua, "Accept-Language": "pt-BR,pt;q=0.9"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                    corpo = _descomprimir(r.read(3_000_000),
                                          r.headers.get("Content-Encoding"))
                    status = r.status
            except urllib.error.HTTPError as e:
                status, corpo = e.code, (e.read(200_000) if e.fp else b"")
                if status in (429, 503):
                    espera = self.pausa_s * (2 ** (t + 1))
                    log.info("%s devolveu %d; backoff %.0fs", host, status, espera)
                    time.sleep(espera)
                    continue
            except (urllib.error.URLError, socket.timeout, socket.gaierror,
                    ConnectionError, OSError):
                return None
            except Exception:
                return None

            if any(m in corpo[:8000].lower() for m in
                   (x.encode() for x in MARCAS_CAPTCHA)):
                self.dominios_bloqueados.add(host)
                raise BloqueioCenso(
                    f"{host}: desafio anti-robô no lugar do conteúdo. "
                    f"Fora da fila automática; vira pendência manual.")
            return status, corpo
        return None

    def guardar(self, ibge: str, nome: str, corpo: bytes) -> dict[str, Any]:
        """Grava a evidência e devolve o ponteiro que vai para o registro."""
        d = self.raiz / "evidencias" / ibge
        d.mkdir(parents=True, exist_ok=True)
        alvo = d / nome
        alvo.write_bytes(corpo)
        return {"evidencia": str(alvo.relative_to(self.raiz)),
                "sha256": hashlib.sha256(corpo).hexdigest(),
                "bytes": len(corpo),
                "coletado_em": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                             time.gmtime())}


# ---------------------------------------------------------------------------
# Universo e amostra
# ---------------------------------------------------------------------------

IBGE_MUNICIPIOS = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"
IBGE_POP = ("https://servicodados.ibge.gov.br/api/v3/agregados/6579/periodos/"
            "2021/variaveis/9324?localidades=N6%5BN3%5B{uf}%5D%5D")


def _uf_do_ibge(m: dict[str, Any]) -> dict[str, Any] | None:
    """UF de um município do IBGE, por qualquer das duas hierarquias.

    A malha antiga (micro/mesorregião) e a nova (região imediata/intermediária)
    coexistem, e município criado depois de 2017 pode ter só a nova:
    `Boa Esperança do Norte/MT` tem `microrregiao: null`. Assumir uma das duas
    derruba a carga inteira do universo por causa de uma linha.
    """
    try:
        return m["microrregiao"]["mesorregiao"]["UF"]
    except (KeyError, TypeError):
        pass
    try:
        return m["regiao-imediata"]["regiao-intermediaria"]["UF"]
    except (KeyError, TypeError):
        return None


def carregar_universo(fetch: Fetcher, forcar: bool = False) -> list[dict[str, Any]]:
    """Os 5.570 municípios com UF, região e população. Cache em disco."""
    alvo = fetch.raiz / "universo.json"
    if alvo.exists() and not forcar:
        return json.loads(alvo.read_text(encoding="utf-8"))
    alvo.parent.mkdir(parents=True, exist_ok=True)

    r = fetch.get(IBGE_MUNICIPIOS)
    if not r or r[0] != 200:
        raise RuntimeError("IBGE não devolveu a lista de municípios")
    brutos = json.loads(r[1])

    pop: dict[str, int] = {}
    ufs = sorted({u["id"] for u in (_uf_do_ibge(m) for m in brutos) if u})
    for uf_id in ufs:
        rr = fetch.get(IBGE_POP.format(uf=uf_id))
        if not rr or rr[0] != 200:
            log.warning("população da UF %s indisponível", uf_id)
            continue
        for serie in json.loads(rr[1])[0]["resultados"][0]["series"]:
            valores = [v for v in serie["serie"].values() if v not in ("-", "...")]
            if valores:
                pop[serie["localidade"]["id"]] = int(valores[-1])

    universo = []
    for m in brutos:
        u = _uf_do_ibge(m)
        if not u:
            log.warning("município sem UF identificável: %s", m.get("nome"))
            continue
        uf = u["sigla"]
        ibge = str(m["id"])
        p = pop.get(ibge)
        universo.append({
            "ibge": ibge, "municipio": m["nome"], "uf": uf,
            "regiao": regiao_de(uf), "populacao": p,
            "estrato": f"{regiao_de(uf)}|{faixa_de(p)}",
            "slug": slug(m["nome"]),
        })
    alvo.write_text(json.dumps(universo, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    log.info("universo: %d municípios, %d com população",
             len(universo), sum(1 for u in universo if u["populacao"]))
    return universo


def amostrar(universo: Sequence[dict[str, Any]], n: int = 300,
             semente: int = 20260830) -> list[dict[str, Any]]:
    """Amostra aleatória estratificada por região × faixa de população.

    Alocação proporcional ao tamanho do estrato, com piso de 1 para nenhum
    estrato sumir: são justamente os extremos (capitais, e municípios de
    menos de 5 mil) que têm infraestrutura mais diferente.

    Semente fixa: a amostra é reproduzível e auditável. Sortear de novo a cada
    execução transformaria "a distribuição mudou" em ruído indistinguível de
    sinal.
    """
    porestrato: dict[str, list[dict[str, Any]]] = {}
    for m in universo:
        porestrato.setdefault(m["estrato"], []).append(m)

    total = len(universo)
    cotas: dict[str, int] = {}
    for e, membros in porestrato.items():
        cotas[e] = max(1, round(n * len(membros) / total))
    # ajuste para bater exatamente n, tirando dos maiores estratos primeiro
    ordem = sorted(cotas, key=lambda e: -cotas[e])
    i = 0
    while sum(cotas.values()) > n and i < 10_000:
        e = ordem[i % len(ordem)]
        if cotas[e] > 1:
            cotas[e] -= 1
        i += 1
    while sum(cotas.values()) < n:
        e = ordem[i % len(ordem)]
        if cotas[e] < len(porestrato[e]):
            cotas[e] += 1
        i += 1

    rng = random.Random(semente)
    saida: list[dict[str, Any]] = []
    for e in sorted(porestrato):
        membros = sorted(porestrato[e], key=lambda m: m["ibge"])
        saida += rng.sample(membros, min(cotas[e], len(membros)))
    saida.sort(key=lambda m: m["ibge"])
    return saida


# ---------------------------------------------------------------------------
# 1. Coletar: cascata determinística, da mais barata para a mais cara
# ---------------------------------------------------------------------------

def candidatos_dominio(m: dict[str, Any]) -> list[tuple[str, str]]:
    """(dominio, metodo), em ordem de custo. O `.leg.br` é pista forte de SAPL."""
    s, uf = m["slug"], m["uf"].lower()
    return [
        (f"{s}.{uf}.leg.br", "padrao_leg_br"),
        (f"www.camara{s}.{uf}.gov.br", "padrao_camara_gov_br"),
        (f"www.cm{s}.{uf}.gov.br", "padrao_cm_gov_br"),
        (f"camara{s}.{uf}.gov.br", "padrao_camara_gov_br"),
    ]


def achar_dominio(fetch: Fetcher, m: dict[str, Any]) -> dict[str, Any] | None:
    for dominio, metodo in candidatos_dominio(m):
        try:
            socket.getaddrinfo(dominio, 443)      # DNS antes de HTTP: barato
        except OSError:
            continue
        r = fetch.get(f"https://{dominio}/")
        if not r or r[0] >= 400:
            continue
        ev = fetch.guardar(m["ibge"], "home.html", r[1])
        return {"valor": dominio, "metodo": metodo, **ev}
    return None


def _schema_sapl(corpo: bytes) -> bool:
    """JSON com a cara da API do SAPL, não basta o 200.

    Um portal qualquer pode devolver 200 em /api/; o que distingue é a forma
    do payload do Django REST Framework que o SAPL expõe.
    """
    try:
        d = json.loads(corpo)
    except Exception:
        return False
    if isinstance(d, dict):
        return ("results" in d and "count" in d) or "pagination" in d
    return isinstance(d, list)


def hosts_sapl(dominio: str) -> list[str]:
    """Domínios onde procurar o SAPL, em ordem: o subdomínio `sapl.` primeiro.

    O portal da câmara e o SAPL são sistemas separados. `espigaodoeste.ro.leg.br`
    roda um portal Joomla e devolve 404 em toda rota de API, enquanto
    `sapl.espigaodoeste.ro.leg.br` responde com o SAPL. Procurar só no domínio
    do portal daria zero SAPL em municípios que o têm, e o silêncio do detector
    seria lido como ausência.
    """
    base = dominio[4:] if dominio.startswith("www.") else dominio
    return [f"sapl.{base}", base]


def checar_sapl(fetch: Fetcher, m: dict[str, Any], dominio: str) -> dict[str, Any]:
    for host in hosts_sapl(dominio):
        try:
            socket.getaddrinfo(host, 443)
        except OSError:
            continue
        for prefixo in ("", "/sapl"):
            for caminho in CAMINHOS_SAPL:
                r = fetch.get(f"https://{host}{prefixo}{caminho}")
                if not r or r[0] != 200 or not _schema_sapl(r[1]):
                    continue
                ev = fetch.guardar(m["ibge"], "sapl.json", r[1])
                return {"presente": True, "metodo": "api_schema_ok",
                        "host": host, "caminho": f"{prefixo}{caminho}", **ev}
    return {"presente": False, "metodo": "api_ausente_ou_schema_invalido",
            "evidencia": None, "sha256": None}


_YT = re.compile(rb"(?:youtube\.com/(?:channel/|c/|@|user/)[A-Za-z0-9_\-.]+"
                 rb"|youtube\.com/watch\?v=[A-Za-z0-9_\-]{11}"
                 rb"|youtu\.be/[A-Za-z0-9_\-]{11})", re.I)
_FB = re.compile(rb"facebook\.com/[A-Za-z0-9_.\-/]{3,60}", re.I)
_PLAYER = re.compile(rb"(?:vimeo\.com|player\.|/tvcamara|camaraaovivo|"
                     rb"transmissao|aovivo|ao-vivo)", re.I)


def checar_transmissao(corpo: bytes) -> dict[str, Any]:
    """Onde a Casa transmite, lido do HTML já baixado. Não navega."""
    yt = sorted({x.decode(errors="ignore") for x in _YT.findall(corpo)})
    fb = sorted({x.decode(errors="ignore") for x in _FB.findall(corpo)})
    proprio = bool(_PLAYER.search(corpo))
    plataforma = "youtube" if yt else ("facebook" if fb else
                                       ("proprio" if proprio else None))
    return {"plataforma": plataforma, "youtube": yt[:5], "facebook": fb[:3],
            "indicio_player_proprio": proprio}


_ATA_LINK = re.compile(rb'href=["\']([^"\']{0,300}?ata[^"\']{0,300}?)["\']', re.I)


def checar_ata(fetch: Fetcher, m: dict[str, Any], dominio: str,
               corpo: bytes) -> dict[str, Any]:
    """Confere que o link de ata baixa um PDF, pela assinatura do arquivo.

    A extensão `.pdf` não garante o conteúdo: o site da Câmara de Goiânia
    devolvia página de desafio anti-robô com nome de PDF.
    """
    links = [x.decode(errors="ignore") for x in _ATA_LINK.findall(corpo)]
    pdfs = [u for u in links if ".pdf" in u.lower()][:2]
    for u in pdfs:
        alvo = urllib.parse.urljoin(f"https://{dominio}/", u)
        r = fetch.get(alvo, tentativas=1)
        if r and r[0] == 200 and r[1][:4] == b"%PDF":
            ev = fetch.guardar(m["ibge"], "ata.pdf", r[1][:400_000])
            return {"publica": True, "metodo": "pdf_assinatura_ok",
                    "url": alvo, **ev}
    return {"publica": False,
            "metodo": "sem_link_de_ata" if not links else "link_nao_devolveu_pdf",
            "links_com_ata": len(links), "evidencia": None, "sha256": None}


def coletar(fetch: Fetcher, m: dict[str, Any]) -> dict[str, Any]:
    reg: dict[str, Any] = {k: m[k] for k in
                           ("ibge", "municipio", "uf", "regiao", "populacao",
                            "estrato")}
    reg["pendencias"] = []
    dom = achar_dominio(fetch, m)
    reg["dominio"] = dom
    if not dom:
        # O passo 3 da cascata (busca web) não está implementado: é o passo
        # caro. A falta dele aparece como taxa de falha da descoberta, e o
        # município não é classificado como "não transmite".
        reg["sapl"] = {"presente": None, "metodo": "sem_dominio"}
        reg["transmissao"] = {"plataforma": None, "metodo": "sem_dominio"}
        reg["ata"] = {"publica": None, "metodo": "sem_dominio"}
        reg["pendencias"].append("dominio_nao_encontrado_por_padrao")
        return reg

    home = (fetch.raiz / dom["evidencia"]).read_bytes()
    reg["sapl"] = checar_sapl(fetch, m, dom["valor"])
    reg["transmissao"] = {**checar_transmissao(home),
                          "evidencia": dom["evidencia"], "sha256": dom["sha256"]}
    reg["ata"] = checar_ata(fetch, m, dom["valor"], home)
    return reg


# ---------------------------------------------------------------------------
# 2. Classificar: determinístico, e `?` quando as regras não decidem
# ---------------------------------------------------------------------------

def classificar(reg: dict[str, Any]) -> dict[str, Any]:
    """Classifica o município em nível A, B, C ou D, ou `?` quando as regras
    não decidem.

    `?` conta no denominador como indeterminado e sai separado no relatório.
    Empurrá-lo para D ("não transmite") transformaria falta de sinal em sinal.
    """
    sapl, tr = reg.get("sapl") or {}, reg.get("transmissao") or {}
    if reg.get("dominio") is None:
        return {"nivel": "?", "confianca": 0.0, "verificado_por": "regra",
                "razao": "domínio não encontrado pelos padrões conhecidos"}
    if sapl.get("presente") is True:
        return {"nivel": "A", "confianca": 0.95, "verificado_por": "regra",
                "razao": f"API SAPL validada por schema em {sapl.get('caminho')}"}
    plat = tr.get("plataforma")
    if plat == "youtube":
        return {"nivel": "B", "confianca": 0.8, "verificado_por": "regra",
                "razao": "link de YouTube no HTML da home"}
    if plat in ("facebook", "proprio"):
        return {"nivel": "C", "confianca": 0.7, "verificado_por": "regra",
                "razao": f"indício de {plat} no HTML da home"}
    return {"nivel": "D", "confianca": 0.5, "verificado_por": "regra",
            "razao": "domínio responde, sem SAPL e sem indício de transmissão"}


# ---------------------------------------------------------------------------
# 3. Verificar: o estágio que tenta refutar
# ---------------------------------------------------------------------------

def verificar(reg: dict[str, Any], raiz: Path = RAIZ) -> list[str]:
    """Devolve as contradições. Lista vazia = sobreviveu.

    Não é revisão do próprio trabalho com outro nome: as checagens são
    mecânicas e o critério é refutar. Todas são condições que, se falharem,
    invalidam o registro, não opiniões sobre ele.
    """
    problemas: list[str] = []

    for campo in ("dominio", "sapl", "transmissao", "ata"):
        d = reg.get(campo)
        if not isinstance(d, dict):
            continue
        ev, sha = d.get("evidencia"), d.get("sha256")
        if ev is None:
            # sem evidência, o campo tem de ser negativo/nulo: nunca afirmativo
            if d.get("presente") is True or d.get("publica") is True:
                problemas.append(f"{campo}: afirma sem evidência em disco")
            continue
        caminho = raiz / ev
        if not caminho.exists():
            problemas.append(f"{campo}: evidência {ev} não existe em disco")
        elif hashlib.sha256(caminho.read_bytes()).hexdigest() != sha:
            problemas.append(f"{campo}: sha256 não confere com {ev}")

    cls = reg.get("classificacao") or {}
    nivel = cls.get("nivel")
    sapl = reg.get("sapl") or {}
    tr = reg.get("transmissao") or {}

    if nivel == "A" and sapl.get("presente") is not True:
        problemas.append("nível A sem endpoint SAPL validado")
    if nivel == "B" and tr.get("plataforma") != "youtube":
        problemas.append("nível B sem link de YouTube na evidência")
    if nivel == "C" and tr.get("plataforma") not in ("facebook", "proprio"):
        problemas.append("nível C sem indício de Facebook nem player próprio")
    if nivel == "D" and (sapl.get("presente") or tr.get("plataforma")):
        problemas.append("nível D com sinal de transmissão ou SAPL")
    if nivel in ("A", "B", "C", "D") and reg.get("dominio") is None:
        problemas.append("classificado sem domínio")

    return problemas


# ---------------------------------------------------------------------------
# O loop
# ---------------------------------------------------------------------------

def caminho_base(raiz: Path = RAIZ) -> Path:
    return raiz / "base.json"


def carregar_base(raiz: Path = RAIZ) -> dict[str, Any]:
    p = caminho_base(raiz)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def salvar_base(base: dict[str, Any], raiz: Path = RAIZ) -> None:
    p = caminho_base(raiz)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")


def rodar(n: int = 300, raiz: Path = RAIZ, limite: int | None = None,
          pausa_s: float = PAUSA_DOMINIO_S,
          teto: int = TETO_REQUISICOES) -> dict[str, Any]:
    """Um município por iteração. Retomável: o que está na base não é refeito."""
    fetch = Fetcher(raiz=raiz, pausa_s=pausa_s, teto=teto)
    universo = carregar_universo(fetch)
    amostra = amostrar(universo, n=n)
    (raiz / "amostra.json").write_text(
        json.dumps(amostra, ensure_ascii=False, indent=1), encoding="utf-8")

    base = carregar_base(raiz)
    fila = [m for m in amostra if m["ibge"] not in base]
    if limite:
        fila = fila[:limite]
    print(f"amostra {len(amostra)} | já na base {len(amostra)-len([m for m in amostra if m['ibge'] not in base])} | fila {len(fila)}",
          flush=True)

    novos = 0
    bloqueios: list[str] = []
    resolvidos_na_rodada = 0
    rodadas_secas = 0
    parada = None
    for i, m in enumerate(fila, 1):
        anterior = base.get(m["ibge"], {})
        tent = int(anterior.get("tentativas", 0))
        if tent >= MAX_TENTATIVAS:
            continue
        try:
            reg = coletar(fetch, m)
            reg["classificacao"] = classificar(reg)
            reg["pendencias"] += verificar(reg, raiz)
            if reg["pendencias"]:
                reg["classificacao"]["nivel"] = "?"
                reg["classificacao"]["razao"] = (
                    "reprovado na verificação: " + "; ".join(reg["pendencias"][:3]))
            reg["tentativas"] = tent + 1
            base[m["ibge"]] = reg
            novos += 1
        except BloqueioCenso as e:
            base[m["ibge"]] = {**{k: m[k] for k in ("ibge", "municipio", "uf",
                                                    "regiao", "populacao", "estrato")},
                               "estado": "bloqueado", "pendencias": [str(e)[:200]],
                               "tentativas": tent + 1,
                               "classificacao": {"nivel": "?", "confianca": 0.0,
                                                 "verificado_por": "regra",
                                                 "razao": "desafio anti-robô"}}
            bloqueios.append(f"{m['municipio']}/{m['uf']}: {e}")
        except RuntimeError as e:
            print(f"PARADO: {e}", flush=True)
            break
        except Exception as e:
            base[m["ibge"]] = {**{k: m[k] for k in ("ibge", "municipio", "uf",
                                                    "regiao", "populacao", "estrato")},
                               "estado": "falhou", "pendencias": [str(e)[:200]],
                               "tentativas": tent + 1,
                               "classificacao": {"nivel": "?", "confianca": 0.0,
                                                 "verificado_por": "regra",
                                                 "razao": f"erro: {type(e).__name__}"}}
        if (base.get(m["ibge"], {}).get("classificacao") or {}).get("nivel") in "ABCD":
            resolvidos_na_rodada += 1

        if i % TAM_RODADA == 0:
            if resolvidos_na_rodada == 0:
                rodadas_secas += 1
                log.warning("rodada de %d municípios sem resolver nenhum "
                            "(%d seguidas)", TAM_RODADA, rodadas_secas)
            else:
                rodadas_secas = 0
            resolvidos_na_rodada = 0
            if rodadas_secas >= RODADAS_SEM_PROGRESSO:
                parada = (
                    f"não-progresso: {rodadas_secas} rodadas de {TAM_RODADA} "
                    f"municípios sem resolver nenhum. O laço está girando — "
                    f"ou o alvo mudou, ou a cascata de descoberta parou de "
                    f"servir. Parando em {i} de {len(fila)}.")
                print(f"\nPARADO — {parada}", flush=True)
                break

        if i % 10 == 0:
            salvar_base(base, raiz)
            print(f"  [{i}/{len(fila)}] {fetch.requisicoes} requisições", flush=True)

    salvar_base(base, raiz)
    return {"base": base, "requisicoes": fetch.requisicoes, "novos": novos,
            "bloqueios": bloqueios, "parada": parada,
            "dominios_bloqueados": sorted(fetch.dominios_bloqueados)}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    m = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (max(0.0, c - m), min(1.0, c + m))


def resumir(base: dict[str, Any]) -> dict[str, Any]:
    regs = list(base.values())
    n = len(regs)
    dist: dict[str, int] = {}
    for r in regs:
        dist[(r.get("classificacao") or {}).get("nivel", "?")] = 1 + dist.get(
            (r.get("classificacao") or {}).get("nivel", "?"), 0)
    ics = {k: wilson(v, n) for k, v in dist.items()}
    com_dom = sum(1 for r in regs if r.get("dominio"))
    transmite = dist.get("A", 0) + dist.get("B", 0) + dist.get("C", 0)
    return {
        "n": n, "distribuicao": dist,
        "ic95": {k: [round(a, 4), round(b, 4)] for k, (a, b) in ics.items()},
        "dominio_encontrado": com_dom,
        "taxa_falha_dominio": round(1 - com_dom / n, 4) if n else None,
        "transmitem": transmite,
        "sapl_entre_os_que_transmitem":
            round(dist.get("A", 0) / transmite, 4) if transmite else None,
    }


def preparar_calibracao(raiz: Path = RAIZ, n: int = 30,
                        semente: int = 20260830) -> Path:
    """Monta o esqueleto dos 30 municípios de calibração, com o rótulo humano em branco.

    Os 30 municípios de calibração são classificados à mão, guardados como
    referência e não usados para ajustar as regras. O código não os preenche:
    classificar aqui seria medir o classificador contra quem o escreveu
    (docs/invariantes.md, congelamento da referência).

    O que se faz aqui: sortear os 30, juntar as evidências já coletadas e
    deixar a coluna `nivel_humano` vazia, como `preparar_referencia` faz com os
    10 minutos de áudio.
    """
    amostra = json.loads((raiz / "amostra.json").read_text(encoding="utf-8"))
    base = carregar_base(raiz)
    rng = random.Random(semente)
    trinta = sorted(rng.sample(amostra, min(n, len(amostra))),
                    key=lambda m: m["ibge"])

    linhas = [
        "# Conjunto de calibração do censo — PENDENTE DE CLASSIFICAÇÃO HUMANA",
        "#",
        "# 30 municípios sorteados da mesma amostra estratificada. Preencher",
        "# `nivel_humano` com A, B, C ou D olhando o site da Câmara — e NÃO",
        "# olhando o que o classificador respondeu, que está aqui só para a",
        "# comparação final.",
        "#",
        "# A|SAPL  B|YouTube organizado  C|Facebook/player próprio  D|não transmite",
        "#",
        "# Enquanto `nivel_humano` estiver vazio, a acurácia do classificador é",
        "# DESCONHECIDA e a distribuição dos 300 não pode ser lida como medida.",
        "",
        "| ibge | município | uf | pop | domínio | classificador | nivel_humano |",
        "|---|---|---|---|---|---|---|",
    ]
    for m in trinta:
        r = base.get(m["ibge"], {})
        dom = (r.get("dominio") or {}).get("valor") or "—"
        niv = (r.get("classificacao") or {}).get("nivel", "?")
        linhas.append(f"| {m['ibge']} | {m['municipio']} | {m['uf']} | "
                      f"{m['populacao'] or '—'} | {dom} | {niv} | |")
    alvo = raiz / "calibracao-30.md"
    alvo.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return alvo


def _main(argv: Sequence[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("rodar", help="coleta, classifica e verifica a amostra")
    p.add_argument("--n", type=int, default=300)
    p.add_argument("--limite", type=int, default=None)
    p.add_argument("--pausa", type=float, default=PAUSA_DOMINIO_S)
    p.add_argument("--teto", type=int, default=TETO_REQUISICOES)
    sub.add_parser("resumir", help="distribuição com IC95, sem tocar na rede")
    sub.add_parser("calibracao", help="esqueleto dos 30, rótulo humano em branco")

    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if a.cmd == "rodar":
        r = rodar(n=a.n, limite=a.limite, pausa_s=a.pausa, teto=a.teto)
        print(json.dumps(resumir(r["base"]), ensure_ascii=False, indent=1))
        if r["bloqueios"]:
            print(f"\nBLOQUEIOS ({len(r['bloqueios'])}):")
            for b in r["bloqueios"][:20]:
                print("  ", b)
    elif a.cmd == "resumir":
        print(json.dumps(resumir(carregar_base()), ensure_ascii=False, indent=1))
    elif a.cmd == "calibracao":
        print(f"preencher à mão: {preparar_calibracao()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
