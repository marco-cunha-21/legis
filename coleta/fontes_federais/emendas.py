#!/usr/bin/env python3
"""Emendas parlamentares ao orçamento federal, do download de dados do Portal da Transparência (CGU).

Roda de madrugada pela rotina de coleta/fontes_federais/rodar.sh, numa máquina que alcança portaldatransparencia.gov.br
(a rede do servidor do portal não alcança). Só biblioteca padrão. Sem chave de API: a API do Portal (api-de-dados) exige chave e não é usada; o arquivo único do download de dados não exige.

    python3 coleta/fontes_federais/emendas.py baixar    --minutos 60
    python3 coleta/fontes_federais/emendas.py processar --minutos 60
    python3 coleta/fontes_federais/emendas.py tudo      --minutos 120

Colunas: as do dicionário oficial "Dicionário de Dados - Emendas Parlamentares" (seção "Por Emenda Parlamentar").
Cabeçalhos são casados por nome normalizado (sem acento e caixa), não por posição.

Ligação do autor com o Legis: "Nome do Autor da Emenda" (como no SIAFI) normalizado = nome do cadastro da Câmara ou do
Senado, e o nome tem de ser único entre as duas casas. Nome que aparece com mais de um "Código do Autor", ou código com
mais de um nome, não casa (pode ser homônimo). Autor institucional (bancada, comissão, relator) não é pessoa e fica
agregado à parte. A parcela do valor empenhado destinada à UF do parlamentar sai como conferência, não como regra.
"""
from __future__ import annotations

import argparse
import codecs
import collections
import csv
import io
import re
import sys
import unicodedata
from decimal import Decimal, InvalidOperation

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from coleta._http import Bloqueio, PrazoEsgotado, Rede, agora_iso  # noqa: E402

URLS = [  # (url, nome local): o .part de uma URL nunca é retomado com a outra
    ("https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares/UNICO", "EmendasParlamentares.zip"),
    ("https://dadosabertos-download.cgu.gov.br/PortalDaTransparencia/saida/emendas-parlamentares/"
     "EmendasParlamentares.zip", "EmendasParlamentares-cgu.zip"),
]
PAGINA = "https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares"
DICIONARIO = "https://portaldatransparencia.gov.br/pagina-interna/603482-dicionario-de-dados-emendas-parlamentares"

UF_IBGE = {"11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO", "21": "MA", "22": "PI",
           "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES",
           "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF"}

VALORES = {"empenhado": "valor_empenhado", "liquidado": "valor_liquidado", "pago": "valor_pago",
           "rp_inscritos": "valor_restos_a_pagar_inscritos", "rp_cancelados": "valor_restos_a_pagar_cancelados",
           "rp_pagos": "valor_restos_a_pagar_pagos"}


def nz(s):
    s = unicodedata.normalize("NFKD", s or "")  # NFKD antes de upper: "º" vira "o" e depois "O"
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


def col(c):
    return nz(c).lower().replace(" ", "_")


def centavos(s):
    s = (s or "").strip()
    if not s or s in {"-", "#NULO#"}:
        return 0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return int((Decimal(s) * 100).to_integral_value())
    except InvalidOperation:
        return None


def tipo_emenda(t):
    x = nz(t)
    if "ESPECIA" in x:
        return "transferencia_especial"
    if "INDIVIDUAL" in x:
        return "individual"
    if "BANCADA" in x:
        return "bancada"
    if "COMISS" in x:
        return "comissao"
    if "RELATOR" in x:
        return "relator"
    return "outro"


def autor_institucional(nome):
    x = nz(nome)
    return (x.startswith("BANCADA") or x.startswith("COM ") or "COMISSAO" in x or "RELATOR" in x
            or x.startswith("SEM AUTOR") or x in {"", "SEM INFORMACAO", "NAO INFORMADO"})


