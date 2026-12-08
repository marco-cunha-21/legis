#!/usr/bin/env python3
"""Coleta as assembleias com API própria, fora do SAPL: ALEPE (PE) e ALRN (RN).

    python coleta/assembleias_api.py pe proposicoes [--desde 2025] [--tipos projetos,requerimentos,indicacoes] [--minutos 60]
    python coleta/assembleias_api.py pe presenca             # só registra o caminho: a presença da ALEPE é HTML
    python coleta/assembleias_api.py rn proposicoes [--desde 2025-01-01] [--minutos 60]
    python coleta/assembleias_api.py rn presenca [--desde 2025-01-01] [--minutos 60]
    python coleta/assembleias_api.py rn conferir-presenca [--n 6]
    python coleta/assembleias_api.py rn votos [--desde 2025-01-01] [--minutos 60] [--sem-lista]
    python coleta/assembleias_api.py rn conferir-votos       # refaz as conferências dos votos em disco, sem rede
    python coleta/assembleias_api.py resumo                  # refaz o resumo a partir do disco, sem rede

Acervo em dados/assembleias/<UF>/ (fora do git, como o do SAPL); resumo versionado em
dados/assembleias/resumo-api.json. Nada é publicado e nada disto está na rotina diária.

Educação (vale para as duas casas):
  - robots.txt lido antes do primeiro pedido a cada host; Crawl-delay obedecido; intervalo mínimo de 1 s;
  - um pedido por vez por host (o script é sequencial);
  - User-Agent do projeto (legis/rede.py), nunca de navegador;
  - TLS sempre verificado (contexto padrão do ssl, sem exceção);
  - 401, 403, 429, CAPTCHA ou página de login encerram a coleta daquela casa sem nova tentativa; o motivo vai
    para o resumo. Queda de conexão (reset) é rede, não bloqueio: até duas novas tentativas espaçadas.

Votos da ALRN (`rn votos`): pauta de cada sessão de plenário (fases 1 e 2), um extrato por votação concluída,
de processo ou de emenda. Votação sem voto por deputado é simbólica e é contada à parte. Cada votação nominal é
conferida contra o placar publicado e contra a presença da mesma sessão (quem votou tem de estar presente), e cada
detector é disparado de propósito num caso real adulterado (controles_positivos).

Dado pessoal: a API da ALRN publica CPF e data de nascimento dos deputados (bloco `pessoa`) junto de qualquer
registro de parlamentar. Esse bloco é removido antes de gravar qualquer coisa em disco; o sha256 registrado é o
da resposta original, para procedência.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import html as _html
import http.client
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from legis.rede import agente  # noqa: E402
DIR = RAIZ / "dados" / "assembleias"
RESUMO = DIR / "resumo-api.json"
AGENTE = agente()
ESPERA_MINIMA_S = 1.0
TIMEOUT_S = 120

PE_API = "https://dadosabertos.alepe.pe.gov.br/api/v1/proposicoes"
PE_TIPOS = ("projetos", "requerimentos", "indicacoes")
PE_FREQUENCIA = "https://www.alepe.pe.gov.br/frequencia/?docid=<n>"
PE_REUNIOES = "https://www.alepe.pe.gov.br/reunioes/"

RN_API = "https://api-transparencialegislativa.al.rn.leg.br/elegis-api-transp-legislativa"
RN_PROJETO = "https://transparencialegislativa.al.rn.leg.br/projeto/{id}"
RN_EVENTO = "https://transparencialegislativa.al.rn.leg.br/evento-legislativo/{id}"
# Sessões de plenário (ids de /entidade-base/tipo-reuniao, lidos em 11/11/2026). Solenes e preparatórias ficam de
# fora: a lista de presença delas não tem o mesmo sentido (não há deliberação).
RN_PLENARIO = {1: "Sessão Plenária Ordinária", 2: "Sessão Plenária Extraordinária", 12: "Sessão Extraordinária - Vetos"}
# O que o próprio portal da ALRN reconhece em `evento.chave` (código do portal, 11/11/2026). `null` não é
# "ausente" por definição nossa, e sim "sem registro": o portal só o chama de "Ausente" no diálogo de votação.
RN_EVENTOS = {"presenca": "presente", "ausencia-justificada": "ausencia_justificada"}
RN_FUSO = dt.timezone(dt.timedelta(hours=-3))       # RN não tem horário de verão
# Siglas como a ALRN as publica (medidas em 11/11/2026); "" é MENSAGEM do governo.
RN_PRIORIDADE = ("PEC", "PLC", "PL", "VET", "", "PRES", "PRTH", "REQINFOR", "IND", "REQ", "OF - GOV", "OF", "COM")

CAMPOS_PESSOAIS = {"pessoa", "cpf", "dataNascimento", "email", "telefone", "endereco", "celular"}


# ---------------------------------------------------------------------------------------------------------------
# Cliente educado


class ErroFonte(Exception):
    """Não consegui ler. Nunca vira lista vazia."""


class Bloqueio(ErroFonte):
    """401/403/429/CAPTCHA/login: encerra a casa sem insistir."""


class ProibidoPorRobots(Bloqueio):
    pass


def _contexto_tls() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    return ctx


def _abrir_padrao(req: urllib.request.Request, timeout: float):
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_contexto_tls()))
    return opener.open(req, timeout=timeout)


_SINAL_BLOQUEIO = re.compile(r"captcha|g-recaptcha|hcaptcha|cf-challenge|validando acesso|fa[cç]a login|<input[^>]+type=[\"']password",
                             re.I)


@dataclass
class Cliente:
    """Um host, um pedido por vez, intervalo = max(1 s, Crawl-delay)."""

    host: str
    agente: str = AGENTE
    espera_minima_s: float = ESPERA_MINIMA_S
    abrir: Callable[[urllib.request.Request, float], Any] = _abrir_padrao
    relogio: Callable[[], float] = time.monotonic
    dormir: Callable[[float], None] = time.sleep
    tentativas_rede: int = 2
    requisicoes: int = 0
    robots_estado: str | None = None
    _robots: urllib.robotparser.RobotFileParser | None = field(default=None, repr=False)
    _ultimo: float | None = field(default=None, repr=False)

    @property
    def intervalo_s(self) -> float:
        d = self._robots.crawl_delay(self.agente) if self._robots is not None else None
        return max(self.espera_minima_s, float(d or 0))

    def _esperar(self) -> None:
        if self._ultimo is not None:
            falta = self.intervalo_s - (self.relogio() - self._ultimo)
            if falta > 0:
                self.dormir(falta)
        self._ultimo = self.relogio()

    def _baixar(self, url: str, accept: str) -> tuple[int, str, bytes]:
        if not url.startswith("https://"):
            raise ErroFonte(f"só HTTPS: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": self.agente, "Accept": accept})
        for tentativa in range(self.tentativas_rede + 1):
            self._esperar()
            self.requisicoes += 1
            try:
                with self.abrir(req, TIMEOUT_S) as r:
                    return getattr(r, "status", 200), (r.headers.get("Content-Type") or ""), r.read()
            except urllib.error.HTTPError as e:
                if e.code >= 500 and tentativa < self.tentativas_rede:
                    self.dormir(10 * (tentativa + 1))
                    continue
                return e.code, (e.headers.get("Content-Type") if e.headers else "") or "", b""
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                if tentativa < self.tentativas_rede:
                    self.dormir(10 * (tentativa + 1))
                    continue
                raise ErroFonte(f"sem resposta de {url}: {e!r}"[:300]) from e
        raise ErroFonte(f"sem resposta de {url}")       # pragma: no cover

    def _carregar_robots(self) -> urllib.robotparser.RobotFileParser:
        if self._robots is not None:
            return self._robots
        url = f"https://{self.host}/robots.txt"
        st, tipo, corpo = self._baixar(url, "text/plain")
        rp = urllib.robotparser.RobotFileParser(url)
        if st in (401, 403):
            raise Bloqueio(f"robots.txt de {self.host} respondeu {st}")
        if st == 200 and tipo.lower().startswith("text/plain"):
            rp.parse(corpo.decode("utf-8", "replace").splitlines())
            self.robots_estado = "lido"
        elif st == 200:
            # Host de API que devolve a página do portal para qualquer caminho: não há regra declarada aqui.
            rp.allow_all = True
            self.robots_estado = f"ausente (devolve {tipo.split(';')[0] or 'sem tipo'})"
        elif 400 <= st < 500:
            rp.allow_all = True
            self.robots_estado = f"ausente ({st})"
        else:
            raise ErroFonte(f"robots.txt de {self.host} respondeu {st}: não sei as regras")
        self._robots = rp
        return rp

    def get(self, url: str, accept: str = "application/json") -> tuple[bytes, str]:
        if urllib.parse.urlsplit(url).hostname != self.host:
            raise ErroFonte(f"{url} não é de {self.host}")
        rp = self._carregar_robots()
        if not rp.can_fetch(self.agente, url):
            raise ProibidoPorRobots(f"robots.txt proíbe {url}")
        st, tipo, corpo = self._baixar(url, accept)
        if st in (401, 403, 407, 429):
            raise Bloqueio(f"HTTP {st} em {url}")
        if st != 200:
            raise ErroFonte(f"HTTP {st} em {url}")
        if "html" in tipo.lower() and "html" not in accept and _SINAL_BLOQUEIO.search(corpo[:20000].decode("utf-8", "replace")):
            raise Bloqueio(f"CAPTCHA ou login em {url}")
        return corpo, tipo


# ---------------------------------------------------------------------------------------------------------------
# Disco


def agora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def gravar_json(p: Path, obj: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def gravar_gz(p: Path, b: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_bytes(gzip.compress(b, mtime=0))
    tmp.replace(p)


def sem_pessoal(x: Any) -> Any:
    """Remove, em qualquer profundidade, os campos de dado pessoal e de contato."""
    if isinstance(x, dict):
        return {k: sem_pessoal(v) for k, v in x.items() if k not in CAMPOS_PESSOAIS}
    if isinstance(x, list):
        return [sem_pessoal(v) for v in x]
    return x


def texto_limpo(s: str | None) -> str | None:
    if s is None:
        return None
    s = _html.unescape(re.sub(r"<[^>]+>", " ", _html.unescape(s)))
    return " ".join(s.split()) or None


def data_br(s: str | None) -> str | None:
    """'31/03/2026' -> '2026-03-31'; o que não for data fica None (o texto bruto vai junto, à parte)."""
    try:
        return dt.datetime.strptime((s or "").strip(), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def data_rn(s: str | None) -> str | None:
    """Carimbo UTC da ALRN -> data local (UTC-3)."""
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(RN_FUSO).date().isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------------------------------------------
# PE: proposições (XML)


def pe_lista(xml: bytes, tipo_endpoint: str) -> list[dict]:
    raiz = ET.fromstring(xml)
    out = []
    for x in raiz:
        out.append({"tipo_endpoint": tipo_endpoint, "docid": x.get("docid"), "numero": (x.get("numero") or "").strip(),
                    "ano": (x.get("ano") or "").strip(), "tipo": (x.get("tipo") or "").strip() or None,
                    "subtipo": (x.get("subtipo") or "").strip() or None, "ementa": texto_limpo(x.get("ementa")),
                    "data_publicacao": data_br(x.get("dataPublicacao")),
                    "autores": [{"nome": a.get("nome"), "tipo": a.get("tipo")} for a in x.iter("autor")]})
    return out


def pe_duplicadas(itens: list[dict]) -> set[tuple[str, str, str]]:
    """(tipo_endpoint, número, ano) repetidos na lista: o detalhe é pedido por essa chave, então é ambíguo."""
    c = Counter((i["tipo_endpoint"], i["numero"], i["ano"]) for i in itens)
    return {k for k, n in c.items() if n > 1}


def pe_url_detalhe(tipo_endpoint: str, numero: str, ano: str) -> str:
    return f"{PE_API}/{tipo_endpoint}/?" + urllib.parse.urlencode({"numero": numero, "ano": ano})


def pe_detalhe(xml: bytes, item: dict) -> dict:
    """Normaliza o XML de uma proposição. Levanta ValueError se o XML não for da proposição pedida."""
    txt = xml.lstrip()
    if not txt.startswith(b"<"):
        raise LookupError(txt[:120].decode("utf-8", "replace"))
    raiz = ET.fromstring(xml)
    if (raiz.get("numero") or "").strip() != item["numero"] or (raiz.get("ano") or "").strip() != item["ano"]:
        raise ValueError(f"pedi {item['numero']}/{item['ano']}, veio {raiz.get('numero')}/{raiz.get('ano')}")
    url = pe_url_detalhe(item["tipo_endpoint"], item["numero"], item["ano"])
    g = lambda tag: (raiz.findtext(tag) or "").strip() or None  # noqa: E731
    eventos = []
    for ev in raiz.iter("evento"):
        bruto = ev.get("data")
        eventos.append({"data": data_br(bruto), "data_bruta": bruto if not data_br(bruto) else None,
                        "texto": " ".join((ev.findtext("acao") or "").split()) or None, "link": url})
    return {**{k: item[k] for k in ("tipo_endpoint", "docid", "numero", "ano", "subtipo")},
            "tipo": (raiz.get("tipo") or "").strip() or item.get("tipo"),
            "ementa": texto_limpo(raiz.findtext("ementa")) or item.get("ementa"),
            "autores": [{"nome": a.get("nome"), "tipo": a.get("tipo")} for a in raiz.iter("autor")] or item.get("autores"),
            "data_publicacao": data_br(g("dataPublicacao")) or item.get("data_publicacao"),
            "regime": g("regimeTramitacao"), "lotacao_atual": g("lotacaoAtual"), "resultado_final": g("resultadoFinal"),
            "distribuicao": [{"comissao": d.get("comissao"), "data": data_br(d.get("data"))} for d in raiz.iter("distribuido")],
            "eventos": eventos, "fonte": url}


def pe_proposicoes(cli: Cliente, base: Path, desde: int, tipos: tuple[str, ...], prazo: float,
                   ate: int | None = None) -> dict:
    ate = ate or dt.date.today().year
    rel: dict = {"listadas": {}, "novas": 0, "ambiguas": [], "nao_encontradas": [], "divergentes": [], "erros": {}}
    itens: list[dict] = []
    for tipo in tipos:
        for ano in range(desde, ate + 1):
            url = f"{PE_API}/{tipo}/?ano={ano}"
            corpo, _ = cli.get(url, "application/xml")
            gravar_gz(base / "listas" / f"{tipo}-{ano}.xml.gz", corpo)
            lst = pe_lista(corpo, tipo)
            rel["listadas"].setdefault(tipo, {})[str(ano)] = len(lst)
            itens += lst
    dup = pe_duplicadas(itens)
    rel["ambiguas"] = sorted("/".join(k) for k in dup)
    gravar_json(base / "itens.json", {"coletado_em": agora(), "itens": itens, "ambiguas": rel["ambiguas"]})
    for it in itens:
        if time.monotonic() > prazo:
            rel["parou"] = "prazo"
            break
        if (it["tipo_endpoint"], it["numero"], it["ano"]) in dup:
            continue
        destino = base / "proposicoes" / it["tipo_endpoint"] / it["ano"] / f"{it['numero']}.json"
        if destino.exists():
            continue
        url = pe_url_detalhe(it["tipo_endpoint"], it["numero"], it["ano"])
        try:
            corpo, _ = cli.get(url, "application/xml")
            reg = pe_detalhe(corpo, it)
        except LookupError as e:
            rel["nao_encontradas"].append({"chave": f"{it['tipo_endpoint']}/{it['numero']}/{it['ano']}", "resposta": str(e)[:120]})
            continue
        except (ValueError, ET.ParseError) as e:
            rel["divergentes"].append({"chave": f"{it['tipo_endpoint']}/{it['numero']}/{it['ano']}", "erro": str(e)[:160]})
            continue
        except Bloqueio:
            raise
        except ErroFonte as e:
            rel["erros"][f"{it['tipo_endpoint']}/{it['numero']}/{it['ano']}"] = str(e)[:200]
            if len(rel["erros"]) >= 20:
                rel["parou"] = "erros de rede demais"
                break
            continue
        reg.update({"casa": "ALEPE", "uf": "PE", "sha256": sha256(corpo), "coletado_em": agora()})
        gravar_gz(destino.with_suffix(".xml.gz"), corpo)
        gravar_json(destino, reg)
        rel["novas"] += 1
    rel["requisicoes"] = cli.requisicoes
    rel["robots"] = cli.robots_estado
    return rel


# ---------------------------------------------------------------------------------------------------------------
# RN: proposições e tramitação (JSON)


def rn_item(x: dict) -> dict:
    p = x.get("propositura") or {}
    t = p.get("tipo") or {}
    ini = x.get("iniciativa") or {}
    return {"id": x["id"], "sigla": (t.get("sigla") or "").strip(), "tipo": t.get("descricao"), "numero": p.get("numero"),
            "ano": p.get("ano"), "processo": f"{x.get('numero')}/{x.get('ano')}", "ementa": texto_limpo(x.get("ementa")),
            "data_entrada": data_rn(x.get("dataEntrada")), "iniciativa": ini.get("descricao"),
            "iniciativa_tipo": ini.get("tipo"), "data_arquivamento": data_rn(x.get("dataArquivamento"))}


def rn_tramitacao(lista: Any, processo_id: int) -> list[dict]:
    if not isinstance(lista, list):
        raise ValueError(f"tramitação de {processo_id} não é lista: {type(lista).__name__}")
    out = []
    for ev in lista:
        o = ev.get("origem") or {}
        st = ev.get("situacaoProcesso") or {}
        out.append({"data": data_rn(o.get("data")), "quando": o.get("data"),
                    "texto": " ".join((st.get("nome") or "").split()) or None,
                    "observacao": texto_limpo(ev.get("observacao")),
                    "setor": ((o.get("setor") or {}).get("nome")),
                    "link": ev.get("linkDOE") or RN_PROJETO.format(id=processo_id),
                    "link_tipo": "DLE" if ev.get("linkDOE") else "pagina_do_processo"})
    return sorted(out, key=lambda e: (e["quando"] or ""))


def _prioridade_rn(it: dict) -> tuple:
    s = it["sigla"]
    return (RN_PRIORIDADE.index(s) if s in RN_PRIORIDADE else len(RN_PRIORIDADE), -(it["id"] or 0))


def rn_listar_processos(cli: Cliente, base: Path, desde: str, por_pagina: int = 500) -> tuple[list[dict], dict]:
    itens, pag, total = [], 0, None
    while True:
        url = f"{RN_API}/processo?" + urllib.parse.urlencode({"pagina": pag, "tamanhoPagina": por_pagina, "dataInicio": desde})
        corpo, _ = cli.get(url)
        j = json.loads(corpo)
        total = j.get("total")
        gravar_gz(base / "listas" / f"processo-{desde}-p{pag}.json.gz",
                  json.dumps(sem_pessoal(j), ensure_ascii=False).encode())
        dados = j.get("dados") or []
        itens += [rn_item(x) for x in dados]
        if not dados or len(itens) >= (total or 0):
            break
        pag += 1
    ids = Counter(i["id"] for i in itens)
    info = {"total_api": total, "listados": len(itens), "ids_repetidos": sum(1 for v in ids.values() if v > 1),
            "entrada_antes_de_desde": sum(1 for i in itens if i["data_entrada"] and i["data_entrada"] < desde)}
    if total is not None and len(itens) != total:
        info["aviso"] = f"listados {len(itens)} de {total}"
    return itens, info


def rn_proposicoes(cli: Cliente, base: Path, desde: str, prazo: float) -> dict:
    itens, info = rn_listar_processos(cli, base, desde)
    unicos = list({i["id"]: i for i in itens}.values())
    gravar_json(base / "itens.json", {"coletado_em": agora(), "desde": desde, "info": info, "itens": unicos})
    rel = {"lista": info, "novas": 0, "erros": {}}
    for it in sorted(unicos, key=_prioridade_rn):
        if time.monotonic() > prazo:
            rel["parou"] = "prazo"
            break
        destino = base / "processos" / f"{it['id']}.json"
        if destino.exists():
            continue
        try:
            corpo, _ = cli.get(f"{RN_API}/processo/{it['id']}/tramitacao")
            bruto = json.loads(corpo)
            eventos = rn_tramitacao(bruto, it["id"])
        except Bloqueio:
            raise
        except (ErroFonte, ValueError) as e:
            rel["erros"][str(it["id"])] = str(e)[:200]
            if len(rel["erros"]) >= 20:
                rel["parou"] = "erros demais"
                break
            continue
        gravar_gz(destino.with_suffix(".tramitacao.json.gz"), json.dumps(sem_pessoal(bruto), ensure_ascii=False).encode())
        gravar_json(destino, {**it, "casa": "ALRN", "uf": "RN", "eventos": eventos,
                              "link": RN_PROJETO.format(id=it["id"]), "fonte": f"{RN_API}/processo/{it['id']}/tramitacao",
                              "sha256": sha256(corpo), "coletado_em": agora()})
        rel["novas"] += 1
    rel["requisicoes"] = cli.requisicoes
    rel["robots"] = cli.robots_estado
    return rel


# ---------------------------------------------------------------------------------------------------------------
# RN: presença em sessão de plenário


def rn_estado(evento: dict | None) -> str:
    if evento is None:
        return "sem_registro"
    ch = evento.get("chave")
    return RN_EVENTOS.get(ch, f"desconhecido:{ch}")


def rn_presenca(j: dict, reuniao: dict) -> dict:
    dados = j.get("dados")
    if not isinstance(dados, list):
        raise ValueError("presença sem 'dados'")
    if j.get("total") is not None and j["total"] != len(dados):
        raise ValueError(f"presença com {len(dados)} de {j['total']}")
    regs = [{"id": str(x["id"]), "nome": x.get("nomeParlamentar"), "partido": (x.get("partido") or {}).get("nome"),
             "estado": rn_estado(x.get("evento"))} for x in dados]
    tr = reuniao.get("tipoReuniao") or {}
    return {"reuniao": reuniao["id"], "numero": reuniao.get("numero"), "data": data_rn(reuniao.get("dataInicio")),
            "inicio": reuniao.get("dataInicio"), "tipo": tr.get("nome"), "tipo_id": tr.get("id"),
            "link": RN_EVENTO.format(id=reuniao["id"]), "fonte": f"{RN_API}/reuniao/presenca/{reuniao['id']}",
            "contagem": dict(Counter(r["estado"] for r in regs)), "registros": regs}


def rn_reunioes(cli: Cliente, base: Path, desde: str, ate: str) -> list[dict]:
    out, pag = [], 0
    while True:
        url = f"{RN_API}/reuniao?" + urllib.parse.urlencode(
            {"dataInicio": desde, "dataFim": ate, "tamanhoPagina": 1000, "pagina": pag})
        j = json.loads(cli.get(url)[0])
        dados = j.get("dados") or []
        out += dados
        if not dados or len(out) >= (j.get("total") or 0):
            break
        pag += 1
    gravar_json(base / "reunioes.json", {"coletado_em": agora(), "desde": desde, "ate": ate, "reunioes": out})
    return out


def rn_presencas(cli: Cliente, base: Path, desde: str, prazo: float) -> dict:
    hoje = dt.date.today().isoformat()
    reun = rn_reunioes(cli, base, desde, hoje)
    tipos = Counter((r.get("tipoReuniao") or {}).get("nome") for r in reun)
    plen = [r for r in reun if (r.get("tipoReuniao") or {}).get("id") in RN_PLENARIO and r.get("situacao") == "R"]
    rel = {"reunioes": len(reun), "por_tipo": dict(tipos), "plenario_realizadas": len(plen), "novas": 0, "erros": {}}
    for r in sorted(plen, key=lambda r: r.get("dataInicio") or "", reverse=True):
        if time.monotonic() > prazo:
            rel["parou"] = "prazo"
            break
        destino = base / "presenca" / f"{r['id']}.json"
        if destino.exists():
            continue
        try:
            corpo, _ = cli.get(f"{RN_API}/reuniao/presenca/{r['id']}")
            reg = rn_presenca(json.loads(corpo), r)
        except Bloqueio:
            raise
        except (ErroFonte, ValueError) as e:
            rel["erros"][str(r["id"])] = str(e)[:200]
            continue
        gravar_json(destino, {**reg, "sha256": sha256(corpo), "coletado_em": agora()})
        rel["novas"] += 1
    rel["requisicoes"] = cli.requisicoes
    rel["robots"] = cli.robots_estado
    return rel


def conferir_presenca_votacao(det: dict, presenca_sessao: dict | None = None) -> dict:
    """Controle positivo da semântica de `evento`: numa votação nominal de plenário, quem votou tem de estar com
    'presenca', e ninguém com `null` pode ter votado. Também compara com a lista da sessão, se houver."""
    votou = {str((v.get("parlamentar") or {}).get("id")) for v in (det.get("votacao") or {}).get("dados") or []}
    pres = {str(x["id"]): rn_estado(x.get("evento")) for x in (det.get("presenca") or {}).get("dados") or []}
    presentes = {i for i, e in pres.items() if e == "presente"}
    r = {"reuniao": (det.get("reuniao") or {}).get("id"), "tipo": ((det.get("reuniao") or {}).get("tipoReuniao") or {}).get("nome"),
         "votantes": len(votou), "presentes": len(presentes),
         "votou_sem_presenca": sorted(votou - presentes), "presente_sem_voto": sorted(presentes - votou),
         "votou_com_sem_registro": sorted(i for i in votou if pres.get(i) == "sem_registro")}
    r["nominal"] = bool(votou)
    r["ok"] = r["nominal"] and not r["votou_sem_presenca"] and not r["votou_com_sem_registro"]
    if presenca_sessao is not None:
        sess = {str(x["id"]): rn_estado(x.get("evento")) for x in presenca_sessao.get("dados") or []}
        r["igual_a_sessao"] = sess == pres
        r["ok"] = r["ok"] and r["igual_a_sessao"]
    return r


def rn_conferir(cli: Cliente, base: Path, n: int) -> dict:
    reun = json.loads((base / "reunioes.json").read_text(encoding="utf-8"))["reunioes"] if (base / "reunioes.json").exists() else []
    tipo = {r["id"]: (r.get("tipoReuniao") or {}).get("id") for r in reun}
    j = json.loads(cli.get(f"{RN_API}/processo/ultimas-votacoes?pagina=0&tamanhoPagina=300")[0])
    cand, vistas = [], set()
    for x in j.get("dados") or []:
        rid = ((x.get("resultadoVotacao") or {}).get("reuniao") or {}).get("id")
        if tipo.get(rid) in RN_PLENARIO and (x["id"], rid) not in vistas:
            vistas.add((x["id"], rid))
            cand.append((x["id"], rid))
    res = []
    for pid, rid in cand:
        if sum(1 for r in res if r["nominal"]) >= n:
            break
        det = json.loads(cli.get(f"{RN_API}/processo/{pid}/detalhamento-votacao/{rid}")[0])
        sess = json.loads(cli.get(f"{RN_API}/reuniao/presenca/{rid}")[0])
        r = conferir_presenca_votacao(det, sess)
        r["processo"] = pid
        res.append(r)
    nominais = [r for r in res if r["nominal"]]
    out = {"quando": agora(), "candidatas_plenario": len(cand), "abertas": len(res), "nominais": len(nominais),
           "nominais_ok": sum(1 for r in nominais if r["ok"]),
           "casos": [{k: r[k] for k in ("processo", "reuniao", "votantes", "presentes", "ok", "igual_a_sessao",
                                        "votou_sem_presenca", "votou_com_sem_registro", "presente_sem_voto")} for r in res],
           "requisicoes": cli.requisicoes}
    gravar_json(base / "conferencias" / "presenca-votacao.json", out)
    return out


# ---------------------------------------------------------------------------------------------------------------
# RN: votos nominais de plenário
#
# Caminho (código do portal da ALRN, lido em 12/11/2026): a página do evento lista a pauta por fase com
# `processo?reuniao=<id>&faseReuniao=<1|2>` (1 = pauta do dia, 2 = expediente). Cada processo (e cada emenda dele)
# traz `resultadoVotacao`; o extrato da votação é `processo/<id>/detalhamento-votacao/<reunião>[/<emenda>]`.
# Os códigos abaixo são os enums do próprio portal; valor fora deles vira `desconhecido:<valor>`, nunca é mapeado.

RN_FASES = (1, 2)
RN_VOTO = {1: "Sim", 0: "Não", 2: "Abstenção"}                     # enum de voto do portal
RN_VOTO_SECRETO = "votou"                                          # na secreta o portal só mostra "Votou"
RN_TIPO_VOTACAO = {"A": "aberta", "S": "secreta", "O": "ostensiva", "X": "simbólica"}
# Tipos em que o portal mostra o voto de cada deputado: aberta e ostensiva (Sim/Não/Abstenção) e secreta ("Votou").
# A ostensiva sem voto por deputado é a simbólica; com voto (14 medidas, todas com o placar batendo) é nominal.
RN_NOMINAL = {"A", "S", "O"}
RN_ABERTA = {"A", "O"}
RN_RESULTADO = {"A": "Aprovado", "R": "Rejeitado"}
RN_NAO_VOTADO = {"X": "retirado de pauta", "N": "não apreciado"}


def rn_voto(v: Any) -> str:
    if isinstance(v, bool):
        return f"desconhecido:{v}"
    if isinstance(v, int) and v in RN_VOTO:
        return RN_VOTO[v]
    if v == RN_VOTO_SECRETO:
        return "Votou"
    return f"desconhecido:{v}"


def _emenda(e: dict) -> dict:
    d = e.get("documento") or {}
    em = d.get("emenda") or {}
    return {"id": em.get("id"), "numero": em.get("numero"), "ano": em.get("ano"),
            "tipo": (em.get("tipoEmenda") or {}).get("descricao"), "autoria": (em.get("iniciativa") or {}).get("descricao"),
            "ementa": texto_limpo(d.get("ementa"))}


def rn_pauta_votadas(j: dict, fase: int) -> tuple[list[dict], Counter]:
    """Itens da pauta de uma sessão com votação concluída (aprovado ou rejeitado), processo e emendas.
    Devolve também a contagem do que ficou de fora e por quê."""
    dados = j.get("dados")
    if not isinstance(dados, list):
        raise ValueError("pauta sem 'dados'")
    if j.get("total") is not None and j["total"] != len(dados):
        raise ValueError(f"pauta com {len(dados)} de {j['total']}")
    out, fora = [], Counter()
    for x in dados:
        it = rn_item(x)
        for e in [None] + list(x.get("emenda") or []):
            dono = x if e is None else e
            rv = dono.get("resultadoVotacao") or {}
            res = rv.get("resultadoVotacao")
            if res in RN_RESULTADO:
                out.append({**{k: it[k] for k in ("id", "sigla", "tipo", "numero", "ano", "processo", "ementa", "iniciativa")},
                            "emenda": _emenda(e) if e is not None else None, "fase": fase,
                            "resultado_votacao_id": rv.get("id"), "evento_votacao": (rv.get("reuniaoEvento") or {}).get("id"),
                            "abertura": rv.get("dataSituacaoAbertura"), "fechamento": rv.get("dataSituacaoFechamento"),
                            "resultado_codigo": res, "tipo_votacao_pauta": dono.get("tipoVotacao")})
            elif res is None:
                fora["sem_votacao"] += 1
            else:
                fora[RN_NAO_VOTADO.get(res, f"desconhecido:{res}")] += 1
    return out, fora


def rn_candidatas(itens: list[dict]) -> tuple[list[dict], list[dict]]:
    """Uma votação por id de resultado. O extrato é pedido por (processo, emenda): se a mesma chave tem dois
    resultados diferentes na mesma sessão, o extrato não diz de qual é -> vetada, não desempatada."""
    por_rv = {}
    for c in itens:
        por_rv.setdefault(c["resultado_votacao_id"], c)
    chave = Counter((c["id"], (c["emenda"] or {}).get("id")) for c in por_rv.values())
    ok = [c for c in por_rv.values() if chave[(c["id"], (c["emenda"] or {}).get("id"))] == 1]
    vet = [c for c in por_rv.values() if chave[(c["id"], (c["emenda"] or {}).get("id"))] > 1]
    return ok, vet


def rn_url_detalhe(c: dict, reuniao_id: int) -> str:
    u = f"{RN_API}/processo/{c['id']}/detalhamento-votacao/{reuniao_id}"
    return u + (f"/{c['emenda']['id']}" if c.get("emenda") else "")


def rn_votacao(det: dict, c: dict, reuniao: dict) -> dict:
    """Normaliza o extrato de uma votação. Levanta ValueError se o extrato for de outra sessão."""
    rid = (det.get("reuniao") or {}).get("id")
    if rid != reuniao["id"]:
        raise ValueError(f"pedi a sessão {reuniao['id']}, o extrato é da {rid}")
    vd = det.get("votacao") or {}
    votos = [{"id": str((v.get("parlamentar") or {}).get("id")), "nome": (v.get("parlamentar") or {}).get("nomeParlamentar"),
              "partido": ((v.get("parlamentar") or {}).get("partido") or {}).get("nome"), "voto": rn_voto(v.get("voto"))}
             for v in vd.get("dados") or []]
    resumo = vd.get("resumo") or {}
    pres = [{"id": str(x.get("id")), "estado": rn_estado(x.get("evento"))} for x in (det.get("presenca") or {}).get("dados") or []]
    tr = reuniao.get("tipoReuniao") or {}
    return {**c, "casa": "ALRN", "uf": "RN", "reuniao": reuniao["id"], "reuniao_numero": reuniao.get("numero"),
            "data": data_rn(reuniao.get("dataInicio")), "tipo_sessao": tr.get("nome"),
            # O extrato de emenda vem com tipoVotacao nulo (medido); aí vale o tipo que a pauta publica para a emenda
            "tipo_votacao": det.get("tipoVotacao") or c.get("tipo_votacao_pauta"),
            "tipo_votacao_fonte": "extrato" if det.get("tipoVotacao") else ("pauta" if c.get("tipo_votacao_pauta") else None),
            "tipo_votacao_extrato": det.get("tipoVotacao"), "nominal": bool(votos), "votos": votos,
            "total_publicado": vd.get("total"),
            "resumo": {"sim": resumo.get("sim"), "nao": resumo.get("nao"), "abstencao": resumo.get("abstencao")},
            "obstrucao": (det.get("obstrucao") or {}).get("total"), "presenca_extrato": pres,
            "resultado": RN_RESULTADO[c["resultado_codigo"]],
            "link": RN_EVENTO.format(id=reuniao["id"]), "link_materia": RN_PROJETO.format(id=c["id"]),
            "fonte": rn_url_detalhe(c, reuniao["id"])}


def conferir_votacao(reg: dict, presenca_sessao: list[dict] | None) -> dict:
    """Detectores de uma votação. `presenca_sessao`: registros de `reuniao/presenca/<id>` da mesma sessão
    (rn_presenca), lidos de outro endpoint. Cada chave True é um problema; `ok` é a ausência de todos."""
    votos = reg["votos"]
    ids = [v["id"] for v in votos]
    ct = Counter(v["voto"] for v in votos)
    tipo, res = reg.get("tipo_votacao"), reg.get("resumo") or {}
    soma_pub = sum(res.get(k) or 0 for k in ("sim", "nao", "abstencao"))
    r: dict = {"nominal": bool(votos), "tipo": tipo}
    r["voto_desconhecido"] = sorted({v["voto"] for v in votos if v["voto"].startswith("desconhecido:")})
    r["votante_repetido"] = sorted(i for i, n in Counter(ids).items() if n > 1)
    r["total_publicado_difere"] = reg.get("total_publicado") is not None and reg["total_publicado"] != len(votos)
    te, tp = reg.get("tipo_votacao_extrato"), reg.get("tipo_votacao_pauta")
    r["tipo_extrato_difere_da_pauta"] = bool(te and tp and te != tp)
    # tipo e forma do voto têm de concordar: voto por deputado só em aberta (Sim/Não/Abstenção) ou secreta (Votou)
    r["tipo_incoerente"] = (bool(votos) and tipo not in RN_NOMINAL) or (not votos and tipo in {"A", "S"}) \
        or (tipo in RN_ABERTA and ct.get("Votou", 0) > 0) or (tipo == "S" and any(k in ct for k in RN_VOTO.values()))
    # Votação marcada secreta cujo extrato traz Sim/Não por deputado: publicar o voto seria expor um voto secreto
    # (ou errar o tipo). Não é desempatado: fica fora do portal e é contado à parte.
    r["secreta_com_voto_aberto"] = tipo == "S" and any(k in ct for k in RN_VOTO.values())
    if votos and tipo in RN_ABERTA:
        r["placar"] = "individual"
        r["placar_difere"] = (ct.get("Sim", 0), ct.get("Não", 0), ct.get("Abstenção", 0)) != (res.get("sim"), res.get("nao"), res.get("abstencao"))
    elif votos and tipo == "S":
        r["placar"] = "total"                      # na secreta só dá para conferir quantos votaram
        r["placar_difere"] = len(votos) != soma_pub
    else:
        r["placar"] = None
        r["placar_difere"] = False
        r["placar_publicado_sem_votos"] = soma_pub > 0
    ext = {p["id"]: p["estado"] for p in reg.get("presenca_extrato") or []}
    r["votou_sem_presenca_extrato"] = sorted(i for i in set(ids) if ext.get(i) != "presente")
    if presenca_sessao is None:
        r["presenca_sessao"] = "nao_coletada"
        r["votou_sem_presenca_sessao"] = None
        r["extrato_difere_da_sessao"] = None
    else:
        ses = {p["id"]: p["estado"] for p in presenca_sessao}
        r["presenca_sessao"] = "coletada"
        r["votou_sem_presenca_sessao"] = sorted(i for i in set(ids) if ses.get(i) != "presente")
        r["votou_com_sem_registro"] = sorted(i for i in set(ids) if ses.get(i) == "sem_registro")
        r["extrato_difere_da_sessao"] = bool(ext) and ext != ses
        r["presentes_sessao"] = sum(1 for e in ses.values() if e == "presente")
        r["presente_sem_voto"] = len({i for i, e in ses.items() if e == "presente"} - set(ids)) if votos else None
    r["ok"] = not (r["voto_desconhecido"] or r["votante_repetido"] or r["total_publicado_difere"] or r["tipo_incoerente"]
                   or r["tipo_extrato_difere_da_pauta"]
                   or r["placar_difere"] or r.get("placar_publicado_sem_votos") or r["votou_sem_presenca_extrato"]
                   or r["votou_sem_presenca_sessao"] or r["extrato_difere_da_sessao"])
    return r


VETO_PORTAL = ("voto_desconhecido", "votante_repetido", "tipo_incoerente", "secreta_com_voto_aberto",
               "votou_sem_presenca_sessao", "votou_sem_presenca_extrato")


def veto_portal(c: dict) -> list[str]:
    """Por que uma votação nominal não vai ao portal (vazio = vai). Placar diferente não veta: vai marcado, como nas
    do SAPL. Sem a presença da sessão em disco também veta: a conferência presença x voto não foi feita."""
    m = [k for k in VETO_PORTAL if c.get(k)]
    if c.get("presenca_sessao") != "coletada":
        m.append("presenca_sessao_nao_coletada")
    return m


def controles_positivos(regs: list[dict], presenca: dict[int, list[dict]]) -> dict:
    """Cada detector de conferir_votacao precisa disparar num caso real adulterado de propósito. Usa a primeira
    votação aberta nominal que passou limpa; se não houver, nada é verificado (e isso é dito)."""
    base = next((r for r in regs if r["nominal"] and r["tipo_votacao"] == "A" and r["reuniao"] in presenca
                 and conferir_votacao(r, presenca[r["reuniao"]])["ok"]), None)
    if base is None:
        return {"verificado": False, "motivo": "nenhuma votação aberta nominal limpa com presença coletada"}
    sess = presenca[base["reuniao"]]
    cp = lambda: json.loads(json.dumps(base))   # noqa: E731
    out = {"verificado": True, "base": {"processo": base["id"], "reuniao": base["reuniao"], "fonte": base["fonte"]}}
    a = cp(); a["votos"][0]["voto"] = "Não" if a["votos"][0]["voto"] != "Não" else "Sim"
    out["placar_difere"] = conferir_votacao(a, sess)["placar_difere"]
    a = cp(); fora = next((p["id"] for p in sess if p["estado"] != "presente" and p["id"] not in {v["id"] for v in a["votos"]}), None)
    if fora is not None:
        a["votos"].append({"id": fora, "nome": "x", "partido": None, "voto": "Sim"}); a["resumo"]["sim"] += 1
        a["total_publicado"] = len(a["votos"])
        out["votou_sem_presenca_sessao"] = bool(conferir_votacao(a, sess)["votou_sem_presenca_sessao"])
    else:
        out["votou_sem_presenca_sessao"] = None             # sessão com todos presentes: não dá para adulterar
    a = cp(); a["presenca_extrato"] = [{**p, "estado": "sem_registro"} for p in a["presenca_extrato"]]
    out["votou_sem_presenca_extrato"] = bool(conferir_votacao(a, sess)["votou_sem_presenca_extrato"])
    out["extrato_difere_da_sessao"] = conferir_votacao(a, sess)["extrato_difere_da_sessao"]
    a = cp(); a["tipo_votacao"] = "X"
    out["tipo_incoerente"] = conferir_votacao(a, sess)["tipo_incoerente"]
    a = cp(); a["tipo_votacao_extrato"], a["tipo_votacao_pauta"] = "A", "O"
    out["tipo_extrato_difere_da_pauta"] = conferir_votacao(a, sess)["tipo_extrato_difere_da_pauta"]
    a = cp(); a["tipo_votacao"] = "S"
    out["secreta_com_voto_aberto"] = conferir_votacao(a, sess)["secreta_com_voto_aberto"] and bool(veto_portal(conferir_votacao(a, sess)))
    a = cp(); a["votos"][0]["voto"] = rn_voto(7)
    out["voto_desconhecido"] = bool(conferir_votacao(a, sess)["voto_desconhecido"])
    a = cp(); a["votos"].append(dict(a["votos"][0]))
    out["votante_repetido"] = bool(conferir_votacao(a, sess)["votante_repetido"])
    a = cp(); a["total_publicado"] = len(a["votos"]) + 1
    out["total_publicado_difere"] = conferir_votacao(a, sess)["total_publicado_difere"]
    a = cp(); a["votos"] = []
    out["placar_publicado_sem_votos"] = bool(conferir_votacao(a, sess).get("placar_publicado_sem_votos"))
    out["todos_dispararam"] = all(v for k, v in out.items() if k not in ("verificado", "base") and v is not None)
    return out


def rn_ultimas_votacoes(cli: Cliente, por_pagina: int = 300) -> list[dict]:
    """Lista de votações do portal (`processo/ultimas-votacoes`), inteira: serve só para conferir completude."""
    out, pag = [], 0
    while True:
        j = json.loads(cli.get(f"{RN_API}/processo/ultimas-votacoes?pagina={pag}&tamanhoPagina={por_pagina}")[0])
        dados = j.get("dados") or []
        out += [{"processo": x.get("id"), "reuniao": ((x.get("resultadoVotacao") or {}).get("reuniao") or {}).get("id"),
                 "resultado_votacao_id": (x.get("resultadoVotacao") or {}).get("id"),
                 "resultado": (x.get("resultadoVotacao") or {}).get("resultadoVotacao")} for x in dados]
        if not dados or len(out) >= (j.get("total") or 0):
            return out
        pag += 1


def completude(nossas: list[dict], ultimas: list[dict], sessoes: set[int]) -> dict:
    """Votação de processo (não de emenda) que o portal lista numa sessão de plenário coberta e que não veio da
    pauta dessa sessão é uma falta da coleta; o contrário mostra o que a lista do portal não traz."""
    a = {(c["id"], c["reuniao"]) for c in nossas if not c.get("emenda")}
    b = {(u["processo"], u["reuniao"]) for u in ultimas if u["reuniao"] in sessoes and u["resultado"] in RN_RESULTADO}
    out = {"lista_do_portal": len(b), "da_pauta": len(a), "na_lista_e_fora_da_pauta": sorted(b - a)[:50],
           "n_na_lista_e_fora_da_pauta": len(b - a), "n_na_pauta_e_fora_da_lista": len(a - b)}
    # controle positivo sobre o dado real: tirar da pauta uma votação que a lista tem precisa aparecer como falta
    comum = sorted(a & b)
    if comum:
        out["controle_positivo"] = len(b - (a - {comum[0]})) == len(b - a) + 1
    return out


def _presenca_disco(base: Path) -> dict[int, list[dict]]:
    out = {}
    for p in (base / "presenca").glob("*.json"):
        j = json.loads(p.read_text(encoding="utf-8"))
        out[j["reuniao"]] = j["registros"]
    return out


def rn_votos(cli: Cliente, base: Path, desde: str, prazo: float, conferir_lista: bool = True) -> dict:
    arq = base / "reunioes.json"
    reun = json.loads(arq.read_text(encoding="utf-8"))["reunioes"] if arq.exists() else rn_reunioes(cli, base, desde, dt.date.today().isoformat())
    plen = sorted((r for r in reun if (r.get("tipoReuniao") or {}).get("id") in RN_PLENARIO and r.get("situacao") == "R"
                   and (data_rn(r.get("dataInicio")) or "") >= desde), key=lambda r: r.get("dataInicio") or "", reverse=True)
    dv = base / "votos"
    rel: dict = {"sessoes": len(plen), "sessoes_lidas": 0, "novas": 0, "vetadas": 0, "fora_da_votacao": {}, "erros": {}}
    fora = Counter()
    for r in plen:
        if time.monotonic() > prazo:
            rel["parou"] = "prazo"
            break
        itens = []
        try:
            for fase in RN_FASES:
                p = dv / "pautas" / f"{r['id']}-f{fase}.json.gz"
                if p.exists():
                    j = json.loads(gzip.decompress(p.read_bytes()))
                else:
                    j = sem_pessoal(json.loads(cli.get(f"{RN_API}/processo?" + urllib.parse.urlencode({"reuniao": r["id"], "faseReuniao": fase}))[0]))
                    gravar_gz(p, json.dumps(j, ensure_ascii=False).encode())
                vs, f = rn_pauta_votadas(j, fase)
                itens += vs
                fora.update(f)
        except Bloqueio:
            raise
        except (ErroFonte, ValueError) as e:
            rel["erros"][f"pauta {r['id']}"] = str(e)[:200]
            continue
        cands, vet = rn_candidatas(itens)
        gravar_json(dv / str(r["id"]) / "pauta.json", {"reuniao": r["id"], "votadas": cands, "vetadas": vet})
        rel["vetadas"] += len(vet)
        for c in cands:
            if time.monotonic() > prazo:
                rel["parou"] = "prazo"
                break
            destino = dv / str(r["id"]) / f"{c['resultado_votacao_id']}.json"
            if destino.exists():
                continue
            try:
                corpo, _ = cli.get(rn_url_detalhe(c, r["id"]))
                bruto = sem_pessoal(json.loads(corpo))
                reg = rn_votacao(bruto, c, r)
            except Bloqueio:
                raise
            except (ErroFonte, ValueError) as e:
                rel["erros"][rn_url_detalhe(c, r["id"])] = str(e)[:200]
                if len(rel["erros"]) >= 20:
                    rel["parou"] = "erros demais"
                    break
                continue
            gravar_gz(destino.with_suffix(".bruto.json.gz"), json.dumps(bruto, ensure_ascii=False).encode())
            gravar_json(destino, {**reg, "sha256": sha256(corpo), "coletado_em": agora()})
            rel["novas"] += 1
        if rel.get("parou"):
            break
        rel["sessoes_lidas"] += 1
    rel["fora_da_votacao"] = dict(fora)
    if conferir_lista and not rel.get("parou"):
        ult = rn_ultimas_votacoes(cli)
        regs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(dv.glob("*/[0-9]*.json"))]
        rel["completude"] = completude(regs, ult, {r["id"] for r in plen})
        gravar_json(base / "conferencias" / "votos-completude.json", {"quando": agora(), **rel["completude"]})
    rel["conferencia"] = conferir_votos_disco(base)
    rel["requisicoes"] = cli.requisicoes
    rel["robots"] = cli.robots_estado
    return rel


def conferir_votos_disco(base: Path) -> dict:
    """Refaz, sem rede, todas as conferências sobre o que está em disco e grava conferencias/votos.json."""
    dv = base / "votos"
    regs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(dv.glob("*/[0-9]*.json"))]
    pres = _presenca_disco(base)
    casos = []
    for g in regs:
        c = conferir_votacao(g, pres.get(g["reuniao"]))
        casos.append({"reuniao": g["reuniao"], "processo": g["id"], "emenda": (g.get("emenda") or {}).get("id"),
                      "resultado_votacao_id": g["resultado_votacao_id"], "fonte": g["fonte"], **c})
    nom = [c for c in casos if c["nominal"]]
    simb = [c for c in casos if not c["nominal"]]
    pautas = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(dv.glob("*/pauta.json"))]
    out = {"quando": agora(), "votacoes": len(casos), "nominais": len(nom), "simbolicas": len(simb),
           "nominais_por_tipo": dict(Counter(c["tipo"] for c in nom)),
           "simbolicas_por_tipo": dict(Counter(str(c["tipo"]) for c in simb)),
           "de_emenda": sum(1 for c in casos if c["emenda"]), "vetadas_chave_ambigua": sum(len(p["vetadas"]) for p in pautas),
           "sessoes_com_pauta": len(pautas), "sessoes_com_nominal": len({c["reuniao"] for c in nom}),
           "placar_conferido_individual": sum(1 for c in nom if c["placar"] == "individual"),
           "placar_conferido_total": sum(1 for c in nom if c["placar"] == "total"),
           "placar_difere": sum(1 for c in nom if c["placar_difere"]),
           "simbolica_com_placar_publicado": sum(1 for c in simb if c.get("placar_publicado_sem_votos")),
           "nominais_com_presenca_da_sessao": sum(1 for c in nom if c["presenca_sessao"] == "coletada"),
           "votos_individuais": sum(len(g["votos"]) for g in regs),
           "votou_sem_presenca_sessao": sum(len(c["votou_sem_presenca_sessao"] or []) for c in nom),
           "votou_com_sem_registro": sum(len(c.get("votou_com_sem_registro") or []) for c in nom),
           "votou_sem_presenca_extrato": sum(len(c["votou_sem_presenca_extrato"]) for c in nom),
           "extrato_difere_da_sessao": sum(1 for c in nom if c["extrato_difere_da_sessao"]),
           "presente_sem_voto": sum(c.get("presente_sem_voto") or 0 for c in nom),
           "tipo_incoerente": sum(1 for c in casos if c["tipo_incoerente"]),
           "secreta_com_voto_aberto": sum(1 for c in casos if c["secreta_com_voto_aberto"]),
           "tipo_extrato_difere_da_pauta": sum(1 for c in casos if c["tipo_extrato_difere_da_pauta"]),
           "tipo_vindo_da_pauta": sum(1 for g in regs if g.get("tipo_votacao_fonte") == "pauta"),
           "voto_desconhecido": sum(1 for c in casos if c["voto_desconhecido"]),
           "votante_repetido": sum(1 for c in casos if c["votante_repetido"]),
           "total_publicado_difere": sum(1 for c in casos if c["total_publicado_difere"]),
           "nominais_ok": sum(1 for c in nom if c["ok"]),
           "nominais_para_o_portal": sum(1 for c in nom if not veto_portal(c)),
           "nominais_vetadas_do_portal": dict(Counter(m for c in nom for m in veto_portal(c))),
           "primeira": min((g["data"] for g in regs if g["data"]), default=None),
           "ultima": max((g["data"] for g in regs if g["data"]), default=None),
           "controles_positivos": controles_positivos(regs, pres)}
    comp = base / "conferencias" / "votos-completude.json"
    if comp.exists():
        c = json.loads(comp.read_text(encoding="utf-8"))
        out["completude"] = {k: c[k] for k in c if k != "na_lista_e_fora_da_pauta"}
    gravar_json(base / "conferencias" / "votos.json", {**out, "casos_com_problema": [c for c in casos if not c["ok"] and c["nominal"]]
                                                       + [c for c in casos if not c["ok"] and not c["nominal"]][:50]})
    return out


# ---------------------------------------------------------------------------------------------------------------
# Resumo versionado (só contagens; nenhum nome de pessoa)


def _contar_eventos(regs: list[dict]) -> dict:
    datas = [e["data"] for r in regs for e in r.get("eventos") or [] if e.get("data")]
    return {"eventos": sum(len(r.get("eventos") or []) for r in regs), "sem_evento": sum(1 for r in regs if not r.get("eventos")),
            "eventos_sem_data": sum(1 for r in regs for e in r.get("eventos") or [] if not e.get("data")),
            "eventos_desde_2025": sum(1 for d in datas if d >= "2025-01-01"),
            "primeiro_evento": min(datas) if datas else None, "ultimo_evento": max(datas) if datas else None}


def resumo_pe(base: Path) -> dict:
    itens = json.loads((base / "itens.json").read_text(encoding="utf-8")) if (base / "itens.json").exists() else {"itens": []}
    listadas = Counter((i["tipo_endpoint"], i["ano"]) for i in itens["itens"])
    regs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((base / "proposicoes").glob("*/*/*.json"))]
    det = Counter((r["tipo_endpoint"], r["ano"]) for r in regs)
    por = {}
    for (t, a), n in sorted(listadas.items()):
        por.setdefault(t, {})[a] = {"listadas": n, "com_tramitacao": det.get((t, a), 0)}
    return {"casa": "ALEPE", "fonte": PE_API, "listadas": sum(listadas.values()), "com_tramitacao": len(regs),
            "por_tipo_ano": por, "ambiguas": itens.get("ambiguas", []), **_contar_eventos(regs)}


def resumo_rn(base: Path) -> dict:
    itens = json.loads((base / "itens.json").read_text(encoding="utf-8")) if (base / "itens.json").exists() else {"itens": [], "info": {}}
    regs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((base / "processos").glob("*.json"))]
    listadas = Counter(i["sigla"] or "(sem sigla)" for i in itens["itens"])
    det = Counter(r["sigla"] or "(sem sigla)" for r in regs)
    pres = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((base / "presenca").glob("*.json"))]
    est = Counter()
    for p in pres:
        est.update(p["contagem"])
    conf = base / "conferencias" / "presenca-votacao.json"
    c = json.loads(conf.read_text(encoding="utf-8")) if conf.exists() else None
    cv = base / "conferencias" / "votos.json"
    votos = json.loads(cv.read_text(encoding="utf-8")) if cv.exists() else None
    if votos:
        votos = {k: v for k, v in votos.items() if k != "casos_com_problema"}
    return {"casa": "ALRN", "fonte": RN_API, "desde": itens.get("desde"), "lista": itens.get("info"),
            "listadas": sum(listadas.values()), "com_tramitacao": len(regs),
            "por_sigla": {s: {"listadas": n, "com_tramitacao": det.get(s, 0)} for s, n in listadas.most_common()},
            **_contar_eventos(regs),
            "eventos_com_link_dle": sum(1 for r in regs for e in r["eventos"] if e["link_tipo"] == "DLE"),
            "presenca": {"sessoes_plenario": len(pres), "registros": sum(est.values()), "por_estado": dict(est),
                         "primeira": min((p["data"] for p in pres if p["data"]), default=None),
                         "ultima": max((p["data"] for p in pres if p["data"]), default=None),
                         "sessoes_com_24": sum(1 for p in pres if len(p["registros"]) == 24),
                         "semantica": "presente = evento.chave 'presenca'; ausencia_justificada = 'ausencia-justificada'; "
                                      "sem_registro = evento null (não é chamado de falta aqui)",
                         "conferencia_votacao": ({k: c[k] for k in ("quando", "nominais", "nominais_ok")} if c else None)},
            "votos": votos}


def atualizar_resumo(execucao: tuple[str, str, dict] | None = None, dir_: Path = DIR) -> dict:
    caminho = dir_ / "resumo-api.json"
    r = json.loads(caminho.read_text(encoding="utf-8")) if caminho.exists() else {}
    r["gerado_em"] = agora()
    r["PE"] = {**resumo_pe(dir_ / "PE"),
               "presenca": {"estado": "pendente: publicada em HTML, leitor fica para depois",
                            "indice": PE_REUNIOES, "pagina": PE_FREQUENCIA,
                            "blocos": ["DEPUTADOS FALTOSOS", "Deputados em Missão Autorizada", "Deputados Licenciados",
                                       "Deputados Presentes"]},
               "execucoes": (r.get("PE") or {}).get("execucoes", {})}
    r["RN"] = {**resumo_rn(dir_ / "RN"), "execucoes": (r.get("RN") or {}).get("execucoes", {})}
    if execucao:
        uf, cmd, rel = execucao
        # "casos" (ids por votação) fica só no acervo, em RN/conferencias/; o resumo versionado leva contagens
        r[uf]["execucoes"][cmd] = {"quando": agora(), **{k: v for k, v in rel.items() if k != "casos"}}
    antes = json.loads(caminho.read_text(encoding="utf-8")) if caminho.exists() else None
    sem_data = lambda x: {k: v for k, v in (x or {}).items() if k != "gerado_em"}
    if antes is None or sem_data(antes) != sem_data(r):   # só gerado_em novo deixaria a árvore suja à toa
        gravar_json(caminho, r)
    return r


# ---------------------------------------------------------------------------------------------------------------


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="casa", required=True)
    pe = sub.add_parser("pe").add_subparsers(dest="cmd", required=True)
    p1 = pe.add_parser("proposicoes")
    p1.add_argument("--desde", type=int, default=2025)
    p1.add_argument("--tipos", default=",".join(PE_TIPOS))
    p1.add_argument("--minutos", type=float, default=60)
    pe.add_parser("presenca")
    rn = sub.add_parser("rn").add_subparsers(dest="cmd", required=True)
    r1 = rn.add_parser("proposicoes")
    r1.add_argument("--desde", default="2025-01-01")
    r1.add_argument("--minutos", type=float, default=60)
    r2 = rn.add_parser("presenca")
    r2.add_argument("--desde", default="2025-01-01")
    r2.add_argument("--minutos", type=float, default=60)
    r3 = rn.add_parser("conferir-presenca")
    r3.add_argument("--n", type=int, default=6)
    r4 = rn.add_parser("votos")
    r4.add_argument("--desde", default="2025-01-01")
    r4.add_argument("--minutos", type=float, default=60)
    r4.add_argument("--sem-lista", action="store_true", help="não confere a completude contra ultimas-votacoes")
    rn.add_parser("conferir-votos")
    sub.add_parser("resumo")
    sub_dir = ap.add_argument_group()
    sub_dir.add_argument("--pasta", default=str(DIR))
    a = ap.parse_args(argv)
    dir_ = Path(a.pasta)

    if a.casa == "resumo":
        atualizar_resumo(None, dir_)
        print(json.dumps({"resumo": str(dir_ / "resumo-api.json")}, ensure_ascii=False))
        return 0
    uf = a.casa.upper()
    if uf == "RN" and a.cmd == "conferir-votos":
        rel = conferir_votos_disco(dir_ / "RN")
        atualizar_resumo((uf, a.cmd, rel), dir_)
        print(json.dumps({k: v for k, v in rel.items() if k != "controles_positivos"}, ensure_ascii=False)[:2000])
        return 0
    if uf == "PE" and a.cmd == "presenca":
        rel = {"estado": "pendente: HTML", "indice": PE_REUNIOES, "pagina": PE_FREQUENCIA, "requisicoes": 0}
        atualizar_resumo((uf, "presenca", rel), dir_)
        print(json.dumps(rel, ensure_ascii=False))
        return 0
    prazo = time.monotonic() + getattr(a, "minutos", 10) * 60
    base = dir_ / uf
    cli = Cliente("dadosabertos.alepe.pe.gov.br" if uf == "PE" else "api-transparencialegislativa.al.rn.leg.br")
    try:
        if uf == "PE":
            rel = pe_proposicoes(cli, base, a.desde, tuple(t for t in a.tipos.split(",") if t), prazo)
        elif a.cmd == "proposicoes":
            rel = rn_proposicoes(cli, base, a.desde, prazo)
        elif a.cmd == "presenca":
            rel = rn_presencas(cli, base, a.desde, prazo)
        elif a.cmd == "votos":
            rel = rn_votos(cli, base, a.desde, prazo, conferir_lista=not a.sem_lista)
        else:
            rel = rn_conferir(cli, base, a.n)
    except Bloqueio as e:
        rel = {"bloqueio": str(e)[:300], "requisicoes": cli.requisicoes}
    except ErroFonte as e:
        rel = {"erro": str(e)[:300], "requisicoes": cli.requisicoes}
    atualizar_resumo((uf, a.cmd, rel), dir_)
    print(json.dumps({uf: {a.cmd: {k: v for k, v in rel.items() if k not in ("casos",)}}}, ensure_ascii=False)[:2000])
    return 1 if "bloqueio" in rel or "erro" in rel else 0


if __name__ == "__main__":
    raise SystemExit(main())
