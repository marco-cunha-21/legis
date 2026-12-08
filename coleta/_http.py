"""Clientes HTTP dos coletores: robots.txt, espera entre pedidos, cache em disco e User-Agent do projeto.

Todo pedido sai com AGENTE no User-Agent, com TLS verificado, e passa pelo robots.txt do host antes. 401, 403 e 429,
CAPTCHA e página de login viram Bloqueio: o coletor registra e para aquela fonte, sem nova tentativa por outro
caminho. Os quatro clientes atendem a padrões de acesso diferentes e por isso têm interfaces diferentes:

- Cliente: um host só, páginas e arquivos pequenos, cache gzip por URL. Usado pelos coletores de assembleias que
  leem páginas HTML (coleta/indices/assembleias, via paginas.py).
- ClienteDocumentos: vários hosts, documentos (PDF, HTML) gravados como arquivo bruto com sha256. Usado pelos
  coletores de assembleias que leem atas e diários (via documentos.py).
- Rede: arquivos grandes (zips do TSE, do Portal da Transparência), baixados em blocos, retomados com Range e
  conferidos contra o tamanho anunciado. Usado por coleta/fontes_federais.
- HostSapl: API REST do SAPL, com lista branca de campos aplicada antes de gravar. Usado pelos coletores de votos
  municipais e de vereadores. Só ele depende de um pacote de fora (requests); os outros rodam só com a biblioteca
  padrão.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import http.client
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # legis/, para quem roda o coletor como script
from legis.rede import agente as _agente  # noqa: E402

AGENTE = _agente()   # com o contato de LEGIS_CONTATO, quando definido
TOKEN_ROBOTS = "legis-pesquisa"


def agora_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class ErroFonte(Exception):
    """A fonte respondeu algo que não dá para usar (HTTP de erro, formato inesperado)."""


class Bloqueio(ErroFonte):
    """robots.txt proíbe, ou a fonte respondeu 401, 403, 407, 429, CAPTCHA ou login. A coleta daquela fonte para."""


class ProibidoPorRobots(Bloqueio):
    pass


class NaoAchado(ErroFonte):
    """404 ou 410 numa URL de documento."""


class PrazoEsgotado(Exception):
    """O --minutos acabou. O que já está em disco fica, e a próxima execução continua dali."""


class Prazo:
    def __init__(self, minutos: float, relogio=time.monotonic):
        self.relogio = relogio
        self.fim = relogio() + minutos * 60

    def restante_s(self) -> float:
        return self.fim - self.relogio()

    def checar(self) -> None:
        if self.restante_s() <= 0:
            raise PrazoEsgotado("prazo (--minutos) esgotado")


# ---------- Cliente: um host, cache gzip por URL ----------

_SINAL_BLOQUEIO = re.compile(r"g-recaptcha|hcaptcha|cf-challenge|captcha|validando acesso|fa[cç]a (o )?login|"
                             r"<input[^>]+type=[\"']password", re.I)


def abrir_padrao(req, timeout):
    ctx = ssl.create_default_context()          # TLS sempre verificado
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx)).open(req, timeout=timeout)


class Cliente:
    """Um host, um pedido por vez. robots.txt lido antes do primeiro pedido; intervalo = max(2 s, Crawl-delay).

    Cache em disco (gzip) por URL: o que já foi baixado não é pedido de novo, e é isso que torna a coleta retomável.
    `fresco=True` ignora o cache na leitura (listas que mudam), mas grava a resposta nova.
    """

    ESPERA_MINIMA_S = 2.0
    TIMEOUT_S = 60

    def __init__(self, host, cache_dir, prazo, abrir=abrir_padrao, dormir=time.sleep, relogio=time.monotonic,
                 espera_minima_s=ESPERA_MINIMA_S, esquema="https"):
        self.host, self.cache_dir, self.prazo = host, Path(cache_dir), prazo
        self.abrir, self.dormir, self.relogio = abrir, dormir, relogio
        self.espera_minima_s, self.esquema = espera_minima_s, esquema
        self.requisicoes = 0
        self.do_cache = 0
        self.robots_estado = None
        self._robots = None
        self._ultimo = None

    # -- robots
    def iniciar(self):
        if self._robots is not None:
            return self._robots
        url = f"{self.esquema}://{self.host}/robots.txt"
        st, tipo, corpo = self._baixar(url, "text/plain")
        rp = urllib.robotparser.RobotFileParser(url)
        if st in (401, 403, 407, 429):
            raise Bloqueio(f"robots.txt de {self.host} respondeu {st}")
        if st == 200 and "html" not in tipo.lower():
            rp.parse(corpo.decode("utf-8", "replace").splitlines())
            self.robots_estado = "lido"
        elif st == 200 or 400 <= st < 500:
            rp.allow_all = True               # sem robots.txt (ou o host devolve uma página HTML): nenhuma regra
            self.robots_estado = f"ausente ({st}, {tipo.split(';')[0] or 'sem tipo'})"
        else:
            raise ErroFonte(f"robots.txt de {self.host} respondeu {st}: regras desconhecidas, não sigo")
        self._robots = rp
        return rp

    @property
    def intervalo_s(self):
        d = self._robots.crawl_delay(AGENTE) if self._robots is not None else None
        return max(self.espera_minima_s, float(d or 0))

    def pode(self, url):
        return self.iniciar().can_fetch(AGENTE, url)

    # -- rede
    def _esperar(self):
        if self._ultimo is not None:
            falta = self.intervalo_s - (self.relogio() - self._ultimo)
            if falta > 0:
                self.dormir(falta)
        self._ultimo = self.relogio()

    def _baixar(self, url, accept):
        req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept": accept})
        for tentativa in range(3):
            self.prazo.checar()
            self._esperar()
            self.requisicoes += 1
            try:
                with self.abrir(req, self.TIMEOUT_S) as r:
                    return getattr(r, "status", 200), (r.headers.get("Content-Type") or ""), r.read()
            except urllib.error.HTTPError as e:
                if e.code >= 500 and tentativa < 2:
                    self.dormir(15 * (tentativa + 1))
                    continue
                return e.code, ((e.headers.get("Content-Type") if e.headers else "") or ""), b""
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                if tentativa < 2:
                    self.dormir(15 * (tentativa + 1))
                    continue
                raise ErroFonte(f"sem resposta de {url}: {e!r}"[:300]) from e
        raise ErroFonte(f"sem resposta de {url}")

    @staticmethod
    def _velho(meta_p, max_idade_h):
        if max_idade_h is None:
            return False
        try:
            t = dt.datetime.fromisoformat(json.loads(meta_p.read_text())["obtido_em"])
        except (OSError, ValueError, KeyError):
            return True
        return (dt.datetime.now(dt.timezone.utc) - t).total_seconds() > max_idade_h * 3600

    def _cache(self, url):
        h = hashlib.sha1(url.encode()).hexdigest()
        return self.cache_dir / h[:2] / f"{h}.gz", self.cache_dir / h[:2] / f"{h}.json"

    def get(self, url, accept="*/*", fresco=False, max_idade_h=None):
        p = urllib.parse.urlsplit(url)
        if p.hostname != self.host or p.scheme != self.esquema:
            raise ErroFonte(f"{url} não é de {self.esquema}://{self.host}")
        corpo_p, meta_p = self._cache(url)
        if not fresco and corpo_p.exists() and not self._velho(meta_p, max_idade_h):
            self.do_cache += 1
            return gzip.decompress(corpo_p.read_bytes())
        if not self.pode(url):
            raise ProibidoPorRobots(f"robots.txt de {self.host} proíbe {url} para {AGENTE}")
        st, tipo, corpo = self._baixar(url, accept)
        if st in (401, 403, 407, 429):
            raise Bloqueio(f"HTTP {st} em {url}")
        if st != 200:
            raise ErroFonte(f"HTTP {st} em {url}")
        if "html" in tipo.lower() and _SINAL_BLOQUEIO.search(corpo[:30000].decode("utf-8", "replace")):
            raise Bloqueio(f"CAPTCHA ou login em {url}")
        corpo_p.parent.mkdir(parents=True, exist_ok=True)
        tmp = corpo_p.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(corpo, mtime=0))
        tmp.replace(corpo_p)
        meta_p.write_text(json.dumps({"url": url, "obtido_em": agora_iso(), "tipo": tipo, "bytes": len(corpo),
                                      "sha256": hashlib.sha256(corpo).hexdigest()}, ensure_ascii=False))
        return corpo


# ---------- ClienteDocumentos: vários hosts, arquivo bruto com sha256 ----------

def _regex_robots(padrao):
    fim = padrao.endswith("$")
    corpo = padrao[:-1] if fim else padrao
    rx = "".join(".*" if c == "*" else re.escape(c) for c in corpo)
    return re.compile("^" + rx + ("$" if fim else ""))


class Robots:
    """robots.txt pela RFC 9309: vale o grupo do nosso token ou, sem ele, o de '*'; a regra mais longa vence e Allow
    ganha o empate. Aceita '*' e '$' nos caminhos, que urllib.robotparser não entende."""

    def __init__(self, texto, token=TOKEN_ROBOTS):
        grupos, atual, em_agentes = [], None, False
        for bruta in (texto or "").splitlines():
            linha = bruta.split("#", 1)[0].strip()
            if ":" not in linha:
                continue
            campo, valor = (p.strip() for p in linha.split(":", 1))
            campo = campo.lower()
            if campo == "user-agent":
                if not em_agentes:
                    atual = {"agentes": [], "regras": [], "delay": None}
                    grupos.append(atual)
                atual["agentes"].append(valor.lower())
                em_agentes = True
                continue
            em_agentes = False
            if atual is None:
                continue
            if campo in ("allow", "disallow"):
                if valor:
                    atual["regras"].append((campo == "allow", valor, _regex_robots(valor)))
            elif campo == "crawl-delay":
                try:
                    atual["delay"] = float(valor)
                except ValueError:
                    pass
        meus = [g for g in grupos if any(a != "*" and a in token.lower() or token.lower() in a for a in g["agentes"])]
        if not meus:
            meus = [g for g in grupos if "*" in g["agentes"]]
        self.regras = [r for g in meus for r in g["regras"]]
        delays = [g["delay"] for g in meus if g["delay"] is not None]
        self.crawl_delay = max(delays) if delays else None

    def permite(self, caminho):
        caminho = caminho or "/"
        melhor = None
        for allow, padrao, rx in self.regras:
            if rx.match(caminho):
                chave = (len(padrao), allow)
                if melhor is None or chave > melhor[0]:
                    melhor = (chave, allow)
        return True if melhor is None else melhor[1]


def _caminho(url):
    p = urllib.parse.urlsplit(url)
    return (p.path or "/") + (("?" + p.query) if p.query else "")


def _origem(url):
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


_SINAIS_BLOQUEIO = ("g-recaptcha", "hcaptcha", "validando acesso", "cf-challenge", "challenge-platform",
                    "are you a robot", "você é um robô")


def abrir_urllib(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept": "*/*"})
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.status, dict(r.headers), r.read(), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read() if e.fp else b"", url


class ClienteDocumentos:
    """Um pedido por vez; robots lido antes do primeiro pedido a cada origem; Crawl-delay obedecido; cache em disco.

    Cada documento baixado fica em <cache>/brutos/ como veio, ao lado de um .meta.json com URL final, status, tipo,
    tamanho, sha256 e hora da leitura."""

    ESPERA_MINIMA_S = 3.0
    TIMEOUT_S = 90

    def __init__(self, cache, minutos=30.0, espera=ESPERA_MINIMA_S, abrir=None, log=None, dormir=time.sleep,
                 relogio=time.monotonic):
        self.cache = Path(cache)
        self.espera = espera
        self.abrir = abrir or abrir_urllib
        self.log = log or (lambda m: print(m, file=sys.stderr))
        self.dormir, self.relogio = dormir, relogio
        self.prazo = relogio() + minutos * 60
        self.robots, self.ultimo = {}, {}
        self.pedidos = 0

    def _esperar_vez(self, origem):
        delay = max(self.espera, (self.robots.get(origem).crawl_delay or 0) if self.robots.get(origem) else 0)
        falta = self.ultimo.get(origem, -1e9) + delay - self.relogio()
        if falta > 0:
            self.dormir(falta)

    def _pedir(self, url):
        origem = _origem(url)
        self._esperar_vez(origem)
        self.pedidos += 1
        try:
            return self.abrir(url, self.TIMEOUT_S)
        finally:
            self.ultimo[origem] = self.relogio()

    def robots_de(self, url):
        origem = _origem(url)
        if origem in self.robots:
            return self.robots[origem]
        st, _h, corpo, _u = self._pedir(origem + "/robots.txt")
        if st in (401, 403, 429):
            raise Bloqueio(f"{origem}/robots.txt respondeu {st}")
        if st >= 500:
            raise Bloqueio(f"{origem}/robots.txt respondeu {st}: tratado como proibição total (RFC 9309)")
        rob = Robots(corpo.decode("utf-8", "replace") if st == 200 else "")
        self.robots[origem] = rob
        return rob

    def exigir(self, url):
        if not self.robots_de(url).permite(_caminho(url)):
            raise Bloqueio(f"robots.txt de {_origem(url)} proíbe {_caminho(url)} para {TOKEN_ROBOTS}")

    def arquivo(self, url, sufixo=""):
        return self.cache / "brutos" / (hashlib.sha1(url.encode()).hexdigest()[:20] + sufixo)

    def baixar(self, url, sufixo="", renovar=False):
        destino = self.arquivo(url, sufixo)
        if destino.exists() and not renovar:
            return destino
        if self.relogio() > self.prazo:
            raise PrazoEsgotado(url)
        self.exigir(url)
        for tentativa in range(3):
            try:
                st, cab, corpo, final = self._pedir(url)
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
                if tentativa == 2:
                    raise
                self.log(f"rede: {e!r}; nova tentativa em {10 * (tentativa + 1)} s")
                self.dormir(10 * (tentativa + 1))
                continue
            if st in (401, 403, 429):
                raise Bloqueio(f"{url} respondeu {st}")
            if 400 <= st < 500:
                raise NaoAchado(f"{url} ({st})")      # 404/410, ou 400 de página além da última (WordPress)
            if st >= 500:
                if tentativa == 2:
                    raise Bloqueio(f"{url} respondeu {st} três vezes")
                self.dormir(30)
                continue
            tipo = {k.lower(): v for k, v in cab.items()}.get("content-type", "")
            if "html" in tipo.lower() and any(s in corpo[:200000].decode("utf-8", "replace").lower()
                                              for s in _SINAIS_BLOQUEIO):
                raise Bloqueio(f"{url}: página de checagem de robô ou CAPTCHA")
            if "/login" in (final or "").lower() and "/login" not in url.lower():
                raise Bloqueio(f"{url} redirecionou para login ({final})")
            destino.parent.mkdir(parents=True, exist_ok=True)
            tmp = destino.with_suffix(destino.suffix + ".tmp")
            tmp.write_bytes(corpo)
            tmp.replace(destino)
            meta = {"url": url, "final": final, "status": st, "content_type": tipo, "bytes": len(corpo),
                    "sha256": hashlib.sha256(corpo).hexdigest(),
                    "lido_em": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
            destino.with_name(destino.name + ".meta.json").write_text(json.dumps(meta, ensure_ascii=False))
            return destino
        raise Bloqueio(url)


# ---------- Rede: arquivos grandes, em blocos, retomáveis ----------
#
# Regras que este cliente impõe a todo pedido:
# - um pedido por vez e intervalo mínimo por host, ou o Crawl-delay do robots, o que for maior;
# - robots.txt lido antes do primeiro pedido a cada host, também no destino de redirecionamento;
#   robots ilegível (página HTML de verificação, erro 5xx, host fora do ar) = tudo proibido; 4xx = sem robots (RFC 9309);
# - 401, 403 e 429 viram Bloqueio e registro em rede.jsonl, nunca nova tentativa;
# - download em streaming para <arquivo>.part, retomado com Range quando o servidor aceita, tamanho conferido contra o
#   Content-Length, zip conferido, sha256 gravado no manifesto;
# - prazo (--minutos) conferido a cada bloco lido: ao estourar, o .part fica e a próxima execução continua dele.

BLOCO = 1 << 20


class _Redirecionamento(urllib.request.HTTPRedirectHandler):
    def __init__(self, rede):
        self.rede = rede

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.rede.exigir_permitido(newurl)
        self.rede.registrar(evento="redirecionado", de=req.full_url, para=newurl, codigo=code)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Rede:
    def __init__(self, cache, minutos=None, intervalo=2.0, timeout=120, saida_log=True):
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.fim = (time.monotonic() + float(minutos) * 60) if minutos else None
        self.intervalo = float(intervalo)
        self.timeout = timeout
        self.saida_log = saida_log
        self._robots = {}
        self._ultimo = {}
        self.log_path = self.cache / "rede.jsonl"
        self.manifesto_path = self.cache / "manifesto.json"
        self.manifesto = {}
        if self.manifesto_path.exists():
            self.manifesto = json.loads(self.manifesto_path.read_text(encoding="utf-8"))
        self._abridor = urllib.request.build_opener(_Redirecionamento(self))

    # prazo e registro
    def restante(self):
        return None if self.fim is None else max(0.0, self.fim - time.monotonic())

    def checar_prazo(self):
        if self.fim is not None and time.monotonic() > self.fim:
            raise PrazoEsgotado("prazo (--minutos) esgotado")

    def registrar(self, **ev):
        ev = {"em": agora_iso(), **ev}
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if self.saida_log:
            print(json.dumps(ev, ensure_ascii=False), flush=True)

    def _gravar_manifesto(self):
        tmp = self.manifesto_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.manifesto, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.manifesto_path)

    # robots
    @staticmethod
    def _host(url):
        p = urllib.parse.urlsplit(url)
        return f"{p.scheme}://{p.netloc}"

    def _carregar_robots(self, host):
        if host in self._robots:
            return self._robots[host]
        url = host + "/robots.txt"
        self._esperar(host, 0.0)
        estado, rp, atraso = "lido", None, 0.0
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENTE})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                corpo = r.read(512 * 1024)
                tipo = (r.headers.get("Content-Type") or "").lower()
            if "html" in tipo or corpo.lstrip()[:1] == b"<":
                estado = "ilegivel"  # página de verificação ou HTML no lugar do robots: não dá para saber o que vale
            else:
                rp = urllib.robotparser.RobotFileParser()
                rp.parse(corpo.decode("utf-8", "replace").splitlines())
                atraso = float(rp.crawl_delay(AGENTE) or rp.crawl_delay("*") or 0)
        except urllib.error.HTTPError as e:
            estado = "ausente" if 400 <= e.code < 500 else f"erro {e.code}"
        except (urllib.error.URLError, OSError) as e:
            estado = f"inalcancavel ({type(e).__name__})"
        self._robots[host] = (estado, rp, atraso)
        self.registrar(evento="robots", host=host, estado=estado, crawl_delay=atraso)
        return self._robots[host]

    def permitido(self, url):
        estado, rp, _ = self._carregar_robots(self._host(url))
        if estado == "ausente":
            return True
        if rp is None:
            return False
        return rp.can_fetch(AGENTE, url)

    def exigir_permitido(self, url):
        if not self.permitido(url):
            estado = self._robots[self._host(url)][0]
            if estado.startswith("inalcancavel"):  # a rede da máquina não chegou ao host; a fonte não decidiu nada
                self.registrar(evento="NAO_ALCANCAVEL", motivo=estado, url=url)
                raise Bloqueio(f"host não alcançável desta máquina ({estado}): {url}")
            self.registrar(evento="BLOQUEADO", motivo=f"robots.txt ({estado})", url=url)
            raise Bloqueio(f"robots.txt não permite (estado: {estado}): {url}")

    def _esperar(self, host, atraso_robots):
        espera = max(self.intervalo, atraso_robots)
        ultimo = self._ultimo.get(host)
        if ultimo is not None:
            falta = espera - (time.monotonic() - ultimo)
            if falta > 0:
                if self.fim is not None and time.monotonic() + falta > self.fim:
                    raise PrazoEsgotado("prazo esgotado antes do próximo pedido")
                time.sleep(falta)
        self._ultimo[host] = time.monotonic()

    def _abrir(self, url, cabecalhos=None, metodo="GET"):
        self.checar_prazo()
        self.exigir_permitido(url)
        host = self._host(url)
        self._esperar(host, self._robots[host][2])
        req = urllib.request.Request(url, headers={"User-Agent": AGENTE, **(cabecalhos or {})}, method=metodo)
        try:
            return self._abridor.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429):
                self.registrar(evento="BLOQUEADO", motivo=f"HTTP {e.code}", url=url)
                raise Bloqueio(f"HTTP {e.code}: {url}") from e
            raise

    # pedidos
    def get_bytes(self, url, limite=256 * 1024 * 1024):
        with self._abrir(url) as r:
            corpo = r.read(limite + 1)
        if len(corpo) > limite:
            raise IOError(f"resposta maior que o limite de {limite} bytes: {url}")
        self.registrar(evento="get", url=url, bytes=len(corpo))
        return corpo

    def get_json(self, url):
        return json.loads(self.get_bytes(url).decode("utf-8"))

    @staticmethod
    def sha256(caminho):
        h = hashlib.sha256()
        with open(caminho, "rb") as f:
            for b in iter(lambda: f.read(BLOCO), b""):
                h.update(b)
        return h.hexdigest()

    def baixar(self, url, nome, max_bytes=None, atualizar=False):
        """Baixa url para <cache>/arquivos/<nome>. Devolve o caminho. Retoma .part; confere tamanho e zip."""
        pasta = self.cache / "arquivos"
        pasta.mkdir(parents=True, exist_ok=True)
        destino = pasta / nome
        parte = pasta / (nome + ".part")
        m = self.manifesto.get(url)
        if destino.exists() and m and m.get("bytes") == destino.stat().st_size:
            if not atualizar:
                return destino
            try:
                with self._abrir(url, metodo="HEAD") as r:
                    tam = r.headers.get("Content-Length")
                    mod = r.headers.get("Last-Modified")
                if mod is not None and mod == m.get("last_modified") and (tam is None or int(tam) == m["bytes"]):
                    self.registrar(evento="sem_mudanca", url=url)
                    return destino
            except (urllib.error.URLError, OSError) as e:
                self.registrar(evento="head_falhou_mantido", url=url, erro=str(e)[:200])
                return destino
        inicio = parte.stat().st_size if parte.exists() else 0
        cab = {"Range": f"bytes={inicio}-"} if inicio else {}
        r = self._abrir(url, cab)
        try:
            total = None
            if inicio and r.status == 206:
                cr = r.headers.get("Content-Range", "")
                if "/" in cr and cr.rsplit("/", 1)[1].strip().isdigit():
                    total = int(cr.rsplit("/", 1)[1])
            else:
                inicio = 0
                cl = r.headers.get("Content-Length")
                total = int(cl) if cl and cl.isdigit() else None
            if max_bytes and total and total > max_bytes:
                raise IOError(f"{nome}: {total} bytes passa do limite {max_bytes} (--max-gb)")
            self.registrar(evento="baixando", url=url, retomado_de=inicio, total=total)
            with open(parte, "ab" if inicio else "wb") as f:
                lidos = inicio
                while True:
                    self.checar_prazo()
                    try:
                        b = r.read(BLOCO)
                    except Exception as e:  # conexão caiu no meio: o .part fica para retomar
                        raise IOError(f"{nome}: conexão interrompida em {lidos} bytes ({type(e).__name__})") from e
                    if not b:
                        break
                    f.write(b)
                    lidos += len(b)
                    if max_bytes and lidos > max_bytes:
                        raise IOError(f"{nome}: passou de {max_bytes} bytes sem Content-Length")
        finally:
            r.close()
        tam = parte.stat().st_size
        if total is not None and tam != total:
            if tam > total:
                parte.unlink()
            raise IOError(f"{nome}: tamanho {tam} diferente do anunciado {total}")
        if nome.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(parte) as z:
                    z.namelist()
            except zipfile.BadZipFile as e:
                os.replace(parte, pasta / (nome + ".ruim"))
                raise IOError(f"{nome}: zip inválido (guardado como .ruim)") from e
        sha = self.sha256(parte)
        os.replace(parte, destino)
        self.manifesto[url] = {"arquivo": nome, "bytes": tam, "sha256": sha, "baixado_em": agora_iso(),
                               "last_modified": r.headers.get("Last-Modified"), "etag": r.headers.get("ETag")}
        self._gravar_manifesto()
        self.registrar(evento="baixado", url=url, arquivo=nome, bytes=tam, sha256=sha)
        return destino

    def procedencia(self, url):
        m = self.manifesto.get(url) or {}
        return {"url": url, "sha256": m.get("sha256"), "bytes": m.get("bytes"), "baixado_em": m.get("baixado_em")}


# ---------- HostSapl: API REST do SAPL ----------
#
# Lista branca de campos por endpoint (o coletor passa a sua em `manter`): o que não está nela sai antes de gravar.
# Endpoint sem lista conhecida perde as chaves que parecem dado pessoal (CAMPOS_SENSIVEIS).

CAMPOS_PAGINACAO = {"pagination", "results", "count", "next", "previous"}
CAMPOS_SENSIVEIS = re.compile(r"mail|telefone|fone|celular|fax|endereco|cep|cpf|rg|nascimento|"
                              r"titulo_eleitor|cnpj|biografia|profissao|escolaridade|locais_atuacao|"
                              r"situacao_militar|sexo|naturalidade|user|^ip$", re.I)


def tipo_sapl(path):
    path = path.split("?", 1)[0]
    if "/api/parlamentares/filiacao" in path:
        return "filiacao"
    if "/api/parlamentares/partido" in path:
        return "partido"
    if "/api/parlamentares/legislatura/" in path and path.rstrip("/").endswith("parlamentares"):
        return "parlamentar"
    if "/api/parlamentares/parlamentar" in path:
        return "parlamentar"
    if "/api/parlamentares/legislatura" in path:
        return "legislatura"
    if "/api/sessao/registrovotacao" in path:
        return "registro"
    if "/api/sessao/votoparlamentar" in path:
        return "voto"
    if "/api/sessao/ordemdia" in path:
        return "ordem"
    if "/api/sessao/expedientemateria" in path:
        return "expediente"
    if "/api/sessao/tiporesultadovotacao" in path:
        return "tiporesultado"
    if "/api/materia/tipomaterialegislativa" in path:
        return "tipomateria"
    if "/api/materia/materialegislativa" in path:
        return "materia"
    if "/api/sessao/sessaoplenariapresenca" in path:
        return "presenca"
    if "/api/sessao/tiposessaoplenaria" in path:
        return "tipo"
    if "/api/sessao/sessaoplenaria" in path:
        return "sessao"
    return None


def _so_campos(rec, manter):
    if not isinstance(rec, dict):
        return rec
    return {k: v for k, v in rec.items() if k in manter}


def sem_campos_sensiveis(o):
    if isinstance(o, dict):
        return {k: sem_campos_sensiveis(v) for k, v in o.items() if not CAMPOS_SENSIVEIS.search(k)}
    if isinstance(o, list):
        return [sem_campos_sensiveis(x) for x in o]
    return o


def limpar_sapl(path, body, manter):
    """body = JSON já decodificado; manter = {tipo do endpoint: campos que ficam}."""
    k = tipo_sapl(path)
    if k is None or k not in manter:
        return sem_campos_sensiveis(body)
    keep = manter[k]
    if isinstance(body, dict) and "results" in body:
        out = {kk: body[kk] for kk in body if kk in CAMPOS_PAGINACAO and kk != "results"}
        out["results"] = [_so_campos(r, keep) for r in body["results"]]
        return out
    if isinstance(body, list):
        return [_so_campos(r, keep) for r in body]
    if isinstance(body, dict):
        return _so_campos(body, keep)
    return body


def parse_robots(txt):
    groups, cur, last_was_ua = [], None, False
    for raw in txt.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k == "user-agent":
            if not last_was_ua or cur is None:
                cur = {"agents": [], "rules": [], "delay": None}
                groups.append(cur)
            cur["agents"].append(v.lower())
            last_was_ua = True
            continue
        last_was_ua = False
        if cur is None:
            continue
        if k in ("allow", "disallow"):
            cur["rules"].append((k, v))
        elif k == "crawl-delay":
            try:
                cur["delay"] = float(v)
            except ValueError:
                pass
    specific = [g for g in groups if any(a != "*" and a in TOKEN_ROBOTS for a in g["agents"] if a)]
    star = [g for g in groups if "*" in g["agents"]]
    chosen = specific or star
    rules, delay = [], None
    for g in chosen:
        rules += g["rules"]
        if g["delay"] is not None:
            delay = max(delay or 0, g["delay"])
    return {"rules": rules, "delay": delay, "specific": bool(specific)}


def _pat(p):
    rx = re.escape(p).replace(r"\*", ".*")
    if rx.endswith(r"\$"):
        rx = rx[:-2] + "$"
    return re.compile(rx)


def allowed(robots, path_q):
    best, verdict = -1, True
    for k, v in robots["rules"]:
        if v == "":
            if k == "disallow":
                continue
        if _pat(v).match(path_q):
            ln = len(v)
            if ln > best or (ln == best and k == "allow"):
                best, verdict = ln, (k == "allow")
    return verdict


class HostBlocked(Bloqueio):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def proxy_reason(e):
    """Motivo gravado quando requests levanta ProxyError (pedido feito por um proxy HTTP configurado na máquina)."""
    t = str(e)
    if "403" in t or "407" in t:
        return "proxy_recusou_conexao(403)"
    if "502" in t:
        return "rede:host_nao_conecta(502_no_proxy)"
    return "rede:ProxyError"


def guardar_resposta(url, status):
    """404 numa URL de lista (com query) não vai para o cache. Medido em 13/11/2026: Nova Friburgo (página 117 de
    votos), Parintins (80) e João Pessoa (109 e um id__in de registros) deram 404 no meio da leitura e 200 na mesma
    URL horas depois; guardado, o 404 voltava em toda recoleta dentro do CACHE_MAX_DIAS e a câmara saía incompleta
    ou inacessível sem pedido novo. 404 do caminho sem query (endpoint ausente) continua guardado."""
    return not (status == 404 and "?" in url)


class HostSapl:
    """Um host SAPL: robots.txt obedecido, Crawl-delay por host (mínimo de 5 s), cache em disco (uma URL não é
    buscada de novo depois de ter resposta), campos pessoais removidos antes de gravar.

    cache_antigo: pasta de cache de outra coleta, lida e nunca gravada (respostas e hora do último pedido).
    refazer_404_de_lista: não guarda 404 de URL com query (guardar_resposta) e ignora os que já estão no cache.
    """

    UA = AGENTE
    MIN_DELAY = 5.0
    TIMEOUT = (30, 120)

    def __init__(self, host, cache, manter, log=None, cache_antigo=None, refazer_404_de_lista=False):
        import requests  # só este cliente usa; os outros coletores rodam com a biblioteca padrão
        self._rq = requests
        self.host = host
        self.dir = os.path.join(cache, host)
        os.makedirs(self.dir, exist_ok=True)
        self.manter = manter
        self.cache_antigo = cache_antigo
        self.refazer_404_de_lista = refazer_404_de_lista
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": self.UA, "Accept": "application/json"})
        self.robots = None
        self.delay = self.MIN_DELAY
        self.last_file = os.path.join(self.dir, "_last_request")
        self.log = log or (lambda *a: None)
        self.fails = 0
        self.nreq = 0
        self.generic = False   # sondagem: só remove chaves sensíveis (sem lista branca)

    def _cpath(self, url):
        return os.path.join(self.dir, hashlib.sha1(url.encode()).hexdigest() + ".json")

    def cached(self, url):
        c = self._cached(url)
        if c is not None and self.refazer_404_de_lista and not guardar_resposta(url, c.get("status")):
            return None   # 404 de lista guardado por versão anterior: busca de novo
        return c

    def _cached(self, url):
        p = self._cpath(url)
        # Atualização periódica: resposta mais velha que CACHE_MAX_DIAS é buscada de novo
        idade = float(os.environ.get("CACHE_MAX_DIAS", "0") or 0)
        if os.path.exists(p) and (not idade or time.time() - os.path.getmtime(p) < idade * 86400):
            with open(p) as f:
                return json.load(f)
        if idade or not self.cache_antigo:
            return None
        po = os.path.join(self.cache_antigo, self.host, os.path.basename(p))
        if os.path.exists(po):
            with open(po) as f:
                return json.load(f)
        return None

    def _wait(self):
        last = 0
        arquivos = [self.last_file]
        if self.cache_antigo:
            arquivos.append(os.path.join(self.cache_antigo, self.host, "_last_request"))
        for lf in arquivos:
            try:
                last = max(last, float(open(lf).read()))
            except Exception:
                pass
        w = last + self.delay - time.time()
        if w > 0:
            time.sleep(w)

    def _mark(self):
        with open(self.last_file, "w") as f:
            f.write(str(time.time()))

    def _store(self, url, rec):
        p = self._cpath(url)
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            json.dump(rec, f, ensure_ascii=False)
        os.replace(tmp, p)

    def raw_get(self, url):
        """Uma requisição, com espera do crawl-delay. Devolve a resposta do requests ou levanta."""
        self._wait()
        try:
            r = self.s.get(url, timeout=self.TIMEOUT, allow_redirects=True)
            self.nreq += 1
            return r
        finally:
            self._mark()

    def load_robots(self):
        rq = self._rq.exceptions
        url = f"https://{self.host}/robots.txt"
        c = self.cached(url)
        if c is None:
            attempts = 0
            while True:
                attempts += 1
                try:
                    r = self.raw_get(url)
                except rq.SSLError:
                    raise HostBlocked("tls_erro")
                except rq.ProxyError as e:
                    raise HostBlocked(proxy_reason(e))
                except rq.RequestException as e:
                    if attempts >= 3:
                        raise HostBlocked("rede:" + type(e).__name__)
                    self.delay = max(self.delay, 15)
                    continue
                if r.status_code == 429:
                    raise HostBlocked("http_429")          # 429 para o host; nunca repete
                if r.status_code == 503 and attempts < 3:
                    self.delay = max(self.delay, 60)
                    continue
                c = {"url": url, "status": r.status_code, "t": time.time(),
                     "final_url": r.url, "body": r.text if r.status_code == 200 else None}
                self._store(url, c)
                break
        st = c["status"]
        if st == 200 and c["body"] is not None and "<html" not in c["body"][:500].lower():
            self.robots = parse_robots(c["body"])
        elif st in (401, 403):
            raise HostBlocked(f"robots_http_{st}")
        elif 400 <= st < 500 or (st == 200):
            # 404/410 (ou página HTML no lugar de robots): sem regras
            self.robots = {"rules": [], "delay": None, "specific": False}
        else:
            raise HostBlocked(f"robots_http_{st}")
        d = self.robots["delay"]
        self.delay = max(self.MIN_DELAY, d or 0)
        return self.robots

    def get_json(self, path):
        """path começa com /. Devolve (status, corpo já limpo, url)."""
        rq = self._rq.exceptions
        url = f"https://{self.host}{path}"
        c = self.cached(url)
        if c is not None:
            return c["status"], c.get("body"), url
        if self.robots is None:
            self.load_robots()
        if not allowed(self.robots, path):
            raise HostBlocked("robots_disallow:" + path.split("?")[0])
        attempts = 0
        while True:
            attempts += 1
            try:
                r = self.raw_get(url)
            except rq.SSLError:
                raise HostBlocked("tls_erro")
            except rq.ProxyError as e:
                raise HostBlocked(proxy_reason(e))
            except rq.RequestException as e:
                self.fails += 1
                if attempts >= 3:
                    raise HostBlocked("rede:" + type(e).__name__)
                time.sleep(min(120, 15 * attempts))
                continue
            if r.status_code == 429:
                raise HostBlocked("http_429")              # 429 para o host; nunca repete
            if r.status_code in (503, 502, 504):
                ra = r.headers.get("Retry-After")
                back = 120 * attempts
                try:
                    back = max(back, float(ra))
                except (TypeError, ValueError):
                    pass
                if attempts >= 3:
                    raise HostBlocked(f"http_{r.status_code}_repetido")
                self.delay = max(self.delay, 60)
                time.sleep(min(back, 600))
                continue
            if r.status_code in (401, 403):
                rec = {"url": url, "status": r.status_code, "t": time.time(), "body": None}
                self._store(url, rec)
                raise HostBlocked(f"http_{r.status_code}")
            body = None
            if r.status_code == 200:
                try:
                    j = r.json()
                    body = sem_campos_sensiveis(j) if self.generic else limpar_sapl(path, j, self.manter)
                except ValueError:
                    body = None
                    rec = {"url": url, "status": "nao_json", "t": time.time(), "body": None,
                           "final_url": r.url}
                    self._store(url, rec)
                    return "nao_json", None, url
            rec = {"url": url, "status": r.status_code, "t": time.time(), "body": body,
                   "final_url": r.url}
            if not self.refazer_404_de_lista or guardar_resposta(url, r.status_code):
                self._store(url, rec)
            return r.status_code, body, url