def codificacao(z, membro, bloco=1 << 20):
    """'utf-8-sig' se o membro inteiro é UTF-8 válido, senão 'latin-1'. Lê o arquivo todo com um decodificador
    incremental: um caractere partido entre dois blocos não é erro (só o fim do arquivo é final), e um byte inválido
    em qualquer ponto (não só nos primeiros 64 KiB) decide latin-1. Antes, o corte fixo em 65536 bytes partia o 'ã'
    e fazia ler como latin-1 um arquivo UTF-8 válido."""
    dec = codecs.getincrementaldecoder("utf-8")()
    try:
        with z.open(membro) as f:
            while True:
                b = f.read(bloco)
                if not b:
                    break
                dec.decode(b, final=False)
        dec.decode(b"", final=True)
    except UnicodeDecodeError:
        return "latin-1"
    return "utf-8-sig"


def _texto(z, membro):
    return io.TextIOWrapper(z.open(membro), encoding=codificacao(z, membro), newline="")


def tabelas(caminho):
    """Membros CSV do zip, classificados pelo cabeçalho: por_emenda, convenios, favorecido."""
    with zipfile.ZipFile(caminho) as z:
        achados = []
        for m in z.namelist():
            if not m.lower().endswith(".csv"):
                continue
            t = _texto(z, m)
            cab = [col(c) for c in next(csv.reader(t, delimiter=";"))]
            t.close()
            if "valor_empenhado" in cab:
                achados.append(("por_emenda", m))
            elif "numero_convenio" in cab:
                achados.append(("convenios", m))
            elif "valor_recebido" in cab:
                achados.append(("favorecido", m))
            else:
                achados.append(("desconhecido", m))
        return achados


def linhas_por_emenda(caminho, membro):
    with zipfile.ZipFile(caminho) as z:
        t = _texto(z, membro)
        r = csv.reader(t, delimiter=";", quotechar='"')
        cab = [col(c) for c in next(r)]
        for lin in r:
            yield dict(zip(cab, lin))


def _vals():
    return {k: 0 for k in VALORES} | {"n": 0}


def _somar(d, linha_vals):
    for k, c in linha_vals.items():
        d[k] += c
    d["n"] += 1


def carregar_pessoas(raiz):
    raiz = Path(raiz)
    ps = []
    for casa in ("camara", "senado"):
        for m in json.loads((raiz / f"dados/cadastros/{casa}.json").read_text(encoding="utf-8"))["membros"]:
            ps.append({"casa": casa, "id": str(m["id"]), "nome": m["nome"], "uf": m.get("uf"),
                       "partido": m.get("partido")})
    return ps


def agregar(linhas):
    autores = {}
    municipios = {}
    sem_municipio = {}
    invalidos = 0
    total = _vals()
    for r in linhas:
        lv = {}
        ruim = False
        for k, c in VALORES.items():
            x = centavos(r.get(c))
            if x is None:
                ruim = True
                x = 0
            lv[k] = x
        if ruim:
            invalidos += 1
        ano = (r.get("ano_da_emenda") or "").strip() or "?"
        tipo_bruto = r.get("tipo_da_emenda") or r.get("tipo_de_emenda") or ""
        tipo = tipo_emenda(tipo_bruto)
        cod = (r.get("codigo_do_autor_da_emenda") or "").strip()
        nome = (r.get("nome_do_autor_da_emenda") or "").strip()
        _somar(total, lv)
        a = autores.setdefault(nz(nome), {"nome_autor": nome, "codigos": set(), "codigos_por_ano": {},
                                          "por_ano": {}, "por_municipio": {}, "por_funcao": {}, "por_uf_destino": {},
                                          "tipos_brutos": set()})
        a["codigos"].add(cod)
        a["codigos_por_ano"].setdefault(ano, set()).add(cod)
        a["tipos_brutos"].add(tipo_bruto.strip())
        _somar(a["por_ano"].setdefault(ano, {}).setdefault(tipo, _vals()), lv)
        fn = (r.get("nome_funcao") or "").strip() or "não informada"
        sf = (r.get("nome_subfuncao") or "").strip() or "não informada"
        _somar(a["por_funcao"].setdefault(fn, {"total": _vals(), "subfuncoes": {}})["total"], lv)
        _somar(a["por_funcao"][fn]["subfuncoes"].setdefault(sf, _vals()), lv)
        ibge = re.sub(r"\D", "", r.get("codigo_municipio_ibge") or "")
        uf_cod = re.sub(r"\D", "", r.get("codigo_uf_ibge") or "") or ibge[:2]
        uf = UF_IBGE.get(uf_cod)
        if uf:
            a["por_uf_destino"][uf] = a["por_uf_destino"].get(uf, 0) + lv["empenhado"]
        if len(ibge) == 7:
            _somar(a["por_municipio"].setdefault(ibge, _vals()), lv)
            m = municipios.setdefault(ibge, {"nome": (r.get("municipio") or "").strip(), "uf": UF_IBGE.get(ibge[:2]),
                                             "por_ano": {}, "_autores": {}})
            _somar(m["por_ano"].setdefault(ano, {}).setdefault(tipo, _vals()), lv)
            _somar(m["_autores"].setdefault(nz(nome), _vals()), lv)
        else:
            loc = (r.get("localidade_do_gasto") or "").strip() or "não informada"
            _somar(sem_municipio.setdefault(loc, _vals()), lv)
    return {"autores": autores, "municipios": municipios, "sem_municipio": sem_municipio, "invalidos": invalidos,
            "total": total}


