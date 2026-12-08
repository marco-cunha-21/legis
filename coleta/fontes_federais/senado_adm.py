#!/usr/bin/env python3
"""Cota (CEAPS), viagens oficiais, benefícios e pessoal de gabinete dos senadores, das APIs
administrativas do Senado (adm.senado.gov.br).

Roda de madrugada pela rotina de coleta/fontes_federais/rodar.sh, numa máquina que alcança adm.senado.gov.br (a rede
do servidor do portal não alcança). Só biblioteca padrão, sem chave.

    python3 coleta/fontes_federais/senado_adm.py coletar   --minutos 60
    python3 coleta/fontes_federais/senado_adm.py processar
    python3 coleta/fontes_federais/senado_adm.py tudo      --minutos 90

Fontes (Swagger público em https://adm.senado.gov.br/adm-dadosabertos/):
- CEAPS por ano, um registro por documento: /adm-dadosabertos/api/v1/senadores/despesas_ceaps/{ano}
- recursos utilizados por senador e ano (cotas, gastos fora da cota com viagens oficiais, benefícios, pessoal):
  /ergon-ng-reports/api/v1/senadores/{codigo}/recursos-utilizados?ano={ano}&formato=json (link da página de
  transparência de cada senador)
- lotações e servidores por lotação: /adm-dadosabertos/api/v1/servidores/lotacoes e
  /adm-dadosabertos/api/v1/servidores/servidores?lotacaoEquals={sigla}

Ligação: CEAPS e recursos usam o código do parlamentar que o próprio Senado publica (codSenador), o mesmo id do
cadastro do Legis; não há casamento por nome. O gabinete (lotação "GABINETE DO SENADOR X") casa pelo nome X com o
cadastro, só quando o nome é único; a quantidade de pessoas do gabinete em recursos-utilizados confere a lista.

Fora: detalhe de cada viagem (destino, motivo) só existe em páginas HTML de www6g.senado.leg.br, cujo robots.txt
devolve uma página de verificação de segurança: não é coletado. Remuneração por servidor: a API publica
(/servidores/remuneracoes/{ano}/{mes}); não é baixada. Publicar remuneração individual é opção desligada; ver
docs/privacidade.md.
"""
from __future__ import annotations

import argparse
import collections
import re
import sys
import unicodedata
from decimal import Decimal

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from coleta._http import Bloqueio, PrazoEsgotado, Rede, agora_iso  # noqa: E402

ADM = "https://adm.senado.gov.br/adm-dadosabertos/api/v1"
ERGON = "https://adm.senado.gov.br/ergon-ng-reports/api/v1"


def url_ceaps(ano):
    return f"{ADM}/senadores/despesas_ceaps/{ano}"


def url_recursos(cod, ano):
    return f"{ERGON}/senadores/{cod}/recursos-utilizados?ano={ano}&formato=json"


URL_LOTACOES = f"{ADM}/servidores/lotacoes"


def url_servidores(sigla):
    return f"{ADM}/servidores/servidores?lotacaoEquals={urllib.parse.quote(sigla)}"


def nz(s):
    s = unicodedata.normalize("NFKD", s or "")  # NFKD antes de upper: "º" vira "o" e depois "O"
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


def digitos(s):
    return re.sub(r"\D", "", s or "")


def cnpj_ok(d):
    if len(d) != 14 or len(set(d)) == 1:
        return False
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6] + w1

    def dv(ds, w):
        t = sum(int(a) * b for a, b in zip(ds, w)) % 11
        return 0 if t < 2 else 11 - t
    return dv(d[:12], w1) == int(d[12]) and dv(d[:13], w2) == int(d[13])


def fmt_cnpj(s):
    return f"{s[:2]}.{s[2:5]}.{s[5:8]}/{s[8:12]}-{s[12:]}"


def centavos(x):
    if x is None or x == "":
        return None
    return int((Decimal(str(x)) * 100).to_integral_value())


