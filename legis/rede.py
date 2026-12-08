"""Faz pedidos HTTP às APIs públicas com a identificação do projeto, o robots.txt de cada host e parada em bloqueio.

Usado pelos coletores que chamam as APIs de dados abertos da Câmara e do Senado sem um cliente próprio. As regras:

- o User-Agent é `AGENTE`, com o contato de LEGIS_CONTATO quando a variável está definida;
- antes do primeiro pedido a um host, o robots.txt dele é lido; caminho proibido não é pedido. robots.txt que
  responde 4xx vale como "sem regras"; servidor que não responde ou dá 5xx no robots.txt para o host, porque não
  se sabe o que ele permite;
- 401, 403 e 429 param aquele host: o pedido não é repetido, e os pedidos seguintes ao mesmo host levantam
  `Bloqueio` sem sair até passar o Retry-After (ou até o fim do processo, se a resposta não trouxer um).
"""
from __future__ import annotations

import email.utils
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

AGENTE_BASE = "legis-pesquisa/1.0 (dados abertos)"


def agente(tarefa: str | None = None) -> str:
    """O User-Agent do projeto, o único que os coletores mandam. A tarefa, quando dada, diz ao administrador do site
    o que está sendo pedido; com LEGIS_CONTATO definido, o contato entra no fim dos parênteses."""
    contato = os.environ.get("LEGIS_CONTATO", "").strip()
    partes = [p for p in (tarefa, contato) if p]
    return f"legis-pesquisa/1.0 (dados abertos; {'; '.join(partes)})" if partes else AGENTE_BASE


class Bloqueio(Exception):
    """robots.txt proíbe, ou o host respondeu 401, 403 ou 429. A coleta daquele host para."""

    def __init__(self, url: str, motivo: str, retry_after_s: float | None = None):
        super().__init__(f"{url}: {motivo}")
        self.url, self.motivo, self.retry_after_s = url, motivo, retry_after_s


_ROBOTS: dict[str, urllib.robotparser.RobotFileParser | None] = {}
_PARADOS: dict[str, tuple[float, str]] = {}   # host -> (até quando, motivo)


def retry_after(valor: str | None, agora: float | None = None) -> float | None:
    """Segundos de espera pedidos no cabeçalho Retry-After (número ou data HTTP); None se não houver."""
    if not valor:
        return None
    valor = valor.strip()
    if valor.isdigit():
        return float(valor)
    try:
        quando = email.utils.parsedate_to_datetime(valor).timestamp()
    except (TypeError, ValueError):
        return None
    return max(0.0, quando - (time.time() if agora is None else agora))


def _robots_de(base: str) -> urllib.robotparser.RobotFileParser | None:
    """robots.txt do host, lido uma vez por processo. None quando ele responde 4xx (sem regras)."""
    if base in _ROBOTS:
        return _ROBOTS[base]
    url = base + "/robots.txt"
    req = urllib.request.Request(url, headers={"User-Agent": agente()})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            texto = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if 400 <= e.code < 500:
            _ROBOTS[base] = None
            return None
        raise Bloqueio(url, f"robots.txt respondeu {e.code}; sem saber o que o host permite, nada é pedido")
    except (urllib.error.URLError, OSError) as e:
        raise Bloqueio(url, f"robots.txt não respondeu ({type(e).__name__}); nada é pedido")
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(texto.splitlines())
    _ROBOTS[base] = rp
    return rp


def conferir(url: str) -> None:
    """Levanta Bloqueio se o host está parado ou se o robots.txt dele proíbe a URL."""
    p = urllib.parse.urlsplit(url)
    parado = _PARADOS.get(p.netloc)
    if parado and time.time() < parado[0]:
        raise Bloqueio(url, f"host parado depois de {parado[1]}")
    rp = _robots_de(f"{p.scheme}://{p.netloc}")
    if rp is not None and not rp.can_fetch(agente(), url):
        raise Bloqueio(url, "robots.txt proíbe este caminho")


def parar(url: str, codigo: int, cabecalhos=None) -> Bloqueio:
    """Marca o host como parado depois de 401, 403 ou 429 e devolve o Bloqueio para levantar."""
    espera = retry_after(cabecalhos.get("Retry-After") if cabecalhos else None)
    _PARADOS[urllib.parse.urlsplit(url).netloc] = (time.time() + espera if espera is not None else float("inf"),
                                                   f"HTTP {codigo}")
    return Bloqueio(url, f"HTTP {codigo}", espera)


def abrir(url: str, aceita: str = "application/json", timeout: float = 60) -> bytes:
    """Corpo da resposta de um GET, depois de conferir robots.txt e se o host não está parado."""
    conferir(url)
    req = urllib.request.Request(url, headers={"User-Agent": agente(), "Accept": aceita})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429):
            raise parar(url, e.code, e.headers) from None
        raise