def ligar(autores, pessoas):
    idx = collections.defaultdict(list)
    for p in pessoas:
        idx[nz(p["nome"])].append(p)
    # O código do autor pode mudar entre legislaturas; a inconsistência que importa é no mesmo ano:
    # um nome com dois códigos (dois autores homônimos) ou um código com dois nomes.
    nomes_do_codigo = collections.defaultdict(set)
    for k, a in autores.items():
        for ano, cs in a["codigos_por_ano"].items():
            for c in cs:
                nomes_do_codigo[(ano, c)].add(k)
    lig, rel = {}, {"ambiguos": [], "autor_inconsistente": [], "institucionais": 0, "sem_cadastro": 0}
    for k, a in autores.items():
        if autor_institucional(a["nome_autor"]):
            rel["institucionais"] += 1
            continue
        cands = idx.get(k, [])
        if not cands:
            rel["sem_cadastro"] += 1
            continue
        dois_codigos = sorted(ano for ano, cs in a["codigos_por_ano"].items() if len(cs) > 1)
        outros = sorted(set().union(*(nomes_do_codigo[(ano, c)] for ano, cs in a["codigos_por_ano"].items()
                                      for c in cs)) - {k})
        if dois_codigos or outros:
            rel["autor_inconsistente"].append({"nome_autor": a["nome_autor"], "codigos": sorted(a["codigos"]),
                                               "anos_com_dois_codigos": dois_codigos,
                                               "outros_nomes_no_mesmo_codigo_e_ano": outros})
            continue
        if len(cands) > 1:
            rel["ambiguos"].append({"nome_autor": a["nome_autor"],
                                    "cadastro": [f"{p['casa']}|{p['id']}" for p in cands]})
            continue
        lig[k] = cands[0]
    return lig, rel


def _top_municipios(d, municipios, n):
    out = []
    for ibge, x in sorted(d.items(), key=lambda kv: -kv[1]["empenhado"])[:n]:
        m = municipios.get(ibge, {})
        out.append({"ibge": ibge, "nome": m.get("nome"), "uf": m.get("uf"), **x})
    return out