def carregar_senadores(raiz):
    d = json.loads((Path(raiz) / "dados/cadastros/senado.json").read_text(encoding="utf-8"))
    return [{"id": str(m["id"]), "nome": m["nome"], "uf": m.get("uf"), "partido": m.get("partido"),
             "inicio": ((m.get("mandato") or {}).get("inicio") or "")[:4]} for m in d["membros"]]


def nome_arq(url):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", url.split("/api/v1/", 1)[-1]) + ".json"


# ---------------------------------------------------------------- coleta

def cmd_coletar(a):
    rede = Rede(a.cache, minutos=a.minutos, intervalo=a.intervalo)
    ano_atual = datetime.now().year
    sens = carregar_senadores(a.raiz)
    tarefas = []
    for ano in a.anos:
        tarefas.append((url_ceaps(ano), ano >= ano_atual - 1))
    tarefas.append((URL_LOTACOES, True))
    pend, bloq = [], []

    def um(url, renovar):
        if renovar:
            rede.manifesto.pop(url, None)  # API sem Last-Modified: baixa de novo o que pode ter mudado
        try:
            return rede.baixar(url, nome_arq(url), max_bytes=int(a.max_mb * 1e6))
        except Bloqueio as e:
            bloq.append(str(e))
        except (IOError, OSError, urllib.error.URLError, ValueError) as e:
            rede.registrar(evento="falhou", url=url, erro=str(e)[:300])
            pend.append(url)
        return None
    try:
        for url, renovar in tarefas:
            um(url, renovar)
        lot = rede.cache / "arquivos" / nome_arq(URL_LOTACOES)
        if lot.exists():
            for l in json.loads(lot.read_text(encoding="utf-8")):
                if gabinete_de(l.get("nome")) is not None:
                    um(url_servidores(l["sigla"].strip()), True)
        for s in sens:
            ini = int(s["inicio"]) if s["inicio"].isdigit() else min(a.anos)
            for ano in a.anos:
                if ano >= ini and ano <= ano_atual:
                    um(url_recursos(s["id"], ano), ano == ano_atual)
    except PrazoEsgotado:
        rede.registrar(evento="prazo_esgotado")
        return 3, pend, bloq
    return (0 if not pend and not bloq else 2), pend, bloq


# ---------------------------------------------------------------- processamento

def gabinete_de(nome_lotacao):
    x = nz(nome_lotacao)
    for pre in ("GABINETE DO SENADOR ", "GABINETE DA SENADORA "):
        if x.startswith(pre):
            return x[len(pre):].strip()
    return None


def agregar_ceaps(registros, top=10):
    por = {}
    for r in registros:
        cod = str(r.get("codSenador") or "")
        ano = str(r.get("ano") or "")
        c = centavos(r.get("valorReembolsado"))
        a = por.setdefault(cod, {}).setdefault(ano, {
            "nome_na_fonte": r.get("nomeSenador"), "total_centavos": 0, "n_documentos": 0, "valores_invalidos": 0,
            "por_tipo": {}, "por_mes": {}, "fornecedor_pessoa_fisica": {"total_centavos": 0, "n_documentos": 0},
            "_pj": {}, "documentos": []})
        if c is None:
            a["valores_invalidos"] += 1
            continue
        a["total_centavos"] += c
        a["n_documentos"] += 1
        tipo = (r.get("tipoDespesa") or "não informado").strip()
        a["por_tipo"][tipo] = a["por_tipo"].get(tipo, 0) + c
        mes = str(r.get("mes") or "?")
        a["por_mes"][mes] = a["por_mes"].get(mes, 0) + c
        doc_bruto = r.get("cpfCnpj") or ""
        d = digitos(doc_bruto)
        if "*" in doc_bruto or len(d) == 11:
            fornecedor, cnpj = "pessoa física", None
            a["fornecedor_pessoa_fisica"]["total_centavos"] += c
            a["fornecedor_pessoa_fisica"]["n_documentos"] += 1
        elif cnpj_ok(d):
            fornecedor, cnpj = (r.get("fornecedor") or "").strip() or "nome não informado", fmt_cnpj(d)
            f = a["_pj"].setdefault(d, {"cnpj": cnpj, "nome": fornecedor, "valor_centavos": 0, "n": 0})
            f["valor_centavos"] += c
            f["n"] += 1
        else:
            fornecedor, cnpj = "fornecedor não identificado", None
        # 'detalhamento' fica de fora: traz nome e matrícula de passageiros
        a["documentos"].append({"id": r.get("id"), "data": r.get("data"), "mes": r.get("mes"), "tipo_despesa": tipo,
                                "tipo_documento": r.get("tipoDocumento"), "documento": r.get("documento"),
                                "fornecedor": fornecedor, "cnpj": cnpj, "valor_centavos": c})
    for anos in por.values():
        for a in anos.values():
            pj = a.pop("_pj")
            a["maiores_fornecedores_pj"] = sorted(pj.values(), key=lambda x: -x["valor_centavos"])[:top]
            a["n_fornecedores_pj"] = len(pj)
            a["documentos"].sort(key=lambda x: (x["data"] or "", str(x["id"])))
    return por


