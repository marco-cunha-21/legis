#!/usr/bin/env python3
"""Índices extras da Câmara dos Deputados por deputado (legislatura 57, desde 01/02/2023).

Blocos (um arquivo cada em --saida):
  comissoes.json     cargos em órgãos (titular, suplente, presidente, vice...) com datas; Mesa; lideranças;
                     presença em reuniões deliberativas de comissão (denominador = reuniões encerradas, com lista
                     publicada, de órgão do qual ele era membro na data), conferida contra a página oficial.
  carreira.json      histórico (posse, licença, troca de partido), mandatos externos, profissões, ocupações,
                     escolaridade.
  viagens.json       "Viagens em missão oficial" por ano, como a página oficial do deputado publica.
  produtividade.json proposições de autoria (PL, PLP, PEC, PDL): viraram norma, arquivadas, aguardando, idade.
  emendas.json       emendas a proposições (não orçamentárias) de autoria do deputado, por tipo.

Fontes: arquivos anuais de https://dadosabertos.camara.leg.br/arquivos/ (orgaosDeputados, eventos, eventosOrgaos,
eventosPresencaDeputados, proposicoes, proposicoesAutores, legislaturasMesas, deputadosProfissoes,
deputadosOcupacoes), API v2 (deputados/{id}, /historico, /mandatosExternos, /legislaturas/57/lideres) e a página
pública https://www.camara.leg.br/deputados/{id}?ano=AAAA (permitida no robots.txt; as subpáginas
/deputados/{id}/... não são, e não são lidas).

Uso:
  python3 coleta/indices/camara_extra.py baixar             # arquivos anuais (um pedido por vez)
  python3 coleta/indices/camara_extra.py api --minutos 60   # por deputado na API v2 (retomável)
  python3 coleta/indices/camara_extra.py paginas --minutos 120  # página oficial por deputado e ano (retomável)
  python3 coleta/indices/camara_extra.py normas --minutos 30    # norma (lei) de cada proposição que virou norma
  python3 coleta/indices/camara_extra.py montar             # grava os cinco JSON
  python3 coleta/indices/camara_extra.py tudo --minutos 240

Ritmo: no máximo 2 pedidos/s na API e arquivos (dadosabertos.camara.leg.br); 1 pedido a cada 1,5 s em
www.camara.leg.br. Um pedido por vez. Cache em disco: rodar de novo continua de onde parou.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import html as htmlmod
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis import rede  # noqa: E402

UA = rede.agente()
API = "https://dadosabertos.camara.leg.br/api/v2"
ARQ = "https://dadosabertos.camara.leg.br/arquivos"
SITE = "https://www.camara.leg.br"
LEGISLATURA = 57
DESDE = "2023-02-01"
ANOS = (2023, 2024, 2025, 2026)

SP = Path(os.environ.get("LEGIS_TRABALHO", "tmp/trabalho"))
CACHE = SP / "indices" / "cache-camara-extra"
SAIDA = SP / "indices" / "camara-extra"
PROPOSICOES_PORTAL = SP / "legis-juntos" / "dados" / "proposicoes-2025-2026.json"

INTERVALO = {"dadosabertos.camara.leg.br": 0.55, "www.camara.leg.br": 1.5}
_ultimo: dict[str, float] = {}


def agora() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hoje() -> str:
    return dt.date.today().isoformat()


# ---------------------------------------------------------------- rede


def _esperar(host: str) -> None:
    gap = INTERVALO.get(host, 1.0)
    t = _ultimo.get(host, 0.0)
    falta = gap - (time.monotonic() - t)
    if falta > 0:
        time.sleep(falta)
    _ultimo[host] = time.monotonic()


def pedir(url: str, aceitar: str = "application/json", timeout: int = 120, tentativas: int = 4) -> bytes:
    """GET com ritmo por host, User-Agent fixo, TLS verificado. Erro 4xx (exceto 429) não é repetido."""
    host = urllib.parse.urlparse(url).hostname or ""
    erro: Exception | None = None
    for n in range(tentativas):
        _esperar(host)
        rede.conferir(url)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": aceitar,
                                                   "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                corpo = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    corpo = gzip.decompress(corpo)
                return corpo
        except urllib.error.HTTPError as e:
            erro = e
            if e.code in (401, 403, 429):
                raise rede.parar(url, e.code, e.headers) from None
            if e.code in (500, 502, 503, 504):
                time.sleep(5 * (n + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            erro = e
            time.sleep(5 * (n + 1))
    raise RuntimeError(f"falhou {url}: {erro}")


def _nome_cache(url: str) -> str:
    s = re.sub(r"^https?://", "", url)
    s = re.sub(r"[^A-Za-z0-9._=-]+", "_", s)
    return s[:200]


def api_json(caminho: str, sub: str = "api") -> dict:
    """GET da API v2 com cache em disco (um arquivo por URL). Pagina 'links next' sozinho."""
    url = caminho if caminho.startswith("http") else API + caminho
    pasta = CACHE / sub
    pasta.mkdir(parents=True, exist_ok=True)
    f = pasta / (_nome_cache(url) + ".json")
    if f.exists():
        return json.loads(f.read_text())
    dados: list = []
    prox = url
    primeiro = None
    while prox:
        d = json.loads(pedir(prox))
        if primeiro is None:
            primeiro = d
        if isinstance(d.get("dados"), list):
            dados.extend(d["dados"])
        else:
            dados = d.get("dados")
        prox = next((l["href"] for l in d.get("links", []) if l.get("rel") == "next"), None)
    out = {"url": url, "baixado_em": agora(), "dados": sem_contato(dados)}
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False))
    tmp.replace(f)
    return out


CHAVES_CONTATO = {"email", "telefone", "gabinete", "cpf", "dataNascimento"}


def sem_contato(x):
    """Tira e-mail, telefone, gabinete, CPF e nascimento em qualquer nível (o cache também não guarda)."""
    if isinstance(x, dict):
        return {k: sem_contato(v) for k, v in x.items() if k not in CHAVES_CONTATO}
    if isinstance(x, list):
        return [sem_contato(v) for v in x]
    return x


ARQUIVOS = {
    "orgaosDeputados-L57": f"{ARQ}/orgaosDeputados/json/orgaosDeputados-L57.json",
    "legislaturasMesas": f"{ARQ}/legislaturasMesas/json/legislaturasMesas.json",
    "orgaos": f"{ARQ}/orgaos/json/orgaos.json",
    "deputadosProfissoes": f"{ARQ}/deputadosProfissoes/json/deputadosProfissoes.json",
    "deputadosOcupacoes": f"{ARQ}/deputadosOcupacoes/json/deputadosOcupacoes.json",
}
for _a in ANOS:
    ARQUIVOS[f"eventos-{_a}"] = f"{ARQ}/eventos/json/eventos-{_a}.json"
    ARQUIVOS[f"eventosOrgaos-{_a}"] = f"{ARQ}/eventosOrgaos/json/eventosOrgaos-{_a}.json"
    ARQUIVOS[f"eventosPresencaDeputados-{_a}"] = f"{ARQ}/eventosPresencaDeputados/json/eventosPresencaDeputados-{_a}.json"
    ARQUIVOS[f"proposicoes-{_a}"] = f"{ARQ}/proposicoes/json/proposicoes-{_a}.json"
    ARQUIVOS[f"proposicoesAutores-{_a}"] = f"{ARQ}/proposicoesAutores/json/proposicoesAutores-{_a}.json"


def baixar(forcar: bool = False) -> None:
    pasta = CACHE / "arquivos"
    pasta.mkdir(parents=True, exist_ok=True)
    reg = pasta / "_baixados.json"
    feito = json.loads(reg.read_text()) if reg.exists() else {}
    for nome, url in ARQUIVOS.items():
        f = pasta / f"{nome}.json"
        if f.exists() and not forcar:
            continue
        print(f"baixando {nome}", flush=True)
        corpo = pedir(url, timeout=600)
        json.loads(corpo)  # confere que é JSON inteiro
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(corpo)
        tmp.replace(f)
        feito[nome] = {"url": url, "baixado_em": agora(), "bytes": len(corpo)}
        reg.write_text(json.dumps(feito, ensure_ascii=False, indent=1))


def arquivo(nome: str) -> list:
    d = json.loads((CACHE / "arquivos" / f"{nome}.json").read_text())
    return d["dados"] if isinstance(d, dict) and "dados" in d else d


def baixado_em(nome: str) -> str | None:
    reg = CACHE / "arquivos" / "_baixados.json"
    if reg.exists():
        return json.loads(reg.read_text()).get(nome, {}).get("baixado_em")
    return None




# ---------------------------------------------------------------- deputados e API por deputado

# Campos guardados de /deputados/{id}: só o que a ficha usa. CPF, nascimento, e-mail, telefone e gabinete
# nunca vão para o cache nem para a saída.
CAMPOS_DEPUTADO = ("id", "escolaridade")
CAMPOS_STATUS = ("nome", "siglaPartido", "siglaUf", "idLegislatura", "situacao", "condicaoEleitoral", "data")


def _limpar_deputado(d: dict) -> dict:
    out = {k: d.get(k) for k in CAMPOS_DEPUTADO}
    st = d.get("ultimoStatus") or {}
    out["ultimoStatus"] = {k: st.get(k) for k in CAMPOS_STATUS}
    return out


def _limpar_historico(lista: list) -> list:
    keep = ("dataHora", "situacao", "condicaoEleitoral", "descricaoStatus", "siglaPartido", "siglaUf",
            "idLegislatura", "nome")
    return [{k: x.get(k) for k in keep} for x in lista]


def api_limpo(caminho: str, limpar) -> dict:
    """Como api_json, mas grava no cache só a versão sem dado pessoal."""
    url = API + caminho
    pasta = CACHE / "api"
    pasta.mkdir(parents=True, exist_ok=True)
    f = pasta / (_nome_cache(url) + ".json")
    if f.exists():
        return json.loads(f.read_text())
    d = json.loads(pedir(url))
    out = {"url": url, "baixado_em": agora(), "dados": limpar(d.get("dados"))}
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False))
    tmp.replace(f)
    return out


def deputados_l57() -> list[dict]:
    """Todos os que tiveram exercício na legislatura 57 (titulares e suplentes que assumiram)."""
    r = api_json(f"/deputados?idLegislatura={LEGISLATURA}&itens=100&ordem=ASC&ordenarPor=nome")
    vistos: dict[str, dict] = {}
    for d in r["dados"]:
        i = str(d["id"])
        if i not in vistos:
            vistos[i] = {"id": i, "nome": d.get("nome"), "partido": d.get("siglaPartido"), "uf": d.get("siglaUf")}
    return list(vistos.values())


def coletar_api(minutos: float) -> dict:
    fim = time.monotonic() + minutos * 60
    api_json(f"/legislaturas/{LEGISLATURA}/lideres?itens=100")
    api_json(f"/legislaturas/{LEGISLATURA}/mesa")
    deps = deputados_l57()
    feitos = 0
    pend = 0
    for d in deps:
        i = d["id"]
        caminhos = [
            (f"/deputados/{i}", _limpar_deputado),
            (f"/deputados/{i}/historico", _limpar_historico),
            (f"/deputados/{i}/mandatosExternos", lambda x: x),
        ]
        caminhos_paginados = [f"/deputados/{i}/orgaos?dataInicio={DESDE}&itens=100&ordem=ASC&ordenarPor=dataInicio"]
        for c, lim in caminhos:
            if time.monotonic() > fim:
                pend += 1
                continue
            try:
                api_limpo(c, lim)
            except urllib.error.HTTPError as e:
                _registrar_erro(API + c, f"HTTP {e.code}")
            except RuntimeError as e:
                _registrar_erro(API + c, str(e))
        for c in caminhos_paginados:
            if time.monotonic() > fim:
                pend += 1
                continue
            try:
                api_json(c)
            except (urllib.error.HTTPError, RuntimeError) as e:
                _registrar_erro(API + c, str(e))
        feitos += 1
    # amostra de conferência arquivo × API (órgãos, profissões, ocupações): 12 deputados
    for d in deps[:: max(1, len(deps) // 12)][:12]:
        if time.monotonic() > fim:
            break
        i = d["id"]
        api_json(f"/deputados/{i}/profissoes")
        api_json(f"/deputados/{i}/ocupacoes")
    n_ok = sum(1 for d in deps if _cache_api(f"/deputados/{d['id']}/mandatosExternos") is not None
               and _cache_api(f"/deputados/{d['id']}/orgaos?dataInicio={DESDE}&itens=100&ordem=ASC&ordenarPor=dataInicio")
               is not None)
    print(f"api: {n_ok}/{len(deps)} deputados completos", flush=True)
    return {"deputados": len(deps), "completos": n_ok}


def _registrar_erro(url: str, msg: str) -> None:
    f = CACHE / "erros.jsonl"
    with f.open("a") as h:
        h.write(json.dumps({"url": url, "erro": msg, "em": agora()}, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- página oficial do deputado

def _qtd(trecho: str) -> list[int | None]:
    out: list[int | None] = []
    for m in re.finditer(r'class="presencas__qtd">\s*([^<]*?)\s*</span>', trecho):
        n = re.match(r"(\d+)", m.group(1).replace(".", ""))
        out.append(int(n.group(1)) if n else None)
    return out


def parse_pagina(h: str) -> dict:
    """Extrai da página https://www.camara.leg.br/deputados/{id}?ano=AAAA o que ela publica por ano.

    Não lê presença em plenário (outro coletor). Devolve None em campo que a página não trouxe.
    """
    out: dict = {"ano_pagina": None, "presenca_comissoes": None, "viagens_missao_oficial": None,
                 "passaporte_diplomatico": None, "imovel_funcional": None, "auxilio_moradia": None,
                 "pessoal_gabinete": None, "pessoal_gabinete_ativos": None, "pessoal_gabinete_texto": None}
    m = re.search(r"Atuação no Plenário e Comissões\s*(?:<[^>]+>\s*)*(\d{4})", h)
    if m:
        out["ano_pagina"] = int(m.group(1))
    i = h.find("em Comissões</a>")
    if i >= 0:
        fim = h.find("</section>", i)
        q = _qtd(h[i:fim])
        if len(q) == 3:
            out["presenca_comissoes"] = {"presencas": q[0], "ausencias_justificadas": q[1],
                                         "ausencias_nao_justificadas": q[2]}
    def beneficio(rotulo: str) -> str | None:
        """Texto do 'beneficio__info' dentro do bloco do benefício (até o </div> do bloco)."""
        i = h.find('beneficio__titulo">' + rotulo)
        if i < 0:
            return None
        j = h.find("</div>", i)
        b = h[i:j if j > 0 else i + 3000]
        m = re.search(r'class="beneficio__info[^"]*">(.*)', b, flags=re.S)
        if not m:
            return None
        return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip() or None

    v = beneficio("Viagens em missão oficial")
    if v is not None:
        out["viagens_missao_oficial"] = int(v) if v.isdigit() else v
    out["passaporte_diplomatico"] = beneficio("Passaporte diplomático")
    out["imovel_funcional"] = beneficio("Imóvel funcional")
    out["auxilio_moradia"] = beneficio("Auxílio-moradia")
    pg = beneficio("Pessoal de gabinete")
    if pg:
        # Ano corrente: "18 pessoas neste ano, sendo 14 ativas atualmente"; anos anteriores: "19 pessoas".
        # pessoal_gabinete = pessoas que passaram pelo gabinete no ano (o primeiro número); ativos = o segundo, que a
        # página só publica para o ano corrente (o portal chegou a mostrar o número do ano corrente como se fosse o de outro ano).
        n = re.match(r"(\d+)", pg)
        out["pessoal_gabinete"] = int(n.group(1)) if n else pg
        a = re.search(r"sendo\s+(\d+)\s+ativ", pg)
        out["pessoal_gabinete_ativos"] = int(a.group(1)) if a else None
        out["pessoal_gabinete_texto"] = pg
    return out


def url_pagina(dep: str, ano: int) -> str:
    return f"{SITE}/deputados/{dep}?ano={ano}"


def pagina(dep: str, ano: int) -> dict | None:
    pasta = CACHE / "paginas"
    pasta.mkdir(parents=True, exist_ok=True)
    f = pasta / f"{dep}-{ano}.json"
    if not f.exists():
        return None
    d = json.loads(f.read_text())
    g = CACHE / "paginas-html" / f"{dep}-{ano}.html.gz"
    if g.exists():  # reparse do HTML guardado: conserto no parser vale sem baixar de novo
        d.update(parse_pagina(gzip.decompress(g.read_bytes()).decode("utf-8", "replace")))
    return d


# A página do deputado muda depois: a ausência em comissão vira "justificada" quando a justificativa chega, dias depois
# (a mesma página, lida de manhã e à tarde do mesmo dia, já mostrou contagens diferentes). O ano corrente é
# relido quando a cópia passa da validade; o anterior também, até março (justificativas de dezembro).
VALIDADE_PAGINA_H = 20


def anos_a_renovar(anos, ref: str | None = None) -> set[int]:
    d = dt.date.fromisoformat(ref or hoje())
    return {a for a in anos if a == d.year or (a == d.year - 1 and d.month <= 3)}


def _vencida(f: Path, ref_iso: str) -> bool:
    try:
        lido = json.loads(f.read_text()).get("baixado_em")
        t0 = dt.datetime.strptime(lido, "%Y-%m-%dT%H:%M:%SZ")
        t1 = dt.datetime.strptime(ref_iso, "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, TypeError, OSError):
        return True
    return (t1 - t0).total_seconds() > VALIDADE_PAGINA_H * 3600


def presenca_oficial(dep: str, anos=ANOS) -> dict:
    """Presença em comissões publicada na página do deputado, por ano, com o dia em que a página foi lida."""
    oficial = {}
    for ano in anos:
        pg = pagina(dep, ano)
        if pg and pg.get("presenca_comissoes"):
            pc = pg["presenca_comissoes"]
            tot = sum(v for v in pc.values() if isinstance(v, int))
            oficial[str(ano)] = {**pc, "reunioes": tot, "prova": pg["url"], "lido_em": (pg.get("baixado_em") or "")[:10] or None}
    return oficial


def coletar_paginas(minutos: float, ids: list[str] | None = None, anos=ANOS) -> dict:
    fim = time.monotonic() + minutos * 60
    renovar, ref = anos_a_renovar(anos), agora()
    deps = ids or [d["id"] for d in deputados_l57()]
    pasta = CACHE / "paginas"
    pasta.mkdir(parents=True, exist_ok=True)
    (CACHE / "paginas-html").mkdir(parents=True, exist_ok=True)
    feitos = falta = 0
    for ano in anos:
        for dep in deps:
            f = pasta / f"{dep}-{ano}.json"
            if f.exists() and not (ano in renovar and _vencida(f, ref)):
                feitos += 1
                continue
            if time.monotonic() > fim:
                falta += 1
                continue
            url = url_pagina(dep, ano)
            try:
                corpo = pedir(url, aceitar="text/html", timeout=60)
            except urllib.error.HTTPError as e:
                _registrar_erro(url, f"HTTP {e.code}")
                falta += 1
                continue
            except RuntimeError as e:
                _registrar_erro(url, str(e))
                falta += 1
                continue
            h = corpo.decode("utf-8", "replace")
            (CACHE / "paginas-html" / f"{dep}-{ano}.html.gz").write_bytes(gzip.compress(corpo))
            d = parse_pagina(h)
            d.update({"url": url, "baixado_em": agora()})
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False))
            tmp.replace(f)
            feitos += 1
    print(f"paginas: {feitos} feitas, {falta} faltam", flush=True)
    return {"feitas": feitos, "faltam": falta}


# ---------------------------------------------------------------- comissões: cargos e presença

ORGAOS_FORA = {"PLEN"}  # presença em plenário é de outro coletor
TIPOS_DELIBERATIVA = {"Reunião Deliberativa"}


def _id_uri(u: str) -> str:
    return str(u).rstrip("/").rsplit("/", 1)[-1]


def _d(s) -> str:
    return (s or "")[:10]


def carregar_membros(com_api: bool = True) -> dict[str, list[dict]]:
    """dep -> [{orgao, sigla, nome, cargo, ini, fim, fonte}]: união do arquivo orgaosDeputados-L57 com a API
    /deputados/{id}/orgaos (cada uma traz registros que a outra não tem; conferência em comissoes.json)."""
    out: dict[str, list[dict]] = defaultdict(list)
    idx: dict[tuple, dict] = {}
    for o in arquivo("orgaosDeputados-L57"):
        dep = _id_uri(o["uriDeputado"])
        r = {"orgao": _id_uri(o["uriOrgao"]), "sigla": o.get("siglaOrgao"), "nome": o.get("nomeOrgao"),
             "cargo": o.get("cargo"), "ini": _d(o.get("dataInicio")), "fim": _d(o.get("dataFim")), "fonte": "arquivo"}
        k = (dep, r["orgao"], r["cargo"], r["ini"])
        if k in idx:
            continue
        idx[k] = r
        out[dep].append(r)
    if not com_api:
        return out
    pasta = CACHE / "api"
    for f in pasta.glob("*_orgaos_dataInicio=*.json") if pasta.exists() else []:
        d = json.loads(f.read_text())
        m = re.search(r"/deputados/(\d+)/orgaos", d["url"])
        if not m:
            continue
        dep = m.group(1)
        for x in d["dados"] or []:
            r = {"orgao": _id_uri(x.get("uriOrgao") or str(x.get("idOrgao"))), "sigla": x.get("siglaOrgao"),
                 "nome": x.get("nomeOrgao"), "cargo": x.get("titulo"), "ini": _d(x.get("dataInicio")),
                 "fim": _d(x.get("dataFim")), "fonte": "api"}
            k = (dep, r["orgao"], r["cargo"], r["ini"])
            if k in idx:
                idx[k]["fonte"] = "arquivo+api"
                continue
            idx[k] = r
            out[dep].append(r)
    return out


def condicao_na_data(membros: list[dict], orgao: str, data: str) -> str | None:
    """'titular' se algum cargo não-suplente vigia na data; 'suplente' se só suplência; None se não era membro.

    Cargos de direção (Presidente, Vice, Relator, Coordenador...) contam como titular: o regimento só dá esses
    cargos a membros, e o arquivo às vezes traz o cargo sem a linha 'Titular' (avisos em comissoes.json do portal).
    """
    cond = None
    for m in membros:
        if m["orgao"] != orgao:
            continue
        if m["ini"] and m["ini"] > data:
            continue
        if m["fim"] and m["fim"] < data:
            continue
        if m["cargo"] == "Suplente":
            cond = cond or "suplente"
        else:
            return "titular"
    return cond


def carregar_eventos(anos=ANOS, ate: str | None = None):
    """eventos encerrados de órgão (fora o Plenário) na janela, com órgãos e lista de presença."""
    ate = ate or hoje()
    eventos: dict[int, dict] = {}
    for a in anos:
        for e in arquivo(f"eventos-{a}"):
            eventos[int(e["id"])] = e
    orgs: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for a in anos:
        for x in arquivo(f"eventosOrgaos-{a}"):
            orgs[int(x["idEvento"])].append((_id_uri(x["uriOrgao"]), x.get("siglaOrgao")))
    pres: dict[int, set[str]] = defaultdict(set)
    for a in anos:
        for x in arquivo(f"eventosPresencaDeputados-{a}"):
            pres[int(x["idEvento"])].add(str(x["idDeputado"]))
    sel = {}
    for i, e in eventos.items():
        d = _d(e.get("dataHoraInicio"))
        if not (DESDE <= d <= ate):
            continue
        if not str(e.get("situacao") or "").startswith("Encerrada"):
            continue
        os_ = [o for o in orgs.get(i, []) if o[1] not in ORGAOS_FORA]
        if not os_:
            continue
        sel[i] = {"id": i, "data": d, "tipo": e.get("descricaoTipo"), "orgaos": os_, "presentes": pres.get(i, set())}
    return sel


def _zero():
    return {"reunioes": 0, "presente": 0, "ausente": 0, "sem_lista": 0}


def presenca_comissao(dep: str, membros: list[dict], eventos: dict, tipos=TIPOS_DELIBERATIVA) -> dict:
    """Presença do deputado nas reuniões (tipos) de órgãos de que era membro na data.

    reunioes = encerradas, de órgão do qual era membro na data, com lista de presença publicada (>= 1 nome).
    Sem lista publicada: não entra em reunioes, vai em sem_lista. Reunião conjunta conta uma vez; condição
    titular se titular em algum dos órgãos.
    """
    out = {"titular": _zero(), "suplente": _zero()}
    por_ano: dict[str, dict] = {}
    por_orgao: dict[str, dict] = {}
    ids = {"titular_presente": [], "titular_ausente": [], "suplente_presente": [], "suplente_ausente": []}
    fora = 0
    orgaos_dep = {m["orgao"] for m in membros}
    for i, e in sorted(eventos.items()):
        if e["tipo"] not in tipos:
            continue
        conds = []
        for org, sigla in e["orgaos"]:
            if org in orgaos_dep:
                c = condicao_na_data(membros, org, e["data"])
                if c:
                    conds.append((c, sigla))
        presente = dep in e["presentes"]
        if not conds:
            if presente:
                fora += 1
            continue
        cond = "titular" if any(c == "titular" for c, _ in conds) else "suplente"
        sigla = next(s for c, s in conds if c == cond)
        ano = e["data"][:4]
        pa = por_ano.setdefault(ano, {"titular": _zero(), "suplente": _zero()})
        po = por_orgao.setdefault(sigla, {"titular": _zero(), "suplente": _zero()})
        for alvo in (out[cond], pa[cond], po[cond]):
            if not e["presentes"]:
                alvo["sem_lista"] += 1
                continue
            alvo["reunioes"] += 1
            alvo["presente" if presente else "ausente"] += 1
        if e["presentes"]:
            ids[f"{cond}_{'presente' if presente else 'ausente'}"].append(i)
    out["por_ano"] = por_ano
    out["por_orgao"] = por_orgao
    out["presente_em_orgao_de_que_nao_era_membro"] = fora
    out["ids_eventos"] = ids
    return out


# ---------------------------------------------------------------- proposições: produtividade e emendas

TIPOS_PRODUCAO = ("PL", "PLP", "PEC", "PDL", "PRC")
# emendas e subemendas a proposições; fora: orçamentárias (EMO, SOR, SLD...), do Senado (EMS), adotadas pela
# comissão (EMC-A, SBE-A, SBT-A: autoria é da comissão) e destaques (DTQ).
TIPOS_EMENDA = {
    "EMC": "Emenda na Comissão", "EMP": "Emenda de Plenário", "EMR": "Emenda de Relator",
    "ESB": "Emenda ao Substitutivo", "ERD": "Emenda de Redação", "EMA": "Emenda Aglutinativa",
    "SBE": "Subemenda", "SBR": "Subemenda de Relator", "SSP": "Subemenda Substitutiva de Plenário",
    "SBT": "Substitutivo",
}
SIT_NORMA = {"Transformado em Norma Jurídica"}
SIT_ARQUIVADA = {"Arquivada"}
SIT_ENCERRADA_SEM_NORMA = {"Retirado pelo(a) Autor(a)", "Perdeu a Eficácia", "Prejudicialidade",
                           "Tramitação Finalizada", "Transformado em nova proposição"}
FICHA = "https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao={id}"


def grupo_situacao(s: str | None) -> str:
    s = (s or "").strip()
    if s in SIT_NORMA:
        return "norma"
    if s in SIT_ARQUIVADA:
        return "arquivada"
    if s in SIT_ENCERRADA_SEM_NORMA:
        return "encerrada_sem_norma"
    if not s:
        return "sem_situacao"
    return "aguardando"


def carregar_proposicoes(tipos: set[str], anos=ANOS) -> tuple[dict, dict]:
    """(proposições da janela por id, autores por id [(dep, ordem)]) dos arquivos anuais."""
    props: dict[int, dict] = {}
    for a in anos:
        for p in arquivo(f"proposicoes-{a}"):
            if p.get("siglaTipo") not in tipos:
                continue
            d = _d(p.get("dataApresentacao"))
            if d < DESDE:
                continue
            st = p.get("ultimoStatus") or {}
            props[int(p["id"])] = {
                "id": int(p["id"]), "tipo": p["siglaTipo"], "numero": p.get("numero"), "ano": p.get("ano"),
                "apresentacao": d, "situacao": st.get("descricaoSituacao") or "",
                "data_status": _d(st.get("data")),
                "principal": _id_uri(p["uriPropPrincipal"]) if p.get("uriPropPrincipal") else None,
            }
    autores: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for a in anos:
        for x in arquivo(f"proposicoesAutores-{a}"):
            i = int(x["idProposicao"])
            if i not in props or x.get("tipoAutor") != "Deputado(a)":
                continue
            dep = str(x.get("idDeputadoAutor") or _id_uri(x.get("uriAutor", "")))
            try:
                ordem = int(x.get("ordemAssinatura") or 0)
            except ValueError:
                ordem = 0
            autores[i].append((dep, ordem))
    return props, autores


def _media(xs: list[int]) -> float | None:
    return round(sum(xs) / len(xs), 1) if xs else None


def _mediana(xs: list[int]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _dias(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def resumo_producao(ids: list[int], props: dict, ref: str) -> dict:
    grupos: dict[str, list[int]] = defaultdict(list)
    por_tipo: Counter = Counter()
    por_sit: Counter = Counter()
    t_norma, t_arq, idade_ag, parado_ag = [], [], [], []
    for i in sorted(ids):
        p = props[i]
        g = grupo_situacao(p["situacao"])
        grupos[g].append(i)
        por_tipo[p["tipo"]] += 1
        por_sit[p["situacao"] or "(sem situação)"] += 1
        if g == "norma" and p["data_status"]:
            t_norma.append(_dias(p["apresentacao"], p["data_status"]))
        elif g == "arquivada" and p["data_status"]:
            t_arq.append(_dias(p["apresentacao"], p["data_status"]))
        elif g == "aguardando":
            idade_ag.append(_dias(p["apresentacao"], ref))
            if p["data_status"]:
                parado_ag.append(_dias(p["data_status"], ref))
    total = len(ids)
    return {
        "total": total,
        "norma": len(grupos["norma"]), "arquivada": len(grupos["arquivada"]),
        "encerrada_sem_norma": len(grupos["encerrada_sem_norma"]), "aguardando": len(grupos["aguardando"]),
        "sem_situacao": len(grupos["sem_situacao"]),
        "sem_situacao_apensada": sum(1 for i in grupos["sem_situacao"] if props[i]["principal"]),
        "taxa_norma": round(len(grupos["norma"]) / total, 4) if total else None,
        "por_tipo": dict(por_tipo), "por_situacao": dict(por_sit),
        "dias_ate_norma": {"media": _media(t_norma), "mediana": _mediana(t_norma), "n": len(t_norma)},
        "dias_ate_arquivar": {"media": _media(t_arq), "mediana": _mediana(t_arq), "n": len(t_arq)},
        "aguardando_idade_dias": {"media": _media(idade_ag), "mediana": _mediana(idade_ag), "n": len(idade_ag)},
        "aguardando_dias_desde_ultimo_status": {"media": _media(parado_ag), "mediana": _mediana(parado_ag),
                                                "n": len(parado_ag)},
        "ids": {k: v for k, v in grupos.items()},
    }


# ---------------------------------------------------------------- norma de cada proposição que virou norma
# A Câmara registra na tramitação o número da norma ("Transformado na Lei Ordinária 15191/2025. DOU 11/08/2025 ...",
# códigos 251 e 1012); o Senado publica a norma, com o endereço oficial do texto (normas.leg.br), em
# /dadosabertos/legislacao. Os dois vêm da fonte; nada é montado por padrão de endereço.
SENADO_LEG = "https://legis.senado.leg.br/dadosabertos/legislacao"
INTERVALO["legis.senado.leg.br"] = 1.0
RX_NORMA = re.compile(r"Transformad[oa]\s+n[ao]s?\s+(Lei Ordinária|Lei Complementar|Decreto Legislativo|Emenda Constitucional|"
                      r"Resolução da Câmara dos Deputados|Resolução)\s*(?:n[º°o.]*\s*)?([\d.]+)\s*/\s*(\d{4})", re.I)
TIPO_NOME = {"lei ordinária": "Lei", "lei complementar": "Lei Complementar", "decreto legislativo": "Decreto Legislativo",
             "emenda constitucional": "Emenda Constitucional", "resolução": "Resolução",
             "resolução da câmara dos deputados": "Resolução da Câmara dos Deputados"}
TIPO_SENADO = {"lei": "LEI", "lei complementar": "LCP", "decreto legislativo": "DLG", "emenda constitucional": "EMC"}
COD_NORMA = {"251", "1012"}


def norma_da_tramitacao(eventos: list[dict]) -> dict | None:
    """{tipo, numero, ano, dou} do último evento de transformação em norma, lido do despacho oficial."""
    for e in sorted(eventos or [], key=lambda e: ((e.get("dataHora") or "")[:10], e.get("sequencia") or 0), reverse=True):
        if str(e.get("codTipoTramitacao")) not in COD_NORMA:
            continue
        m = RX_NORMA.search(e.get("despacho") or "")
        if m:
            dou = re.search(r"DOU[^.]*?(\d{2}[/ ]\d{2}[/ ]\d{2,4})", e.get("despacho") or "")
            return {"tipo": TIPO_NOME.get(m.group(1).lower(), m.group(1)), "numero": int(m.group(2).replace(".", "")),
                    "ano": int(m.group(3)), "dou": dou.group(1).replace(" ", "/") if dou else None,
                    "data_evento": (e.get("dataHora") or "")[:10]}
    return None


def _senado_json(url: str) -> dict | None:
    pasta = CACHE / "normas"
    pasta.mkdir(parents=True, exist_ok=True)
    f = pasta / (_nome_cache(url) + ".json")
    if f.exists():
        return json.loads(f.read_text())
    try:
        d = json.loads(pedir(url))
    except (urllib.error.HTTPError, RuntimeError, ValueError) as e:
        _registrar_erro(url, str(e)[:120])
        return None
    f.write_text(json.dumps(d, ensure_ascii=False))
    return d


def norma_no_senado(n: dict, rede: bool = True) -> dict | None:
    """Nome oficial e endereço do texto da norma no Senado (lista por tipo, número e ano; depois o detalhe)."""
    tp = TIPO_SENADO.get(n["tipo"].lower())
    if not tp:
        return None
    url = f"{SENADO_LEG}/lista?tipo={tp}&numero={n['numero']}&ano={n['ano']}"
    lst = _senado_json(url) if rede else (_cache_senado(url))
    docs = (((lst or {}).get("ListaDocumento") or {}).get("documentos") or {}).get("documento") or []
    docs = docs if isinstance(docs, list) else [docs]
    docs = [d for d in docs if str(d.get("numero")) == str(n["numero"]) and str(d.get("anoassinatura")) == str(n["ano"])]
    if len(docs) != 1:
        return None
    du = f"{SENADO_LEG}/{docs[0]['id']}"
    det = _senado_json(du) if rede else _cache_senado(du)
    dd = ((((det or {}).get("DetalheDocumento") or {}).get("documentos") or {}).get("documento") or [{}])
    ident = (dd[0] if isinstance(dd, list) else dd).get("identificacao") or {}
    return {"nome": docs[0].get("normaNome"), "u": ident.get("urlDocumento"), "prova": du}


def _cache_senado(url: str) -> dict | None:
    f = CACHE / "normas" / (_nome_cache(url) + ".json")
    return json.loads(f.read_text()) if f.exists() else None


def ids_com_norma() -> list[int]:
    props, autores = carregar_proposicoes(set(TIPOS_PRODUCAO))
    return sorted(i for i in props if grupo_situacao(props[i]["situacao"]) == "norma" and i in autores)


def coletar_normas(minutos: float) -> dict:
    """Tramitação (Câmara) e norma (Senado) de cada proposição de deputado que virou norma; retomável."""
    fim = time.monotonic() + minutos * 60
    feitas = falta = 0
    for i in ids_com_norma():
        if time.monotonic() > fim:
            falta += 1
            continue
        try:
            tr = api_json(f"/proposicoes/{i}/tramitacoes", sub="tramitacoes")
        except (urllib.error.HTTPError, RuntimeError) as e:
            _registrar_erro(f"{API}/proposicoes/{i}/tramitacoes", str(e)[:120])
            falta += 1
            continue
        n = norma_da_tramitacao(tr.get("dados") or [])
        if n:
            norma_no_senado(n)
        feitas += 1
    print(f"normas: {feitas} feitas, {falta} faltam", flush=True)
    return {"feitas": feitas, "faltam": falta}


def normas_lidas(ids) -> dict:
    """{id: {rotulo, tipo, numero, ano, dou, u, prova_camara, prova_senado}} só do cache (montar não usa a rede)."""
    out = {}
    for i in ids:
        tr = _cache_api(f"/proposicoes/{i}/tramitacoes") or _cache_sub("tramitacoes", f"/proposicoes/{i}/tramitacoes")
        n = norma_da_tramitacao((tr or {}).get("dados") or [])
        if not n:
            continue
        s = norma_no_senado(n, rede=False) or {}
        out[str(i)] = {"rotulo": s.get("nome") or f"{n['tipo']} nº {n['numero']:,}/{n['ano']}".replace(",", "."),
                       **n, "u": s.get("u"), "prova_camara": f"{API}/proposicoes/{i}/tramitacoes", "prova_senado": s.get("prova")}
    return out


def _cache_sub(sub: str, caminho: str) -> dict | None:
    f = CACHE / sub / (_nome_cache(API + caminho) + ".json")
    return json.loads(f.read_text()) if f.exists() else None


def produtividade(props: dict, autores: dict, ref: str) -> dict:
    prim: dict[str, list[int]] = defaultdict(list)
    todos: dict[str, list[int]] = defaultdict(list)
    for i, lst in autores.items():
        for dep, ordem in set(lst):
            todos[dep].append(i)
            if ordem == 1:
                prim[dep].append(i)
    out = {}
    for dep in set(todos):
        r_todos = resumo_producao(sorted(set(todos[dep])), props, ref)
        r_prim = resumo_producao(sorted(set(prim.get(dep, []))), props, ref)
        # ids por item só para primeiro autor (a lista de coautoria é grande); da coautoria, só os que viraram norma
        r_todos["ids"] = {"norma": r_todos["ids"].get("norma", [])}
        out[dep] = {"primeiro_autor": r_prim, "autor_ou_coautor": r_todos}
    return out


def emendas(props: dict, autores: dict) -> dict:
    out = {}
    por_dep: dict[str, dict] = defaultdict(lambda: {"prim": [], "todos": []})
    for i, lst in autores.items():
        for dep, ordem in set(lst):
            por_dep[dep]["todos"].append(i)
            if ordem == 1:
                por_dep[dep]["prim"].append(i)
    for dep, d in por_dep.items():
        prim = sorted(set(d["prim"]))
        todos = sorted(set(d["todos"]))
        out[dep] = {
            "primeiro_autor": {"total": len(prim), "por_tipo": dict(Counter(props[i]["tipo"] for i in prim)),
                               "proposicoes_emendadas": len({props[i]["principal"] for i in prim if props[i]["principal"]}),
                               "ids": prim},
            "autor_ou_coautor": {"total": len(todos), "por_tipo": dict(Counter(props[i]["tipo"] for i in todos))},
        }
    return out


# ---------------------------------------------------------------- carreira

def _cache_api(caminho: str) -> dict | None:
    f = CACHE / "api" / (_nome_cache(API + caminho) + ".json")
    return json.loads(f.read_text()) if f.exists() else None




# Saída e entrada do exercício: o gatilho é a troca de `situacao` entre registros
# consecutivos do histórico (Exercício <-> outra), e o texto oficial é só o motivo. A recontagem de votos de 2025 e a
# retotalização de 2026 vêm como "DIVERSO - Decisão da Mesa - ..." e mudam a situação sem a palavra "Saída".
SITUACAO_TXT = {"SUPLENCIA": "Suplência", "CONVOCADO": "Convocado", "VACANCIA": "Vacância", "SUSPENSO": "Suspenso",
                "FIM_MANDATO": "Fim de mandato", "Licença": "Licença", "Exercício": "Exercício"}
# Trecho oficial do texto do status: a partir do último marcador conhecido. O que vem antes (anotação livre da
# secretaria, às vezes com nome de servidor) nunca é motivo.
_MARCADOR = re.compile(r"(Saída - |Entrada - |Decisão da Mesa - |Convocação Eleito ou Suplente|Negativas de Recusa de Convocação - )")


def trecho_oficial(t: str | None) -> str | None:
    t = re.sub(r"\s+", " ", t or "").strip()
    if not t:
        return None
    ms = list(_MARCADOR.finditer(t))
    if not ms:
        return None
    m = ms[-1]
    r = t[m.end():] if m.group(1) in ("Saída - ", "Entrada - ") else t[m.start():]
    return r.replace("Decisão da Mesa - ", "Decisão da Mesa: ").strip(" -/") or None


def movimentos_exercicio(eventos: list[dict], brutos: list[str | None]) -> tuple[list[dict], list[dict]]:
    """Saídas e entradas do exercício. Duas portas, e nenhuma perde o que a outra pega:
    - o texto oficial do registro diz "Saída - ..." ou "Entrada - ..." (licença renovada, renúncia durante licença:
      a situação não muda e o registro conta);
    - a situação muda: de Exercício (alcançado por uma entrada) para outra é saída; de uma situação conhecida fora
      do exercício (Suplência, Convocado, Licença...) para Exercício é entrada (recontagem, retotalização,
      restabelecimento por decisão da Mesa).
    Registro "Exercício" sem entrada (anotação antes da posse) não abre exercício, para a mudança seguinte não
    virar saída."""
    saidas, entradas = [], []
    estado = None  # True = em exercício por uma entrada; False = fora (situação conhecida); None = não se sabe
    for e, b in zip(eventos, brutos):
        b = re.sub(r"\s+", " ", b or "").strip()
        s = e["situacao"]
        txt_sai = b.startswith("Saída")
        txt_ent = b.startswith("Entrada") or "/ Entrada - " in b
        if txt_sai or (estado is True and s and s != "Exercício"):
            saidas.append({"data": e["data"], "motivo": e["descricao"] or f"situação passou a {SITUACAO_TXT.get(s, s)} no histórico oficial"})
            estado = False
        elif txt_ent or (estado is False and s == "Exercício"):
            entradas.append({"data": e["data"], "motivo": e["descricao"] or "volta ao exercício (situação Exercício no histórico oficial)"})
            estado = True
        elif s and s != "Exercício":
            estado = False
    return saidas, entradas


def carreira(dep: str, profs: dict, ocups: dict) -> dict | None:
    det = _cache_api(f"/deputados/{dep}")
    hist = _cache_api(f"/deputados/{dep}/historico")
    mext = _cache_api(f"/deputados/{dep}/mandatosExternos")
    if hist is None or det is None or mext is None:
        return None
    h = sorted(hist["dados"] or [], key=lambda x: x.get("dataHora") or "")
    janela = [x for x in h if (x.get("dataHora") or "")[:10] >= DESDE and x.get("idLegislatura") in (LEGISLATURA, None)]
    eventos = [{"data": (x.get("dataHora") or "")[:10], "situacao": x.get("situacao"),
                "condicao": x.get("condicaoEleitoral"), "partido": x.get("siglaPartido"),
                "descricao": trecho_oficial(x.get("descricaoStatus"))} for x in janela]
    partidos: list[str] = []
    for x in janela:
        p = x.get("siglaPartido")
        if p and (not partidos or partidos[-1] != p):
            partidos.append(p)
    saidas, entradas = movimentos_exercicio(eventos, [x.get("descricaoStatus") for x in janela])
    # Situação de hoje pelo mesmo histórico, conferida com o cadastro (/deputados/{id}, ultimoStatus): a ficha e o
    # detector de exercício leem a mesma coisa e não podem se contradizer
    ult = next((e for e in reversed(eventos) if e["situacao"]), None)
    cad = ((det["dados"] or {}).get("ultimoStatus") or {}).get("situacao")
    movs = sorted(saidas + entradas, key=lambda x: x["data"])
    exercicio_atual = None if ult is None else {
        "em_exercicio": ult["situacao"] == "Exercício", "desde": movs[-1]["data"] if movs else ult["data"],
        "situacao": SITUACAO_TXT.get(ult["situacao"], ult["situacao"]),
        "confere_com_cadastro": None if not cad else (cad == "Exercício") == (ult["situacao"] == "Exercício")}
    legs = sorted({x.get("idLegislatura") for x in h if isinstance(x.get("idLegislatura"), int)
                   and x["idLegislatura"] < LEGISLATURA})
    return {
        "escolaridade": (det["dados"] or {}).get("escolaridade"),
        "profissoes": sorted({p for p in profs.get(dep, []) if p}),
        "ocupacoes": ocups.get(dep, []),
        "mandatos_externos": [{"cargo": m.get("cargo"), "uf": m.get("siglaUf"), "municipio": m.get("municipio"),
                               "ano_inicio": m.get("anoInicio"), "ano_fim": m.get("anoFim"),
                               "partido": m.get("siglaPartidoEleicao")} for m in (mext["dados"] or [])],
        "legislaturas_anteriores_na_camara": legs,
        "historico_na_janela": {"registros": len(eventos), "eventos": eventos},
        "partidos_na_janela": partidos,
        "trocas_de_partido": max(0, len(partidos) - 1),
        "saidas_do_exercicio": {"n": len(saidas), "de_registros": len(eventos), "lista": saidas},
        "entradas_no_exercicio": {"n": len(entradas), "lista": entradas},
        "situacoes_registradas": dict(Counter(e["situacao"] for e in eventos if e["situacao"])),
        "exercicio_atual": exercicio_atual,
        "prova": {"historico": f"{API}/deputados/{dep}/historico",
                  "mandatos_externos": f"{API}/deputados/{dep}/mandatosExternos",
                  "profissoes": f"{API}/deputados/{dep}/profissoes",
                  "ocupacoes": f"{API}/deputados/{dep}/ocupacoes",
                  "escolaridade": f"{API}/deputados/{dep}"},
    }


def carregar_prof_ocup() -> tuple[dict, dict]:
    profs: dict[str, list[str]] = defaultdict(list)
    for p in arquivo("deputadosProfissoes"):
        if p.get("titulo"):
            profs[str(p["id"])].append(p["titulo"].strip())
    ocups: dict[str, list[dict]] = defaultdict(list)
    for o in arquivo("deputadosOcupacoes"):
        if o.get("titulo") or o.get("entidade"):
            ocups[str(o["id"])].append({"titulo": (o.get("titulo") or "").strip() or None,
                                        "entidade": (o.get("entidade") or "").strip() or None,
                                        "uf": o.get("entidadeUF") or None, "ano_inicio": o.get("anoInicio") or None,
                                        "ano_fim": o.get("anoFim") or None})
    return profs, ocups


# ---------------------------------------------------------------- montagem

def _meta(fonte, regra, extra=None) -> dict:
    m = {"fonte": fonte, "regra": regra, "gerado_em": agora(),
         "janela": {"desde": DESDE, "ate": hoje(), "legislatura": LEGISLATURA}}
    if extra:
        m.update(extra)
    return m


def _gravar(nome: str, obj: dict) -> Path:
    SAIDA.mkdir(parents=True, exist_ok=True)
    f = SAIDA / nome
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    tmp.replace(f)
    return f


def montar_comissoes(deps: list[dict]) -> dict:
    membros = carregar_membros()
    orgaos = {_id_uri(o["uri"]): o for o in arquivo("orgaos")}
    eventos = carregar_eventos()
    lideres = (_cache_api(f"/legislaturas/{LEGISLATURA}/lideres?itens=100") or {}).get("dados") or []
    mesa_api = (_cache_api(f"/legislaturas/{LEGISLATURA}/mesa") or {}).get("dados") or []
    mesa_arq = [m for m in arquivo("legislaturasMesas") if str(m.get("idLegislatura")) == str(LEGISLATURA)]
    lid_por: dict[str, list] = defaultdict(list)
    for l in lideres:
        p = l.get("parlamentar") or {}
        lid_por[str(p.get("id"))].append({"titulo": l.get("titulo"), "bancada": (l.get("bancada") or {}).get("nome"),
                                          "tipo_bancada": (l.get("bancada") or {}).get("tipo"),
                                          "inicio": _d(l.get("dataInicio")), "fim": _d(l.get("dataFim")) or None})
    mesa_por: dict[str, list] = defaultdict(list)
    vistos = set()
    for m in mesa_arq:
        k = (str(m["idDeputado"]), m["cargo"], _d(m["dataInicio"]))
        vistos.add(k)
        mesa_por[k[0]].append({"cargo": m["cargo"], "inicio": k[2], "fim": _d(m.get("dataFim")) or None,
                               "fonte": "arquivo legislaturasMesas"})
    for m in mesa_api:
        k = (str(m["id"]), m.get("titulo"), _d(m.get("dataInicio")))
        if k not in vistos:
            mesa_por[k[0]].append({"cargo": k[1], "inicio": k[2], "fim": _d(m.get("dataFim")) or None,
                                   "fonte": "API legislaturas/57/mesa"})
    pessoas = {}
    for d in deps:
        dep = d["id"]
        ms = membros.get(dep, [])
        cargos = []
        for m in sorted(ms, key=lambda x: (x["ini"], x["sigla"] or "")):
            if m["fim"] and m["fim"] < DESDE:
                continue
            o = orgaos.get(m["orgao"], {})
            cargos.append({"orgao_id": int(m["orgao"]), "sigla": m["sigla"], "orgao": o.get("nome") or m["nome"],
                           "tipo_orgao": o.get("tipoOrgao"), "cargo": m["cargo"], "inicio": m["ini"],
                           "fim": m["fim"] or None, "fonte": m.get("fonte"),
                           "prova": f"{API}/orgaos/{m['orgao']}/membros?dataInicio={m['ini'] or DESDE}"})
        direcao = [c for c in cargos if c["cargo"] not in ("Titular", "Suplente")]
        org_tit = {c["orgao_id"] for c in cargos if c["cargo"] != "Suplente"}
        org_sup = {c["orgao_id"] for c in cargos if c["cargo"] == "Suplente"}
        pres = presenca_comissao(dep, ms, eventos)
        oficial = presenca_oficial(dep)
        pessoas[dep] = {
            "nome": d["nome"],
            "cargos": {"registros": len(cargos), "orgaos_distintos": len({c["orgao_id"] for c in cargos}),
                       "orgaos_como_titular": len(org_tit), "orgaos_como_suplente": len(org_sup),
                       "cargos_de_direcao": len(direcao),
                       "por_cargo": dict(Counter(c["cargo"] for c in cargos)),
                       "lista": cargos,
                       "prova": f"{API}/deputados/{dep}/orgaos?dataInicio={DESDE}&itens=100"},
            "mesa": mesa_por.get(dep, []),
            "liderancas": sorted(lid_por.get(dep, []), key=lambda x: x["inicio"]),
            "presenca_comissao": {**pres, "prova": f"{API}/eventos/{{id}}/deputados",
                                  "prova_reuniao": f"{SITE}/evento-legislativo/{{id}}"},
            "presenca_comissao_oficial": oficial,
        }
    conf = conferir_oficial(pessoas, membros, eventos)
    return pessoas, conf


def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sx = sum((x - mx) ** 2 for x in xs) ** 0.5
    sy = sum((y - my) ** 2 for y in ys) ** 0.5
    return round(sxy / (sx * sy), 3) if sx and sy else None


TIPOS_TECNICOS = {"Visita Técnica", "Teste do Painel Eletrônico", "Evento Técnico", "Seminário", "Mesa Redonda",
                  "Reunião Técnica", "Visita Oficial", "Diligência"}


def conferir_oficial(pessoas: dict, membros: dict, eventos: dict) -> dict:
    """Compara, por deputado e ano, o que a página oficial publica com o cálculo dos dados abertos.

    Leituras do cálculo (tipos de evento; condições que contam presença; condições que contam ausência):
      a: deliberativa; titular; titular            b: deliberativa; titular+suplente; titular+suplente
      c: qualquer reunião; titular+suplente; titular+suplente
      d: qualquer reunião menos eventos técnicos/visitas; titular+suplente; titular
    Mede pares iguais, pares a até 10% e correlação. Nenhum número da saída é ajustado por isto.
    """
    todos = {e["tipo"] for e in eventos.values()}
    T, S = ("titular",), ("titular", "suplente")
    variantes = {"a_deliberativa_titular": (TIPOS_DELIBERATIVA, T, T),
                 "b_deliberativa_titular_ou_suplente": (TIPOS_DELIBERATIVA, S, S),
                 "c_qualquer_reuniao_titular_ou_suplente": (todos, S, S),
                 "d_reunioes_sem_tecnicas_presenca_tit_ou_sup_ausencia_tit": (todos - TIPOS_TECNICOS, S, T)}
    pares = []
    for dep, p in pessoas.items():
        if not p["presenca_comissao_oficial"]:
            continue
        calc = {k: presenca_comissao(dep, membros.get(dep, []), eventos, v[0])["por_ano"] for k, v in variantes.items()}
        for ano, of in p["presenca_comissao_oficial"].items():
            if not all(isinstance(of.get(x), int) for x in ("presencas", "ausencias_justificadas",
                                                             "ausencias_nao_justificadas")):
                continue
            linha = {"dep": dep, "ano": ano, "oficial_presencas": of["presencas"],
                     "oficial_ausencias": of["ausencias_justificadas"] + of["ausencias_nao_justificadas"]}
            for k, (_, cp, ca) in variantes.items():
                pa = calc[k].get(ano, {})
                linha[k] = {"presente": sum(pa.get(c, {}).get("presente", 0) for c in cp),
                            "ausente": sum(pa.get(c, {}).get("ausente", 0) for c in ca)}
            pares.append(linha)

    def medir(xs, ys):
        return {"iguais": sum(1 for x, y in zip(xs, ys) if x == y),
                "ate_10pct": sum(1 for x, y in zip(xs, ys) if abs(x - y) <= max(1, 0.1 * y)),
                "correlacao": _pearson(xs, ys), "soma_calculo": sum(xs), "soma_oficial": sum(ys)}

    out = {"pares_deputado_ano": len(pares), "variantes": {}}
    for k in variantes:
        out["variantes"][k] = {
            "presencas": medir([l[k]["presente"] for l in pares], [l["oficial_presencas"] for l in pares]),
            "ausencias": medir([l[k]["ausente"] for l in pares], [l["oficial_ausencias"] for l in pares]),
        }
    out["amostra"] = pares[:20]
    return out


def conferir_arquivo_api(deps: list[dict]) -> dict:
    """Amostra: o que a API por deputado devolve (orgaos, profissoes, ocupacoes) bate com os arquivos?"""
    membros = carregar_membros(com_api=False)
    profs, ocups = carregar_prof_ocup()
    org = {"deputados": 0, "iguais": 0, "so_api": 0, "so_arquivo": 0, "exemplos": []}
    po = {"deputados": 0, "profissoes_iguais": 0, "ocupacoes_iguais": 0}
    for d in deps:
        i = d["id"]
        r = _cache_api(f"/deputados/{i}/orgaos?dataInicio={DESDE}&itens=100&ordem=ASC&ordenarPor=dataInicio")
        if r is None:
            continue
        api = {(_id_uri(x.get("uriOrgao") or str(x.get("idOrgao"))), x.get("titulo"), _d(x.get("dataInicio")))
               for x in r["dados"]}
        arq = {(m["orgao"], m["cargo"], m["ini"]) for m in membros.get(i, []) if not m["fim"] or m["fim"] >= DESDE}
        org["deputados"] += 1
        org["iguais"] += api == arq
        org["so_api"] += len(api - arq)
        org["so_arquivo"] += len(arq - api)
        if api != arq and len(org["exemplos"]) < 5:
            org["exemplos"].append({"dep": i, "so_api": sorted(api - arq)[:3], "so_arquivo": sorted(arq - api)[:3]})
        rp = _cache_api(f"/deputados/{i}/profissoes")
        ro = _cache_api(f"/deputados/{i}/ocupacoes")
        if rp is not None and ro is not None:
            po["deputados"] += 1
            po["profissoes_iguais"] += {x.get("titulo") for x in rp["dados"] if x.get("titulo")} == set(profs.get(i, []))
            po["ocupacoes_iguais"] += ({(x.get("titulo") or None, x.get("entidade") or None) for x in ro["dados"]
                                        if x.get("titulo") or x.get("entidade")}
                                       == {(o["titulo"], o["entidade"]) for o in ocups.get(i, [])})
    return {"orgaos": org, "profissoes_ocupacoes": po}


def montar() -> None:
    deps = deputados_l57()
    ids = [d["id"] for d in deps]
    ref = hoje()

    # comissões
    pessoas, conf_of = montar_comissoes(deps)
    conf_api = conferir_arquivo_api(deps)
    n_of = sum(1 for p in pessoas.values() if p["presenca_comissao_oficial"])
    _gravar("comissoes.json", {
        "meta": _meta(
            {"membros": ARQUIVOS["orgaosDeputados-L57"], "orgaos": ARQUIVOS["orgaos"],
             "mesa": [ARQUIVOS["legislaturasMesas"], f"{API}/legislaturas/{LEGISLATURA}/mesa"],
             "liderancas": f"{API}/legislaturas/{LEGISLATURA}/lideres",
             "eventos": [ARQUIVOS[f"eventos-{a}"] for a in ANOS],
             "eventos_orgaos": [ARQUIVOS[f"eventosOrgaos-{a}"] for a in ANOS],
             "presencas": [ARQUIVOS[f"eventosPresencaDeputados-{a}"] for a in ANOS],
             "oficial": f"{SITE}/deputados/{{id}}?ano={{ano}}"},
            {"cargos": "todo registro do arquivo orgaosDeputados-L57 com fim vazio ou >= início da janela; "
                       "cargos de direção = tudo que não é Titular nem Suplente",
             "presenca_comissao": "evento com situação 'Encerrada*', tipo 'Reunião Deliberativa', de órgão que não "
                                  "é o Plenário, do qual o deputado era membro na data (titular: qualquer cargo "
                                  "não-suplente vigente; suplente: só suplência); reunioes = as que têm lista de "
                                  "presença publicada (>= 1 deputado no arquivo eventosPresencaDeputados); sem "
                                  "lista não é falta e vai em sem_lista; reunião conjunta conta uma vez; a lista "
                                  "de presença não distingue ausência justificada",
             "presenca_comissao_oficial": "números que a página do deputado publica em 'Presença em Comissões' "
                                          "(presenças, ausências justificadas e não justificadas) para o ano; "
                                          "reunioes = soma das três; lido_em = dia em que a página foi lida (o "
                                          "ano corrente é relido a cada coleta, e o anterior até março, porque a "
                                          "justificativa da ausência chega depois). A Câmara não publica a regra nem a lista "
                                          "por reunião em página permitida pelo robots.txt (/deputados/*/* é "
                                          "Disallow); não coincide com o cálculo dos dados abertos",
             "liderancas": "API legislaturas/57/lideres (titulo: Líder, Vice-Líder etc., por bancada)",
             "mesa": "arquivo legislaturasMesas (L57), completado pela API legislaturas/57/mesa"}),
        "pessoas_com_oficial": n_of,
        "conferencia_oficial": conf_of,
        "conferencia_arquivo_api": conf_api["orgaos"],
        "pessoas": pessoas,
    })

    # carreira
    profs, ocups = carregar_prof_ocup()
    carr = {}
    sem = []
    for d in deps:
        c = carreira(d["id"], profs, ocups)
        if c is None:
            sem.append(d["id"])
        else:
            carr[d["id"]] = {"nome": d["nome"], **c}
    _gravar("carreira.json", {
        "meta": _meta({"historico": f"{API}/deputados/{{id}}/historico",
                       "mandatos_externos": f"{API}/deputados/{{id}}/mandatosExternos",
                       "escolaridade": f"{API}/deputados/{{id}}",
                       "profissoes": ARQUIVOS["deputadosProfissoes"], "ocupacoes": ARQUIVOS["deputadosOcupacoes"]},
                      {"historico_na_janela": "registros do histórico com data >= início da janela e "
                                              "legislatura 57; partidos_na_janela = sequência de siglas sem "
                                              "repetição consecutiva; trocas = len-1",
                       "saidas_do_exercicio": "registro em que a situação passa de Exercício para outra (licença, "
                                              "afastamento para cargo no Executivo, suplência por recontagem ou "
                                              "retotalização, renúncia, perda de mandato, falecimento...); motivo = "
                                              "o trecho oficial do texto do registro",
                       "entradas_no_exercicio": "registro em que a situação passa a Exercício (posse, reassunção, "
                                                "titular por recontagem ou retotalização)",
                       "exercicio_atual": "situação do último registro do histórico; confere_com_cadastro = se bate "
                                          "com ultimoStatus de /deputados/{id}",
                       "legislaturas_anteriores": "legislaturas < 57 que aparecem no histórico da API",
                       "dados_pessoais": "CPF, nascimento, e-mail, telefone e gabinete não são lidos para a saída"}),
        "deputados": len(deps), "coletados": len(carr), "sem_coleta": sem,
        "conferencia_arquivo_api": conf_api["profissoes_ocupacoes"],
        "pessoas": carr,
    })

    # viagens
    viag = {}
    falta_pag = 0
    for d in deps:
        anos = {}
        rec = None
        for ano in ANOS:
            pg = pagina(d["id"], ano)
            if pg is None:
                falta_pag += 1
                continue
            anos[str(ano)] = {"viagens_missao_oficial": pg.get("viagens_missao_oficial"), "prova": pg["url"]}
            if ano == max(ANOS):
                rec = {k: pg.get(k) for k in ("passaporte_diplomatico", "imovel_funcional", "auxilio_moradia",
                                               "pessoal_gabinete", "pessoal_gabinete_ativos", "pessoal_gabinete_texto")}
                rec["prova"] = pg["url"]
        if anos:
            nums = [v["viagens_missao_oficial"] for v in anos.values() if isinstance(v["viagens_missao_oficial"], int)]
            viag[d["id"]] = {"nome": d["nome"], "por_ano": anos,
                             "total_anos_com_dado": sum(nums), "anos_com_dado": len(nums),
                             "anos_sem_dado": sorted(a for a, v in anos.items()
                                                     if not isinstance(v["viagens_missao_oficial"], int)),
                             "recursos_pagina_atual": rec}
    _gravar("viagens.json", {
        "meta": _meta({"pagina": f"{SITE}/deputados/{{id}}?ano={{ano}}"},
                      {"viagens_missao_oficial": "número que a página oficial do deputado publica em 'Viagens em "
                                                 "missão oficial' para o ano. Destino, motivo, datas e valores "
                                                 "ficam em /deputados/{id}/missao-oficial, que o robots.txt da "
                                                 "Câmara proíbe (Disallow: /deputados/*/*): BLOQUEADO, não lido; "
                                                 "rota: LAI ou um dado aberto que a Câmara venha a publicar",
                       "total_anos_com_dado": "soma dos anos 2023-2026 em que a página trouxe o número "
                                              "(anos_com_dado é o denominador; ano sem o bloco = página sem "
                                              "dado, em geral fora do exercício, e não é zero). A página conta "
                                              "por ano civil: 2023 pode incluir janeiro, da legislatura 56",
                       "recursos_pagina_atual": "passaporte diplomático, imóvel funcional, auxílio-moradia e "
                                                "pessoal de gabinete como a página do ano corrente publica; "
                                                "não é passagem da cota (CEAP já está no portal)",
                       "pessoal_gabinete": "PESSOAS que passaram pelo gabinete no ano (primeiro número de 'N pessoas "
                                           "neste ano, sendo M ativas atualmente'); não é 'secretários parlamentares': "
                                           "a página diz que a maioria é secretário parlamentar, não todos",
                       "pessoal_gabinete_ativos": "pessoas ATIVAS no gabinete na data da coleta (o M acima); só o ano "
                                                  "corrente publica; null quando a página não traz",
                       "pessoal_gabinete_texto": "a frase da página, literal"}),
        "deputados": len(deps), "com_pagina": len(viag), "paginas_faltando": falta_pag,
        "pessoas": viag,
    })

    # produtividade
    props, autores = carregar_proposicoes(set(TIPOS_PRODUCAO))
    prod = produtividade(props, autores, ref)
    conf = conferir_portal(props, autores)
    for dep in prod:
        prod[dep]["prova"] = FICHA
    _gravar("produtividade.json", {
        "meta": _meta({"proposicoes": [ARQUIVOS[f"proposicoes-{a}"] for a in ANOS],
                       "autores": [ARQUIVOS[f"proposicoesAutores-{a}"] for a in ANOS],
                       "ficha": FICHA},
                      {"universo": f"proposições dos tipos {list(TIPOS_PRODUCAO)} apresentadas desde {DESDE} "
                                   "(arquivos anuais 2023-2026, deduplicadas por id)",
                       "autoria": "primeiro_autor = ordemAssinatura 1; autor_ou_coautor = qualquer assinatura "
                                  "de deputado (RICD art. 102)",
                       "grupos": {"norma": sorted(SIT_NORMA), "arquivada": sorted(SIT_ARQUIVADA),
                                  "encerrada_sem_norma": sorted(SIT_ENCERRADA_SEM_NORMA),
                                  "aguardando": "qualquer outra situação (inclui 'Tramitando em Conjunto' e "
                                                "'Aguardando Apreciação pelo Senado Federal')"},
                       "sem_situacao": "o arquivo traz a situação vazia (em geral proposição apensada, que "
                                       "segue a principal: sem_situacao_apensada); não é classificada por "
                                       "inferência e fica fora de norma/arquivada/aguardando",
                       "taxa_norma": "norma / total (total inclui sem_situacao)",
                       "tempo": "dias_ate_norma e dias_ate_arquivar = data do último status − apresentação "
                                "(o último status pode ser posterior à sanção: é teto); aguardando_idade = data "
                                "de geração − apresentação",
                       "limite": "proposição apensada que teve o conteúdo aprovado dentro de outra fica como "
                                 "'Tramitando em Conjunto' ou arquivada; a norma conta só para a proposição "
                                 "que a API marca como transformada"}),
        "universo": {"proposicoes": len(props), "por_tipo": dict(Counter(p["tipo"] for p in props.values())),
                     "por_grupo": dict(Counter(grupo_situacao(p["situacao"]) for p in props.values()))},
        "conferencia_portal": conf,
        # número e texto oficial da norma de cada proposição que virou norma (do cache de `normas`)
        "normas": normas_lidas(sorted({i for v in prod.values() for k in ("primeiro_autor", "autor_ou_coautor")
                                       for i in ((v.get(k) or {}).get("ids") or {}).get("norma") or []})),
        "pessoas": {k: v for k, v in prod.items() if k in set(ids)},
        "autores_fora_da_lista_l57": sorted(set(prod) - set(ids)),
    })
    del props, autores

    # emendas
    props, autores = carregar_proposicoes(set(TIPOS_EMENDA))
    em = emendas(props, autores)
    _gravar("emendas.json", {
        "meta": _meta({"proposicoes": [ARQUIVOS[f"proposicoes-{a}"] for a in ANOS],
                       "autores": [ARQUIVOS[f"proposicoesAutores-{a}"] for a in ANOS], "ficha": FICHA},
                      {"tipos": TIPOS_EMENDA,
                       "fora": "emendas orçamentárias (EMO, SOR, SLD e afins, que são do Congresso/CMO), emendas "
                               "do Senado (EMS), textos adotados pela comissão (EMC-A, SBE-A, SBT-A: autoria da "
                               "comissão) e destaques (DTQ)",
                       "universo": f"apresentadas desde {DESDE}",
                       "autoria": "primeiro_autor = ordemAssinatura 1",
                       "aprovacao": "não calculada: a situação das emendas no arquivo vem quase sempre vazia"}),
        "universo": {"emendas": len(props), "por_tipo": dict(Counter(p["tipo"] for p in props.values()))},
        "pessoas": {k: {**v, "prova": FICHA} for k, v in em.items() if k in set(ids)},
        "autores_fora_da_lista_l57": sorted(set(em) - set(ids)),
    })


# Regra única de janela para autoria, a mesma do índice (coleta/indices/camara.py,
# JANELA_INICIO): conta na janela a proposição apresentada a partir de 01/02/2025, pela data oficial de apresentação
# (dataApresentacao). Proposição de número 2025 ou 2026 com apresentação anterior (PL 1342/2026, apresentada em 2009; PL
# 2876/2025, de 2004; PL 1019/2025, de 2004; PL 1242/2026, de 2018: reapresentadas com número novo) é a mesma matéria de
# antes: o deputado a assinou na data original, não na janela. Ela fica na lista como proposição (tramita agora), mas
# não conta como autoria da janela, em nenhuma tela.
JANELA_AUTORIA_DESDE = "2025-02-01"


def na_janela_de_autoria(p: dict) -> bool:
    return (p.get("apresentacao") or "") >= JANELA_AUTORIA_DESDE


def reapresentada_com_numero_novo(p: dict) -> bool:
    return str(p.get("ano")) in ("2025", "2026") and bool(p.get("apresentacao")) and not na_janela_de_autoria(p)


def conferir_portal(props: dict, autores: dict) -> dict:
    """Compara autoria (PL, PLP, PEC, PDL de 2025-2026) com o arquivo do portal, por deputado. Pela regra de
    JANELA_AUTORIA_DESDE: a reapresentada com número novo sai dos dois lados e é contada à parte."""
    if not PROPOSICOES_PORTAL.exists():
        return {"feito": False}
    d = json.loads(PROPOSICOES_PORTAL.read_text())
    portal: dict[str, set[int]] = defaultdict(set)
    sit_portal = {}
    reap_pares, reap_ids = 0, set()
    for p in d["proposicoes"]:
        if p[1] not in ("PL", "PLP", "PEC", "PDL"):
            continue
        sit_portal[p[0]] = d["situacoes"][p[8]] if isinstance(p[8], int) else None
        if reapresentada_com_numero_novo({"ano": p[3], "apresentacao": p[4]}):
            n = sum(1 for a in p[7] if isinstance(a, int))
            if n:
                reap_pares += n
                reap_ids.add(p[0])
            continue
        for a in p[7]:
            if isinstance(a, int):
                portal[str(a)].add(p[0])
    meu: dict[str, set[int]] = defaultdict(set)
    for i, lst in autores.items():
        p = props[i]
        if p["tipo"] in ("PL", "PLP", "PEC", "PDL") and str(p["ano"]) in ("2025", "2026") and na_janela_de_autoria(p):
            for dep, _ in lst:
                meu[dep].add(i)
    deps = set(portal) | set(meu)
    iguais = sum(1 for x in deps if portal.get(x, set()) == meu.get(x, set()))
    so_portal = sum(len(portal.get(x, set()) - meu.get(x, set())) for x in deps)
    so_meu = sum(len(meu.get(x, set()) - portal.get(x, set())) for x in deps)
    sit_dif = sum(1 for i, s in sit_portal.items() if i in props and s is not None and props[i]["situacao"] != s)
    sit_comp = sum(1 for i, s in sit_portal.items() if i in props and s is not None)
    return {"feito": True, "deputados_comparados": len(deps), "deputados_com_mesma_lista": iguais,
            "pares_so_no_portal": so_portal, "pares_so_aqui": so_meu,
            "reapresentadas_no_portal": {"pares": reap_pares, "ids": sorted(reap_ids)},
            "situacao_comparada": sit_comp, "situacao_diferente": sit_dif,
            "nota": "situação diferente = o portal e os arquivos foram gerados em dias diferentes"}


# ---------------------------------------------------------------- linha de comando

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("acao", choices=["baixar", "api", "paginas", "normas", "montar", "tudo"])
    ap.add_argument("--minutos", type=float, default=60.0)
    ap.add_argument("--forcar", action="store_true", help="baixar de novo os arquivos anuais")
    ap.add_argument("--anos", default=",".join(str(a) for a in ANOS))
    ap.add_argument("--validade-horas", type=float, default=None,
                    help="paginas: página do ano corrente (e do anterior até março) mais velha que isso é relida (padrão 20)")
    a = ap.parse_args(argv)
    anos = tuple(int(x) for x in a.anos.split(","))
    if a.acao in ("baixar", "tudo"):
        baixar(a.forcar)
    if a.acao in ("api", "tudo"):
        coletar_api(a.minutos)
    if a.acao in ("paginas", "tudo"):
        if a.validade_horas is not None:
            globals()["VALIDADE_PAGINA_H"] = a.validade_horas
        coletar_paginas(a.minutos, anos=anos)
    if a.acao in ("normas", "tudo"):
        coletar_normas(a.minutos)
    if a.acao in ("montar", "tudo"):
        montar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