def montar(ag, pessoas):
    lig, rel = ligar(ag["autores"], pessoas)
    saida = {"camara": {}, "senado": {}}
    chave_de = {}
    for k, p in lig.items():
        a = ag["autores"][k]
        chave_de[k] = f"{p['casa']}|{p['id']}"
        na_uf = a["por_uf_destino"].get(p["uf"], 0)
        com_uf = sum(a["por_uf_destino"].values())
        tot = _vals()
        for por_tipo in a["por_ano"].values():
            for x in por_tipo.values():
                for kk in tot:
                    tot[kk] += x[kk]
        saida[p["casa"]][p["id"]] = {
            "nome_autor_na_fonte": a["nome_autor"], "codigo_autor_siafi": sorted(a["codigos"]),
            "regra": "nome do autor (SIAFI) = nome no cadastro, único entre Câmara e Senado; sem homônimo no "
                     "mesmo ano (um código por nome e um nome por código)",
            "total": tot, "por_ano": a["por_ano"], "por_funcao": a["por_funcao"],
            "municipios": _top_municipios(a["por_municipio"], ag["municipios"], 50),
            "n_municipios": len(a["por_municipio"]),
            "conferencia_uf": {"uf_cadastro": p["uf"], "empenhado_na_uf": na_uf, "empenhado_com_uf_identificada":
                               com_uf, "parcela": (round(na_uf / com_uf, 4) if com_uf else None)},
        }
    conferir = []
    for k, p in lig.items():
        parcela = saida[p["casa"]][p["id"]]["conferencia_uf"]["parcela"]
        if parcela is not None and parcela < 0.5:  # 0.0 é o caso mais grave: não pode sumir por ser falso
            conferir.append({"pessoa": chave_de[k], "parcela_na_uf": parcela})
    rel["conferir_parcela_fora_da_uf"] = conferir
    sem = {}
    for k, a in ag["autores"].items():
        if k in lig:
            continue
        tot = _vals()
        for por_tipo in a["por_ano"].values():
            for x in por_tipo.values():
                for kk in tot:
                    tot[kk] += x[kk]
        sem[a["nome_autor"] or "(sem nome)"] = {"institucional": autor_institucional(a["nome_autor"]),
                                                "codigos": sorted(a["codigos"]), "total": tot}
    por_uf = collections.defaultdict(dict)
    for ibge, m in ag["municipios"].items():
        autores = []
        for k, x in sorted(m["_autores"].items(), key=lambda kv: -kv[1]["empenhado"]):
            p = lig.get(k)
            autores.append({"pessoa": (f"{p['casa']}|{p['id']}" if p else None),
                            "nome_autor": ag["autores"][k]["nome_autor"], **x})
        por_uf[m["uf"] or "??"][ibge] = {"nome": m["nome"], "uf": m["uf"], "por_ano": m["por_ano"],
                                         "autores": autores}
    return saida, sem, por_uf, rel


def _caminho(rede):
    for u, nome in URLS:
        m = rede.manifesto.get(u)
        p = rede.cache / "arquivos" / nome
        if m and p.exists() and p.stat().st_size == m["bytes"]:
            return u, p
    return None, None


def cmd_baixar(a):
    rede = Rede(a.cache, minutos=a.minutos, intervalo=a.intervalo)
    erros = []
    for u, nome in URLS:
        try:
            rede.baixar(u, nome, max_bytes=int(a.max_gb * 1e9), atualizar=True)
            return 0, erros
        except PrazoEsgotado:
            return 3, erros
        except Bloqueio as e:
            erros.append(f"BLOQUEADO {e}")
        except (IOError, OSError, urllib.error.URLError) as e:
            rede.registrar(evento="falhou", url=u, erro=str(e)[:300])
            erros.append(f"{u}: {str(e)[:200]}")
    return 2, erros


def gravar(caminho, obj):
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=sorted), encoding="utf-8")
    os.replace(tmp, caminho)