def ler_recursos(obj):
    """Resposta de recursos-utilizados -> totais em centavos. None se a resposta não tem dado."""
    dados = (obj or {}).get("data") or []
    if not dados:
        return None
    d = dados[0]
    cotas = d.get("cotas") or {}
    nao = d.get("gastosNaoInclusos") or {}
    itens_nao = {(x.get("recurso") or "").strip(): centavos(x.get("valor")) for x in nao.get("despesas") or []}
    viagens = {k: v for k, v in itens_nao.items() if "VIAGE" in nz(k) or "PASSAGE" in nz(k)}
    return {
        "parlamentar_na_fonte": d.get("parlamentar"),
        "cotas_total_centavos": centavos(cotas.get("totalValor")),
        "cotas_por_recurso": {(x.get("recurso") or "").strip(): centavos(x.get("valor"))
                              for x in cotas.get("despesas") or []},
        "fora_da_cota_total_centavos": centavos(nao.get("totalValor")),
        "fora_da_cota_por_recurso": itens_nao,
        "viagens_oficiais": {"itens": viagens, "total_centavos": sum(v for v in viagens.values() if v)},
        "beneficios": d.get("beneficios") or [],
        "pessoal": d.get("pessoal") or [],
    }


def ligar_gabinetes(lotacoes, senadores):
    idx = collections.defaultdict(list)
    for s in senadores:
        idx[nz(s["nome"])].append(s)
    lig, rel = {}, {"lotacao_sem_senador": [], "lotacao_ambigua": [], "senador_com_dois_gabinetes": []}
    for l in lotacoes:
        nome = gabinete_de(l.get("nome"))
        if nome is None:
            continue
        cs = idx.get(nome, [])
        sig = (l.get("sigla") or "").strip()
        if len(cs) == 1:
            lig.setdefault(cs[0]["id"], []).append({"sigla": sig, "nome": (l.get("nome") or "").strip()})
        elif cs:
            rel["lotacao_ambigua"].append({"sigla": sig, "nome": (l.get("nome") or "").strip(),
                                           "cadastro": [s["id"] for s in cs]})
        else:
            rel["lotacao_sem_senador"].append({"sigla": sig, "nome": (l.get("nome") or "").strip()})
    for sid, ls in list(lig.items()):
        if len(ls) > 1:
            rel["senador_com_dois_gabinetes"].append({"id": sid, "lotacoes": ls})
            del lig[sid]
    return {k: v[0] for k, v in lig.items()}, rel


