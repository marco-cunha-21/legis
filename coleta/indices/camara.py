#!/usr/bin/env python3
"""Índices de pessoa da Câmara dos Deputados: presença, autoria, relatoria e votos de cada deputado na legislatura.

Uso:
  camara.py coletar-api --cache DIR [--minutos 600]      # dadosabertos.camara.leg.br (arquivos + API v2)
  camara.py coletar-www --cache DIR [--minutos 240]      # www.camara.leg.br (frequência oficial + perfil)
  camara.py montar --cache DIR --portal DIR --saida ARQ  # grava dados/indices/camara.json
  camara.py estado --cache DIR                           # quanto falta coletar

Os dois coletores falam com hosts diferentes e podem rodar ao mesmo tempo; cada um faz um pedido por vez.
Tudo vai para o cache em disco e é retomado de onde parou.

Renovação (a cada execução; --validade-horas, padrão 12): anos coletados = do início da coleta até o ano de --ate
(nada fixo); arquivos anuais (eventos, presenças, votações, autores, proposicoes.csv) do ano de --ate e do anterior
são rebaixados quando mais velhos que a validade; proposição de qualquer ano com tramitação desde a execução anterior
entra pela listagem /proposicoes?dataInicio&dataFim e tem a tramitação rebaixada (também quando o último status do
arquivo é posterior à gravação); cadastro (ObterDeputados, /deputados, /deputados?idLegislatura da legislatura de
--ate) e página oficial do deputado (ano de --ate e anterior) são relidos depois da validade; lista de frequência
dos últimos 60 dias também, e as do ano de --ate e do anterior a cada 7 dias (justificativa chega depois).
Legislatura: vem da data (01/02 de 2023 + 4k; conferida com /legislaturas?data=). A carteira do serviço de
frequência é reusada entre legislaturas: a chave é "L<n>-<carteira>", com um mapa ObterDeputados por legislatura;
a lista de deputados da legislatura de --ate é unida ao cadastro atual (/deputados). janela.ate = último dia com
lista de frequência lida; lido_ate diz até onde cada fonte chegou.

Fontes e regras (escritas antes de contar):

Presença. Fonte: serviço oficial de frequência da Câmara, SitCamaraWS/sessoesreunioes.asmx/ListarPresencasDia
(um dia por pedido, todos os deputados em exercício naquele dia, com a frequência do dia e a justificativa).
Os dias pedidos são todos os dias com algum evento do Plenário (órgão PLEN) nos arquivos anuais eventos e
eventosOrgaos; o serviço só devolve lista em dia com sessão em que a presença é apurada. A frequência oficial é dada
por DIA (a página do deputado escreve "dias", mas a conta dela é por sessão: 2025 teve 120 sessões deliberativas em 117 dias
e a página soma 121 para quem esteve o ano todo). Índice: cada sessão deliberativa (sem a preparatória de 01/02)
leva a frequência oficial do dia: "Presença" (ou "Presença (~)"), "Ausência justificada" ou "Ausência". Falta
justificada só quando o campo oficial diz "Ausência justificada". Valor fora desses vai para sem_registro.
Conferência: números da página oficial do deputado (www.camara.leg.br/deputados/{id}?ano=AAAA) e a lista do
serviço por deputado (ListarPresencasParlamentar). robots.txt de www.camara.leg.br proíbe /deputados/*/* (a página
detalhada de presença): ela não é lida.
Casamento carteira -> id: ObterDeputados (matrícula = carteira, ideCadastro = id da API) para quem está em
exercício; para os demais, nome normalizado + UF contra /deputados?idLegislatura=57, confirmado pela presença
registrada no arquivo eventosPresencaDeputados (mesmo id da API). Sem casamento -> sem_cadastro.

Relatoria. Fonte: /proposicoes/{id}/tramitacoes da API v2 (campo uriUltimoRelator + codTipoTramitacao).
Proposições candidatas: as dos arquivos anuais proposicoes-{ano}.csv (1934 a hoje, todos os tipos) com
ultimoStatus_uriRelator preenchido e ultimoStatus_dataHora desde 01/02/2023 (a listagem /proposicoes?dataInicio da API
leva 11-15 s por página e é inviável para a legislatura). RIC (requerimento de informação, relator da Mesa) fica fora.
Se o despacho nomeia o designado e o nome não é o do id em uriUltimoRelator, a designação não é atribuída
(relatoria_conflitos). Designação = codTipoTramitacao 320 (Designação), 321
(Redistribuição), 327 (Relator do Vencedor), 328 (Parcial), 329 (Revisor). Relatoria = par (proposição, órgão) com
o deputado designado; redesignação do mesmo deputado no mesmo órgão não conta de novo. Parecer apresentado = no
mesmo órgão, depois da designação, evento 322-326 (Parecer do Relator), 501 (Recebimento - Relator) ou 1255
(Saída de relator com parecer apresentado) com uriUltimoRelator igual ao deputado.

Autoria. Fonte: dados/proposicoes-2025-2026.json do portal (arquivos anuais proposicoes e proposicoesAutores da
Câmara, tipos PL, PLP, PEC, PDL, MPV). Primeiro autor = primeiro da lista, que segue ordemAssinatura; conferido
contra proposicoesAutores (campo proponente/ordemAssinatura) no teste e na montagem.

Votos. Fonte: arquivos anuais votacoes e votacoesVotos. Votação nominal da casa = votação do órgão PLEN com voto
individual no arquivo votacoesVotos. Denominador do deputado = votações nominais em dias em que ele está na lista
oficial de frequência do dia (em exercício). votou = tem voto registrado (qualquer tipoVoto, inclusive Obstrução e
Art. 17); nao_votou_presente = sem voto, mas frequência do dia "Presença"; ausente = sem voto e frequência do dia
"Ausência" ou "Ausência justificada".
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as htmlmod
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis import rede  # noqa: E402

AGENTE = rede.agente()
API = "https://dadosabertos.camara.leg.br/api/v2"
ARQ = "https://dadosabertos.camara.leg.br/arquivos/{t}/json/{t}-{a}.json"
WS = "https://www.camara.leg.br/SitCamaraWS"
LEGISLATURA_INICIO = "2023-02-01"
JANELA_INICIO = "2025-02-01"
ANO_MAIS_ANTIGO = 1934
VALIDADE_HORAS = 12  # arquivo do ano corrente, cadastro, perfil e listas recentes são relidos depois disso
TIPOS_RELATORIA = ("PL", "PLP", "PEC", "PDL", "MPV", "PRC", "TVR", "MSC", "PFC", "SUG", "PLV", "REC")
TIPOS_MESA = {"RIC"}  # requerimento de informação: relator designado na Mesa; contado à parte
COD_DESIGNACAO = {"320": "designacao", "321": "redistribuicao", "327": "vencedor", "328": "parcial", "329": "revisor"}
COD_PARECER = {"322", "323", "324", "325", "326", "501", "1255"}
FREQ = {"presença": "presente", "presença (~)": "presente", "ausência": "falta", "ausência justificada": "justificada"}


# ----------------------------------------------------------------------------------------------- rede

class Cliente:
    def __init__(self, pausa: float, prazo: float):
        self.pausa, self.prazo, self.ultimo, self.pedidos = pausa, prazo, 0.0, 0

    def acabou(self) -> bool:
        return time.time() > self.prazo

    def get(self, url: str, aceita: str = "application/json", tentativas: int = 4) -> bytes:
        for k in range(tentativas):
            espera = self.pausa - (time.time() - self.ultimo)
            if espera > 0:
                time.sleep(espera)
            self.ultimo = time.time()
            self.pedidos += 1
            rede.conferir(url)
            req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept": aceita})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 429):
                    raise rede.parar(url, e.code, e.headers) from None
                if e.code in (500, 502, 503, 504) and k < tentativas - 1:
                    time.sleep(int(e.headers.get("Retry-After") or 30))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if k < tentativas - 1:
                    time.sleep(20 * (k + 1))
                    continue
                raise
        raise RuntimeError("inalcançável")

    def json(self, url: str):
        return json.loads(self.get(url))


def gravar(arq: Path, conteudo) -> None:
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_suffix(arq.suffix + ".tmp")
    if isinstance(conteudo, (bytes, bytearray)):
        tmp.write_bytes(conteudo)
    else:
        tmp.write_text(json.dumps(conteudo, ensure_ascii=False), encoding="utf-8")
    tmp.replace(arq)


def log(cache: Path, msg: str) -> None:
    linha = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}"
    print(linha, flush=True)
    with open(cache / "coleta.log", "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def falha(cache: Path, o_que: str, url: str, erro: Exception) -> None:
    with open(cache / "falhas.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"o_que": o_que, "url": url, "erro": str(erro)[:300],
                            "em": time.strftime("%Y-%m-%dT%H:%M:%S")}, ensure_ascii=False) + "\n")


# ----------------------------------------------------------------------------------------------- parsers

def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").strip().lower())
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip()


def _tag(bloco: str, nome: str) -> str:
    m = re.search(rf"<{nome}>(.*?)</{nome}>", bloco, re.S)
    return htmlmod.unescape(m.group(1)).strip() if m else ""


def parse_presenca_dia(xml: str) -> dict:
    """ListarPresencasDia -> {data, qtde_sessoes, legislatura, parlamentares: [...]}. Sem dado pessoal."""
    if "<dia>" not in xml:
        return {"data": None, "qtde_sessoes": 0, "parlamentares": []}
    cab = xml.split("<parlamentares>")[0]
    data = _tag(cab, "data")[:10]
    out = {"data": "-".join(reversed(data.split("/"))) if data else None,
           "qtde_sessoes": int(_tag(cab, "qtdeSessoesDia") or 0), "legislatura": _tag(cab, "legislatura"),
           "parlamentares": []}
    for b in re.findall(r"<parlamentar>(.*?)</parlamentar>", xml, re.S):
        sess = [(_tag(s, "descricao"), _tag(s, "frequencia")) for s in re.findall(r"<sessaoDia>(.*?)</sessaoDia>", b, re.S)]
        nome = _tag(b, "nomeParlamentar")
        out["parlamentares"].append({
            "carteira": _tag(b, "carteiraParlamentar"), "nome": nome.rsplit("-", 1)[0].strip(),
            "partido": _tag(b, "siglaPartido"), "uf": _tag(b, "siglaUF"),
            "freq_dia": _tag(b, "descricaoFrequenciaDia"), "justificativa": _tag(b, "justificativa"),
            "presenca_externa": _tag(b, "presencaExterna"), "sessoes": sess})
    return out


def parse_presenca_parlamentar(xml: str) -> dict:
    """ListarPresencasParlamentar -> {carteira, dias: {data: freq}}."""
    out = {"carteira": _tag(xml.split("<diasDeSessoes2>")[0], "carteiraParlamentar"), "dias": {}}
    for b in re.findall(r"<dia>(.*?)</dia>", xml, re.S):
        d = _tag(b, "data")[:10]
        out["dias"]["-".join(reversed(d.split("/")))] = _tag(b, "frequencianoDia")
    return out


def parse_obter_deputados(xml: str) -> dict:
    """ObterDeputados -> {matricula: ideCadastro}. Só esses dois campos saem (o resto tem telefone e e-mail)."""
    out = {}
    for b in re.findall(r"<deputado>(.*?)</deputado>", xml, re.S):
        ide, mat = _tag(b, "ideCadastro"), _tag(b, "matricula")
        if ide and mat:
            out[mat] = ide
    return out


def parse_perfil(html: str) -> dict:
    """Página oficial do deputado (www.camara.leg.br/deputados/{id}?ano=AAAA): números de presença e atuação."""
    out = {}
    secoes = re.split(r'<section class="presencas__section', html)
    for s in secoes:
        tit = re.search(r'presencas__section-heading">(.*?)</h4>', s, re.S)
        if not tit:
            continue
        t = norm(re.sub(r"<[^>]+>", " ", tit.group(1)))
        chave = "plenario" if "plenario" in t else "comissoes" if "comiss" in t else None
        if not chave:
            continue
        for li in re.findall(r'<li class="presencas__data[^"]*">(.*?)</li>', s, re.S):
            txt = norm(re.sub(r"<[^>]+>", " ", li))
            m = re.match(r"(.*?)\s(\d+)\s(dias|dia|reunioes|reuniao)$", txt)
            if not m:
                continue
            lab = m.group(1)
            k = "presencas" if lab.startswith("presenca") else "nao_justificadas" if "nao" in lab.split() else "justificadas"
            out[f"{chave}_{k}"] = int(m.group(2))
    for tipo, href, qtd in re.findall(r'<span class="atuacao__tipo">(.*?)</span>\s*<a class="atuacao__quantidade" href="([^"]*)">([^<]*)</a>', html, re.S):
        tipo, href = norm(tipo), htmlmod.unescape(href)
        n = int(qtd) if qtd.strip().isdigit() else None
        if "autoria" in tipo:
            out["autoria"] = n
        elif "relatadas" in tipo:
            out["relatadas"] = n
        elif "votacoes-nominais-plenario" in href:
            out["votacoes_nominais_plenario"] = n
        elif "SitaqWeb" in href:
            out["discursos_plenario"] = n
    return out


RE_DESIGNADO = re.compile(r"Designad[oa]\s+Relator[a]?[^,]*,\s*Dep(?:utad[oa])?\.?\s+(.+?)\s*\(")


def relatorias_de(pid: int, eventos: list, desde: str, ate: str, nomes: dict | None = None,
                  conflitos: list | None = None) -> list:
    """Uma linha por (proposição, órgão, deputado) designado no período [desde, ate].
    nomes {id: {nomes normalizados}}: se o despacho nomeia o designado e o nome não é o do id em uriUltimoRelator,
    a designação não é atribuída a ninguém e vai para conflitos (o campo da API e o texto oficial discordam)."""
    def dep(e):
        u = e.get("uriUltimoRelator") or ""
        m = re.search(r"/deputados/(\d+)$", u)
        return m.group(1) if m else None
    ev = sorted(eventos, key=lambda e: (e.get("dataHora") or "", e.get("sequencia") or 0))
    vistos = {}
    for i, e in enumerate(ev):
        cod = str(e.get("codTipoTramitacao") or "")
        data = (e.get("dataHora") or "")[:10]
        if cod not in COD_DESIGNACAO or not (desde <= data <= ate):
            continue
        d = dep(e)
        if not d:
            continue
        if nomes is not None:
            m = RE_DESIGNADO.search(e.get("despacho") or "")
            if m and d in nomes and norm(m.group(1)) not in nomes[d]:
                if conflitos is not None:
                    conflitos.append({"proposicao": pid, "orgao": e.get("siglaOrgao"), "data": data, "id_api": d,
                                      "nome_no_despacho": m.group(1)})
                continue
        chave = (pid, e.get("siglaOrgao") or "?", d)
        if chave in vistos:
            vistos[chave]["redesignacoes"] += 1
            continue
        vistos[chave] = {"proposicao": pid, "orgao": chave[1], "deputado": d, "data": data,
                         "tipo": COD_DESIGNACAO[cod], "redesignacoes": 0, "parecer": False, "i": i}
    for r in vistos.values():
        for e in ev[r["i"]:]:
            if (str(e.get("codTipoTramitacao") or "") in COD_PARECER and (e.get("siglaOrgao") or "?") == r["orgao"]
                    and dep(e) == r["deputado"] and (e.get("dataHora") or "")[:10] <= ate):
                r["parecer"] = True
                break
        del r["i"]
    return list(vistos.values())


# ----------------------------------------------------------------------------------------------- coleta API

def trimestres(desde: str, ate: str):
    """Janelas de até 3 meses (limite da API), da mais recente para a mais antiga."""
    out = []
    a = dt.date.fromisoformat(desde)
    fim = dt.date.fromisoformat(ate)
    while a <= fim:
        m = a.month + 3
        b = dt.date(a.year + (m - 1) // 12, (m - 1) % 12 + 1, 1) - dt.timedelta(days=1)
        b = min(b, fim)
        out.append((a.isoformat(), b.isoformat()))
        a = b + dt.timedelta(days=1)
    return out[::-1]


def filtrar_candidatas(texto_csv: str, desde: str) -> tuple[int, list]:
    """CSV anual proposicoes -> (total de linhas, [[id, sigla, ultimoStatus_dataHora]] com relator e status >= desde)."""
    import csv
    import io
    csv.field_size_limit(10**9)
    total, out = 0, []
    for r in csv.DictReader(io.StringIO(texto_csv), delimiter=";"):
        total += 1
        if (r.get("ultimoStatus_uriRelator") or "").strip() and (r.get("ultimoStatus_dataHora") or "")[:10] >= desde:
            out.append([int(r["id"]), r.get("siglaTipo"), r["ultimoStatus_dataHora"]])
    return total, out


def ler_candidatas(cache: Path, campo: int = 2) -> dict:
    """{id: ultimoStatus_dataHora} (campo=2) ou {id: siglaTipo} (campo=1) de todas as candidatas já filtradas."""
    out = {}
    for f in (cache / "relatoria" / "candidatas").glob("*.json"):
        for linha in json.loads(f.read_text())["candidatas"]:
            out[linha[0]] = linha[campo]
    return out


# ----------------------------------------------------------------------------------------------- datas e validade

def legislatura_de(data: str) -> tuple[int, str, str]:
    """(número, início, fim) da legislatura da Câmara que contém a data. Regra constitucional: quatro anos a partir
    de 1º de fevereiro; a 57ª começou em 01/02/2023. A coleta confere com /legislaturas?data= da API."""
    d = dt.date.fromisoformat(data)
    ano = d.year if (d.month, d.day) >= (2, 1) else d.year - 1
    n = 57 + (ano - 2023) // 4
    ini = 2023 + 4 * (n - 57)
    return n, f"{ini}-02-01", f"{ini + 4}-01-31"


def coleta_inicio(ate: str) -> str:
    """Primeiro dia coletado: o início da legislatura anterior à atual se a janela principal começa nela, senão o da
    atual; nunca depois de JANELA_INICIO."""
    return min(LEGISLATURA_INICIO, JANELA_INICIO, legislatura_de(ate)[1])


def anos(desde: str, ate: str) -> range:
    return range(int(desde[:4]), int(ate[:4]) + 1)


def velho(arq: Path, horas: float) -> bool:
    """True se o arquivo não existe, está vazio ou foi gravado há mais de `horas`."""
    try:
        st = arq.stat()
    except FileNotFoundError:
        return True
    return st.st_size == 0 or (time.time() - st.st_mtime) > horas * 3600


def renovar_ano(arq: Path, ano: int, ate: str, horas: float) -> bool:
    """Arquivo de ano: baixa se falta; renova se é do ano de `ate` ou do anterior e tem mais de `horas`."""
    if not arq.exists() or arq.stat().st_size == 0:
        return True
    return ano >= int(ate[:4]) - 1 and velho(arq, horas)


def _mtime_iso(arq: Path) -> str:
    return dt.datetime.fromtimestamp(arq.stat().st_mtime).strftime("%Y-%m-%dT%H:%M")


# ----------------------------------------------------------------------------------------------- coleta API

def _listar(cli: Cliente, url: str) -> list:
    out, pag = [], 1
    while True:
        d = cli.json(f"{url}&itens=100&pagina={pag}")
        out += d.get("dados", [])
        if not any(l.get("rel") == "next" for l in d.get("links", [])):
            return out
        pag += 1


def coletar_api(cache: Path, minutos: float, ate: str, tram_antiga: Path | None, horas: float = VALIDADE_HORAS) -> None:
    cli = Cliente(pausa=0.35, prazo=time.time() + 60 * minutos)
    inicio_rodada = time.strftime("%Y-%m-%dT%H:%M")
    arqs = cache / "arquivos"
    desde = coleta_inicio(ate)
    # 1. arquivos anuais: anos de `desde` até o de `ate`; o do ano de `ate` e o do anterior são renovados
    for t in ("eventos", "eventosOrgaos", "eventosPresencaDeputados", "votacoes", "votacoesVotos", "proposicoesAutores"):
        for a in anos(desde, ate):
            if t == "proposicoesAutores" and a < int(JANELA_INICIO[:4]):
                continue
            f = arqs / f"{t}-{a}.json"
            if not renovar_ano(f, a, ate, horas):
                continue
            url = ARQ.format(t=t, a=a)
            try:
                gravar(f, cli.get(url))
                log(cache, f"arquivo {f.name} {f.stat().st_size}")
            except Exception as e:  # noqa: BLE001
                falha(cache, "arquivo", url, e)
    # 2. legislaturas da coleta (conferidas com a API) e seus deputados; o cadastro atual (/deputados) à parte.
    #    Só id, nome, partido e UF: o que a API lista, sem dado pessoal.
    fl = cache / "legislaturas.json"
    legs = json.loads(fl.read_text()) if fl.exists() else {}
    n_atual = legislatura_de(ate)[0]
    for n in range(legislatura_de(desde)[0], n_atual + 1):
        if str(n) in legs and n < n_atual:
            continue
        _, ini, fim = legislatura_de(f"{2023 + 4 * (n - 57)}-02-01")
        try:
            d = cli.json(f"{API}/legislaturas?data={ini}")["dados"]
            api = d[0] if d else {}
        except Exception as e:  # noqa: BLE001
            falha(cache, "legislaturas", ini, e)
            api = {}
        legs[str(n)] = {"inicio": ini, "fim": fim, "api_id": api.get("id"), "api_inicio": api.get("dataInicio"),
                        "confere": (not api) or (api.get("id") == n and (api.get("dataInicio") or "")[:10] == ini)}
    gravar(fl, legs)
    for n in range(legislatura_de(desde)[0], n_atual + 1):
        f = cache / f"deputados-L{n}.json"
        if f.exists() and not (n == n_atual and velho(f, horas)):
            continue
        try:
            todos = _listar(cli, f"{API}/deputados?idLegislatura={n}&ordem=ASC&ordenarPor=id")
            gravar(f, [{k: x.get(k) for k in ("id", "nome", "siglaPartido", "siglaUf")} for x in todos])
            log(cache, f"deputados L{n}: {len(todos)}")
        except Exception as e:  # noqa: BLE001
            falha(cache, "deputados", str(n), e)
    f = cache / "deputados-atual.json"
    if velho(f, horas):
        try:
            todos = _listar(cli, f"{API}/deputados?ordem=ASC&ordenarPor=id")
            gravar(f, [{k: x.get(k) for k in ("id", "nome", "siglaPartido", "siglaUf")} for x in todos])
        except Exception as e:  # noqa: BLE001
            falha(cache, "deputados-atual", "", e)
    # 3. candidatas: arquivos anuais proposicoes (todos os anos e tipos) filtrados por ultimoStatus_uriRelator não
    #    vazio e ultimoStatus_dataHora >= início da coleta. Regra conferida em 12/11/2026 contra 6.323
    #    proposições com designação no cache antigo (designação com relator => campo não vazio: 0 exceções; data da
    #    última designação <= data do último status: 0 exceções). Na montagem, as listas da API por trimestre que já
    #    tinham sido baixadas servem de controle (relatoria_controle_listas_api). O arquivo do ano de `ate` e o do
    #    anterior são renovados; proposição de ano mais antigo que voltou a tramitar entra pelo passo 4.
    cand_dir = cache / "relatoria" / "candidatas"
    for ano in range(ANO_MAIS_ANTIGO, int(ate[:4]) + 1):
        f = cand_dir / f"{ano}.json"
        if cli.acabou() or not renovar_ano(f, ano, ate, horas):
            continue
        url = ARQ.format(t="proposicoes", a=ano).replace("/json/", "/csv/").replace(".json", ".csv")
        try:
            bruto = cli.get(url, "text/csv")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                gravar(f, {"ano": ano, "http": 404, "total": 0, "candidatas": []})
                continue
            falha(cache, "proposicoes-csv", url, e)
            continue
        except Exception as e:  # noqa: BLE001
            falha(cache, "proposicoes-csv", url, e)
            continue
        total, cands = filtrar_candidatas(bruto.decode("utf-8-sig"), desde)
        gravar(f, {"ano": ano, "total": total, "candidatas": cands})
        log(cache, f"candidatas {ano}: {len(cands)} de {total}")
    # 4. incremento: proposições (de qualquer ano e tipo) com tramitação desde a última execução, pela API
    #    (/proposicoes?dataInicio&dataFim). Entram como candidatas com status = fim da janela, o que força rebaixar a
    #    tramitação delas no passo 5.
    marca = cache / "relatoria" / "incremento.json"
    ultimo = json.loads(marca.read_text())["ate"] if marca.exists() else None
    # primeira execução: dois dias antes de `ate` cobrem o atraso de um dia do arquivo anual
    de = (dt.date.fromisoformat(ultimo or ate) - dt.timedelta(days=2 if not ultimo else 1)).isoformat()
    if de <= ate and not cli.acabou():
        novos, ok = [], True
        for a, b in sorted(trimestres(de, ate)):
            try:
                novos += [[x["id"], x.get("siglaTipo"), f"{b}T23:59"]
                          for x in _listar(cli, f"{API}/proposicoes?dataInicio={a}&dataFim={b}&ordem=ASC&ordenarPor=id")]
            except Exception as e:  # noqa: BLE001
                falha(cache, "incremento", f"{a} {b}", e)
                ok = False
        if novos:
            gravar(cand_dir / f"incremento-{de}-{ate}.json", {"de": de, "ate": ate, "total": len(novos), "candidatas": novos})
        if ok:
            gravar(marca, {"ate": ate, "em": inicio_rodada, "n": len(novos)})
            log(cache, f"incremento {de}..{ate}: {len(novos)} proposições com tramitação")
    # 5. tramitações: baixa as que faltam e rebaixa as que têm status posterior à gravação; janela principal primeiro
    tram = cache / "relatoria" / "tramitacoes"
    tram.mkdir(parents=True, exist_ok=True)
    corte_antigo = _corte_antigo(tram_antiga)
    cands = ler_candidatas(cache)
    sig = ler_candidatas(cache, campo=1)
    ordem = sorted((p for p in cands if sig[p] not in TIPOS_MESA),  # RIC fica fora da conta: não é baixado
                   key=lambda pid: cands[pid] < JANELA_INICIO)
    feitos = 0
    for pid in ordem:
        if cli.acabou():
            break
        f = tram / f"{pid}.json"
        if f.exists() and cands[pid][:16] < _mtime_iso(f):
            continue
        if (not f.exists() and tram_antiga and corte_antigo and (tram_antiga / f"{pid}.json").exists()
                and cands[pid][:16] < corte_antigo):
            continue
        url = f"{API}/proposicoes/{pid}/tramitacoes"
        try:
            gravar(f, cli.json(url)["dados"])
            feitos += 1
            if feitos % 500 == 0:
                log(cache, f"tramitações novas ou renovadas: {feitos}")
        except Exception as e:  # noqa: BLE001
            falha(cache, "tramitacao", url, e)
    log(cache, f"coletar-api fim: pedidos {cli.pedidos}, tramitações {feitos}, acabou o prazo: {cli.acabou()}")


# ----------------------------------------------------------------------------------------------- coleta www

def dias_plenario(arqs: Path, desde: str, ate: str) -> list:
    dias = set()
    for a in anos(desde, ate):
        fe, fo = arqs / f"eventos-{a}.json", arqs / f"eventosOrgaos-{a}.json"
        if not (fe.exists() and fo.exists()):
            continue
        plen = {x["idEvento"] for x in json.loads(fo.read_text())["dados"] if x.get("siglaOrgao") == "PLEN"}
        for x in json.loads(fe.read_text())["dados"]:
            d = (x.get("dataHoraInicio") or "")[:10]
            if x["id"] in plen and desde <= d <= ate:
                dias.add(d)
    return sorted(dias)


def _migrar_mapa_antigo(cache: Path) -> None:
    """carteira-id-exercicio.json (coleta de 12/11/2026, legislatura 57) vira carteira-id-L57.json."""
    velho_arq, novo = cache / "carteira-id-exercicio.json", cache / "carteira-id-L57.json"
    if velho_arq.exists() and not novo.exists():
        gravar(novo, json.loads(velho_arq.read_text()))
        t = velho_arq.stat().st_mtime
        import os
        os.utime(novo, (t, t))


def ler_mapas(cache: Path) -> dict:
    """{"L57-10": "990880", ...}: matrícula (= carteira) -> id da API, por legislatura (a carteira é reusada)."""
    _migrar_mapa_antigo(cache)
    out = {}
    for f in sorted(cache.glob("carteira-id-L*.json")):
        n = f.stem.split("-L")[1]
        out.update({f"L{n}-{c}": i for c, i in json.loads(f.read_text()).items()})
    return out


def renovar_dia(arq: Path, d: str, ate: str, horas: float) -> bool:
    """Lista de frequência do dia: baixa se falta; renova as dos últimos 60 dias com mais de `horas` (justificativa
    pode chegar depois) e as do ano de `ate` e do anterior com mais de 7 dias."""
    if not arq.exists():
        return True
    if d >= (dt.date.fromisoformat(ate) - dt.timedelta(days=60)).isoformat():
        return velho(arq, horas)
    return int(d[:4]) >= int(ate[:4]) - 1 and velho(arq, 24 * 7)


def coletar_www(cache: Path, minutos: float, ate: str, anos_perfil: tuple | None, amostra_parlamentar: int,
                horas: float = VALIDADE_HORAS) -> None:
    cli = Cliente(pausa=1.0, prazo=time.time() + 60 * minutos)
    arqs = cache / "arquivos"
    # 1. carteira -> id da legislatura de `ate` (ObterDeputados lista quem está em exercício; só os dois campos são
    #    gravados). Renovado a cada `horas`; quem saiu de exercício continua no mapa (união com o anterior).
    _migrar_mapa_antigo(cache)
    n_atual = legislatura_de(ate)[0]
    f = cache / f"carteira-id-L{n_atual}.json"
    if velho(f, horas):
        try:
            novo = parse_obter_deputados(cli.get(f"{WS}/Deputados.asmx/ObterDeputados", "text/xml").decode("utf-8"))
            antigo = json.loads(f.read_text()) if f.exists() else {}
            gravar(f, {**antigo, **novo})
        except Exception as e:  # noqa: BLE001
            falha(cache, "ObterDeputados", WS, e)
    # 2. frequência por dia
    pd = cache / "presenca-dia"
    dias = dias_plenario(arqs, coleta_inicio(ate), ate)
    log(cache, f"dias com evento do Plenário: {len(dias)}")
    for d in sorted(dias, reverse=True):
        if cli.acabou():
            break
        arq = pd / f"{d}.json"
        if not renovar_dia(arq, d, ate, horas):
            continue
        a, m, dd = d.split("-")
        url = f"{WS}/sessoesreunioes.asmx/ListarPresencasDia?data={dd}/{m}/{a}&numMatriculaParlamentar=&siglaPartido=&siglaUF="
        try:
            xml = cli.get(url, "text/xml").decode("utf-8")
            gravar(arq, parse_presenca_dia(xml))
        except urllib.error.HTTPError as e:
            # dia sem sessão com presença apurada: o serviço responde erro; fica registrado como dia sem lista
            gravar(arq, {"data": d, "qtde_sessoes": 0, "parlamentares": [], "http": e.code})
        except Exception as e:  # noqa: BLE001
            falha(cache, "presenca-dia", url, e)
    # 3. página oficial do deputado (conferência): quem está em exercício; anos da janela; o do ano de `ate` e o do
    #    anterior são relidos a cada `horas`
    try:
        exerc = json.loads(f.read_text())
    except Exception:  # noqa: BLE001
        exerc = {}
    ids = sorted(set(exerc.values()), key=int)
    pf = cache / "perfil"
    for ano in (anos_perfil or tuple(str(a) for a in anos(JANELA_INICIO, ate))):
        for i in ids:
            if cli.acabou():
                break
            arq = pf / f"{i}-{ano}.json"
            if not renovar_ano(arq, int(ano), ate, horas):
                continue
            url = f"https://www.camara.leg.br/deputados/{i}?ano={ano}"
            try:
                gravar(arq, {"url": url, "lido_em": time.strftime("%Y-%m-%dT%H:%M:%S"),
                             **parse_perfil(cli.get(url, "text/html").decode("utf-8"))})
            except Exception as e:  # noqa: BLE001
                falha(cache, "perfil", url, e)
    # 4. lista oficial por deputado (conferência da soma por dia), amostra; mesma regra de renovação
    pp = cache / "presenca-parlamentar"
    cart = sorted(exerc, key=int)
    cart = cart[:: max(1, len(cart) // max(1, amostra_parlamentar))][:amostra_parlamentar] if amostra_parlamentar else []
    for c in cart:
        for ano in (str(a) for a in anos(JANELA_INICIO, ate)):
            if cli.acabou():
                break
            arq = pp / f"{c}-{ano}.json"
            if not renovar_ano(arq, int(ano), ate, horas):
                continue
            url = (f"{WS}/sessoesreunioes.asmx/ListarPresencasParlamentar?dataIni=01/01/{ano}&dataFim=31/12/{ano}"
                   f"&numMatriculaParlamentar={c}")
            try:
                gravar(arq, {"url": url, "legislatura": n_atual, **parse_presenca_parlamentar(cli.get(url, "text/xml").decode("utf-8"))})
            except Exception as e:  # noqa: BLE001
                falha(cache, "presenca-parlamentar", url, e)
    log(cache, f"coletar-www fim: pedidos {cli.pedidos}, acabou o prazo: {cli.acabou()}")


# ----------------------------------------------------------------------------------------------- montagem

def _zero():
    return {"sessoes": 0, "presente": 0, "falta": 0, "justificada": 0, "sem_registro": 0}


def _preparatoria(descricao: str) -> bool:
    return norm(descricao).startswith("preparatoria")


def contar_presenca(dias: list, desde: str, ate: str) -> tuple[dict, dict, Counter]:
    """dias: saídas de parse_presenca_dia -> ({carteira: {"dia": ..., "sessao": ..., "sessao_peso_do_dia": ...}},
    {carteira: (nome, partido, uf)}, valores de frequência vistos).

    dia: uma unidade por dia, com a frequência que a Câmara dá ao dia ("Presença" e "Presença (~)" = presente;
      "Ausência justificada" = justificada; "Ausência" = falta; outro = sem_registro). Traz também quantos dias
      presentes vieram marcados "(~)" e, das justificadas, quantas são missão autorizada e quantas licença.
    sessao: uma unidade por sessão do dia; presente se a sessão diz "Presença" ou o dia diz "Presença (~)"; senão
      justificada se o dia é "Ausência justificada", falta se não.
    sessao_peso_do_dia: uma unidade por sessão, com a frequência do dia."""
    cont = defaultdict(lambda: {"dia": {**_zero(), "presenca_til": 0, "missao": 0, "outra_justificativa": 0},
                                "sessao": _zero(), "sessao_peso_do_dia": _zero()})
    quem, vistos = {}, Counter()
    for d in dias:
        if not d.get("data") or not (desde <= d["data"] <= ate) or not d["parlamentares"]:
            continue
        for p in d["parlamentares"]:
            sess = [x for x in (p["sessoes"] or [("", p["freq_dia"])]) if not _preparatoria(x[0])]
            if not sess:  # dia só com sessão preparatória (posse/eleição da Mesa): não é sessão deliberativa
                vistos["(dia só com sessão preparatória)"] += 1
                continue
            c = cont[p["carteira"]]
            fd = p["freq_dia"].strip().lower()
            vistos[p["freq_dia"].strip()] += 1
            cat = FREQ.get(fd, "sem_registro")
            c["dia"]["sessoes"] += 1
            c["dia"][cat] += 1
            if fd == "presença (~)":
                c["dia"]["presenca_til"] += 1
            if cat == "justificada":
                j = norm(p.get("justificativa"))
                c["dia"]["missao" if j.startswith("missao") else "outra_justificativa"] += 1   # licença de saúde não sai por pessoa: é dado de saúde (12/11/2026)
            for _desc, fr in sess:
                fr = fr.strip().lower()
                if fr == "presença" or fd == "presença (~)":
                    k = "presente"
                elif cat in ("justificada", "sem_registro"):
                    k = cat
                else:
                    k = "falta"
                c["sessao"]["sessoes"] += 1
                c["sessao"][k] += 1
                c["sessao_peso_do_dia"]["sessoes"] += 1
                c["sessao_peso_do_dia"][cat] += 1
            quem[p["carteira"]] = (p["nome"], p["partido"].strip(), p["uf"].strip())
    return dict(cont), quem, vistos


def casar_carteiras(quem: dict, exercicio: dict, l57: list, presenca_api: dict, dias_soap: dict) -> tuple[dict, dict]:
    """carteira -> id. exercicio: {matricula: id} oficial. Demais: nome normalizado + UF e confirmação pela presença
    registrada na API (fração de dias com presença coincidentes >= 0,8). -> (mapa, sem_cadastro{carteira: motivo})."""
    mapa, sem = {}, {}
    por_nome_uf = defaultdict(list)
    for x in l57:
        if str(x["id"]) not in por_nome_uf[(norm(x["nome"]), x["siglaUf"])]:  # a API repete o deputado por filiação
            por_nome_uf[(norm(x["nome"]), x["siglaUf"])].append(str(x["id"]))
    usados = set(exercicio.values())
    for c, (nome, partido, uf) in quem.items():
        if c in exercicio:
            mapa[c] = exercicio[c]
            continue
        cand = [i for i in por_nome_uf.get((norm(nome), uf), []) if i not in usados]
        if len(cand) != 1:
            sem[c] = {"nome": nome, "uf": uf, "motivo": f"{len(cand)} candidatos por nome+UF"}
            continue
        i = cand[0]
        ds = dias_soap.get(c, set())
        da = presenca_api.get(i, set())
        conc = len(ds & da) / max(1, len(ds))
        if ds and conc < 0.8:
            sem[c] = {"nome": nome, "uf": uf, "motivo": f"presença na API não confirma ({conc:.2f})"}
            continue
        mapa[c] = i
    return mapa, sem


def carregar_dias(cache: Path) -> list:
    """Listas de frequência gravadas, com a carteira prefixada pela legislatura ("L57-10"): o número da carteira é
    reusado de uma legislatura para outra."""
    out = []
    for f in sorted((cache / "presenca-dia").glob("*.json")):
        d = json.loads(f.read_text())
        if d.get("parlamentares"):
            n = d.get("legislatura") or legislatura_de(d["data"])[0]
            for p in d["parlamentares"]:
                if not str(p["carteira"]).startswith("L"):
                    p["carteira"] = f"L{n}-{p['carteira']}"
        out.append(d)
    return out


def deputados_por_legislatura(cache: Path, ate: str) -> dict:
    """{n: [deputados]} das listas /deputados?idLegislatura=n gravadas; a da legislatura de `ate` unida ao cadastro
    atual (/deputados), como faz o índice do Senado."""
    out = {}
    for f in sorted(cache.glob("deputados-L*.json")):
        out[int(f.stem.split("-L")[1])] = json.loads(f.read_text())
    n = legislatura_de(ate)[0]
    fa = cache / "deputados-atual.json"
    if fa.exists():
        vistos = {str(x["id"]) for x in out.get(n, [])}
        out[n] = out.get(n, []) + [x for x in json.loads(fa.read_text()) if str(x["id"]) not in vistos]
    return out


def montar(cache: Path, portal: Path, saida: Path, ate: str, tram_antiga: Path | None) -> dict:
    arqs = cache / "arquivos"
    exercicio = ler_mapas(cache)
    n_atual, LEG_INI, _ = legislatura_de(ate)
    desde_coleta = coleta_inicio(ate)
    por_leg = deputados_por_legislatura(cache, ate)
    l57 = [x for lst in por_leg.values() for x in lst]  # todos os deputados das legislaturas da coleta
    em_exercicio = {v for k, v in exercicio.items() if k.startswith(f"L{n_atual}-")}
    cad = {m["id"] for m in json.loads((Path(__file__).resolve().parents[2] / "dados/cadastros/camara.json").read_text())["membros"]}
    # --- presença
    dias = carregar_dias(cache)
    dias_plen = dias_plenario(arqs, desde_coleta, ate)
    com_lista = sorted(d["data"] for d in dias if d.get("parlamentares"))
    sem_lista = sorted(set(dias_plen) - set(com_lista))
    # presença registrada nos eventos do Plenário (API), para confirmar casamento e comparar
    plen_ev, ev_dia, ev_sit = set(), {}, {}
    for a in anos(desde_coleta, ate):
        for x in json.loads((arqs / f"eventosOrgaos-{a}.json").read_text())["dados"]:
            if x.get("siglaOrgao") == "PLEN":
                plen_ev.add(x["idEvento"])
        for x in json.loads((arqs / f"eventos-{a}.json").read_text())["dados"]:
            if x["id"] in plen_ev and x.get("descricaoTipo") == "Sessão Deliberativa":
                ev_dia[x["id"]] = x["dataHoraInicio"][:10]
                ev_sit[x["id"]] = x.get("situacao") or ""
    presenca_api = defaultdict(set)
    for a in anos(desde_coleta, ate):
        for x in json.loads((arqs / f"eventosPresencaDeputados-{a}.json").read_text())["dados"]:
            if x["idEvento"] in ev_dia:
                presenca_api[str(x["idDeputado"])].add(ev_dia[x["idEvento"]])
    dias_soap = defaultdict(set)
    for d in dias:
        for p in d.get("parlamentares", []):
            if (p["freq_dia"].strip().lower().startswith("presença")
                    and not all(_preparatoria(x[0]) for x in p["sessoes"] or [("", "")])):
                dias_soap[p["carteira"]].add(d["data"])
    cont_j, quem, _ = contar_presenca(dias, JANELA_INICIO, ate)
    cont_l, quem_l, _ = contar_presenca(dias, LEG_INI, ate)
    _, quem_t, _ = contar_presenca(dias, desde_coleta, ate)
    quem_t.update(quem_l)
    quem_t.update(quem)
    mapa, sem_cad = {}, {}
    for n in sorted({int(c.split("-")[0][1:]) for c in quem_t}):
        grupo = {c: v for c, v in quem_t.items() if c.startswith(f"L{n}-")}
        m, sc = casar_carteiras(grupo, exercicio, por_leg.get(n, []), presenca_api, dias_soap)
        mapa.update(m)
        sem_cad.update(sc)
    id_carteiras = defaultdict(list)
    for k, v in sorted(mapa.items()):
        id_carteiras[v].append(k)
    # --- relatoria
    tram = cache / "relatoria" / "tramitacoes"
    cands = ler_candidatas(cache)
    sig = ler_candidatas(cache, campo=1)
    lidas_mesa = 0
    ids_listados = set()  # controle: ids que a API lista com tramitação por trimestre (amostra coletada antes)
    for fl in sorted((cache / "relatoria" / "listas").glob("*.json")):
        ids_listados.update(json.loads(fl.read_text()))
    corte = _corte_antigo(tram_antiga)
    rel_j, rel_l = defaultdict(list), defaultdict(list)
    lidas, faltam, faltam_janela, controle = 0, 0, 0, Counter()
    nomes_l57, conflitos = defaultdict(set), []
    for x in l57:
        nomes_l57[str(x["id"])].add(norm(x["nome"]))
    for pid in sorted(set(cands) | ids_listados):
        f = _arq_tram(pid, cands.get(pid), tram, tram_antiga, corte)
        if f is None:
            faltam += pid in cands and sig.get(pid) not in TIPOS_MESA
            faltam_janela += pid in cands and sig.get(pid) not in TIPOS_MESA and cands[pid] >= JANELA_INICIO
            continue
        rs = relatorias_de(pid, json.loads(f.read_text()), desde_coleta, ate, nomes_l57, conflitos)
        if pid not in cands:
            controle["listadas_fora_das_candidatas_lidas"] += 1
            controle["listadas_fora_das_candidatas_com_relatoria"] += bool(rs)
            continue
        lidas += 1
        if sig.get(pid) in TIPOS_MESA:
            lidas_mesa += 1
            continue
        for r in rs:
            if r["data"] >= LEG_INI:
                rel_l[r["deputado"]].append(r)
            if r["data"] >= JANELA_INICIO:
                rel_j[r["deputado"]].append(r)
    # --- autoria
    P = json.loads((portal / "proposicoes-2025-2026.json").read_text())
    aut, aut_fora = contar_autoria(P["proposicoes"], JANELA_INICIO, ate)
    # --- votos
    votos_info, votos = montar_votos(arqs, dias, mapa, JANELA_INICIO, ate)
    # --- pessoas
    pessoas = {}
    todos = set(cad) | set(mapa.values()) | set(rel_l) | set(aut)
    l57_ids = {str(x["id"]) for x in l57}
    sem_cadastro_outros = Counter()
    ultimo_dia = max((d for d in com_lista if d <= ate), default=ate)
    for i in sorted(todos, key=int):
        if i not in l57_ids and i not in cad:
            sem_cadastro_outros["id fora das legislaturas da coleta"] += 1
            continue
        b = {}
        cs = id_carteiras.get(i, [])
        def provas(desde):
            return [f"{WS}/sessoesreunioes.asmx/ListarPresencasParlamentar?dataIni={_br(max(desde, legislatura_de_carteira(c)[1]))}"
                    f"&dataFim={_br(min(ultimo_dia, legislatura_de_carteira(c)[2]))}&numMatriculaParlamentar={c.split('-', 1)[1]}"
                    for c in cs]
        cj = [cont_j[c] for c in cs if c in cont_j]
        if cj:
            pv = provas(JANELA_INICIO)
            b["presenca"] = bloco_presenca(somar_contagens(cj), pv[0] if len(pv) == 1 else pv,
                                           [f"https://www.camara.leg.br/deputados/{i}?ano={a}" for a in anos(JANELA_INICIO, ate)])
        cl = [cont_l[c] for c in cs if c in cont_l]
        if cl:
            pv = provas(LEG_INI)
            b["presenca_legislatura"] = {**bloco_presenca(somar_contagens(cl), pv[0] if len(pv) == 1 else pv, []),
                                         "legislatura": n_atual, "desde": LEG_INI, "ate": ultimo_dia}
        if i in aut:
            x = aut[i]
            b["autoria"] = {"total": x["total"], "primeiro_autor": x["primeiro_autor"], "por_tipo": dict(x["por_tipo"]),
                            "ids": [str(v) for v in x["ids"]]}
        elif i in cad or i in em_exercicio:
            b["autoria"] = {"total": 0, "primeiro_autor": 0, "por_tipo": {}, "ids": []}
        for nome, R in (("relatoria", rel_j), ("relatoria_legislatura", rel_l)):
            if i in R:
                rs = R[i]
                b[nome] = {"total": len(rs), "com_parecer": sum(r["parecer"] for r in rs),
                           "por_orgao": dict(Counter("Plenário" if r["orgao"] == "PLEN" else r["orgao"] for r in rs).most_common()),
                           "por_tipo": dict(Counter(sig.get(r["proposicao"], "?") for r in rs).most_common()),
                           "por_tipo_designacao": dict(Counter(r["tipo"] for r in rs)),
                           "ids": [f"{r['proposicao']}@{r['orgao']}" for r in sorted(rs, key=lambda r: r["data"])],
                           "datas": [r["data"] for r in sorted(rs, key=lambda r: r["data"])]}
            elif i in cad or i in em_exercicio:
                b[nome] = {"total": 0, "com_parecer": 0, "por_orgao": {}, "por_tipo": {}, "por_tipo_designacao": {},
                           "ids": [], "datas": []}
        if i in votos:
            b["votos"] = votos[i]
        if b:
            pessoas[i] = b
    estado = estado_coleta(cache, ate, tram_antiga)
    out = {
        "casa": "camara",
        "nome_casa": "Câmara dos Deputados",
        "gerado_em": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "janela": {"desde": JANELA_INICIO, "ate": ultimo_dia, "ate_pedido": ate},
        "janela_legislatura": {"legislatura": n_atual, "desde": LEG_INI, "ate": ultimo_dia},
        "lido_ate": lido_ate(cache, arqs, com_lista, ate),
        "fontes": {
            "presenca": f"{WS}/sessoesreunioes.asmx/ListarPresencasDia (um pedido por dia de evento do Plenário); conferência: https://www.camara.leg.br/deputados/{{id}}?ano=AAAA",
            "autoria": "dados/proposicoes-2025-2026.json do portal (https://dadosabertos.camara.leg.br/arquivos/proposicoes e /proposicoesAutores)",
            "relatoria": (f"{API}/proposicoes/{{id}}/tramitacoes (uriUltimoRelator, codTipoTramitacao); proposições: "
                          f"https://dadosabertos.camara.leg.br/arquivos/proposicoes/csv/proposicoes-{{ano}}.csv ({ANO_MAIS_ANTIGO}-{ate[:4]}) com "
                          f"ultimoStatus_uriRelator preenchido e ultimoStatus_dataHora desde {desde_coleta}, mais as que "
                          f"{API}/proposicoes?dataInicio&dataFim lista com tramitação desde a execução anterior"),
            "votos": f"https://dadosabertos.camara.leg.br/arquivos/votacoes e /votacoesVotos (anos {JANELA_INICIO[:4]} a {ate[:4]})",
        },
        "regras": {
            "presenca": ("sessoes = sessões deliberativas do Plenário (sem a preparatória) em dia em que o deputado está na lista "
                         "oficial de frequência do dia (ListarPresencasDia); cada sessão leva a frequência oficial do dia: "
                         "presente = 'Presença' ou 'Presença (~)'; justificada = 'Ausência justificada'; falta = 'Ausência'; "
                         "sem_registro = outro valor; mesma unidade da página oficial do deputado (que difere desta conta em cerca "
                         "de uma sessão por ano; ver conferência); por_dia traz a conta com um por dia e, das justificadas, "
                         "quantas são missão autorizada e quantas licença"),
            "autoria": ("proposições PL, PLP, PEC, PDL e MPV apresentadas na janela com o deputado entre os autores; "
                        "primeiro_autor = primeiro da lista em ordem de assinatura"),
            "relatoria": ("par (proposição, órgão) em que o deputado foi designado relator na janela (tramitação 320, 321, 327, 328 "
                          "ou 329, deputado em uriUltimoRelator); redesignação do mesmo deputado no mesmo órgão não conta de novo; "
                          "com_parecer = parecer do relator registrado depois, no mesmo órgão (322-326, 501 ou 1255); "
                          "requerimento de informação (RIC, relator da Mesa) fica fora da conta"),
            "votos": ("votações nominais do Plenário na janela em dia em que o deputado está na lista oficial de frequência; "
                      "votou = voto registrado (inclui Obstrução e Art. 17; em votação secreta o arquivo traz só a participação e "
                      "é só ela que conta); nao_votou_presente = sem voto e 'Presença' no dia; ausente = sem voto e "
                      "ausência (justificada ou não) no dia"),
        },
        "nao_publicado": [],
        "presenca_dias": sessoes_da_casa(dias, ev_dia, ev_sit, com_lista, sem_lista, ate),
        "votos_info": votos_info,
        "relatoria_conflitos": {"n": len(conflitos), "regra": "despacho nomeia outro deputado que não o de uriUltimoRelator: não atribuído", "casos": conflitos},
        "casamento_carteira": {"carteiras_nas_listas": len(quem_t),
                               "por_obter_deputados": sum(1 for c in mapa if c in exercicio),
                               "por_nome_uf_confirmado_pela_presenca_na_api": sum(1 for c in mapa if c not in exercicio),
                               "sem_casamento": len(sem_cad)},
        "sem_cadastro": {"presenca_carteiras": sem_cad, "outros": dict(sem_cadastro_outros)},
        "cobertura": {"relatoria_candidatas": len(cands),
                      "relatoria_candidatas_ric_mesa": sum(1 for v in sig.values() if v in TIPOS_MESA),
                      "relatoria_ric_lidas_e_fora_da_conta": lidas_mesa, "relatoria_tramitacoes_lidas": lidas,
                      "relatoria_tramitacoes_faltam": faltam, "relatoria_tramitacoes_faltam_janela": faltam_janela, "relatoria_controle_listas_api": dict(controle),
                      **estado},
        "pessoas": pessoas,
    }
    gravar(saida, out)
    return out


def legislatura_de_carteira(chave: str) -> tuple[int, str, str]:
    n = int(chave.split("-")[0][1:])
    return legislatura_de(f"{2023 + 4 * (n - 57)}-02-01")


def somar_contagens(cs: list) -> dict:
    """Soma, campo a campo, contagens de presença de mais de uma carteira da mesma pessoa (uma por legislatura)."""
    if len(cs) == 1:
        return cs[0]
    out = {}
    for un in cs[0]:
        out[un] = {k: sum(c[un][k] for c in cs) for k in cs[0][un]}
    return out


def lido_ate(cache: Path, arqs: Path, com_lista: list, ate: str) -> dict:
    """Até onde cada fonte foi efetivamente lida (não a data pedida)."""
    vot = []
    for a in anos(JANELA_INICIO, ate):
        f = arqs / f"votacoes-{a}.json"
        if f.exists():
            vot += [(v.get("data") or "")[:10] for v in json.loads(f.read_text())["dados"] if v.get("siglaOrgao") == "PLEN"]
    marca = cache / "relatoria" / "incremento.json"
    return {"presenca_ultimo_dia_com_lista": max((d for d in com_lista if d <= ate), default=None),
            "votos_ultima_votacao_do_plenario": max((d for d in vot if d <= ate), default=None),
            "relatoria_incremento_ate": json.loads(marca.read_text())["ate"] if marca.exists() else None,
            "arquivos_anuais_gravados_em": {f.name: _mtime_iso(f) for f in sorted(arqs.glob(f"*-{ate[:4]}.json"))}}


def sessoes_da_casa(dias, ev_dia, ev_sit, com_lista, sem_lista, ate) -> dict:
    """Contagem da casa: sessões deliberativas nas listas oficiais x no arquivo de eventos, e as sem lista."""
    out = {}
    for nome, desde in (("janela", JANELA_INICIO), ("legislatura", legislatura_de(ate)[1])):
        lista = sum(len([x for x in (d["parlamentares"][0]["sessoes"] if d.get("parlamentares") else [])
                         if not _preparatoria(x[0])]) for d in dias if d.get("data") and desde <= d["data"] <= ate)
        enc = [i for i, dd in ev_dia.items() if desde <= dd <= ate and ev_sit[i].startswith("Encerrada")]
        canc = [i for i, dd in ev_dia.items() if desde <= dd <= ate and not ev_sit[i].startswith("Encerrada")]
        sem = [i for i in enc if ev_dia[i] not in set(com_lista)]
        out[nome] = {"dias_com_lista": sum(1 for d in com_lista if desde <= d <= ate),
                     "sessoes_deliberativas_nas_listas": lista,
                     "sessoes_deliberativas_encerradas_no_arquivo_eventos": len(enc),
                     "sessoes_deliberativas_canceladas_no_arquivo_eventos": len(canc),
                     "sessoes_sem_lista": len(sem),
                     "dias_com_evento_do_plenario_sem_lista": sum(1 for d in sem_lista if desde <= d <= ate)}
    out["regra"] = ("sessão deliberativa encerrada sem lista oficial de frequência não entra no denominador nem conta "
                    "como falta (sessoes_sem_lista); dia com evento do Plenário sem lista é sessão solene, não "
                    "deliberativa ou cancelada")
    return out


UNIDADE = "sessao_peso_do_dia"  # a que reproduz a página oficial do deputado; ver conferir()


def bloco_presenca(c: dict, prova: str, paginas: list) -> dict:
    u = c[UNIDADE]
    return {"sessoes": u["sessoes"], "presente": u["presente"], "falta": u["falta"], "justificada": u["justificada"],
            "sem_registro": u["sem_registro"], "unidade": UNIDADE,
            "por_dia": {k: c["dia"][k] for k in ("sessoes", "presente", "falta", "justificada", "sem_registro",
                                                 "presenca_til", "missao", "outra_justificativa")},
            "prova": prova, "paginas_oficiais": paginas}


def contar_autoria(linhas: list, desde: str, ate: str) -> tuple[dict, Counter]:
    """linhas do portal [id, sigla, numero, ano, data, ementa, temas, autores, situacao, url]; autores em ordem de
    assinatura (int = id de deputado). Primeiro autor = posição 0 da lista inteira (autor não deputado em primeiro
    tira o crédito de primeiro autor de todos os deputados)."""
    aut = defaultdict(lambda: {"total": 0, "primeiro_autor": 0, "por_tipo": Counter(), "ids": []})
    fora = Counter()
    for p in linhas:
        pid, sigla, data, autores = p[0], p[1], p[4], p[7]
        if not (desde <= (data or "")[:10] <= ate):
            fora["fora_da_janela"] += 1
            continue
        for k, a in enumerate(dict.fromkeys(autores)):
            if not isinstance(a, int):
                continue
            x = aut[str(a)]
            x["total"] += 1
            x["primeiro_autor"] += k == 0
            x["por_tipo"][sigla] += 1
            x["ids"].append(pid)
    return dict(aut), fora


def _br(iso: str) -> str:
    a, m, d = iso.split("-")
    return f"{d}/{m}/{a}"


def montar_votos(arqs: Path, dias: list, mapa: dict, desde: str, ate: str) -> tuple[dict, dict]:
    freq = {}  # (id, data) -> freq do dia
    for d in dias:
        for p in d.get("parlamentares", []):
            i = mapa.get(p["carteira"])
            if i:
                freq[(i, d["data"])] = p["freq_dia"].strip().lower()
    votacoes = {}
    for a in anos(desde, ate):
        f = arqs / f"votacoes-{a}.json"
        if not f.exists():
            continue
        for v in json.loads(f.read_text())["dados"]:
            if v.get("siglaOrgao") == "PLEN" and desde <= (v.get("data") or "")[:10] <= ate:
                votacoes[v["id"]] = v["data"][:10]
    votos = defaultdict(set)
    for a in anos(desde, ate):
        f = arqs / f"votacoesVotos-{a}.json"
        if not f.exists():
            continue
        for x in json.loads(f.read_text())["dados"]:
            if x["idVotacao"] in votacoes:
                votos[x["idVotacao"]].add(str((x.get("deputado_") or {}).get("id") or x.get("deputado_id") or ""))
    nominais = {v: d for v, d in votacoes.items() if votos.get(v)}
    por_dia = defaultdict(list)
    for v, d in nominais.items():
        por_dia[d].append(v)
    out = defaultdict(lambda: {"nominais_da_casa": 0, "votou": 0, "nao_votou_presente": 0, "ausente": 0,
                               "voto_em_dia_sem_lista": 0, "nominais_total_janela": len(nominais)})
    sem_lista = Counter()
    ids = {i for i, _ in freq} | {i for s in votos.values() for i in s if i}
    for i in ids:
        for d, vs in por_dia.items():
            fr = freq.get((i, d))
            for v in vs:
                if i in votos[v]:
                    out[i]["nominais_da_casa"] += 1
                    out[i]["votou"] += 1
                    if fr is None:
                        out[i]["voto_em_dia_sem_lista"] += 1
                elif fr is None:
                    continue
                else:
                    out[i]["nominais_da_casa"] += 1
                    out[i]["nao_votou_presente" if fr.startswith("presença") else "ausente"] += 1
    for d in por_dia:
        if not any(dd["data"] == d and dd.get("parlamentares") for dd in dias):
            sem_lista[d] += len(por_dia[d])
    info = {"votacoes_plenario_janela": len(votacoes), "nominais_da_casa": len(nominais),
            "nominais_em_dia_sem_lista_de_frequencia": sum(sem_lista.values()),
            "dias_sem_lista_com_votacao": sorted(sem_lista)}
    return info, dict(out)


def _corte_antigo(tram_antiga: Path | None) -> str | None:
    if not (tram_antiga and tram_antiga.exists()):
        return None
    m = max((p.stat().st_mtime for p in tram_antiga.glob("*.json")), default=0)
    return dt.datetime.fromtimestamp(m).strftime("%Y-%m-%dT%H:%M") if m else None


def _arq_tram(pid, status, tram: Path, tram_antiga: Path | None, corte: str | None):
    """Tramitação em cache: a coletada aqui; ou a do cache antigo, se ele é posterior ao último status."""
    f = tram / f"{pid}.json"
    if f.exists():
        return f
    if tram_antiga and corte and (tram_antiga / f"{pid}.json").exists() and (status is None or status[:16] < corte):
        return tram_antiga / f"{pid}.json"
    return None


def estado_coleta(cache: Path, ate: str, tram_antiga: Path | None) -> dict:
    cands = ler_candidatas(cache) if (cache / "relatoria" / "candidatas").exists() else {}
    n_anos = len(list((cache / "relatoria" / "candidatas").glob("[0-9]*.json"))) if cands else 0
    tram = cache / "relatoria" / "tramitacoes"
    corte = _corte_antigo(tram_antiga)
    sig = ler_candidatas(cache, campo=1) if cands else {}
    cands = {p: st for p, st in cands.items() if sig.get(p) not in TIPOS_MESA}
    tem = sum(1 for p, st in cands.items() if _arq_tram(p, st, tram, tram_antiga, corte))
    tem_j = sum(1 for p, st in cands.items() if st >= JANELA_INICIO and _arq_tram(p, st, tram, tram_antiga, corte))
    n_j = sum(1 for st in cands.values() if st >= JANELA_INICIO)
    dias = dias_plenario(cache / "arquivos", coleta_inicio(ate), ate) if (cache / "arquivos").exists() else []
    pd = cache / "presenca-dia"
    return {"anos_de_arquivo_lidos": n_anos, "anos_de_arquivo_esperados": int(ate[:4]) - ANO_MAIS_ANTIGO + 1,
            "candidatas_sem_ric": len(cands), "tramitacoes_em_cache": tem, "tramitacoes_faltam": len(cands) - tem,
            "candidatas_status_na_janela": n_j, "tramitacoes_faltam_janela": n_j - tem_j,
            "dias_plenario": len(dias), "dias_lidos": sum(1 for d in dias if (pd / f"{d}.json").exists()),
            "perfis_lidos": len(list((cache / "perfil").glob("*.json"))) if (cache / "perfil").exists() else 0}


def conferir(cache: Path, indice: dict, ate: str, tram_antiga: Path | None) -> dict:
    """Compara, por deputado e ano civil, a contagem daqui com a página oficial (perfil) e com a lista oficial por
    deputado (ListarPresencasParlamentar). Devolve o resumo e grava conferencia.json no cache."""
    exercicio = ler_mapas(cache)
    dias = carregar_dias(cache)
    por_ano = {}
    for a in anos(JANELA_INICIO, ate):
        cont, _, _ = contar_presenca(dias, f"{a}-01-01", min(f"{a}-12-31", ate))
        por_ano[str(a)] = cont
    lidos = [json.loads(f.read_text()).get("lido_em", "") for f in (cache / "perfil").glob("*.json")]
    # relatorias por ano de designação (todas as do índice, legislatura)
    rel_ano = defaultdict(Counter)
    for i, b in indice["pessoas"].items():
        for x in (b.get("relatoria_legislatura") or {}).get("datas", []):
            rel_ano[i][x[:4]] += 1
    linhas, resumo = [], defaultdict(Counter)
    for f in sorted((cache / "perfil").glob("*.json")):
        i, ano = f.stem.split("-")
        pf = json.loads(f.read_text())
        cs = [k for k, v in exercicio.items() if v == i and k in por_ano.get(ano, {})]
        meu = somar_contagens([por_ano[ano][k] for k in cs]) if cs else None
        lin = {"id": i, "ano": ano, "url": pf.get("url"),
               "oficial": {k: pf.get(k) for k in ("plenario_presencas", "plenario_justificadas", "plenario_nao_justificadas",
                                                   "relatadas", "votacoes_nominais_plenario")},
               "aqui": None}
        if meu:
            lin["aqui"] = {}
            for un in ("dia", "sessao", "sessao_peso_do_dia"):
                lin["aqui"][un] = {"plenario_presencas": meu[un]["presente"], "plenario_justificadas": meu[un]["justificada"],
                                   "plenario_nao_justificadas": meu[un]["falta"]}
                ok_tudo = True
                for k in ("plenario_presencas", "plenario_justificadas", "plenario_nao_justificadas"):
                    o, a = lin["oficial"][k], lin["aqui"][un][k]
                    if o is None:
                        resumo[(ano, un, k)]["oficial_sem_numero"] += 1
                        ok_tudo = False
                        continue
                    resumo[(ano, un, k)]["igual" if o == a else "difere"] += 1
                    resumo[(ano, un, k)]["soma_abs_dif"] += abs(o - a)
                    ok_tudo &= o == a
                resumo[(ano, un, "os_tres")]["igual" if ok_tudo else "difere"] += 1
            lin["aqui"]["relatadas"] = rel_ano[i].get(ano, 0)
            o = lin["oficial"]["relatadas"]
            if o is not None:
                resumo[(ano, "relatoria", "relatadas")]["igual" if o == lin["aqui"]["relatadas"] else "difere"] += 1
                resumo[(ano, "relatoria", "relatadas")]["soma_oficial"] += o
                resumo[(ano, "relatoria", "relatadas")]["soma_aqui"] += lin["aqui"]["relatadas"]
        else:
            resumo[(ano, "presenca", "-")]["sem_contagem_aqui"] += 1
        linhas.append(lin)
    # lista por deputado
    pl = Counter()
    for f in sorted((cache / "presenca-parlamentar").glob("*.json")):
        x = json.loads(f.read_text())
        c, ano = f.stem.split("-")
        c = f"L{x.get('legislatura') or 57}-{c}"
        meu = {d["data"]: next((p["freq_dia"] for p in d["parlamentares"] if p["carteira"] == c), None)
               for d in dias if (d.get("data") or "")[:4] == ano and d.get("parlamentares")}
        meu = {k: v for k, v in meu.items() if v and k <= ate}
        ofi = {k: v for k, v in x["dias"].items() if k <= ate}
        pl["deputado_ano"] += 1
        pl["dias_iguais"] += sum(1 for k in ofi if meu.get(k) == ofi[k])
        pl["dias_so_na_lista_por_deputado"] += sum(1 for k in ofi if k not in meu)
        pl["dias_so_na_lista_por_dia"] += sum(1 for k in meu if k not in ofi)
        pl["dias_frequencia_diferente"] += sum(1 for k in ofi if k in meu and meu[k] != ofi[k])
    out = {"perfil_lido_em": {"min": min(lidos, default=None), "max": max(lidos, default=None)},
           "perfil": {" ".join(k): dict(v) for k, v in sorted(resumo.items())}, "lista_por_deputado": dict(pl),
           "linhas": linhas}
    gravar(cache / "conferencia.json", out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("acao", choices=["coletar-api", "coletar-www", "montar", "estado", "conferir"])
    ap.add_argument("--cache", required=True, type=Path)
    ap.add_argument("--minutos", type=float, default=600)
    ap.add_argument("--ate", default=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    ap.add_argument("--tram-antiga", type=Path, default=None, help="cache de tramitações já coletado (só leitura)")
    ap.add_argument("--anos-perfil", default=None, help="padrão: anos da janela principal até o de --ate")
    ap.add_argument("--amostra-parlamentar", type=int, default=20)
    ap.add_argument("--validade-horas", type=float, default=VALIDADE_HORAS,
                    help="arquivo do ano corrente/anterior, cadastro, perfil e listas recentes mais velhos que isso são relidos")
    ap.add_argument("--portal", type=Path)
    ap.add_argument("--saida", type=Path)
    a = ap.parse_args(argv)
    a.cache.mkdir(parents=True, exist_ok=True)
    if a.acao == "coletar-api":
        coletar_api(a.cache, a.minutos, a.ate, a.tram_antiga, a.validade_horas)
    elif a.acao == "coletar-www":
        coletar_www(a.cache, a.minutos, a.ate, tuple(a.anos_perfil.split(",")) if a.anos_perfil else None,
                    a.amostra_parlamentar, a.validade_horas)
    elif a.acao == "estado":
        print(json.dumps(estado_coleta(a.cache, a.ate, a.tram_antiga), ensure_ascii=False, indent=1))
    elif a.acao == "conferir":
        r = conferir(a.cache, json.loads(a.saida.read_text()), a.ate, a.tram_antiga)
        print(json.dumps({k: r[k] for k in ("perfil_lido_em", "perfil", "lista_por_deputado")}, ensure_ascii=False, indent=1))
    else:
        out = montar(a.cache, a.portal, a.saida, a.ate, a.tram_antiga)
        print(json.dumps({k: out[k] for k in ("presenca_dias", "votos_info", "cobertura")}, ensure_ascii=False, indent=1))
        print("pessoas:", len(out["pessoas"]))


if __name__ == "__main__":
    sys.exit(main())