def cmd_processar(a):
    rede = Rede(a.cache, minutos=a.minutos, saida_log=False)
    url, p = _caminho(rede)
    if p is None:
        print(json.dumps({"erro": "arquivo do Portal não baixado; rode 'baixar'"}, ensure_ascii=False))
        return 2
    tabs = tabelas(p)
    principais = [m for t, m in tabs if t == "por_emenda"]
    if not principais:
        print(json.dumps({"erro": "nenhum CSV com 'Valor Empenhado' no zip", "membros": tabs}, ensure_ascii=False))
        return 1

    def todas():
        for m in principais:
            for i, r in enumerate(linhas_por_emenda(p, m)):
                if i % 50000 == 0:
                    rede.checar_prazo()
                yield r
    ag = agregar(todas())
    saida, sem, por_uf, rel = montar(ag, carregar_pessoas(a.raiz))
    fonte = {**rede.procedencia(url), "pagina": PAGINA, "dicionario": DICIONARIO, "membros_lidos": principais,
             "membros_no_zip": [m for _, m in tabs]}
    regras = {"valores": "centavos inteiros; empenhado, liquidado e pago no ano, e restos a pagar inscritos, "
                         "cancelados e pagos, somados como publicados",
              "tipo": "a partir de 'Tipo da Emenda': transferencia_especial (contém 'especia'), individual, "
                      "bancada, comissao, relator, outro",
              "municipio": "Código Município IBGE; linha sem código fica em sem_municipio pela Localidade do Gasto",
              "ligacao": "nome do autor = nome do cadastro, único entre Câmara e Senado, um só código; ambíguo não "
                         "casa"}
    out = Path(a.saida)
    gravar(out / "por-parlamentar.json", {"gerado_em": agora_iso(), "fonte": fonte, "regras": regras,
                                          "total_arquivo": ag["total"], "linhas_com_valor_invalido": ag["invalidos"],
                                          **saida, "autores_sem_ligacao": sem})
    for uf, ms in por_uf.items():
        gravar(out / "municipios" / f"{uf}.json", {"gerado_em": agora_iso(), "fonte": fonte, "regras": regras,
                                                   "uf": uf, "municipios": ms})
    gravar(out / "sem-municipio.json", {"gerado_em": agora_iso(), "fonte": fonte, "localidades": ag["sem_municipio"]})
    n_cad = {c: sum(1 for x in carregar_pessoas(a.raiz) if x["casa"] == c) for c in ("camara", "senado")}
    rel_out = {"gerado_em": agora_iso(), "cadastro": n_cad, "ligados": {c: len(saida[c]) for c in saida},
               "autores_no_arquivo": len(ag["autores"]), **rel}
    gravar(out / "relatorio.json", rel_out)
    print(json.dumps({k: rel_out[k] for k in ("cadastro", "ligados", "autores_no_arquivo", "sem_cadastro",
                                              "institucionais")}
                     | {"ambiguos": len(rel["ambiguos"]), "autor_inconsistente": len(rel["autor_inconsistente"])},
                     ensure_ascii=False))
    return 0


def argumentos(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    raiz_padrao = Path(__file__).resolve().parents[2]
    for nome in ("baixar", "processar", "tudo"):
        s = sub.add_parser(nome)
        s.add_argument("--cache", default=str(Path.home() / "legis-cache" / "emendas"))
        s.add_argument("--minutos", type=float, default=None)
        s.add_argument("--intervalo", type=float, default=3.0)
        s.add_argument("--max-gb", type=float, default=4.0)
        s.add_argument("--raiz", default=str(raiz_padrao))
        s.add_argument("--saida", default=None)
    a = ap.parse_args(argv)
    if a.saida is None:
        a.saida = str(Path(a.raiz) / "dados" / "fontes-federais" / "emendas")
    return a


def main(argv=None):
    a = argumentos(argv)
    t0 = time.monotonic()
    try:
        if a.cmd in ("baixar", "tudo"):
            cod, erros = cmd_baixar(a)
            print(json.dumps({"baixar": cod, "erros": erros}, ensure_ascii=False))
            if a.cmd == "baixar" or cod != 0:
                return cod
        if a.cmd == "tudo" and a.minutos:  # um prazo só para as duas etapas
            a.minutos = max(0.01, a.minutos - (time.monotonic() - t0) / 60)
        return cmd_processar(a)
    except PrazoEsgotado as e:
        print(json.dumps({"prazo_esgotado": str(e)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