def quadro(servidores):
    """Quadro do gabinete sem nome de servidor (cargos e total gasto, sem nome nem remuneração individual; ver
    docs/privacidade.md). Sai só contagem por vínculo, cargo, função e cessão."""
    n, titular = 0, False
    por_vinculo, por_cargo, por_funcao = collections.Counter(), collections.Counter(), collections.Counter()
    cedidos = collections.Counter()
    for s in servidores or []:
        if nz(s.get("vinculo")) == "PARLAMENTAR":
            titular = True
            continue
        n += 1
        por_vinculo[s.get("vinculo") or "não informado"] += 1
        por_cargo[(s.get("cargo") or {}).get("nome") or "não informado"] += 1
        f = (s.get("funcao") or {}).get("nome")
        if f:
            por_funcao[f] += 1
        ced = s.get("cedido") or {}
        if ced.get("tipo_cessao"):
            cedidos[ced.get("orgao_origem") or "não informado"] += 1
    return {"n": n, "por_vinculo": dict(por_vinculo), "por_cargo": dict(por_cargo), "por_funcao": dict(por_funcao),
            "cedidos_por_orgao": dict(cedidos), "titular_na_lotacao": titular}


def _ler(rede, url):
    m = rede.manifesto.get(url)
    if not m:
        return None
    p = rede.cache / "arquivos" / m["arquivo"]
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def gravar(caminho, obj):
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, caminho)


def cmd_processar(a):
    rede = Rede(a.cache, saida_log=False)
    sens = carregar_senadores(a.raiz)
    ids = {s["id"] for s in sens}
    ceaps, faltando = {}, []
    for ano in a.anos:
        regs = _ler(rede, url_ceaps(ano))
        if regs is None:
            faltando.append(f"ceaps_{ano}")
            continue
        for cod, anos in agregar_ceaps(regs).items():
            ceaps.setdefault(cod, {}).update(anos)
    lot = _ler(rede, URL_LOTACOES) or []
    gab, rel_gab = ligar_gabinetes(lot, sens)
    out = Path(a.saida)
    indice, divergencias, conferidos = {}, [], 0
    for s in sens:
        sid = s["id"]
        rec = {}
        for ano in a.anos:
            r = _ler(rede, url_recursos(sid, ano))
            if r is not None:
                rec[str(ano)] = ler_recursos(r)
        for ano, rr in rec.items():
            c = (ceaps.get(sid) or {}).get(ano)
            if rr and rr["cotas_total_centavos"] is not None and c is not None:
                conferidos += 1
                dif = c["total_centavos"] - rr["cotas_total_centavos"]
                if abs(dif) > 1:
                    divergencias.append({"id": sid, "ano": ano, "ceaps_documentos_centavos": c["total_centavos"],
                                         "recursos_utilizados_centavos": rr["cotas_total_centavos"],
                                         "diferenca_centavos": dif})
        g = gab.get(sid)
        pessoal = None
        if g:
            servs = _ler(rede, url_servidores(g["sigla"]))
            if servs is not None:
                pessoal = {"lotacao": g, **quadro(servs),
                           "coletado_em": (rede.manifesto.get(url_servidores(g["sigla"])) or {}).get("baixado_em"),
                           "fonte": url_servidores(g["sigla"])}
                ano_ref = max((y for y, x in rec.items() if x), default=None)
                atual = rec.get(ano_ref) or {}
                q_gab = next((p.get("quantidade") for p in atual.get("pessoal") or []
                              if nz(p.get("local")) == "GABINETE"), None)
                pessoal["conferencia"] = {"ano_recursos_utilizados": ano_ref, "recursos_utilizados_gabinete": q_gab,
                                          "lista": pessoal["n"], "confere": (q_gab == pessoal["n"]) if q_gab is not None
                                          else None}
        reg = {"id": sid, "nome": s["nome"], "uf": s["uf"], "gerado_em": agora_iso(),
               "ceaps": (ceaps.get(sid) or {}), "recursos_utilizados": rec, "pessoal_gabinete": pessoal,
               "fontes": {"ceaps": {str(y): rede.procedencia(url_ceaps(y)) for y in a.anos},
                          "recursos_utilizados": url_recursos(sid, "{ano}"), "lotacoes": URL_LOTACOES},
               "pendente": ["remuneração por servidor: a fonte publica; não baixada nem publicada (ver docs/privacidade.md)"]}
        gravar(out / "senadores" / f"{sid}.json", reg)
        indice[sid] = {"arquivo": f"senadores/{sid}.json",
                       "ceaps_por_ano": {y: {"total_centavos": x["total_centavos"], "n_documentos": x["n_documentos"]}
                                         for y, x in (ceaps.get(sid) or {}).items()},
                       "viagens_oficiais_por_ano": {y: (x or {}).get("viagens_oficiais", {}).get("total_centavos")
                                                    for y, x in rec.items()},
                       "pessoal_gabinete": (pessoal or {}).get("n")}
    fora = {cod: {y: {"nome_na_fonte": x["nome_na_fonte"], "total_centavos": x["total_centavos"],
                      "n_documentos": x["n_documentos"]} for y, x in anos.items()}
            for cod, anos in ceaps.items() if cod not in ids}
    gravar(out / "senado-adm.json", {
        "casa": "senado", "gerado_em": agora_iso(), "anos": a.anos,
        "regras": {"ceaps": "soma de valorReembolsado por documento, em centavos; fornecedor pessoa física sem nome "
                            "nem CPF; 'detalhamento' não é publicado (traz passageiros)",
                   "viagens": "itens de 'gastos não inclusos na cota' de recursos-utilizados cujo nome tem 'viage' ou "
                              "'passage' (diárias e passagens de viagens oficiais), total anual",
                   "pessoal": "lista atual de servidores da lotação do gabinete; quantidade conferida com "
                              "recursos-utilizados do ano corrente"},
        "pendente": ["remuneração por servidor (API /servidores/remuneracoes/{ano}/{mes}): não baixada nem publicada",
                     "nomes dos servidores do gabinete: a fonte publica; o Legis publica só a contagem"],
        "senadores": indice, "codigos_fora_do_cadastro": fora})
    rel = {"gerado_em": agora_iso(), "faltando": faltando, "senadores_no_cadastro": len(sens),
           "com_ceaps": sum(1 for s in sens if ceaps.get(s["id"])), "com_gabinete": len(gab),
           "conferencia_ceaps_x_recursos": {"pares_conferidos": conferidos, "divergentes": divergencias},
           **rel_gab, "codigos_ceaps_fora_do_cadastro": len(fora)}
    gravar(out / "relatorio.json", rel)
    print(json.dumps({k: rel[k] for k in ("faltando", "senadores_no_cadastro", "com_ceaps", "com_gabinete",
                                          "codigos_ceaps_fora_do_cadastro")}
                     | {"ceaps_x_recursos": f"{len(divergencias)} divergentes em {conferidos}"}, ensure_ascii=False))
    return 0 if not faltando else 2


