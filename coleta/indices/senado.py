#!/usr/bin/env python3
"""Índices de pessoa do Senado Federal: presença, autoria, relatoria e votos de cada senador na legislatura.

Uso:
  senado.py coletar --cache DIR [--minutos 240] [--desde 2025-02-01] [--ate AAAA-MM-DD]   (legis.senado.leg.br)
  senado.py missoes --cache DIR [--minutos 45]                                             (www25.senado.leg.br, 10 s)
  senado.py montar  --cache DIR --saida senado.json [--desde ...] [--ate ...] [--sem-rede]
  senado.py tudo    --cache DIR --saida senado.json [--minutos ...]     (coleta e depois monta)
  (--cadastro dados/cadastros/senado.json por padrão; --ate padrão = ontem)

Fontes (todas oficiais do Senado; uma requisição por vez, 1 s entre elas; o robots.txt de legis.senado.leg.br
responde 403, o que pela RFC 9309 equivale a "sem regras", e a API pede no máximo 10 req/s):
  pessoas      /dadosabertos/senador/lista/legislatura/57?exercicio=S, /senador/{c}/mandatos (exercícios),
               /senador/{c}/licencas (licenças e missões oficiais)
  sessões      /dadosabertos/plenario/agenda/mes/{AAAAMM01} (sessões deliberativas realizadas no Plenário do SF)
  presença     Diário do Senado Federal (DSF), seção "REGISTRO DE COMPARECIMENTO" de cada sessão deliberativa:
               /diarios/resources/calendario-html (DSF por data de sessão) -> /diarios/ver/{cod} (paginação e sumário)
               -> /diarios/BuscaPaginasDiario?codDiario=..&paginaInicial=..&paginaFinal=..&download=true (páginas)
  votos        /dadosabertos/votacao?dataInicio=..&dataFim=.. (um mês por consulta)
  relatoria    /dadosabertos/processo/relatoria?codigoParlamentar={c} (histórico completo; o filtro por data da
               própria API devolve subconjunto, ver regras) -- substituto oficial do /senador/{c}/relatorias depreciado
  autoria      /dadosabertos/processo?codigoParlamentarAutor={c} -- substituto oficial do /senador/{c}/autorias
  missões      www25.senado.leg.br/web/senadores/senador/-/perfil/{c}, tabela "Missões no Exterior" (robots.txt permite;
               Crawl-delay 10 s respeitado; só a tabela vai para o cache)

O cache guarda só o necessário: JSON da API como veio, e dos PDFs do DSF apenas o texto (pdftotext -layout).
Coleta retomável: o que está no cache não é pedido de novo, salvo o que tem validade curta (Cliente.vencido): agenda do
Plenário, calendário do DSF e votações do mês corrente e do anterior, mandatos, licenças, lista da legislatura, missões
e as listas de autoria e relatoria de cada senador valem 24 h; meses fechados e detalhe de processo ficam. Sem rede
(--sem-rede ou pedido que falhou), o vencido é usado e listado em medicoes.cache. Nada de dado pessoal sai no JSON final.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis import rede  # noqa: E402

API = "https://legis.senado.leg.br/dadosabertos"
DIARIOS = "https://legis.senado.leg.br/diarios"
PERFIL = "https://www25.senado.leg.br/web/senadores/senador/-/perfil/{c}"   # robots.txt: permitido; Crawl-delay: 10
PAUSA_WWW25 = 10.0
UA = rede.agente()
PAUSA = 1.0
INICIO_LEG57 = "2023-02-01"
UFS = ("AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO").split()

# códigos de comparecimento nas votações nominais (tabela oficial /plenario/lista/tiposComparecimento e página da votação)
VOTO = {"Sim", "Não", "Abstenção"}
VOTO_SECRETO = {"Votou"}
PRESENTE_SEM_VOTO = {"P-NRV", "P-OD", "Presidente (art. 51 RISF)"}
JUST_LICENCA = {"LS", "LP", "LG", "LAP"}
JUST_MISSAO = {"AP", "MIS", "MERC"}          # atividade parlamentar (art. 13), missão (art. 40), Parlamento do Mercosul
JUST_OUTRA = {"NA"}                          # "Dispositivo não citado" (ausência registrada com justificativa)
AUSENTE = {"NCom"}


class Prazo(Exception):
    pass


# ----------------------------------------------------------------------------- cliente

VALIDADE_CURTA = 24 * 3600      # segundos
# chaves que mudam enquanto o período está aberto: sempre de validade curta
RX_CURTA = re.compile(r"^(api_senador/|api_processo_codigoParlamentarAutor=|api_processo/relatoria_codigoParlamentar=|perfil_)")
# chaves por mês: curtas só no mês corrente e no anterior; mês fechado fica para sempre
RX_MES = re.compile(r"^(?:api_plenario/agenda/mes/(\d{4})(\d{2})|cal_(\d{4})(\d{2})$|api_votacao_dataInicio=(\d{4})-(\d{2}))")


class Cliente:
    def __init__(self, cache: Path, minutos: float | None = None, pausa: float = PAUSA, rede: bool = True,
                 hoje: dt.date | None = None):
        self.hoje = hoje or dt.date.today()
        self.vencidos_usados: list[str] = []
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.fim = time.time() + minutos * 60 if minutos else None
        self.pausa = pausa
        self.rede = rede
        self.n_rede = 0
        self.falhas: list[dict] = []
        self._ultimo = 0.0

    def _arq(self, chave: str, ext: str) -> Path:
        limpo = re.sub(r"[^A-Za-z0-9._-]+", "_", chave)[:150]
        h = hashlib.sha1(chave.encode()).hexdigest()[:10]
        sub = self.cache / limpo.split("_", 1)[0]
        sub.mkdir(parents=True, exist_ok=True)
        return sub / f"{limpo}.{h}.{ext}"

    def tem(self, chave: str, ext: str) -> bool:
        return self._arq(chave, ext).exists()

    def validade(self, chave: str) -> float | None:
        """Segundos de validade do arquivo em cache (None = para sempre)."""
        if RX_CURTA.match(chave):
            return VALIDADE_CURTA
        m = RX_MES.match(chave)
        if m:
            a, ms = [int(x) for x in m.groups() if x is not None][:2]
            h = self.hoje
            anterior = (h.year - 1, 12) if h.month == 1 else (h.year, h.month - 1)
            return VALIDADE_CURTA if (a, ms) >= anterior else None
        return None

    def vencido(self, chave: str, ext: str = "json") -> bool:
        a = self._arq(chave, ext)
        v = self.validade(chave)
        return a.exists() and v is not None and time.time() - a.stat().st_mtime > v

    def _baixar_ou_vencido(self, url: str, chave: str, ext: str, accept: str = "application/json") -> bytes | str:
        """Baixa; se a rede falhar e houver cópia vencida, usa a cópia (str) e registra em vencidos_usados."""
        try:
            return self._baixar(url, accept=accept)
        except Prazo:
            raise
        except Exception:  # noqa: BLE001
            a = self._arq(chave, ext)
            if a.exists():
                self.vencidos_usados.append(chave)
                return a.read_text(encoding="utf-8")
            raise

    def _do_cache(self, chave: str, ext: str) -> str | None:
        """Texto do cache, ou None se precisa pedir à rede. Sem rede, o vencido serve e fica registrado."""
        a = self._arq(chave, ext)
        if not a.exists():
            return None
        if self.vencido(chave, ext):
            if self.rede:
                return None
            self.vencidos_usados.append(chave)
        return a.read_text(encoding="utf-8")

    def _baixar(self, url: str, accept: str = "application/json", tent: int = 4) -> bytes:
        if not self.rede:
            raise FileNotFoundError(url)
        if self.fim and time.time() > self.fim:
            raise Prazo(url)
        for t in range(tent):
            espera = self.pausa - (time.time() - self._ultimo)
            if espera > 0:
                time.sleep(espera)
            rede.conferir(url)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
                with urllib.request.urlopen(req, timeout=120) as r:
                    b = r.read()
                self._ultimo = time.time()
                self.n_rede += 1
                return b
            except urllib.error.HTTPError as e:
                self._ultimo = time.time()
                if e.code in (401, 403, 429):
                    raise rede.parar(url, e.code, e.headers) from None
                if e.code in (400, 404) or t == tent - 1:
                    raise
                time.sleep(10 * (t + 1))
            except Exception:  # noqa: BLE001
                self._ultimo = time.time()
                if t == tent - 1:
                    raise
                time.sleep(10 * (t + 1))
        raise RuntimeError(url)

    def json(self, caminho: str, **params):
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{API}/{caminho}" + (f"?{q}" if q else "")
        chave = "api_" + caminho + ("_" + q if q else "")
        a = self._arq(chave, "json")
        t = self._do_cache(chave, "json")
        if t is not None:
            return json.loads(t)
        b = self._baixar_ou_vencido(url, chave, "json")
        if isinstance(b, str):
            return json.loads(b)
        j = json.loads(b)
        a.write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
        return j

    def texto(self, url: str, chave: str, conv=None) -> str:
        """Baixa url e guarda só o texto (conv transforma os bytes em texto)."""
        a = self._arq(chave, "txt")
        t = self._do_cache(chave, "txt")
        if t is not None:
            return t
        b = self._baixar_ou_vencido(url, chave, "txt", accept="*/*")
        if isinstance(b, str):
            return b
        t = conv(b) if conv else b.decode("utf-8", "replace")
        a.write_text(t, encoding="utf-8")
        return t


def pdf_para_texto(b: bytes) -> str:
    if not b.startswith(b"%PDF"):
        raise ValueError("resposta não é PDF")
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.pdf"
        p.write_bytes(b)
        r = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, timeout=120)
        if r.returncode != 0:
            raise ValueError("pdftotext falhou: " + r.stderr.decode()[:200])
        return r.stdout.decode("utf-8", "replace")


def lista(x):
    return x if isinstance(x, list) else ([x] if x else [])


def meses(desde: str, ate: str):
    a = dt.date.fromisoformat(desde[:8] + "01")
    f = dt.date.fromisoformat(ate)
    while a <= f:
        yield a
        a = (a.replace(day=28) + dt.timedelta(days=4)).replace(day=1)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(senadora?|sen|dra?|prof|professora?|delegad[oa]|coronel|cel)\b\.?", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# ----------------------------------------------------------------------------- pessoas

def pessoas_da_legislatura(cli: Cliente) -> dict:
    j = cli.json("senador/lista/legislatura/57", exercicio="S")
    out = {}
    for p in lista(j["ListaParlamentarLegislatura"]["Parlamentares"]["Parlamentar"]):
        i = p["IdentificacaoParlamentar"]
        ufs = {m.get("UfParlamentar") for m in lista((p.get("Mandatos") or {}).get("Mandato"))}
        out[str(i["CodigoParlamentar"])] = {"nome": i["NomeParlamentar"], "ufs": sorted(u for u in ufs if u)}
    return out


def exercicios(cli: Cliente, c: str) -> list[dict]:
    j = cli.json(f"senador/{c}/mandatos")
    par = (j.get("MandatoParlamentar") or {}).get("Parlamentar") or {}
    ex = []
    for m in lista((par.get("Mandatos") or {}).get("Mandato")):
        fim_m = ((m.get("SegundaLegislaturaDoMandato") or {}).get("DataFim")
                 or (m.get("PrimeiraLegislaturaDoMandato") or {}).get("DataFim"))
        for e in lista((m.get("Exercicios") or {}).get("Exercicio")):
            ex.append({"uf": m.get("UfParlamentar"), "inicio": e.get("DataInicio"), "fim": e.get("DataFim"),
                       "causa": e.get("DescricaoCausaAfastamento") or e.get("SiglaCausaAfastamento"),
                       "participacao": m.get("DescricaoParticipacao"), "fim_mandato": fim_m})
    return ex


def licencas(cli: Cliente, c: str) -> list[dict]:
    j = cli.json(f"senador/{c}/licencas", dataInicio=INICIO_LEG57.replace("-", ""))
    par = (j.get("LicencaParlamentar") or {}).get("Parlamentar") or {}
    out = []
    for l in lista((par.get("Licencas") or {}).get("Licenca")):
        out.append({"inicio": l.get("DataInicio"), "fim": l.get("DataFim") or l.get("DataInicio"),
                    "sigla": l.get("SiglaTipoAfastamento"), "desc": l.get("DescricaoTipoAfastamento")})
    return out


def tipo_licenca(sigla: str | None, desc: str | None) -> str:
    s = f"{sigla or ''} {desc or ''}".upper()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    if any(k in s for k in ("ATIVIDADE_PARLAMENTAR", "MISSAO", "REPRESENTACAO", "MERCOSUL")):
        return "missao"
    return "licenca"


def ex_sessao(ex: list[dict], s: dict) -> dict | None:
    """Exercício em qualquer dia da sessão (sessão reaberta em outro dia conta para quem estava em exercício num deles)."""
    for d in reversed(s.get("datas") or [s["data"]]):
        e = em_exercicio(ex, d)
        if e:
            return e
    return None


CADEIRAS_POR_UF = 3


def resolver_troca_de_cadeira(cands: dict[str, dict], s: dict, EX: dict[str, list[dict]], consta: set[str]
                              ) -> tuple[dict[str, dict], list[dict]]:
    """Troca de titular no meio da sessão. No dia em que a cadeira troca de dono, a API fecha um exercício e abre o outro na mesma data, e os dois
    parecem em exercício. Numa UF com mais de 3 em exercício na sessão, os que têm início ou fim de exercício entre o
    primeiro e o último dia dela são 'contestados': fica quem consta do registro de comparecimento ou da lista nominal da
    sessão; se nenhum contestado consta, fica quem tem exercício começando ou seguindo depois do dia da sessão, e sai
    aquele cujo exercício termina nela. Quem sai não entra no denominador dessa sessão (nem como falta).
    cands: código -> exercício (ex_sessao). Devolve (em exercício, retirados)."""
    d0, d1 = min(s.get("datas") or [s["data"]]), max(s.get("datas") or [s["data"]])
    por_uf = defaultdict(list)
    for c, e in cands.items():
        por_uf[e["uf"]].append(c)
    em = dict(cands)
    retirados = []
    for uf, cs in sorted(por_uf.items()):
        if len(cs) <= CADEIRAS_POR_UF:
            continue
        cont = [c for c in cs if any((e["inicio"] and d0 <= e["inicio"] <= d1) or (e["fim"] and d0 <= e["fim"] <= d1)
                                     for e in EX.get(c, []))]
        if any(c in consta for c in cont):
            sai = [c for c in cont if c not in consta]
            motivo = "outro ocupante da cadeira consta do registro ou da lista nominal"
        else:
            def ex_d(c):
                return em_exercicio(EX.get(c, []), s["data"]) or {}
            comeca = [c for c in cont if ex_d(c).get("inicio") == s["data"]]
            # sai quem não está em exercício no dia do registro ou tem o exercício terminando nele, desde que outro
            # contestado comece nesse dia
            sai = [c for c in cont if c not in comeca and (not ex_d(c) or ex_d(c).get("fim") == s["data"])] if comeca else []
            motivo = "exercício termina no dia da sessão e outro começa; nenhum dos dois consta"
        for c in sai:
            em.pop(c, None)
            retirados.append({"sessao": s["codigo"], "data": s["data"], "uf": uf, "senador": c, "motivo": motivo})
    return em, retirados


def em_exercicio(ex: list[dict], dia: str) -> dict | None:
    for e in ex:
        if e["inicio"] and e["inicio"] <= dia and (not e["fim"] or dia <= e["fim"]):
            return e
    return None


def parse_missoes(html_txt: str) -> list[dict]:
    """Tabela 'Missões no Exterior' da página oficial do senador: [{inicio, fim, documento, evento}]."""
    i = html_txt.find('id="missoes"')
    if i < 0:
        return []
    j = html_txt.find("</table>", i)
    out = []
    for tr in re.findall(r"(?s)<tr>(.*?)</tr>", html_txt[i:j]):
        tds = re.findall(r"(?s)<td>(.*?)</td>", tr)
        if len(tds) < 3:
            continue
        datas = re.findall(r"(\d{2})/(\d{2})/(\d{4})", tds[1])
        if not datas:
            continue
        iso = [f"{a}-{m}-{d}" for d, m, a in datas]
        doc = re.sub(r"<[^>]+>", " ", tds[2])
        ev = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tds[0])).strip()
        out.append({"inicio": iso[0], "fim": iso[-1], "documento": re.sub(r"\s+", " ", doc).strip(), "evento": ev[:160]})
    return out


def missoes_exterior(cli_www25: "Cliente", c: str) -> list[dict]:
    def conv(b: bytes) -> str:
        return json.dumps(parse_missoes(b.decode("utf-8", "replace")), ensure_ascii=False)
    return json.loads(cli_www25.texto(PERFIL.format(c=c), f"perfil_{c}_missoes", conv))


# ----------------------------------------------------------------------------- sessões (agenda)

def sessoes_deliberativas(cli: Cliente, desde: str, ate: str) -> list[dict]:
    out = []
    for m in meses(desde, ate):
        j = cli.json(f"plenario/agenda/mes/{m.strftime('%Y%m%d')}")
        for s in lista(((j.get("AgendaPlenario") or {}).get("Sessoes") or {}).get("Sessao")):
            tipo = (s.get("TipoSessao") or "").strip().upper()
            if s.get("Casa") != "SF" or not e_deliberativa(tipo):
                continue
            if (s.get("Realizada") or {}).get("Status") != "Sim":
                continue
            if not (desde <= s["Data"] <= ate):
                continue
            num = re.match(r"\s*(\d+)", s.get("NumeroSessao") or "")
            out.append({"codigo": str(s["CodigoSessao"]), "data": s["Data"], "numero": int(num.group(1)) if num else None,
                        "tipo": tipo.title(), "presenca": s.get("DescricaoTipoPresenca")})
    # a agenda do mês pode repetir sessão; único por código
    # a agenda pode repetir sessão (mesmo código) e lista uma sessão reaberta em outro dia com código novo e o mesmo
    # número (ex.: 120ª de 2026, aberta em 01/09 e reaberta em 02 e 03/09): é uma sessão só, datada do último dia
    por_cod = {s["codigo"]: s for s in out}
    grupos = defaultdict(list)
    for s in por_cod.values():
        grupos[(s["data"][:4], s["numero"], s["tipo"])].append(s)
    res = []
    for g in grupos.values():
        g.sort(key=lambda s: s["data"])
        u = dict(g[-1])
        u["datas"] = [s["data"] for s in g]
        u["codigos"] = [s["codigo"] for s in g]
        res.append(u)
    return sorted(res, key=lambda s: (s["data"], s["numero"] or 0))


def e_deliberativa(tipo: str | None) -> bool:
    t = unicodedata.normalize("NFKD", (tipo or "")).encode("ascii", "ignore").decode().upper()
    return "DELIBERATIVA" in t and "NAO DELIBERATIVA" not in t


# ----------------------------------------------------------------------------- DSF: registro de comparecimento

def diarios_do_mes(cli: Cliente, m: dt.date) -> dict[str, list[str]]:
    """{dia da sessão: [códigos de diário]} pelo calendário oficial do DSF (tipo=1: data da sessão)."""
    url = f"{DIARIOS}/resources/calendario-html?mes={m.month}&ano={m.year}&veiculo=1&tipo=1"
    t = cli.texto(url, f"cal_{m.year}{m.month:02d}")
    out = {}
    for td in re.findall(r"(?s)<td[^>]*>(.*?)</td>", t):
        ids = re.findall(r"/diarios/ver/(\d+)", td)
        dia = re.search(r">\s*(\d{1,2})\s*<", td)
        if ids and dia:
            out[f"{m.year}-{m.month:02d}-{int(dia.group(1)):02d}"] = ids
    return out


def meta_diario(cli: Cliente, cod: str) -> dict:
    def conv(b: bytes) -> str:
        t = b.decode("utf-8", "replace")
        m = re.search(r"var diario = (\{.*?\});\s*</script>", t, re.S)
        if not m:
            raise ValueError("sem 'var diario' na página do diário")
        return m.group(1)
    return json.loads(cli.texto(f"{DIARIOS}/ver/{cod}", f"dsfmeta_{cod}", conv))


def paginas(cli: Cliente, cod: str, ini: int, fim: int) -> str:
    url = f"{DIARIOS}/BuscaPaginasDiario?codDiario={cod}&paginaInicial={ini}&paginaFinal={fim}&download=true"
    return cli.texto(url, f"dsfpag_{cod}_{ini}_{fim}", pdf_para_texto)


RX_SUM_RC = re.compile(r"REGISTRO DE COMPARECIMENTO(?: E VOTOS?)?[ .\u2026]*?(\d+)\s*$", re.M)


def paginas_registro_no_sumario(sumario: str) -> list[int]:
    return sorted({int(x) for x in RX_SUM_RC.findall(sumario)})


# ----------------------------------------------------------------------------- DSF: requerimentos de licença deferidos
# O Senado publica no DSF (Parte III, "REQUERIMENTOS DE LICENÇA") a tabela "Requerimentos de Licença Deferidos
# Pela Mesa. Total: N" com número do REQ (Comissão Diretora), senador, fundamento, período e descrição. Parte desses
# afastamentos não aparece em /senador/{c}/licencas.

RX_SUM_LIC = re.compile(r"REQUERIMENTOS DE LICEN[CÇ]A[ .\u2026]*?(\d+)\s*$", re.M)
RX_DATA_BR = re.compile(r"\d{2}/\d{2}/\d{4}")
RX_PERIODO_LIC = re.compile(r"(?:De\s+)?\d{2}/\d{2}/\d{4}(?:\s*(?:a|e|,)\s*\d{2}/\d{2}/\d{4})*")
RX_REQ_LIC = re.compile(r"REQ\s*n[ºo°]\s*(\d+)\s*/\s*(\d{4})")
RX_ART = re.compile(r"Art\.\s*(\d+)")


def paginas_licenca_no_sumario(sumario: str) -> list[int]:
    return sorted({int(x) for x in RX_SUM_LIC.findall(sumario)})


def _iso_br(d: str) -> str:
    dd, mm, aa = d.split("/")
    return f"{aa}-{mm}-{dd}"


def _dias_entre(a: str, b: str) -> list[str]:
    x, y = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    return [(x + dt.timedelta(days=i)).isoformat() for i in range((y - x).days + 1)] if y >= x else [a]


RX_TABELA_LIC = re.compile(r"Requerimentos de (?:Licen[çc]a Deferidos[^\n]*?|Miss[ãa]o sem [ÔO]nus[^\n]*?)Total:\s*(\d+)", re.I)
RX_REQ_SO = re.compile(r"REQ\s*n[ºo°]\s*$")
RX_NUM_REQ = re.compile(r"^\s*(\d{2,5})\s*/\s*(\d{4})")


def _mediana(xs: list[int], padrao: int) -> int:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else padrao


def _parse_tabela_lic(L: list[str]) -> list[dict]:
    arts = [m.start() for ln in L for m in re.finditer(r"Art\.", ln) if m.start() < 70]
    c_art = _mediana(arts, 45)
    # números de REQ: "REQ nº 123/2099" numa linha, ou "REQ nº" e o número na linha seguinte
    toks = []
    for k, ln in enumerate(L):
        for m in RX_REQ_LIC.finditer(ln[:c_art]):
            toks.append((k, f"REQ {int(m.group(1))}/{m.group(2)} - CDIR"))
        if RX_REQ_SO.search(ln[:c_art].rstrip()):
            for k2 in (k + 1, k + 2):
                if k2 < len(L):
                    mm = RX_NUM_REQ.match(L[k2][:c_art])
                    if mm:
                        toks.append((k, f"REQ {int(mm.group(1))}/{mm.group(2)} - CDIR"))
                        break
    linhas = []
    for k, ln in enumerate(L):
        m = RX_PERIODO_LIC.search(ln, c_art - 5 if c_art > 5 else 0)
        if not m or m.start() >= 80 or "DIÁRIO DO SENADO" in ln or "Total:" in ln:
            continue
        per = m.group(0)
        resto = ln[m.end():m.end() + 4]
        if re.match(r"De\s", per) and len(RX_DATA_BR.findall(per)) == 1 and re.match(r"\s*a\s*$", resto + " ") is not None \
                and k + 1 < len(L):
            m2 = RX_DATA_BR.search(L[k + 1], max(0, m.start() - 6))
            if m2 and m2.start() < 80:
                per = per + " a " + m2.group(0)

        def nome_em(l2: str) -> str:
            seg = RX_REQ_LIC.sub(" ", l2[:c_art])
            seg = re.sub(r"REQ\s*n[ºo°]|\d{2,5}\s*/\s*\d{4}", " ", seg)
            # pedaços da coluna Dispositivo que invadem a do nome quando o leiaute desloca ("Art", "do R")
            seg = re.sub(r"\bArt\b\.?|\bdo R(?:ISF)?(?![\wÀ-ÿ])", " ", seg)
            seg = re.sub(r"\s+", " ", seg).strip()
            return seg if seg and not re.search(r"\d|Art\.|RISF", seg) else ""
        partes = [nome_em(L[k - 1]) if k else "", nome_em(ln), nome_em(L[k + 1]) if k + 1 < len(L) else ""]
        nome = " ".join(x for x in partes if x)
        datas = [_iso_br(x) for x in RX_DATA_BR.findall(per)]
        dias = _dias_entre(datas[0], datas[1]) if re.match(r"De\s", per) and len(datas) == 2 else datas
        jan = " ".join(x[c_art - 2:c_art + 14] for x in L[max(0, k - 1):k + 2])
        na = [int(a) for a in RX_ART.findall(jan)]
        tipo = "licenca" if 43 in na else ("missao" if na and set(na) <= {13, 40} else tipo_licenca(None, " ".join(L[max(0, k - 1):k + 2])))
        linhas.append({"req": None, "nome": nome, "dias": dias, "tipo": tipo, "_k": k})
    # cada número vai para a linha mais próxima; empate entre linhas do mesmo senador vale para as duas
    for t, req in toks:
        if not linhas:
            break
        dmin = min(abs(x["_k"] - t) for x in linhas)
        alvo = [x for x in linhas if abs(x["_k"] - t) == dmin]
        if len({norm(x["nome"]) for x in alvo}) == 1:
            for x in alvo:
                x["req"] = x["req"] or req
    # linha sem número: a célula do REQ é a da linha vizinha do mesmo senador
    mudou = True
    while mudou:
        mudou = False
        for a, b in zip(linhas, linhas[1:]):
            if norm(a["nome"]) == norm(b["nome"]) and bool(a["req"]) != bool(b["req"]):
                a["req"] = b["req"] = a["req"] or b["req"]
                mudou = True
    for x in linhas:
        x.pop("_k")
    return linhas


def parse_deferidos(texto: str) -> tuple[list[dict], int | None]:
    """Linhas das tabelas 'Requerimentos de Licença Deferidos Pela Mesa' e 'Requerimentos de Missão sem Ônus' (texto de
    pdftotext -layout) e a soma dos 'Total: N' impressos. Cada linha: req ('REQ n/aaaa - CDIR'; a célula do número pode
    cobrir várias linhas do mesmo senador), nome, dias (datas ISO; 'De x a y' expandido) e tipo (pelo fundamento:
    art. 43 = licenca; arts. 13 e 40 = missao). O texto dos requerimentos que vem depois da tabela não é lido."""
    ms = list(RX_TABELA_LIC.finditer(texto))
    if not ms:
        return [], None
    fim_geral = texto.find("REQUERIMENTO Nº", ms[0].start())
    out, total = [], 0
    for a, b in zip(ms, ms[1:] + [None]):
        fim = b.start() if b else (fim_geral if fim_geral > 0 else len(texto))
        if fim_geral > 0:
            fim = min(fim, fim_geral) if fim_geral > a.start() else fim
        total += int(a.group(1))
        out += _parse_tabela_lic(texto[a.end():fim].splitlines())
    return out, total


def ligar_deferidos(linhas: list[dict], idx_req: dict[str, set[str]], nomes: dict[str, str], prova: str
                    ) -> tuple[dict[str, list[dict]], list[dict]]:
    """Liga cada linha ao senador pelo número do REQ (o /processo do REQ tem o código do autor) e confere o nome.
    Nome sozinho não liga. Devolve ({código: [{inicio, fim, tipo, req, prova}]}, linhas sem casamento)."""
    por, sem = defaultdict(list), []
    for x in linhas:
        cods = sorted(idx_req.get(x["req"] or "", set()))
        c = None
        if len(cods) == 1:
            c, _ = casar_registro({"nome": x["nome"]}, [(cods[0], nomes.get(cods[0], ""))])
        if not c:
            sem.append({"req": x["req"], "nome": x["nome"], "dias": x["dias"], "candidatos": cods})
            continue
        por[c] += [{"inicio": d, "fim": d, "tipo": x["tipo"], "req": x["req"], "prova": prova} for d in x["dias"]]
    return dict(por), sem


def deferidos_do_diario(cli: "Cliente", cod: str) -> tuple[list[dict], dict]:
    meta = meta_diario(cli, cod)
    pg = meta.get("paginacao") or {}
    info = {"cod": cod, "titulo": meta.get("tituloCurto"), "paginas": [], "linhas": 0, "total_declarado": None, "reqs": 0}
    s0, s1 = pg.get("sequenciaSumarioInicio"), pg.get("sequenciaSumarioFim")
    if not s0 or not s1:
        return [], info
    sumario = paginas(cli, cod, s0, min(s1, s0 + 19))
    out = []
    ult = pg.get("quantidadePaginas") or 10**6
    for p in paginas_licenca_no_sumario(sumario):
        info["paginas"].append(p)
        t = paginas(cli, cod, p, min(p + 2, ult))
        linhas, total = parse_deferidos(t)
        extra, fim = 0, min(p + 2, ult)
        # tabela que continua: mais 3 páginas enquanto o número de REQs lidos não chega ao Total impresso
        while total and len({x["req"] for x in linhas if x["req"]}) < total and extra < 3 and fim < ult:
            ini2, fim = fim + 1, min(fim + 3, ult)
            t += "\n" + paginas(cli, cod, ini2, fim)
            linhas, total = parse_deferidos(t)
            extra += 1
        prova = f"{DIARIOS}/BuscaPaginasDiario?codDiario={cod}&paginaInicial={p}&paginaFinal={min(p + 2, ult)}&download=true"
        for x in linhas:
            x["prova"] = prova
        info["linhas"] += len(linhas)
        info["reqs"] += len({x["req"] for x in linhas if x["req"]})
        info["total_declarado"] = (info["total_declarado"] or 0) + (total or 0)
        out += linhas
    return out, info


RX_CAB = re.compile(r"(\d+)\s*[ªa°º]\s+Sess[ãa]o\s+((?:Deliberativa|N[ãa]o Deliberativa|Especial|Solene|Conjunta|de Debates)[^,\n]*?)(?:,|\s{2,}|$)", re.M)
RX_PERIODO = re.compile(r"Presenças no período:\s*(\d{2})/(\d{2})/(\d{4})[^\n]*?até\s*(\d{2})/(\d{2})/(\d{4})")
RX_HORA = re.compile(r"\s+\d{2}/\d{2}/\d{4} \d{2}:\d{2}(:\d{2})?")
RX_TOTAL = re.compile(r"Compareceram\s+(\d+)\s+senador", re.I)
RX_PREFIXO = re.compile(r"^\s*(?P<p>\S(?:.*?\S)?)\s{2,}(?P<uf>" + "|".join(UFS) + r")\s{2,}(?P<n>\S(?:.*?\S)?)(?=\s{2,}|\s*$)")


def parse_registro(texto: str) -> list[dict]:
    """Lê o texto (pdftotext -layout) de páginas do DSF e devolve um registro por sessão encontrada:
    {numero, tipo, data, presentes:[{partido, uf, nome}], so_voto:[...], total_declarado, com_voto}.
    As marcas 'X' são atribuídas à coluna ('Presença' ou 'Voto') do cabeçalho mais próxima, pela posição."""
    regs: dict[tuple, dict] = {}
    ordem = []
    for pag in texto.split("\f"):
        if "REGISTRO DE COMPARECIMENTO" not in pag:
            continue
        cab = RX_CAB.search(pag[pag.find("REGISTRO DE COMPARECIMENTO"):])
        per = RX_PERIODO.search(pag)
        if not cab or not per:
            continue
        # o período de presença pode começar na véspera (sessões semipresenciais); a sessão é a do fim do período
        data = f"{per.group(6)}-{per.group(5)}-{per.group(4)}"
        k = (int(cab.group(1)), data)
        if k not in regs:
            regs[k] = {"numero": k[0], "tipo": cab.group(2).strip(), "data": data, "presentes": [], "so_voto": [],
                       "periodo_inicio": f"{per.group(3)}-{per.group(2)}-{per.group(1)}",
                       "total_declarado": None, "com_voto": False}
            ordem.append(k)
        r = regs[k]
        vistos = {(x["uf"], x["nome"]) for x in r["presentes"] + r["so_voto"]}
        cols = None
        for ln in pag.splitlines():
            if "Nome Senador" in ln and ("Presen" in ln or "Horário" in ln):
                # dois leiautes oficiais: coluna "Presença" com X, ou coluna "Horário" com a hora do registro de presença
                ref = "Presen" if "Presen" in ln else "Horário"
                cols = {"presenca": ln.index(ref) + 4}
                r["leiaute"] = "presenca" if ref == "Presen" else "horario"
                if "Voto" in ln[ln.index(ref):]:
                    cols["voto"] = ln.index("Voto", ln.index(ref)) + 2
                    r["com_voto"] = True
                continue
            if cols is None:
                continue
            m = RX_PREFIXO.match(ln)
            if not m:
                continue
            marcas = [i for i, ch in enumerate(ln) if ch == "X" and i >= m.end() and (i + 1 == len(ln) or ln[i + 1] == " ")
                      and ln[i - 1] == " "]
            tem = {min(cols, key=lambda c: abs(cols[c] - i)) for i in marcas}
            if r.get("leiaute") == "horario" and RX_HORA.match(ln[m.end():]):
                tem.add("presenca")
            chave = (m.group("uf"), m.group("n"))
            if chave in vistos:
                continue
            vistos.add(chave)
            item = {"partido": m.group("p"), "uf": m.group("uf"), "nome": m.group("n"), "voto": "voto" in tem}
            (r["presentes"] if "presenca" in tem else r["so_voto"]).append(item)
        tot = RX_TOTAL.search(pag)
        if tot:
            r["total_declarado"] = int(tot.group(1))
    return [regs[k] for k in ordem]


def registros_do_diario(cli: Cliente, cod: str) -> tuple[list[dict], dict]:
    meta = meta_diario(cli, cod)
    pg = meta.get("paginacao") or {}
    cad = meta.get("caderno") or {}
    info = {"cod": cod, "titulo": meta.get("tituloCurto"), "data_sessao": (cad.get("dataSessao") or "")[:10],
            "paginas_registro": [], "erros": []}
    s0, s1 = pg.get("sequenciaSumarioInicio"), pg.get("sequenciaSumarioFim")
    if not s0 or not s1:
        info["erros"].append("sem sumário")
        return [], info
    s1 = min(s1, s0 + 19)
    sumario = paginas(cli, cod, s0, s1)
    rcs = paginas_registro_no_sumario(sumario)
    info["paginas_registro"] = rcs
    out = []
    ult = pg.get("quantidadePaginas") or 10**6
    for p in rcs:
        ini, fim = p, min(p + 2, ult)
        t = paginas(cli, cod, ini, fim)
        regs = parse_registro(t)
        # registro que continua além das 3 páginas: pega mais 3 enquanto faltar o "Compareceram N"
        extra = 0
        while regs and regs[-1]["total_declarado"] is None and extra < 2 and fim < ult:
            ini2, fim = fim + 1, min(fim + 3, ult)
            t += "\f" + paginas(cli, cod, ini2, fim)
            regs = parse_registro(t)
            extra += 1
        if not regs:
            info["erros"].append(f"página {p}: registro não lido")
        for r in regs:
            r["diario"] = cod
            r["pagina"] = p
            r["prova"] = f"{DIARIOS}/BuscaPaginasDiario?codDiario={cod}&paginaInicial={p}&paginaFinal={p + 1}&download=true"
        out += regs
    return out, info


# ----------------------------------------------------------------------------- votos

def url_votacao_do_mes(dia: str, desde: str, ate: str) -> str:
    """A consulta mensal de /votacao que o coletor usa para o mês de 'dia' (mesmos parâmetros, mesma resposta)."""
    m = dt.date.fromisoformat(dia[:8] + "01")
    f = dt.date(m.year, m.month, calendar.monthrange(m.year, m.month)[1])
    return f"{API}/votacao?" + urllib.parse.urlencode({"dataInicio": max(desde, m.isoformat()), "dataFim": min(ate, f.isoformat())})


def votacoes(cli: Cliente, desde: str, ate: str) -> list[dict]:
    out = {}
    for m in meses(desde, ate):
        f = dt.date(m.year, m.month, calendar.monthrange(m.year, m.month)[1])
        d0, d1 = max(desde, m.isoformat()), min(ate, f.isoformat())
        for v in lista(cli.json("votacao", dataInicio=d0, dataFim=d1)):
            if v.get("casaSessao") == "SF" and desde <= (v.get("dataSessao") or "")[:10] <= ate:
                out[v["codigoSessaoVotacao"]] = v
    return sorted(out.values(), key=lambda v: (v["dataSessao"], v["codigoSessaoVotacao"]))


# ----------------------------------------------------------------------------- coleta

def coletar(cli: Cliente, desde: str, ate: str, cadastro: dict | None = None, log=print) -> dict:
    est = {"etapas": {}, "falhas": []}

    def etapa(nome, f):
        try:
            r = f()
            est["etapas"][nome] = "ok"
            return r
        except Prazo:
            est["etapas"][nome] = "prazo"
            raise

    leg = etapa("legislatura", lambda: pessoas_da_legislatura(cli))
    cods = set(leg)
    if cadastro:
        for m in cadastro.get("membros", []):
            cods.add(str(m["id"]))
            if (m.get("titular") or {}).get("id"):
                cods.add(str(m["titular"]["id"]))
    log(f"pessoas candidatas: {len(cods)}")
    for c in sorted(cods):
        for f in (exercicios, licencas):
            try:
                f(cli, c)
            except Prazo:
                raise
            except Exception as e:  # noqa: BLE001
                est["falhas"].append({"etapa": f.__name__, "senador": c, "erro": f"{type(e).__name__}: {e}"[:200]})
    log("mandatos e licenças: ok")
    ses = etapa("agenda", lambda: sessoes_deliberativas(cli, desde, ate))
    log(f"sessões deliberativas realizadas na agenda: {len(ses)}")
    etapa("votacoes", lambda: votacoes(cli, desde, ate))
    log("votações: ok")
    for c in sorted(cods):
        for cam, par in (("processo/relatoria", "codigoParlamentar"), ("processo", "codigoParlamentarAutor")):
            try:
                cli.json(cam, **{par: c})
            except Prazo:
                raise
            except Exception as e:  # noqa: BLE001
                est["falhas"].append({"etapa": cam, "senador": c, "erro": f"{type(e).__name__}: {e}"[:200]})
    log("relatorias e autorias: ok")
    dias = {d for s in ses for d in s["datas"]}
    for m in meses(desde, ate):
        cal = diarios_do_mes(cli, m)
        for dia, cods_d in sorted(cal.items()):
            if dia not in dias:
                continue
            for cod in cods_d:
                try:
                    registros_do_diario(cli, cod)
                except Prazo:
                    raise
                except Exception as e:  # noqa: BLE001
                    est["falhas"].append({"etapa": "dsf", "diario": cod, "dia": dia, "erro": f"{type(e).__name__}: {e}"[:200]})
        log(f"DSF {m:%Y-%m}: ok ({cli.n_rede} requisições até aqui)")
    # requerimentos de licença deferidos (Parte III de qualquer DSF da janela, não só os de sessão deliberativa)
    for m in meses(desde, ate):
        for dia, cods_d in sorted(diarios_do_mes(cli, m).items()):
            for cod in cods_d:
                try:
                    deferidos_do_diario(cli, cod)
                except Prazo:
                    raise
                except Exception as e:  # noqa: BLE001
                    est["falhas"].append({"etapa": "dsf_licencas", "diario": cod, "dia": dia, "erro": f"{type(e).__name__}: {e}"[:200]})
        log(f"DSF requerimentos de licença {m:%Y-%m}: ok ({cli.n_rede} requisições até aqui)")
    return est


# ----------------------------------------------------------------------------- montagem

def casar_registro(linha: dict, cands: list[tuple[str, str]]) -> tuple[str | None, str]:
    """cands: [(codigo, nome parlamentar)] de quem é da UF da linha. Nome sozinho nunca basta: a UF é a 2ª chave."""
    n = norm(linha["nome"])
    exatos = [c for c, nm in cands if norm(nm) == n]
    if len(exatos) == 1:
        return exatos[0], "nome+uf"
    tn = set(n.split())
    best = []
    for c, nm in cands:
        tc = set(norm(nm).split())
        if not tc or not tn:
            continue
        j = len(tn & tc) / len(tn | tc)
        best.append((j, c))
    best.sort(reverse=True)
    if best and best[0][0] >= 0.5 and (len(best) == 1 or best[1][0] < best[0][0]):
        return best[0][1], "tokens+uf"
    return None, "sem_casamento"


def primeiro_autor(autoria: str, nomes: set[str], ufs: set[str]) -> bool:
    """A lista 'autoria' do /processo vem na ordem oficial (ordem 1 primeiro; conferido contra /processo/{id})."""
    if not autoria:
        return False
    # primeiro autor = texto até o primeiro "(PARTIDO/UF)"; aceita prefixo de cargo ("Senadora", "Líder do PT", ...)
    # a sigla pode ter barra: "Senador Fulano (S/Partido/ZZ)"; a UF é o que vem depois da última barra
    m = re.match(r"\s*([^()]+?)\s*\(([^()]*?)/([A-Z]{2})\)", autoria)
    if not m:
        return False
    alvo = " " + norm(m.group(1))
    return any(n and alvo.endswith(" " + n) for n in (norm(x) for x in nomes)) and (not ufs or m.group(3) in ufs)


def sigla_de(ident: str) -> str:
    return (ident or "?").split()[0]


def motivo_sem_lista(s: dict, diarios_info: list[dict]) -> str:
    ds = [d for d in diarios_info if d.get("dia") in s["datas"]]
    if not ds:
        return "nenhum DSF com essa data de sessão no calendário oficial (ainda não publicado)"
    if not any(d.get("paginas_registro") for d in ds):
        return "DSF publicado, sem 'Registro de Comparecimento' legível no sumário: " + ", ".join(d.get("titulo") or d["cod"] for d in ds)
    return "registro achado mas não lido (texto do PDF com erro de reconhecimento): " + ", ".join(d.get("titulo") or d["cod"] for d in ds)


def classe_voto(cod: str) -> str:
    if cod in VOTO or cod in VOTO_SECRETO:
        return "votou"
    if cod in PRESENTE_SEM_VOTO:
        return "nao_votou_presente"
    if cod in AUSENTE:
        return "ausente"
    if cod in JUST_LICENCA:
        return "licenca"
    if cod in JUST_MISSAO:
        return "missao"
    if cod in JUST_OUTRA:
        return "justificada_outra"
    return "codigo_desconhecido"


def estado_na_sessao(no_registro: dict | None, so_voto: bool, vcod: list[str], lics: list[dict], dia: str,
                     missoes: list[dict] | None = None, deferidos: list[dict] | None = None) -> tuple[str, str]:
    """Estado de quem estava em exercício numa sessão com registro publicado.
    no_registro: a linha do Registro de Comparecimento (ou None); vcod: códigos dele nas votações nominais da sessão;
    lics: licenças oficiais (/senador/{c}/licencas)."""
    if no_registro is not None:
        return "presente", ("registro_so_voto" if so_voto else "registro")
    if any(classe_voto(x) in ("votou", "nao_votou_presente") for x in vcod):
        return "presente", "votacao_sem_registro"
    lic = [l for l in lics if l.get("inicio") and l["inicio"] <= dia <= (l.get("fim") or l["inicio"])]
    if lic:
        return tipo_licenca(lic[0].get("sigla"), lic[0].get("desc")), "licencas:" + (lic[0].get("sigla") or "")
    mis = [m for m in (missoes or []) if m["inicio"] <= dia <= m["fim"]]
    if mis:
        return "missao", "perfil_missoes:" + mis[0]["documento"]
    dfs = [x for x in (deferidos or []) if x["inicio"] <= dia <= x["fim"]]
    if dfs:
        return dfs[0]["tipo"], "dsf_deferidos:" + (dfs[0].get("req") or "")
    j = [x for x in vcod if classe_voto(x) in ("licenca", "missao", "justificada_outra")]
    if j:
        return classe_voto(j[0]), "votacao:" + j[0]
    return "falta", "nao_consta" + ("_e_NCom" if "NCom" in vcod else "")


AD_HOC = "Relator Ad hoc"


def _resumo_pares(grupos: dict) -> dict:
    por_orgao, por_tipo, enc = Counter(), Counter(), Counter()
    em_curso = 0
    ids = []
    for (idp, org), rs in sorted(grupos.items(), key=lambda kv: str(kv[0])):
        por_orgao[org or "?"] += 1
        tipos = {x.get("descricaoTipoRelator") for x in rs} - {None}
        por_tipo["Relator" if "Relator" in tipos else (sorted(tipos)[0] if tipos else "?")] += 1
        if any(not x.get("dataDestituicao") for x in rs):
            em_curso += 1
        else:
            ult = max(rs, key=lambda x: x.get("dataDestituicao") or "")
            enc[ult.get("descricaoTipoEncerramento") or "sem motivo"] += 1
        ids.append(str(rs[0].get("codigoMateria") or f"p{idp}"))
    return {"total": len(grupos), "por_orgao": dict(por_orgao.most_common()), "em_curso": em_curso,
            "encerrada": sum(enc.values()), "encerramento": dict(enc.most_common()), "por_tipo": dict(por_tipo),
            "designacoes": sum(len(v) for v in grupos.values()), "ids": ids}


def resumir_relatorias(R: list[dict], desde: str, ate: str) -> dict:
    """Par (processo, colegiado) = uma relatoria. Designação 'Relator Ad hoc' (relator só para uma reunião, no lugar do
    titular) não entra no total: vai em ad_hoc, com em_curso/encerrada próprios."""
    grupos, ah = {}, {}
    for r in R:
        d = (r.get("dataDesignacao") or "")[:10]
        if not (desde <= d <= ate) or (r.get("casaRelator") or "SF") != "SF":
            continue
        alvo = ah if r.get("descricaoTipoRelator") == AD_HOC else grupos
        alvo.setdefault((r.get("idProcesso"), r.get("siglaColegiado")), []).append(r)
    out = _resumo_pares(grupos)
    a = _resumo_pares(ah)
    out["ad_hoc"] = {k: a[k] for k in ("total", "em_curso", "encerrada", "designacoes", "ids")}
    return out


# entradas "Nome (PARTIDO/UF)" do campo 'autoria' do /processo; texto antes do nome (cargo, "Comissão X,") é ignorado
RX_AUTOR = re.compile(r"([^,()]+?)\s*\(([^()]*?)/([A-Z]{2})\)")   # sigla com barra: "(S/Partido/RJ)"
# desdobramento do mesmo processo: "PEC 66/2023 (fase 2)", "PL 2950/2019 (Substitutivo-CD)", "PL 4293/2025 (Emenda-CD)"
RX_DESDOBRAMENTO = re.compile(r"\s*\(([^()]*)\)\s*$")
SIGLAS_INSTITUCIONAIS = {"VET"}      # veto: autoria é sempre da Presidência; autoriaIniciativa traz os autores do PL vetado


def base_da_identificacao(ident: str) -> str:
    return RX_DESDOBRAMENTO.sub("", ident or "").strip()


def senador_na_lista(autoria: str, nomes: set[str], ufs: set[str]) -> bool:
    """O senador é uma das entradas 'Nome (PARTIDO/UF)' do campo autoria: nome no fim do texto da entrada e UF batendo."""
    alvos = [norm(n) for n in nomes if n and norm(n)]
    for txt, _, uf in RX_AUTOR.findall(autoria or ""):
        if uf in ufs and any((" " + norm(txt)).endswith(" " + n) for n in alvos):
            return True
    return False


RX_LICENCA_NO_MANDATO = re.compile(r"licenca|afastamento")


def em_mandato(ex: list[dict], dia: str) -> bool:
    """Em exercício no dia, ou licenciado/afastado: o último exercício antes do dia terminou por licença ou afastamento
    (para cargo no Executivo, por exemplo), que não tiram o mandato, e o mandato ainda não acabou. Fora do mandato:
    suplente depois do retorno do titular, e qualquer um depois de renúncia, término, falecimento ou cassação."""
    if em_exercicio(ex, dia):
        return True
    ant = sorted((e for e in ex if e["inicio"] and e["inicio"] <= dia), key=lambda e: e["inicio"])
    if not ant:
        return False
    u = ant[-1]
    return bool(u["fim"]) and u["fim"] < dia <= (u.get("fim_mandato") or "") and bool(RX_LICENCA_NO_MANDATO.search(norm(u.get("causa") or "")))


def requerimento_administrativo(ident: str) -> bool:
    """Requerimento à Comissão Diretora ('REQ n/aaaa - CDIR'): licença, missão, justificação de ausência e retirada
    desses pedidos. É o próprio pedido de afastamento, não proposição; vai em requerimentos_administrativos."""
    return (ident or "").rstrip().endswith("- CDIR")


def exerceu_na_janela(ex: list[dict], desde: str, ate: str) -> bool:
    return any(e["inicio"] and e["inicio"] <= ate and (not e["fim"] or e["fim"] >= desde) for e in ex)


MOTIVOS_EXCLUSAO = ("fora_do_mandato", "desdobramento", "institucional", "senador_fora_da_lista", "sem_detalhe", "repetido")


def resumir_autorias(A: list[dict], desde: str, ate: str, nomes: set[str], ufs: set[str], *, ex: list[dict],
                     codigo: str, detalhe=None) -> dict:
    """Autoria do senador: item do /processo?codigoParlamentarAutor apresentado na janela, num dia em que
    ele estava em exercício, que não é desdobramento de outro processo nem de autoria institucional, e cujo autor oficial
    inclui o senador: nome + UF numa entrada do campo 'autoria', ou, se o campo não o traz (lista truncada em "e outros",
    requerimento de comissão), o código dele em autoriaIniciativa de /processo/{id} (detalhe). Mesma identificação-base
    conta uma vez."""
    ok, decisoes, vistos, adm = [], [], set(), []
    exc = {m: [] for m in MOTIVOS_EXCLUSAO}
    via = Counter()
    prim = set()
    for a in A:
        d = (a.get("dataApresentacao") or "")[:10]
        if not (desde <= d <= ate):
            continue
        ident = a.get("identificacao") or ""
        au = a.get("autoria") or ""
        idm = str(a.get("codigoMateria") or f"p{a.get('id')}")
        if not em_mandato(ex, d):
            exc["fora_do_mandato"].append(idm)
            continue
        if RX_DESDOBRAMENTO.search(ident):
            exc["desdobramento"].append(idm)
            continue
        if sigla_de(ident) in SIGLAS_INSTITUCIONAIS or not RX_AUTOR.search(au):
            exc["institucional"].append(idm)
            continue
        if senador_na_lista(au, nomes, ufs):
            metodo, primeiro = "nome+uf", primeiro_autor(au, nomes, ufs)
        else:
            if detalhe is None:
                exc["sem_detalhe"].append(idm)
                continue
            try:
                ai = lista((detalhe(a.get("id")) or {}).get("autoriaIniciativa"))
            except Exception:  # noqa: BLE001
                exc["sem_detalhe"].append(idm)
                continue
            if not any(str(x.get("codigoParlamentar")) == str(codigo) for x in ai):
                exc["senador_fora_da_lista"].append(idm)
                continue
            metodo = "codigo"
            primeiro = any(x.get("ordem") == 1 and str(x.get("codigoParlamentar")) == str(codigo) for x in ai)
        b = base_da_identificacao(ident)
        if b in vistos:
            exc["repetido"].append(idm)
            continue
        vistos.add(b)
        if requerimento_administrativo(ident):
            adm.append(idm)
            continue
        via[metodo] += 1
        ok.append(a)
        if primeiro:
            prim.add(id(a))
        decisoes.append((a.get("id"), primeiro))
    n_prim = len(prim)
    return {"total": len(ok), "primeiro_autor": n_prim, "coautor": len(ok) - n_prim,
            "por_tipo": dict(Counter(sigla_de(a.get("identificacao")) for a in ok).most_common()),
            "por_tipo_documento": dict(Counter(a.get("tipoDocumento") or "?" for a in ok).most_common()),
            "ids": [str(a.get("codigoMateria") or f"p{a.get('id')}") for a in ok],
            "verificado_por": dict(via),
            "excluidos": {m: len(v) for m, v in exc.items()},
            "excluidos_ids": {m: v for m, v in exc.items() if v},
            "requerimentos_administrativos": {"total": len(adm), "ids": adm},
            "_decisoes": decisoes}


def votacoes_fora_da_agenda(ses: list[dict], vots: list[dict]) -> list[dict]:
    """Votações nominais cuja sessão não está entre as sessões deliberativas da agenda (sinal de agenda congelada no cache)."""
    cods = {str(c) for s in ses for c in s.get("codigos") or [s["codigo"]]}
    return [{"votacao": v.get("codigoSessaoVotacao"), "sessao": v.get("codigoSessao"), "data": (v.get("dataSessao") or "")[:10]}
            for v in vots if str(v.get("codigoSessao")) not in cods]


def checar_votacoes_na_agenda(ses: list[dict], vots: list[dict]) -> None:
    fora = votacoes_fora_da_agenda(ses, vots)
    if fora:
        raise RuntimeError(f"{len(fora)} votação(ões) nominal(is) em sessão fora da agenda de sessões deliberativas "
                           f"(agenda desatualizada no cache?): {fora[:5]}")


def montar(cli: Cliente, desde: str, ate: str, cadastro: dict | None = None, cliw: Cliente | None = None) -> dict:
    med = {}
    leg = pessoas_da_legislatura(cli)
    cods = set(leg)
    cad_ids = set()
    if cadastro:
        for m in cadastro.get("membros", []):
            cad_ids.add(str(m["id"]))
            if (m.get("titular") or {}).get("id"):
                cad_ids.add(str(m["titular"]["id"]))
    cods |= cad_ids
    EX, LIC, NOME, UF = {}, {}, {}, {}
    sem_dados = []
    for c in sorted(cods):
        try:
            EX[c] = exercicios(cli, c)
            LIC[c] = licencas(cli, c)
        except Exception:  # noqa: BLE001
            sem_dados.append(c)
            continue
        NOME[c] = (leg.get(c) or {}).get("nome") or c
        UF[c] = {e["uf"] for e in EX[c] if e["uf"]} | set((leg.get(c) or {}).get("ufs") or [])
    # nomes de cadastro (ficha) para casar o primeiro autor e o registro
    if cadastro:
        for m in cadastro.get("membros", []):
            NOME.setdefault(str(m["id"]), m["nome"])
    pessoas = sorted(c for c in EX if any((not e["fim"] or e["fim"] >= INICIO_LEG57) for e in EX[c] if e["inicio"]))
    MIS, sem_missoes = {}, []
    for c in pessoas:
        try:
            MIS[c] = missoes_exterior(cliw, c) if cliw else None
        except Exception:  # noqa: BLE001
            MIS[c] = None
        if MIS[c] is None:
            sem_missoes.append(c)
    med["pessoas"] = {"legislatura_57_com_exercicio": len(leg), "com_exercicio_desde_2023_02_01": len(pessoas),
                      "sem_dados_de_mandato": sem_dados, "sem_pagina_de_missoes": sem_missoes}

    # ---- sessões e registro de comparecimento
    ses = sessoes_deliberativas(cli, desde, ate)
    por_chave = {(s["numero"], d): s for s in ses for d in s["datas"]}
    regs = {}
    diarios_info = []
    dias = {d for s in ses for d in s["datas"]}
    for m in meses(desde, ate):
        try:
            cal = diarios_do_mes(cli, m)
        except Exception:  # noqa: BLE001
            continue
        for dia, cods_d in cal.items():
            if dia not in dias:
                continue
            for cod in cods_d:
                try:
                    rr, info = registros_do_diario(cli, cod)
                except Exception as e:  # noqa: BLE001
                    diarios_info.append({"cod": cod, "dia": dia, "erros": [f"{type(e).__name__}"]})
                    continue
                info["dia"] = dia
                info["lidos"] = [(r["numero"], r["data"]) for r in rr]
                diarios_info.append(info)
                for r in rr:
                    for k in ((r["numero"], r["data"]), (r["numero"], r["periodo_inicio"])):
                        if k in por_chave:
                            s = por_chave[k]
                            regs.setdefault((s["numero"], s["data"]), r)
                            break
    sem_lista = [s for s in ses if (s["numero"], s["data"]) not in regs]
    com_lista = [s for s in ses if (s["numero"], s["data"]) in regs]
    # controle: soma lida == "Compareceram N senadores" declarado pelo DSF
    conf = [(len(regs[(s["numero"], s["data"])]["presentes"]), regs[(s["numero"], s["data"])]["total_declarado"]) for s in com_lista]
    med["registro"] = {"sessoes_deliberativas_agenda": len(ses), "com_registro_lido": len(com_lista), "sem_registro": len(sem_lista),
                       "sem_registro_lista": [f"{s['data']} {s['numero']}ª {s['tipo']} ({s['codigo']}): {motivo_sem_lista(s, diarios_info)}"
                                              for s in sem_lista],
                       "sessoes_reabertas_em_outro_dia": [{"numero": s["numero"], "datas": s["datas"], "codigos": s["codigos"]}
                                                          for s in ses if len(s["datas"]) > 1],
                       "conferidos_contra_total_declarado": sum(1 for a, b in conf if b is not None and a == b),
                       "divergentes_do_total_declarado": [(s["codigo"], a, b) for s, (a, b) in zip(com_lista, conf) if b is None or a != b],
                       "diarios_lidos": len(diarios_info),
                       "diarios_com_erro": [d for d in diarios_info if d.get("erros")]}

    # ---- votos (por sessão e por pessoa)
    vots = votacoes(cli, desde, ate)
    voto_ses = defaultdict(lambda: defaultdict(list))   # cod sessão -> senador -> [códigos]
    vp = defaultdict(Counter)
    vp_nom = Counter()
    vp_dia = {}
    for v in vots:
        sec = v.get("votacaoSecreta") == "S"
        for x in lista(v.get("votos")):
            c = str(x.get("codigoParlamentar"))
            cod = x.get("siglaVotoParlamentar") or "?"
            voto_ses[str(v.get("codigoSessao"))][c].append(cod)
            vp_nom[c] += 1
            vp_dia[c] = min(vp_dia.get(c) or "9999", (v.get("dataSessao") or "")[:10])
            k = classe_voto(cod)
            vp[c][k] += 1
            if k == "votou":
                vp[c]["votou_secreta" if sec else "votou_aberta"] += 1
            if not sec and cod in VOTO:
                vp[c][cod] += 1
            vp[c]["cod:" + cod] += 1
    med["votos"] = {"votacoes_nominais_da_janela": len(vots), "secretas": sum(1 for v in vots if v.get("votacaoSecreta") == "S"),
                    "sem_lista_nominal": [v["codigoSessaoVotacao"] for v in vots if not lista(v.get("votos"))]}
    # controle: toda votação nominal tem de cair numa sessão da agenda; se não cai, a agenda está velha e o
    # denominador de presença perderia sessões -- falha em vez de gravar
    checar_votacoes_na_agenda(ses, vots)
    med["votos"]["votacoes_fora_da_agenda"] = 0

    # ---- requerimentos de licença deferidos publicados no DSF
    idx_req = defaultdict(set)
    for c in pessoas:
        try:
            for a in lista(cli.json("processo", codigoParlamentarAutor=c)):
                if (a.get("identificacao") or "").endswith("- CDIR"):
                    idx_req[a["identificacao"]].add(c)
        except Exception:  # noqa: BLE001
            pass
    DEF = defaultdict(list)
    lic_info = {"diarios_no_calendario": 0, "diarios_lidos": 0, "diarios_sem_cache": [], "secoes": 0, "linhas": 0,
                "reqs_lidos": 0, "total_declarado": 0, "secoes_com_total_divergente": [], "sem_casamento": []}
    vistos_req = set()
    for m in meses(desde, ate):
        try:
            cal = diarios_do_mes(cli, m)
        except Exception:  # noqa: BLE001
            continue
        for dia, cods_d in sorted(cal.items()):
            for cod in cods_d:
                lic_info["diarios_no_calendario"] += 1
                try:
                    linhas, info = deferidos_do_diario(cli, cod)
                except Exception:  # noqa: BLE001
                    lic_info["diarios_sem_cache"].append(cod)
                    continue
                lic_info["diarios_lidos"] += 1
                if not info["paginas"]:
                    continue
                lic_info["secoes"] += len(info["paginas"])
                lic_info["linhas"] += info["linhas"]
                lic_info["reqs_lidos"] += info["reqs"]
                lic_info["total_declarado"] += info["total_declarado"] or 0
                if info["reqs"] != (info["total_declarado"] or 0):
                    lic_info["secoes_com_total_divergente"].append((cod, info["reqs"], info["total_declarado"]))
                por_prova = defaultdict(list)
                for x in linhas:
                    por_prova[x["prova"]].append(x)
                for prova, xs in por_prova.items():
                    por, sem = ligar_deferidos(xs, idx_req, NOME, prova)
                    for c, ds in por.items():
                        DEF[c] += ds
                    lic_info["sem_casamento"] += [{**x, "diario": cod} for x in sem]
                vistos_req |= {x["req"] for x in linhas if x["req"]}
    lic_info["reqs_distintos"] = len(vistos_req)
    lic_info["n_sem_casamento"] = len(lic_info["sem_casamento"])
    lic_info["sem_casamento"] = lic_info["sem_casamento"][:40]
    lic_info["n_diarios_sem_cache"] = len(lic_info["diarios_sem_cache"])
    med["requerimentos_de_licenca_dsf"] = lic_info

    # ---- casar o registro com os códigos
    pres = defaultdict(dict)       # c -> codigo sessao -> estado
    sem_cad = Counter()
    metodos = Counter()
    fora_exerc = []
    reg_voto = defaultdict(Counter)
    troca_cadeira, uf_acima = [], []
    for s in com_lista:
        r = regs[(s["numero"], s["data"])]
        cands_uf = defaultdict(list)
        for c in pessoas:
            e = ex_sessao(EX[c], s)
            if e:
                cands_uf[e["uf"]].append((c, NOME.get(c, c)))
        lidos = {}
        for ln in r["presentes"] + r["so_voto"]:
            c, met = casar_registro(ln, cands_uf.get(ln["uf"], []))
            if not c:   # fora de exercício pelos dados de mandato? tenta todos da UF, e marca
                c, met = casar_registro(ln, [(x, NOME.get(x, x)) for x in pessoas if ln["uf"] in UF.get(x, set())])
                if c:
                    fora_exerc.append((s["codigo"], c, ln["nome"]))
                    met += "(fora_de_exercicio)"
            metodos[met] += 1
            if not c:
                sem_cad[f"{ln['nome']} ({ln['uf']})"] += 1
                continue
            lidos[c] = ln
        cands = {c: e for c in pessoas if (e := ex_sessao(EX[c], s))}
        consta = set(lidos) | {c for sc in s["codigos"] for c in voto_ses.get(sc, {})}
        em_ex, ret = resolver_troca_de_cadeira(cands, s, EX, consta)
        troca_cadeira += ret
        n_uf = Counter(e["uf"] for e in em_ex.values())
        # mais de 3 por UF só é aceito quando todos constam do registro ou da lista (os dois ocupantes assinaram no dia)
        uf_acima += [{"sessao": s["codigo"], "data": s["data"], "uf": uf, "em_exercicio": k,
                      "sem_constar": sorted(c for c, e in em_ex.items() if e["uf"] == uf and c not in consta)}
                     for uf, k in n_uf.items() if k > CADEIRAS_POR_UF]
        for c in pessoas:
            if c not in em_ex and c not in lidos:
                continue
            ln = lidos.get(c)
            vcod = [x for sc in s["codigos"] for x in voto_ses.get(sc, {}).get(c, [])]
            pres[c][s["codigo"]] = estado_na_sessao(ln, ln is not None and ln not in r["presentes"], vcod, LIC.get(c, []), s["data"],
                                                    MIS.get(c), DEF.get(c))
            if ln is not None and r["com_voto"]:
                reg_voto[c]["sessoes_com_coluna_voto"] += 1
                if not ln["voto"]:
                    reg_voto[c]["presente_sem_voto"] += 1
    med["troca_de_cadeira"] = {"retirados_do_denominador": troca_cadeira,
                               "sessoes_com_mais_de_3_em_exercicio_na_uf": uf_acima,
                               "das_quais_com_alguem_sem_constar": sum(1 for x in uf_acima if x["sem_constar"])}
    med["casamento_registro"] = {"metodos": dict(metodos), "sem_cadastro": dict(sem_cad),
                                 "presente_fora_de_exercicio": fora_exerc[:50], "n_presente_fora_de_exercicio": len(fora_exerc)}
    # controle: quem votou numa sessão tem de constar do registro dela
    vot_sem_reg = sum(1 for c in pres for sc, (e, o) in pres[c].items() if o == "votacao_sem_registro")
    med["controle_votou_sem_constar_do_registro"] = vot_sem_reg

    # ---- relatoria e autoria
    out_p = {}
    rel_falhas, aut_falhas = [], []
    prim_amostra = []
    aut_exc, aut_via, sem_exerc = Counter(), Counter(), []
    aut_adm = 0

    def detalhe(idp):
        return cli.json(f"processo/{idp}")
    ses_cod = {s["codigo"]: s for s in com_lista}
    for c in pessoas:
        janela_ex = [e for e in EX[c] if e["inicio"] and e["inicio"] <= ate and (not e["fim"] or e["fim"] >= desde)]
        P = {"nome": NOME.get(c), "no_cadastro": c in cad_ids,
             "exercicio_na_janela": [{"inicio": max(e["inicio"], desde), "fim": min(e["fim"], ate) if e["fim"] else None,
                                      "uf": e["uf"]} for e in janela_ex]}
        # presença
        if pres.get(c):
            st = Counter(e for e, _ in pres[c].values())
            orig = Counter(o.split(":")[0] for e, o in pres[c].values() if e != "presente" and e != "falta")
            exemplo = next((regs[(s["numero"], s["data"])]["prova"] for s in com_lista if s["codigo"] in pres[c]), None)
            aus = [{"sessao": sc, "data": ses_cod[sc]["data"], "prova": regs[(ses_cod[sc]["numero"], ses_cod[sc]["data"])]["prova"],
                    "ncom_na_lista_nominal": o.endswith("_e_NCom")}
                   for sc, (e, o) in sorted(pres[c].items(), key=lambda kv: ses_cod[kv[0]]["data"]) if e == "falta"]
            P["presenca"] = {"sessoes": sum(st.values()), "presente": st["presente"],
                             "ausencia_sem_justificativa_encontrada": st["falta"],
                             "ausencia_confirmada_ncom": sum(1 for a in aus if a["ncom_na_lista_nominal"]),
                             "justificada": st["licenca"] + st["missao"] + st["justificada_outra"],
                             "licenca": st["licenca"], "missao": st["missao"], "justificada_outra": st["justificada_outra"],
                             "sem_registro": 0,
                             "sessoes_sem_lista": sum(1 for s in sem_lista if ex_sessao(EX[c], s)),
                             "presente_so_por_voto": sum(1 for e, o in pres[c].values() if o in ("votacao_sem_registro", "registro_so_voto")),
                             "registro_com_coluna_voto": reg_voto[c]["sessoes_com_coluna_voto"],
                             "presente_sem_voto_no_registro": reg_voto[c]["presente_sem_voto"],
                             "justificativa_fonte": dict(orig),
                             "ausencias_sem_justificativa_encontrada": aus,
                             "prova": aus[0]["prova"] if aus else exemplo}
        elif janela_ex:
            P["presenca"] = {"sessoes": 0, "presente": 0, "ausencia_sem_justificativa_encontrada": 0, "justificada": 0,
                             "sem_registro": 0,
                             "sessoes_sem_lista": sum(1 for s in sem_lista if ex_sessao(EX[c], s))}
        # votos
        if vp_nom.get(c):
            k = vp[c]
            P["votos"] = {"nominais_da_casa": vp_nom[c], "votou": k["votou"], "votou_aberta": k["votou_aberta"],
                          "votou_secreta": k["votou_secreta"], "nao_votou_presente": k["nao_votou_presente"],
                          "ausente": k["ausente"], "justificada": k["licenca"] + k["missao"] + k["justificada_outra"],
                          "licenca": k["licenca"], "missao": k["missao"], "justificada_outra": k["justificada_outra"],
                          "sim": k["Sim"], "nao": k["Não"], "abstencao": k["Abstenção"],
                          "por_codigo": {x[4:]: n for x, n in sorted(k.items()) if x.startswith("cod:")},
                          "prova": url_votacao_do_mes(vp_dia[c], desde, ate)}
            assert P["votos"]["votou"] + P["votos"]["nao_votou_presente"] + P["votos"]["ausente"] + P["votos"]["justificada"] \
                + k["codigo_desconhecido"] == P["votos"]["nominais_da_casa"]
        # relatoria e autoria só para quem exerceu na janela (sem exercício, não há bloco: nem total nem zero)
        if not janela_ex:
            sem_exerc.append(c)
            out_p[c] = P
            continue
        try:
            P["relatoria"] = resumir_relatorias(lista(cli.json("processo/relatoria", codigoParlamentar=c)), desde, ate)
            P["relatoria"]["prova"] = f"{API}/processo/relatoria?codigoParlamentar={c}"
        except Exception as e:  # noqa: BLE001
            rel_falhas.append((c, type(e).__name__))
        try:
            nomes = {NOME.get(c, "")} | ({(leg.get(c) or {}).get("nome")} - {None})
            P["autoria"] = resumir_autorias(lista(cli.json("processo", codigoParlamentarAutor=c)), desde, ate, nomes,
                                            UF.get(c, set()), ex=EX[c], codigo=c, detalhe=detalhe)
            prim_amostra += [(c, i, f) for i, f in P["autoria"].pop("_decisoes")]
            P["autoria"]["prova"] = f"{API}/processo?codigoParlamentarAutor={c}"
            aut_exc.update(P["autoria"]["excluidos"])
            aut_via.update(P["autoria"]["verificado_por"])
            aut_adm += P["autoria"]["requerimentos_administrativos"]["total"]
        except Exception as e:  # noqa: BLE001
            aut_falhas.append((c, type(e).__name__))
        out_p[c] = P
    med["falhas_relatoria"] = rel_falhas
    med["falhas_autoria"] = aut_falhas
    med["autoria"] = {"itens_contados": sum(aut_via.values()), "verificado_por": dict(aut_via), "excluidos": dict(aut_exc),
                      "requerimentos_administrativos": aut_adm,
                      "sem_bloco_sem_exercicio_na_janela": sem_exerc}
    med["_amostra_primeiro_autor"] = prim_amostra
    return {"pessoas": out_p, "medicoes": med, "sessoes": {"com_lista": com_lista, "sem_lista": sem_lista}, "regs": regs}


FONTES = {
    "presenca": "https://legis.senado.leg.br/diarios/ver (Diário do Senado Federal, seção 'REGISTRO DE COMPARECIMENTO' ou 'REGISTRO DE COMPARECIMENTO E VOTO' de cada sessão deliberativa; o link 'prova' de cada sessão baixa as páginas); sessões: https://legis.senado.leg.br/dadosabertos/plenario/agenda/mes/{AAAAMMDD}; exercício: https://legis.senado.leg.br/dadosabertos/senador/{codigo}/mandatos; justificativas: https://legis.senado.leg.br/dadosabertos/senador/{codigo}/licencas, tabela 'Missões no Exterior' de https://www25.senado.leg.br/web/senadores/senador/-/perfil/{codigo} e motivo de ausência na lista nominal de https://legis.senado.leg.br/dadosabertos/votacao",
    "autoria": "https://legis.senado.leg.br/dadosabertos/processo?codigoParlamentarAutor={codigo} (ordem dos autores conferida em https://legis.senado.leg.br/dadosabertos/processo/{id})",
    "relatoria": "https://legis.senado.leg.br/dadosabertos/processo/relatoria?codigoParlamentar={codigo}",
    "votos": "https://legis.senado.leg.br/dadosabertos/votacao?dataInicio=AAAA-MM-01&dataFim=AAAA-MM-DD",
    "regimento": "https://legis.senado.leg.br/norma/574802/publicacao/15716949 (RISF, arts. 13 e 40, redação da Res. 37/1995)",
    "tutorial_assiduidade": "https://www12.senado.leg.br/assessoria-de-imprensa/guia-para-jornalistas/tutorial-de-verificacao-da-assiduidade-dos-senadores",
    "denominador_2025": "https://www25.senado.leg.br/documents/12427/153850672/RAP+2025/d1d2df43-bd1d-4220-acf5-07dc43c93883 (Relatório da Presidência 2025: 69 sessões deliberativas ordinárias + 7 extraordinárias)",
    "link_materia": "https://www25.senado.leg.br/web/atividade/materias/-/materia/{id} (ids de autoria e relatoria são o código da matéria)",
}

REGRAS = {
    "presenca": ("Sessão = sessão deliberativa (ordinária ou extraordinária) do Plenário do Senado, realizada, na agenda oficial; "
                 "sessão reaberta em outro dia com o mesmo número conta uma vez (sessoes.*.datas). Entra no denominador quando o DSF "
                 "publica o 'Registro de Comparecimento' dela e o texto foi lido com a soma das presenças igual ao 'Compareceram N "
                 "senadores' impresso. Presente = nome no registro (marca na coluna Presença, ou hora na coluna Horário), casado por "
                 "nome + UF entre quem estava em exercício num dos dias da sessão. No dia em que a cadeira troca de dono (a API fecha "
                 "um exercício e abre o outro na mesma data), numa UF com mais de 3 em exercício fica quem consta do registro ou da "
                 "lista nominal; se nenhum dos dois consta, fica quem começa e sai quem termina (medicoes.troca_de_cadeira). Quem "
                 "estava em exercício e não consta: licenca ou missao quando há justificativa oficial cobrindo a data, nesta ordem: "
                 "afastamento em /senador/{codigo}/licencas (missão política/cultural, representação = missao; saúde, particular etc. "
                 "= licenca); missão no exterior na página oficial do senador (requerimento aprovado pela Comissão Diretora); "
                 "requerimento de licença deferido pela Mesa na tabela 'Requerimentos de Licença Deferidos' do DSF (Parte III), "
                 "ligado ao senador pelo número do REQ (o /processo do REQ tem o código do autor) e conferido pelo nome (art. 43 = "
                 "licenca; arts. 13 e 40 = missao); motivo registrado na lista nominal de votação da sessão (LS/LP/LG/LAP = "
                 "licenca; AP/MIS/MERC = missao; NA = justificada_outra). Sem nenhuma delas: ausencia_sem_justificativa_encontrada "
                 "-- é o que sobra depois dessas fontes, uma conta do Legis e não uma falta declarada pelo Senado; "
                 "ausencia_confirmada_ncom conta as que a lista nominal da sessão marca NCom (não compareceu, sem "
                 "justificativa), e ausencias_sem_justificativa_encontrada lista cada uma com data e link do registro do DSF. Art. 13 do RISF: é "
                 "ausente quem não consta da lista de comparecimento, salvo licença, representação ou missão aprovadas. O § 2º "
                 "(ausente também quem consta da lista mas não vai às votações) não entra em ausência: aparece em "
                 "presente_sem_voto_no_registro (sessões cujo registro tem coluna Voto) e no bloco 'votos'. Sessão sem registro "
                 "publicado ou legível fica fora do denominador, em sessoes_sem_lista (motivo em medicoes.registro). sem_registro é "
                 "sempre 0: toda sessão com lista em que a pessoa estava em exercício recebe presente, justificada ou "
                 "ausencia_sem_justificativa_encontrada; presente + ausencia_sem_justificativa_encontrada + justificada + "
                 "sem_registro = sessoes."),
    "autoria": ("Item do /processo?codigoParlamentarAutor={codigo} conta para o senador quando: (1) dataApresentacao está na "
                "janela e num dia em que ele tinha o mandato (/senador/{codigo}/mandatos): em exercício, ou titular licenciado "
                "ou afastado (licença não tira o mandato); fica fora só quem estava fora do mandato -- suplente fora do "
                "exercício, titular depois de renúncia, término ou falecimento (excluidos.fora_do_mandato); (2) não é desdobramento de outro "
                "processo -- identificação com sufixo entre parênteses, como '(fase 2)', '(Substitutivo-CD)', '(Emenda-CD)': "
                "substitutivo ou emenda da Câmara e retorno de PEC não são nova autoria, e a proposição de origem conta uma vez, "
                "pela própria identificação; (3) não é de autoria institucional -- campo 'autoria' sem nenhum parlamentar "
                "'Nome (PARTIDO/UF)' (Presidência da República, Câmara dos Deputados, comissão sozinha) ou veto (VET, cuja "
                "autoriaIniciativa traz os autores do projeto vetado); (4) o autor oficial inclui o senador: nome + UF numa "
                "entrada do campo 'autoria', ou, quando o campo não o traz (lista truncada em 'e outros', requerimento de "
                "comissão), o código dele em autoriaIniciativa de /processo/{id}. A mesma identificação-base conta uma vez. "
                "Requerimento à Comissão Diretora ('REQ n/aaaa - CDIR': pedido de licença, de missão, de justificação de "
                "ausência ou a retirada de um desses) é o próprio pedido de afastamento e não entra em total: vai em "
                "requerimentos_administrativos (total e ids), depois das mesmas verificações de autoria. "
                "Quem não exerceu na janela não recebe bloco. excluidos dá quantos itens da janela caíram em cada regra "
                "(excluidos_ids, os códigos); verificado_por, se o senador foi achado pelo nome+UF ou pelo código. "
                "primeiro_autor = o senador é o primeiro da lista 'autoria' (prefixo de cargo aceito, ex. 'Líder do PT'), com a "
                "UF batendo, ou ordem 1 em autoriaIniciativa quando a verificação foi pelo código; conferido contra "
                "autoriaIniciativa.ordem de /processo/{id} (medicoes.conferencia_primeiro_autor). Inclui requerimentos, "
                "indicações e PECs; por_tipo é a sigla da identificação (RQS = requerimento do Senado)."),
    "relatoria": ("Designações de relator (/processo/relatoria, histórico completo do senador) com dataDesignacao na janela. Uma "
                  "relatoria = par (processo, colegiado): redesignar o mesmo senador no mesmo órgão não conta duas vezes (designacoes "
                  "mostra o bruto). em_curso = alguma designação do par sem dataDestituicao; encerrada = todas destituídas, com o "
                  "motivo oficial da última (deliberação, redistribuição etc.); em_curso + encerrada = total. Relator ad hoc "
                  "(designado só para uma reunião, no lugar do titular) não entra em total: vai em ad_hoc (total, em_curso, "
                  "encerrada, designacoes, ids), porque o mesmo par já conta para o titular, que fica com o encerramento "
                  "'Substituído por \"ad hoc\"'. Quem não exerceu na janela não recebe bloco. O filtro "
                  "dataInicio/dataFim da própria API devolve um subconjunto (33 de 80 designações num teste), por isso não é usado."),
    "votos": ("Votações nominais do Plenário do SF na janela (/votacao), abertas e secretas. nominais_da_casa = votações em cuja lista o "
              "senador aparece. votou = Sim/Não/Abstenção (abertas) ou 'Votou' (secretas; só a participação, nunca o voto). "
              "nao_votou_presente = P-NRV, P-OD (obstrução), Presidente da sessão. ausente = NCom (não compareceu, sem justificativa). "
              "justificada = licenca (LS, LP, LG, LAP) + missao (AP, MIS, MERC) + justificada_outra (NA). sim/nao/abstencao só de "
              "votações abertas."),
}


def conferir_primeiro_autor(cli: Cliente, decisoes: list, n: int = 40) -> dict:
    """Confere a regra do primeiro autor contra autoriaIniciativa.ordem de /processo/{id}, numa amostra determinística
    (n decididos como primeiro autor e n como coautor; ordem pelo sha1 do id)."""
    def chave(x):
        return hashlib.sha1(f"{x[0]}-{x[1]}".encode()).hexdigest()
    amostra = sorted([d for d in decisoes if d[2]], key=chave)[:n] + sorted([d for d in decisoes if not d[2]], key=chave)[:n]
    ok, erro, sem = 0, [], 0
    for c, idp, flag in amostra:
        try:
            det = cli.json(f"processo/{idp}")
        except Exception:  # noqa: BLE001
            sem += 1
            continue
        au = [a for a in lista(det.get("autoriaIniciativa")) if a.get("ordem") == 1]
        real = bool(au) and str(au[0].get("codigoParlamentar")) == str(c)
        if real == flag:
            ok += 1
        else:
            erro.append({"senador": c, "processo": idp, "regra": flag, "ordem1": au[0].get("codigoParlamentar") if au else None})
    return {"amostra": len(amostra), "concordam": ok, "discordam": erro, "sem_detalhe": sem,
            "fonte": "https://legis.senado.leg.br/dadosabertos/processo/{id} (autoriaIniciativa[].ordem)"}


RX_MODELO = re.compile(r"[{}]|AAAA|MM-DD|\s")


def links_de_prova(J: dict) -> list[tuple[str, str, str]]:
    """(pessoa, bloco, url) de cada link de prova por pessoa, inclusive o de cada ausência."""
    out = []
    for c, P in (J.get("pessoas") or {}).items():
        for b in ("presenca", "autoria", "relatoria", "votos"):
            x = P.get(b) or {}
            if x.get("prova"):
                out.append((c, b, x["prova"]))
            for a in x.get("ausencias_sem_justificativa_encontrada") or []:
                out.append((c, b + ".ausencia", a.get("prova") or ""))
    for s in (J.get("sessoes") or {}).get("com_lista") or []:
        out.append(("sessao", s.get("codigo"), s.get("prova") or ""))
    return out


def checar_links(J: dict) -> None:
    """Link de prova tem de ser URL preenchida (nada de {codigo}, AAAA-MM-01 ou texto explicativo)."""
    ruins = [(c, b, u) for c, b, u in links_de_prova(J) if not u.startswith("https://") or RX_MODELO.search(u)]
    if ruins:
        raise ValueError(f"{len(ruins)} link(s) de prova com modelo ou texto: {ruins[:5]}")


def gerar(cli: Cliente, desde: str, ate: str, cadastro: dict | None, cliw: Cliente | None = None) -> dict:
    M = montar(cli, desde, ate, cadastro, cliw)
    pessoas = {}
    for c, P in M["pessoas"].items():
        Q = {k: v for k, v in P.items()}
        if "presenca" in Q:
            Q["presenca"] = {k: v for k, v in Q["presenca"].items()}
        pessoas[c] = Q
    med = M["medicoes"]
    med["conferencia_primeiro_autor"] = conferir_primeiro_autor(cli, med.pop("_amostra_primeiro_autor", []))
    vu = sorted(set(cli.vencidos_usados + (cliw.vencidos_usados if cliw else [])))
    med["cache"] = {"validade_curta_horas": VALIDADE_CURTA // 3600, "vencidos_usados": len(vu), "exemplos": vu[:20]}
    J = {
        "casa": "senado",
        "nome_casa": "Senado Federal",
        "gerado_em": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "janela": {"desde": desde, "ate": ate},
        "fontes": FONTES,
        "regras": REGRAS,
        "nao_publicado": [],
        "sem_cadastro": med["casamento_registro"]["sem_cadastro"],
        "sessoes": {"com_lista": [{"codigo": s["codigo"], "data": s["data"], "numero": s["numero"], "tipo": s["tipo"],
                                   "datas": s["datas"], "codigos": s["codigos"],
                                   "presentes": len(M["regs"][(s["numero"], s["data"])]["presentes"]),
                                   "prova": M["regs"][(s["numero"], s["data"])]["prova"]} for s in M["sessoes"]["com_lista"]],
                    "sem_lista": [{"codigo": s["codigo"], "data": s["data"], "numero": s["numero"], "tipo": s["tipo"],
                                   "datas": s["datas"], "codigos": s["codigos"]}
                                  for s in M["sessoes"]["sem_lista"]]},
        "medicoes": med,
        "pessoas": pessoas,
    }
    checar_links(J)
    return J


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("acao", choices=["coletar", "missoes", "montar", "tudo"])
    ap.add_argument("--cache", required=True)
    ap.add_argument("--saida")
    ap.add_argument("--desde", default="2025-02-01")
    ap.add_argument("--ate", default=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    ap.add_argument("--minutos", type=float, default=None)
    ap.add_argument("--sem-rede", action="store_true", help="montar só com o cache (o que faltar fica de fora)")
    ap.add_argument("--cadastro", default=str(Path(__file__).resolve().parents[2] / "dados/cadastros/senado.json"))
    a = ap.parse_args(argv)
    cad = json.loads(Path(a.cadastro).read_text(encoding="utf-8")) if a.cadastro and Path(a.cadastro).exists() else None
    cli = Cliente(Path(a.cache), a.minutos)
    cliw = Cliente(Path(a.cache), a.minutos, pausa=PAUSA_WWW25)      # outro host: www25.senado.leg.br
    if a.acao == "missoes":
        # página oficial de cada pessoa com exercício desde 2023 (só a tabela 'Missões no Exterior' vai para o cache)
        cods = sorted(c for c in pessoas_da_legislatura(cli))
        if cad:
            cods = sorted(set(cods) | {str(m["id"]) for m in cad["membros"]} |
                          {str(m["titular"]["id"]) for m in cad["membros"] if (m.get("titular") or {}).get("id")})
        f = 0
        for c in cods:
            try:
                ex = exercicios(cli, c)
            except Exception:  # noqa: BLE001
                continue
            if not any((not e["fim"] or e["fim"] >= INICIO_LEG57) for e in ex if e["inicio"]):
                continue
            try:
                missoes_exterior(cliw, c)
            except Prazo:
                print("prazo esgotado", flush=True)
                return 2
            except Exception as e:  # noqa: BLE001
                f += 1
                print("falha", c, type(e).__name__, e, flush=True)
        print("missões: ok;", cliw.n_rede, "requisições;", f, "falhas", flush=True)
        return 0
    if a.acao in ("coletar", "tudo"):
        try:
            est = coletar(cli, a.desde, a.ate, cad, log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
            print("coleta completa;", cli.n_rede, "requisições;", len(est["falhas"]), "falhas", flush=True)
            (Path(a.cache) / "estado.json").write_text(json.dumps({"completa": True, **est}, ensure_ascii=False, indent=1), encoding="utf-8")
        except Prazo:
            print("prazo esgotado; rode de novo para continuar (cache retomável).", cli.n_rede, "requisições", flush=True)
            (Path(a.cache) / "estado.json").write_text(json.dumps({"completa": False}), encoding="utf-8")
            if a.acao == "tudo":
                return 2
    if a.acao in ("montar", "tudo"):
        cli.rede = not a.sem_rede
        cli.fim = None
        cliw.rede = cli.rede
        cliw.fim = None
        J = gerar(cli, a.desde, a.ate, cad, cliw)
        Path(a.saida).parent.mkdir(parents=True, exist_ok=True)
        Path(a.saida).write_text(json.dumps(J, ensure_ascii=False, indent=1), encoding="utf-8")
        print("gravado", a.saida, len(J["pessoas"]), "pessoas;", json.dumps(J["medicoes"]["registro"], ensure_ascii=False)[:600])
    return 0


if __name__ == "__main__":
    sys.exit(main())