def argumentos(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    raiz_padrao = Path(__file__).resolve().parents[2]
    ano = datetime.now().year
    for nome in ("coletar", "processar", "tudo"):
        s = sub.add_parser(nome)
        s.add_argument("--anos", type=int, nargs="+", default=list(range(2019, ano + 1)))
        s.add_argument("--cache", default=str(Path.home() / "legis-cache" / "senado-adm"))
        s.add_argument("--minutos", type=float, default=None)
        s.add_argument("--intervalo", type=float, default=2.0)
        s.add_argument("--max-mb", type=float, default=200.0)
        s.add_argument("--raiz", default=str(raiz_padrao))
        s.add_argument("--saida", default=None)
    a = ap.parse_args(argv)
    if a.saida is None:
        a.saida = str(Path(a.raiz) / "dados" / "fontes-federais" / "senado-adm")
    return a


def main(argv=None):
    a = argumentos(argv)
    t0 = time.monotonic()
    try:
        if a.cmd in ("coletar", "tudo"):
            cod, pend, bloq = cmd_coletar(a)
            print(json.dumps({"coletar": cod, "pendentes": len(pend), "bloqueados": len(bloq),
                              "primeiros_bloqueios": bloq[:3]}, ensure_ascii=False))
            if a.cmd == "coletar" or cod == 3:
                return cod
        if a.cmd == "tudo" and a.minutos:  # um prazo só para as duas etapas
            a.minutos = max(0.01, a.minutos - (time.monotonic() - t0) / 60)
        return cmd_processar(a)
    except PrazoEsgotado as e:
        print(json.dumps({"prazo_esgotado": str(e)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
