#!/usr/bin/env python3
"""Eleição e patrimônio dos parlamentares do Legis, a partir dos arquivos de dados abertos do TSE.

Roda de madrugada pela rotina de coleta/fontes_federais/rodar.sh, numa máquina que alcança cdn.tse.jus.br (a rede do
servidor do portal não alcança). Só biblioteca padrão.

    python3 coleta/fontes_federais/tse.py baixar    --minutos 240          # retomável; um pedido por vez
    python3 coleta/fontes_federais/tse.py processar --minutos 120          # lê os zips sem extrair
    python3 coleta/fontes_federais/tse.py tudo      --minutos 360

Fontes (dadosabertos.tse.jus.br, conjuntos "candidatos-AAAA", "resultados-AAAA", "prestacao-de-contas-eleitorais-AAAA";
o robots.txt desse portal proíbe /api, por isso as URLs são as de download direto em cdn.tse.jus.br):
    consulta_cand_AAAA.zip, bem_candidato_AAAA.zip, votacao_candidato_munzona_AAAA.zip,
    prestacao_de_contas_eleitorais_candidatos_AAAA.zip

Ligação com a pessoa do Legis:
1. Âncora: na eleição do mandato atual, nome de urna (normalizado) = nome do cadastro, na mesma UF, no mesmo cargo, e
   partido igual (ou sucessor por fusão/incorporação, tabela SUCESSORES). Situação tem de ser eleito ou suplente.
   Mais de um candidato com o mesmo nome = ambíguo, não casa. Dois parlamentares no mesmo candidato = os dois vetados.
   Partido diferente = não casa (vai para o relatório), salvo --aceitar-troca-de-partido (desligado por padrão; ver
   docs/privacidade.md).
2. Outras eleições: mesmo CPF do candidato-âncora. O CPF é lido só em memória para casar e é descartado; nenhum
   arquivo gravado (saída, relatório ou cache) contém CPF. A saída guarda SQ_CANDIDATO e o número de urna.
   Ano sem CPF publicado (2024: o TSE deixou de publicar): não liga. --aceitar-nome-civil-unico liga quando o nome
   civil completo da âncora aparece uma única vez no arquivo nacional daquele ano e na mesma UF (desligado por padrão).

Privacidade: patrimônio só com total e tipo do bem (a descrição pode ter endereço e não é lida). Doador pessoa física:
só total, número de doações e número de doadores distintos, sem nome nem CPF (ver docs/privacidade.md). Fornecedor
pessoa física: idem.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import importlib.util
import io
import re
import sys
import unicodedata
from decimal import Decimal, InvalidOperation

import hashlib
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

CDN = "https://cdn.tse.jus.br/estatistica/sead/odsele"
CONJUNTOS = {
    "candidatos": CDN + "/consulta_cand/consulta_cand_{ano}.zip",
    "bens": CDN + "/bem_candidato/bem_candidato_{ano}.zip",
    "votacao": CDN + "/votacao_candidato_munzona/votacao_candidato_munzona_{ano}.zip",
    "contas": CDN + "/prestacao_contas/prestacao_de_contas_eleitorais_candidatos_{ano}.zip",
}
ORDEM_CONJUNTOS = ["candidatos", "bens", "votacao", "contas"]  # do menor para o maior
PRIMEIRO_ANO = 2018


def anos_padrao(hoje=None):
    """Eleições que 'baixar'/'processar' leem sem --anos: os anos pares de 2018 em diante, até o ano corrente quando
    ele é de eleição e já passou de 1º de agosto (os arquivos de candidatos começam a sair com os registros de
    candidatura, em agosto). Derivado da data: em 2026 já inclui 2026; em 2028, 2028 entra em agosto."""
    hoje = hoje or dt.date.today()
    ult = hoje.year if (hoje.year % 2 == 0 and hoje >= dt.date(hoje.year, 8, 1)) else hoje.year - 1 - (hoje.year - 1) % 2
    return list(range(PRIMEIRO_ANO, ult + 1, 2))


def eleicao_geral_de(data):
    """Eleição geral (federal e estadual: anos com resto 2 por 4) do mandato vigente numa data: a mais recente cuja
    posse (1º de fevereiro do ano seguinte) já aconteceu. 2026-11-12 -> 2022; 2027-02-01 -> 2026; 2019-02-01 -> 2018."""
    d = dt.date.fromisoformat(str(data)[:10])
    y = d.year - 1
    while y % 4 != 2 or dt.date(y + 1, 2, 1) > d:
        y -= 1
    return y


ANOS_PADRAO = anos_padrao()
PRIORIDADE_ANOS = [2022, 2018, 2024, 2020, 2026]

NULOS = {"", "#NULO#", "#NULO", "#NE#", "#NE", "-1", "-3", "-4", "NULO"}

# Fusões e incorporações registradas no TSE. Chave: sigla atual (normalizada). Valor: siglas anteriores.
# A ligação por partido aceita a sigla antiga quando o cadastro mostra a sucessora. Fecho transitivo abaixo.
SUCESSORES = {
    "PRD": {"PATRIOTA", "PTB"},          # fusão Patriota + PTB (2023)
    "PATRIOTA": {"PATRI", "PRP", "PEN"},  # PEN virou Patriota; PRP incorporado (2019)
    "PODE": {"PSC", "PHS", "PTN"},        # PTN virou Podemos; PHS (2019) e PSC (2023) incorporados
    "SOLIDARIEDADE": {"PROS", "SD"},      # PROS incorporado (2023)
    "UNIAO": {"DEM", "PSL"},              # fusão DEM + PSL (2022)
    "AGIR": {"PTC"},                      # PTC virou Agir
    "PL": {"PR"},                         # PR virou PL (2019)
    "REPUBLICANOS": {"PRB"},              # PRB virou Republicanos (2019)
    "CIDADANIA": {"PPS"},                 # PPS virou Cidadania (2019)
    "PCDOB": {"PPL"},                     # PPL incorporado (2019)
    "MDB": {"PMDB"},
    "MOBILIZA": {"PMN"},                  # PMN virou Mobiliza
}
APELIDOS_PARTIDO = {"PODEMOS": "PODE", "UNIAOBRASIL": "UNIAO", "PROGRESSISTAS": "PP", "PATRI": "PATRIOTA",
                    "SD": "SOLIDARIEDADE", "PCDOB": "PCDOB"}

CARGOS = {
    "camara": {"DEPUTADO FEDERAL"},
    "senado": {"SENADOR", "1O SUPLENTE", "2O SUPLENTE", "1 SUPLENTE", "2 SUPLENTE"},  # "1º" ou "1°"
    "estadual": {"DEPUTADO ESTADUAL", "DEPUTADO DISTRITAL"},
}


def nz(s):
    s = unicodedata.normalize("NFKD", s or "")  # NFKD antes de upper: "º" vira "o" e depois "O"
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


def sigla(s):
    p = nz(s).replace(" ", "")
    return APELIDOS_PARTIDO.get(p, p)


def _fecho():
    ant = {k: set(map(sigla, v)) for k, v in SUCESSORES.items()}
    mudou = True
    while mudou:
        mudou = False
        for k, v in ant.items():
            extra = set().union(*(ant.get(x, set()) for x in v)) - v
            if extra:
                v |= extra
                mudou = True
    return ant


ANTECESSORES = _fecho()


def comparar_partido(tse, cadastro):
    a, b = sigla(tse), sigla(cadastro)
    if not a or not b:
        return "sem_partido"
    if a == b:
        return "igual"
    if a in ANTECESSORES.get(b, set()):
        return "sucessor"
    return "divergente"


def situacao_ok(sit):
    s = nz(sit)
    return s.startswith("ELEITO") or s.startswith("SUPLENTE") or s.startswith("MEDIA")


def v(x):
    x = (x or "").strip()
    return "" if x.upper() in NULOS else x


def digitos(s):
    return re.sub(r"\D", "", s or "")


def cpf_valido(s):
    d = digitos(s)
    return len(d) == 11 and len(set(d)) > 1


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


_NUM_LONGO = re.compile(r"\d(?:[\d.\-/ ]*\d)?")


def limpar_nome(n):
    """Tira do nome de empresa qualquer sequência com 11+ dígitos (MEI costuma trazer o CPF no nome)."""
    n = _NUM_LONGO.sub(lambda m: " " if len(digitos(m.group())) >= 11 else m.group(), n or "")
    return re.sub(r"\s{2,}", " ", n).strip(" -–/.,;") or "nome não informado"


def centavos(s):
    """'1.234,56' ou '1234,56' ou '1234.56' -> 123456. Inválido -> None."""
    s = v(s)
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        q = Decimal(s) * 100
    except InvalidOperation:
        return None
    return int(q.to_integral_value())


# ---------------------------------------------------------------- leitura dos zips do TSE

def membros(z, prefixo):
    """Membros CSV de um zip do TSE com o prefixo dado. Usa o arquivo _BRASIL quando existe (evita contar duas vezes
    o que também está nos arquivos por UF); senão, todos os arquivos por UF (e o _BR, de presidente)."""
    pad = re.compile(re.escape(prefixo) + r"_\d{4}_([A-Z]{2}|BRASIL)\.csv$", re.I)
    nomes = [n for n in z.namelist() if pad.search(n.rsplit("/", 1)[-1])]
    brasil = [n for n in nomes if n.upper().endswith("_BRASIL.CSV")]
    return sorted(brasil or nomes)


def linhas(z, membro):
    with z.open(membro) as bruto:
        texto = io.TextIOWrapper(bruto, encoding="latin-1", newline="")
        for r in csv.DictReader(texto, delimiter=";", quotechar='"'):
            yield r


def candidaturas(caminho):
    with zipfile.ZipFile(caminho) as z:
        for m in membros(z, "consulta_cand"):
            for r in linhas(z, m):
                yield {
                    "ano": int(v(r.get("ANO_ELEICAO")) or 0),
                    "turno": int(v(r.get("NR_TURNO")) or 1),
                    "sq": v(r.get("SQ_CANDIDATO")),
                    "nr": v(r.get("NR_CANDIDATO")),
                    "cargo": v(r.get("DS_CARGO")),
                    "uf": v(r.get("SG_UF")),
                    "ue": v(r.get("SG_UE")),
                    "nm_ue": v(r.get("NM_UE")),
                    "urna": v(r.get("NM_URNA_CANDIDATO")),
                    "civil": v(r.get("NM_CANDIDATO")),
                    "partido": v(r.get("SG_PARTIDO")),
                    "situacao": v(r.get("DS_SIT_TOT_TURNO")),
                    "situacao_candidatura": v(r.get("DS_SITUACAO_CANDIDATURA")),
                    "tipo_eleicao": v(r.get("NM_TIPO_ELEICAO")),
                    "_cpf": digitos(v(r.get("NR_CPF_CANDIDATO"))),  # só em memória; nunca gravado
                }


def publico(c):
    """Candidatura sem os campos de memória (CPF, nome civil)."""
    return {k: c[k] for k in ("sq", "nr", "cargo", "uf", "ue", "nm_ue", "urna", "partido", "situacao",
                              "situacao_candidatura", "tipo_eleicao")}


def _melhor(a, b):
    """Duas linhas do mesmo SQ (1º e 2º turno): fica a do turno mais alto, que tem a situação final."""
    return b if b["turno"] > a["turno"] else a


# ---------------------------------------------------------------- cadastro do Legis

def _data_ref(*cands, hoje=None):
    """Primeira data ISO válida entre os candidatos (início do mandato, data da coleta do cadastro); senão hoje."""
    for c in cands:
        if isinstance(c, str) and re.match(r"^\d{4}-\d{2}-\d{2}", c):
            return c[:10]
    return (hoje or dt.date.today()).isoformat()


def carregar_pessoas(raiz, casas, hoje=None):
    """Pessoas do cadastro com o ano da eleição do mandato ('anos'), derivado do início do mandato: o do próprio
    membro quando o cadastro traz (Senado: mandato.inicio), senão a data em que o cadastro foi coletado (a lista é a
    da legislatura vigente nessa data), senão hoje. Nada fixo: depois da posse de 01/02/2027 a Câmara e as
    assembleias passam a ligar à eleição de 2026 sozinhas. Senador sem data de mandato: as duas eleições que elegem
    os senadores em exercício (a do mandato vigente e a anterior)."""
    raiz = Path(raiz)
    pessoas = []
    if "camara" in casas:
        cad = json.loads((raiz / "dados/cadastros/camara.json").read_text(encoding="utf-8"))
        for m in cad["membros"]:
            e = eleicao_geral_de(_data_ref((m.get("mandato") or {}).get("inicio"), cad.get("coletado_em"), hoje=hoje))
            pessoas.append({"casa": "camara", "id": str(m["id"]), "nome": m["nome"], "partido": m.get("partido"),
                            "uf": m.get("uf"), "anos": [e]})
    if "senado" in casas:
        cad = json.loads((raiz / "dados/cadastros/senado.json").read_text(encoding="utf-8"))
        for m in cad["membros"]:
            ini = (m.get("mandato") or {}).get("inicio")
            if isinstance(ini, str) and re.match(r"^\d{4}-\d{2}-\d{2}", ini):
                anos = [eleicao_geral_de(ini)]
            else:
                e = eleicao_geral_de(_data_ref(cad.get("coletado_em"), hoje=hoje))
                anos = [e, e - 4]
            pessoas.append({"casa": "senado", "id": str(m["id"]), "nome": m["nome"], "partido": m.get("partido"),
                            "uf": m.get("uf"), "anos": anos})
    if "estadual" in casas:
        cad = json.loads((raiz / "dados/portal/estadual.json").read_text(encoding="utf-8"))
        for m in cad["deputados_estaduais"]:
            e = eleicao_geral_de(_data_ref((m.get("mandato") or {}).get("inicio"), m.get("coletado_em"),
                                           cad.get("gerado_em"), hoje=hoje))
            pessoas.append({"casa": "estadual", "id": m["u"], "nome": m["nome"], "partido": m.get("partido"),
                            "uf": m.get("uf"), "anos": [e]})
    return pessoas


def chave(p):
    return f"{p['casa']}|{p['id']}"


# ---------------------------------------------------------------- ligação

def _fonte(cands_por_ano):
    """Aceita {ano: lista} (testes) ou {ano: função que devolve um iterador} (arquivos grandes, lidos em fluxo)."""
    def ler(ano):
        x = cands_por_ano.get(ano)
        if x is None:
            return iter(())
        return x() if callable(x) else iter(x)
    return ler


def indice_ancora(cands_por_ano, pessoas):
    """(ano, uf, cargo, nome de urna normalizado) -> {sq: candidatura}. Só cargos e anos de âncora."""
    alvo = {(a, p["casa"]) for p in pessoas for a in p["anos"]}
    cargos_ano = collections.defaultdict(set)
    for a, casa in alvo:
        cargos_ano[a] |= CARGOS[casa]
    idx = collections.defaultdict(dict)
    ler = _fonte(cands_por_ano)
    for ano in sorted(cargos_ano):
        for c in ler(ano):
            cg = nz(c["cargo"])
            if cg not in cargos_ano.get(ano, ()):
                continue
            k = (ano, c["uf"], cg, nz(c["urna"]))
            idx[k][c["sq"]] = _melhor(idx[k][c["sq"]], c) if c["sq"] in idx[k] else c
    return idx


def ancorar(pessoas, idx, aceitar_troca=False):
    rel = {"ambiguos": [], "partido_divergente": [], "sem_candidatura": [], "situacao_incompativel": [],
           "vetados_mesmo_candidato": []}
    prop = {}
    for p in pessoas:
        achado = None
        for ano in p["anos"]:
            cands = {}
            for cg in CARGOS[p["casa"]]:
                cands.update(idx.get((ano, p["uf"], cg, nz(p["nome"])), {}))
            if not cands:
                continue
            achado = (ano, cands)
            break
        base = {"casa": p["casa"], "id": p["id"], "nome": p["nome"], "uf": p["uf"], "partido_cadastro": p["partido"]}
        if not achado:
            rel["sem_candidatura"].append({**base, "anos_procurados": p["anos"]})
            continue
        ano, cands = achado
        if len(cands) > 1:
            rel["ambiguos"].append({**base, "ano": ano, "candidatos": [
                {k: c[k] for k in ("sq", "nr", "urna", "cargo", "partido", "situacao")} for c in cands.values()]})
            continue
        c = next(iter(cands.values()))
        cmp_ = comparar_partido(c["partido"], p["partido"])
        resumo = {**base, "ano": ano, "sq": c["sq"], "urna": c["urna"], "partido_tse": c["partido"],
                  "situacao": c["situacao"]}
        if not situacao_ok(c["situacao"]):
            rel["situacao_incompativel"].append(resumo)
            continue
        if cmp_ == "divergente" and not aceitar_troca:
            rel["partido_divergente"].append(resumo)
            continue
        regra = {"igual": "nome de urna + UF + cargo + partido + eleição",
                 "sucessor": "nome de urna + UF + cargo + partido sucessor (fusão/incorporação) + eleição",
                 "divergente": "nome de urna + UF + cargo + eleição; partido mudou depois (aceito por "
                               "--aceitar-troca-de-partido)",
                 "sem_partido": "nome de urna + UF + cargo + eleição (cadastro sem partido)"}[cmp_]
        if cmp_ == "sem_partido" and not aceitar_troca:
            rel["partido_divergente"].append({**resumo, "motivo": "partido ausente no cadastro ou no TSE"})
            continue
        prop[chave(p)] = {"ano": ano, "cand": c, "regra": regra}
    # veto: dois parlamentares no mesmo candidato
    por_sq = collections.defaultdict(list)
    for k, x in prop.items():
        por_sq[(x["ano"], x["cand"]["sq"])].append(k)
    for (ano, sq), ks in por_sq.items():
        if len(ks) > 1:
            rel["vetados_mesmo_candidato"].append({"ano": ano, "sq": sq, "pessoas": ks})
            for k in ks:
                del prop[k]
    return prop, rel


def propagar(prop, cands_por_ano, anos, aceitar_nome_civil=False):
    """Liga as outras candidaturas de cada pessoa ancorada. CPF só em memória."""
    ligadas = collections.defaultdict(lambda: collections.defaultdict(dict))  # chave -> ano -> sq -> registro
    for k, x in prop.items():
        ligadas[k][x["ano"]][x["cand"]["sq"]] = {**publico(x["cand"]), "ligacao": {"regra": x["regra"]}}
    cpf_de = collections.defaultdict(set)
    for k, x in prop.items():
        if cpf_valido(x["cand"]["_cpf"]):
            cpf_de[x["cand"]["_cpf"]].add(k)
    cpf_de = {c: next(iter(ks)) for c, ks in cpf_de.items() if len(ks) == 1}
    civil_alvo = {}
    for k, x in prop.items():
        civil_alvo.setdefault(nz(x["cand"]["civil"]), []).append(k)
    estat, provaveis = {}, []
    ler = _fonte(cands_por_ano)
    for ano in anos:
        if ano not in cands_por_ano:
            estat[ano] = {"arquivo": "faltando"}
            continue
        n_cpf, n_lig = 0, 0
        por_civil = collections.defaultdict(dict)
        for c in ler(ano):
            if cpf_valido(c["_cpf"]):
                n_cpf += 1
                k = cpf_de.get(c["_cpf"])
                if k is not None:
                    x = prop[k]
                    if (ano, c["sq"]) != (x["ano"], x["cand"]["sq"]):
                        reg = ligadas[k][ano].get(c["sq"])
                        if reg is None or c["turno"] > reg.get("_turno", 0):
                            ligadas[k][ano][c["sq"]] = {**publico(c), "_turno": c["turno"], "ligacao": {
                                "regra": "mesmo CPF da candidatura-âncora (CPF lido só em memória)",
                                "ancora": {"ano": x["ano"], "sq": x["cand"]["sq"]}}}
                            n_lig += 1
            nc = nz(c["civil"])
            if nc in civil_alvo:
                por_civil[nc][c["sq"]] = c
        estat[ano] = {"linhas_com_cpf_valido": n_cpf, "candidaturas_ligadas_por_cpf": n_lig}
        if n_cpf:
            continue
        estat[ano]["cpf_publicado"] = False
        for nc, ks in civil_alvo.items():
            achados = por_civil.get(nc, {})
            if len(ks) != 1 or len(achados) != 1:
                continue
            k = ks[0]
            x = prop[k]
            c = next(iter(achados.values()))
            if (ano, c["sq"]) == (x["ano"], x["cand"]["sq"]) or c["uf"] != x["cand"]["uf"]:
                continue
            item = {"pessoa": k, "ano": ano, "sq": c["sq"], "cargo": c["cargo"], "uf": c["uf"], "nm_ue": c["nm_ue"],
                    "urna": c["urna"], "partido": c["partido"], "situacao": c["situacao"]}
            if aceitar_nome_civil:
                ligadas[k][ano][c["sq"]] = {**publico(c), "ligacao": {
                    "regra": "nome civil completo único no arquivo nacional do ano, mesma UF da âncora "
                             "(ano sem CPF publicado; aceito por --aceitar-nome-civil-unico)",
                    "ancora": {"ano": x["ano"], "sq": x["cand"]["sq"]}}}
                item["ligado"] = True
            provaveis.append(item)
    for k in ligadas:
        for ano in ligadas[k]:
            for reg in ligadas[k][ano].values():
                reg.pop("_turno", None)
    return ligadas, estat, provaveis


# ---------------------------------------------------------------- agregados (bens, contas, votação)

def agregar_bens(caminho, alvo):
    out = {}
    with zipfile.ZipFile(caminho) as z:
        for m in membros(z, "bem_candidato"):
            for r in linhas(z, m):
                sq = v(r.get("SQ_CANDIDATO"))
                if sq not in alvo:
                    continue
                a = out.setdefault(sq, {"total_centavos": 0, "n_bens": 0, "por_tipo": {}, "valores_invalidos": 0})
                c = centavos(r.get("VR_BEM_CANDIDATO"))
                if c is None:
                    a["valores_invalidos"] += 1
                    continue
                tipo = v(r.get("DS_TIPO_BEM_CANDIDATO")) or "tipo não informado"
                a["total_centavos"] += c
                a["n_bens"] += 1
                a["por_tipo"][tipo] = a["por_tipo"].get(tipo, 0) + c
    return out


def categoria_receita(fonte, origem):
    f, o = nz(fonte), nz(origem)
    if "FUNDO ESPECIAL" in f or "FEFC" in f:
        return "fundo_eleitoral"
    if "FUNDO PARTIDARIO" in f:
        return "fundo_partidario"
    if "PROPRIOS" in o:
        return "recursos_proprios"
    if "PESSOAS FISICAS" in o or "PESSOA FISICA" in o:
        return "pessoa_fisica"
    if "FINANCIAMENTO COLETIVO" in o or "INTERNET" in o:
        return "financiamento_coletivo"
    if "OUTROS CANDIDATOS" in o:
        return "outros_candidatos"
    if "PARTIDO" in o:
        return "partido_outros_recursos"
    if "NAO IDENTIFICAD" in o:
        return "origem_nao_identificada"
    if "APLICAC" in o or "RENDIMENTO" in o:
        return "rendimentos"
    if "COMERCIALIZ" in o or "EVENTO" in o:
        return "eventos_e_vendas"
    return "outros"


CATEG_PF = {"pessoa_fisica", "financiamento_coletivo"}


def _top(d, n):
    return sorted(d.values(), key=lambda x: -x["valor_centavos"])[:n]


def agregar_contas(caminho, alvo, cpfs_vistos, top=10):
    rec, desp = {}, {}
    with zipfile.ZipFile(caminho) as z:
        for m in membros(z, "receitas_candidatos"):
            if "doador_originario" in m:
                continue
            pf_doadores = collections.defaultdict(set)
            for r in linhas(z, m):
                sq = v(r.get("SQ_CANDIDATO"))
                if sq not in alvo:
                    continue
                a = rec.setdefault(sq, {"total_centavos": 0, "n_receitas": 0, "valores_invalidos": 0,
                                        "por_categoria": {}, "por_natureza": {}, "por_fonte_e_origem": {},
                                        "pessoa_fisica": {"total_centavos": 0, "n_doacoes": 0, "n_doadores": 0},
                                        "_pj": {}})
                c = centavos(r.get("VR_RECEITA"))
                if c is None:
                    a["valores_invalidos"] += 1
                    continue
                fonte, origem = v(r.get("DS_FONTE_RECEITA")), v(r.get("DS_ORIGEM_RECEITA"))
                cat = categoria_receita(fonte, origem)
                a["total_centavos"] += c
                a["n_receitas"] += 1
                a["por_categoria"][cat] = a["por_categoria"].get(cat, 0) + c
                nat = v(r.get("DS_NATUREZA_RECEITA")) or "não informada"
                a["por_natureza"][nat] = a["por_natureza"].get(nat, 0) + c
                fo = f"{fonte or '-'} | {origem or '-'}"
                a["por_fonte_e_origem"][fo] = a["por_fonte_e_origem"].get(fo, 0) + c
                doc = digitos(v(r.get("NR_CPF_CNPJ_DOADOR")))
                if cat in CATEG_PF:
                    a["pessoa_fisica"]["total_centavos"] += c
                    a["pessoa_fisica"]["n_doacoes"] += 1
                    if len(doc) == 11:
                        pf_doadores[sq].add(doc)
                        cpfs_vistos.add(doc)
                    continue
                if len(doc) == 11:
                    cpfs_vistos.add(doc)
                if cat == "recursos_proprios" or not cnpj_ok(doc):
                    continue
                if cat == "outros_candidatos":
                    tipo = "campanha de outro candidato"
                elif "PARTIDO" in nz(origem) or v(r.get("DS_ESFERA_PARTIDARIA_DOADOR")) or cat.startswith("fundo"):
                    tipo = "partido"
                else:
                    tipo = "pessoa jurídica"
                d = a["_pj"].setdefault(doc, {"cnpj": fmt_cnpj(doc), "nome": limpar_nome(
                    v(r.get("NM_DOADOR_RFB")) or v(r.get("NM_DOADOR"))), "tipo": tipo,
                    "esfera_partidaria": v(r.get("DS_ESFERA_PARTIDARIA_DOADOR")) or None,
                    "partido": v(r.get("SG_PARTIDO_DOADOR")) or None, "valor_centavos": 0, "n": 0, "categorias": {}})
                d["valor_centavos"] += c
                d["n"] += 1
                d["categorias"][cat] = d["categorias"].get(cat, 0) + c
            for sq, s in pf_doadores.items():
                rec[sq]["pessoa_fisica"]["n_doadores"] = len(s)
        for m in membros(z, "despesas_contratadas_candidatos"):
            pf_forn = collections.defaultdict(set)
            for r in linhas(z, m):
                sq = v(r.get("SQ_CANDIDATO"))
                if sq not in alvo:
                    continue
                a = desp.setdefault(sq, {"total_centavos": 0, "n_despesas": 0, "valores_invalidos": 0,
                                         "por_origem": {}, "fornecedor_pessoa_fisica": {
                                             "total_centavos": 0, "n_despesas": 0, "n_fornecedores": 0}, "_pj": {}})
                c = centavos(r.get("VR_DESPESA_CONTRATADA"))
                if c is None:
                    a["valores_invalidos"] += 1
                    continue
                a["total_centavos"] += c
                a["n_despesas"] += 1
                og = v(r.get("DS_ORIGEM_DESPESA")) or "não informada"
                a["por_origem"][og] = a["por_origem"].get(og, 0) + c
                doc = digitos(v(r.get("NR_CPF_CNPJ_FORNECEDOR")))
                if len(doc) == 11:
                    cpfs_vistos.add(doc)
                    pf_forn[sq].add(doc)
                    a["fornecedor_pessoa_fisica"]["total_centavos"] += c
                    a["fornecedor_pessoa_fisica"]["n_despesas"] += 1
                    continue
                if not cnpj_ok(doc):
                    continue
                d = a["_pj"].setdefault(doc, {"cnpj": fmt_cnpj(doc), "nome": limpar_nome(
                    v(r.get("NM_FORNECEDOR_RFB")) or v(r.get("NM_FORNECEDOR"))), "valor_centavos": 0, "n": 0})
                d["valor_centavos"] += c
                d["n"] += 1
            for sq, s in pf_forn.items():
                desp[sq]["fornecedor_pessoa_fisica"]["n_fornecedores"] = len(s)
    for a in rec.values():
        pj = a.pop("_pj")
        a["maiores_doadores_pj_e_partido"] = _top(pj, top)
        a["n_doadores_pj_e_partido"] = len(pj)
    for a in desp.values():
        pj = a.pop("_pj")
        a["maiores_fornecedores_pj"] = _top(pj, top)
        a["n_fornecedores_pj"] = len(pj)
    return rec, desp


def _carregar_pares(raiz):
    p = Path(raiz) / "coleta/tse/eleitos_municipais.py"
    if not p.exists():
        return {}
    spec = importlib.util.spec_from_file_location("_eleitos_municipais", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, "PARES", {})


def mapa_municipios(raiz):
    """(UF, nome do TSE normalizado) -> código IBGE, pelo nome em dados/portal/municipal.json + tabela PARES
    (grafias que mudaram, conferidas à mão em coleta/tse/eleitos_municipais.py)."""
    arq = Path(raiz) / "dados/portal/municipal.json"
    if not arq.exists():
        return {}
    ms = json.loads(arq.read_text(encoding="utf-8"))["municipios"]
    idx = {(m["uf"], nz(m["m"])): m["ibge"] for m in ms}
    for (uf, nome_tse), nome_ibge in _carregar_pares(raiz).items():
        if (uf, nz(nome_ibge)) in idx:
            idx[(uf, nz(nome_tse))] = idx[(uf, nz(nome_ibge))]
    return idx


def agregar_votacao(caminho, alvo, munis):
    out, sem_ibge = {}, set()
    with zipfile.ZipFile(caminho) as z:
        for m in membros(z, "votacao_candidato_munzona"):
            for r in linhas(z, m):
                sq = v(r.get("SQ_CANDIDATO"))
                if sq not in alvo:
                    continue
                turno = v(r.get("NR_TURNO")) or "1"
                uf, cd, nome = v(r.get("SG_UF")), v(r.get("CD_MUNICIPIO")), v(r.get("NM_MUNICIPIO"))
                q = int(v(r.get("QT_VOTOS_NOMINAIS")) or 0)
                qv = v(r.get("QT_VOTOS_NOMINAIS_VALIDOS"))
                t = out.setdefault(sq, {}).setdefault(turno, {"total": 0, "validos": None, "_m": {}})
                t["total"] += q
                if qv != "":
                    t["validos"] = (t["validos"] or 0) + int(qv)
                ibge = munis.get((uf, nz(nome)))
                if ibge is None:
                    sem_ibge.add((uf, cd, nome))
                mm = t["_m"].setdefault((uf, cd), {"ibge": ibge, "cd_tse": cd, "nome": nome, "uf": uf,
                                                    "votos": 0, "zonas": {}})
                mm["votos"] += q
                zona = v(r.get("NR_ZONA")) or "?"
                mm["zonas"][zona] = mm["zonas"].get(zona, 0) + q
    for t in out.values():
        for x in t.values():
            x["municipios"] = sorted(x.pop("_m").values(), key=lambda m: (-m["votos"], m["nome"]))
            x["n_municipios"] = len(x["municipios"])
    return out, sorted(sem_ibge)


# ---------------------------------------------------------------- guarda de CPF

_CPF_SOLTO = re.compile(r"(?<!\d)(\d{3})\.?(\d{3})\.?(\d{3})-?(\d{2})(?!\d)")


def guarda_cpf(texto, cpfs):
    """Levanta erro se algum CPF visto em memória aparece no texto que vai ser gravado."""
    for m in _CPF_SOLTO.finditer(texto):
        if "".join(m.groups()) in cpfs:
            raise RuntimeError("CPF apareceria na saída; nada foi gravado")


def gravar(caminho, obj, cpfs):
    texto = json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=False)
    guarda_cpf(texto, cpfs)
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    os.replace(tmp, caminho)


def arquivo_pessoa(casa, id_):
    if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", id_):
        return f"{casa}/{id_}.json"
    return f"{casa}/{hashlib.sha1(id_.encode('utf-8')).hexdigest()[:16]}.json"


# ---------------------------------------------------------------- comandos

def url_de(conjunto, ano):
    return CONJUNTOS[conjunto].format(ano=ano)


def nome_de(url):
    return url.rsplit("/", 1)[-1]


def cmd_baixar(a):
    rede = Rede(a.cache, minutos=a.minutos, intervalo=a.intervalo)
    anos = sorted(a.anos, key=lambda x: PRIORIDADE_ANOS.index(x) if x in PRIORIDADE_ANOS else 99)
    faltam, bloqueados = [], []
    for conj in [c for c in ORDEM_CONJUNTOS if c in a.conjuntos]:
        for ano in anos:
            url = url_de(conj, ano)
            try:
                rede.baixar(url, nome_de(url), max_bytes=int(a.max_gb * 1e9), atualizar=a.atualizar)
            except PrazoEsgotado:
                faltam.append(url)
                rede.registrar(evento="prazo_esgotado", faltam=len(faltam))
                return 3, faltam, bloqueados
            except Bloqueio as e:
                bloqueados.append(str(e))
            except (IOError, OSError, urllib.error.URLError) as e:
                rede.registrar(evento="falhou", url=url, erro=str(e)[:300])
                faltam.append(url)
    return (0 if not faltam and not bloqueados else 2), faltam, bloqueados


def _caminho(rede, conj, ano):
    url = url_de(conj, ano)
    m = rede.manifesto.get(url)
    p = rede.cache / "arquivos" / nome_de(url)
    return p if (m and p.exists() and p.stat().st_size == m["bytes"]) else None


def cmd_processar(a):
    rede = Rede(a.cache, minutos=a.minutos, saida_log=False)
    raiz, saida = Path(a.raiz), Path(a.saida)
    anos = sorted(a.anos)
    faltando = [f"{c}_{y}" for c in ORDEM_CONJUNTOS for y in anos if _caminho(rede, c, y) is None]
    pessoas = carregar_pessoas(raiz, a.casas)
    cands = {}
    for ano in anos:
        p = _caminho(rede, "candidatos", ano)
        if p is not None:
            cands[ano] = (lambda p=p: candidaturas(p))  # lido em fluxo, duas passadas
    idx = indice_ancora(cands, pessoas)
    rede.checar_prazo()
    prop, rel = ancorar(pessoas, idx, aceitar_troca=a.aceitar_troca_de_partido)
    del idx
    ligadas, estat, provaveis = propagar(prop, cands, anos, aceitar_nome_civil=a.aceitar_nome_civil_unico)
    rede.checar_prazo()
    cpfs_vistos = {x["cand"]["_cpf"] for x in prop.values() if cpf_valido(x["cand"]["_cpf"])}
    for x in prop.values():
        x["cand"] = publico(x["cand"])  # CPF e nome civil da âncora saem da memória aqui
    alvo_ano = collections.defaultdict(dict)  # ano -> sq -> chave
    for k, por_ano in ligadas.items():
        for ano, sqs in por_ano.items():
            for sq in sqs:
                alvo_ano[ano][sq] = k
    munis = mapa_municipios(raiz)
    bens, recs, desps, votos, sem_ibge = {}, {}, {}, {}, set()
    for ano in anos:
        alvo = set(alvo_ano.get(ano, {}))
        if not alvo:
            continue
        p = _caminho(rede, "bens", ano)
        if p is not None:
            bens[ano] = agregar_bens(p, alvo)
            rede.checar_prazo()
        p = _caminho(rede, "contas", ano)
        if p is not None:
            recs[ano], desps[ano] = agregar_contas(p, alvo, cpfs_vistos)
            rede.checar_prazo()
        p = _caminho(rede, "votacao", ano)
        if p is not None:
            votos[ano], si = agregar_votacao(p, alvo, munis)
            sem_ibge |= set(si)
            rede.checar_prazo()
    fontes = {f"{c}_{y}": rede.procedencia(url_de(c, y)) for c in ORDEM_CONJUNTOS for y in anos}
    regras = {
        "ligacao": "âncora por nome de urna + UF + cargo + partido + eleição do mandato; outras eleições pelo CPF "
                   "da âncora, lido só em memória; ambíguo não casa",
        "valores": "centavos inteiros, somados como o TSE publica (VR_BEM_CANDIDATO, VR_RECEITA, "
                   "VR_DESPESA_CONTRATADA)",
        "patrimonio": "total e soma por DS_TIPO_BEM_CANDIDATO; a descrição do bem não é lida",
        "receitas": "categoria a partir de DS_FONTE_RECEITA (Fundo Especial = fundo eleitoral; Fundo Partidário) e "
                    "DS_ORIGEM_RECEITA; doador pessoa física só em total, número de doações e de doadores",
        "votos": "QT_VOTOS_NOMINAIS por município (código IBGE pelo nome) e zona, por turno",
    }
    pendente = ["doador pessoa física sai só agregado (total e contagem, sem nome); ver docs/privacidade.md",
                "ligação com troca de partido: desligada por padrão (--aceitar-troca-de-partido)",
                "ligação por nome civil único em ano sem CPF: desligada por padrão (--aceitar-nome-civil-unico)"]
    indices = collections.defaultdict(dict)
    nome_de_pessoa = {chave(p): p for p in pessoas}
    for k, por_ano in ligadas.items():
        p = nome_de_pessoa[k]
        eleicoes, resumo = {}, {}
        for ano in sorted(por_ano):
            lst = []
            for sq, reg in por_ano[ano].items():
                reg = dict(reg)
                reg["sq_candidato"] = reg.pop("sq")
                reg["nr_candidato"] = reg.pop("nr")
                reg["nome_urna"] = reg.pop("urna")
                reg["patrimonio"] = bens.get(ano, {}).get(sq)
                reg["receitas"] = recs.get(ano, {}).get(sq)
                reg["despesas_contratadas"] = desps.get(ano, {}).get(sq)
                reg["votos"] = votos.get(ano, {}).get(sq)
                lst.append(reg)
                resumo[str(ano)] = {"cargo": reg["cargo"], "uf": reg["uf"], "nm_ue": reg["nm_ue"],
                                    "situacao": reg["situacao"], "partido": reg["partido"],
                                    "votos": sum(t["total"] for t in (reg["votos"] or {}).values()) if reg["votos"]
                                    else None,
                                    "patrimonio_centavos": (reg["patrimonio"] or {}).get("total_centavos"),
                                    "receitas_centavos": (reg["receitas"] or {}).get("total_centavos")}
            eleicoes[str(ano)] = lst
        arq = arquivo_pessoa(p["casa"], p["id"])
        gravar(saida / arq, {"casa": p["casa"], "id": p["id"], "nome": p["nome"], "gerado_em": agora_iso(),
                             "fontes": fontes, "regras": regras, "eleicoes": eleicoes}, cpfs_vistos)
        indices[p["casa"]][p["id"]] = {"arquivo": arq, "anos": resumo}
    relatorio = {"gerado_em": agora_iso(), "anos": anos, "faltando": faltando, "propagacao": estat,
                 "provaveis_sem_cpf": provaveis, "municipios_sem_ibge": [list(x) for x in sorted(sem_ibge)],
                 "casas": {}}
    for casa in a.casas:
        ps = [p for p in pessoas if p["casa"] == casa]
        lig = [k for k in prop if k.startswith(casa + "|")]
        por_regra = collections.Counter(prop[k]["regra"] for k in lig)
        relatorio["casas"][casa] = {
            "pessoas_no_cadastro": len(ps), "ancoradas": len(lig), "por_regra": dict(por_regra),
            **{m: [x for x in rel[m] if x.get("casa") == casa
                   or any(k.startswith(casa + "|") for k in x.get("pessoas", ()))] for m in rel}}
        gravar(saida / f"{casa}.json", {"casa": casa, "gerado_em": agora_iso(), "fontes": fontes, "regras": regras,
                                        "pendente": pendente, "pessoas": indices.get(casa, {}),
                                        "sem_ligacao": {"n": len(ps) - len(lig), "ver": "ligacao.json"}},
               cpfs_vistos)
    gravar(saida / "ligacao.json", relatorio, cpfs_vistos)
    resumo = {c: {"pessoas": v_["pessoas_no_cadastro"], "ancoradas": v_["ancoradas"],
                  "ambiguos": len(v_["ambiguos"]), "partido_divergente": len(v_["partido_divergente"]),
                  "sem_candidatura": len(v_["sem_candidatura"])} for c, v_ in relatorio["casas"].items()}
    print(json.dumps({"saida": str(saida), "faltando": faltando, "casas": resumo, "propagacao": estat},
                     ensure_ascii=False))
    return (0 if not faltando else 2)


def argumentos(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    raiz_padrao = Path(__file__).resolve().parents[2]
    for nome in ("baixar", "processar", "tudo"):
        s = sub.add_parser(nome)
        s.add_argument("--anos", type=int, nargs="+", default=ANOS_PADRAO)
        s.add_argument("--cache", default=str(Path.home() / "legis-cache" / "tse"))
        s.add_argument("--minutos", type=float, default=None)
        if nome in ("baixar", "tudo"):
            s.add_argument("--conjuntos", nargs="+", default=ORDEM_CONJUNTOS, choices=ORDEM_CONJUNTOS)
            s.add_argument("--max-gb", type=float, default=8.0)
            s.add_argument("--intervalo", type=float, default=3.0)
            s.add_argument("--atualizar", action="store_true", help="confere com HEAD se o arquivo mudou")
        if nome in ("processar", "tudo"):
            s.add_argument("--raiz", default=str(raiz_padrao))
            s.add_argument("--saida", default=None)
            s.add_argument("--casas", nargs="+", default=["camara", "senado", "estadual"], choices=list(CARGOS))
            s.add_argument("--aceitar-troca-de-partido", action="store_true",
                           help="liga candidato de partido diferente do cadastro (desligado por padrão)")
            s.add_argument("--aceitar-nome-civil-unico", action="store_true",
                           help="em ano sem CPF publicado, liga pelo nome civil único na UF (desligado por padrão)")
    a = ap.parse_args(argv)
    if getattr(a, "saida", "x") is None:
        a.saida = str(Path(a.raiz) / "dados" / "fontes-federais" / "tse")
    return a


def main(argv=None):
    a = argumentos(argv)
    t0 = time.monotonic()
    try:
        if a.cmd in ("baixar", "tudo"):
            cod, faltam, bloq = cmd_baixar(a)
            print(json.dumps({"baixar": cod, "faltam": faltam, "bloqueados": len(bloq),
                              "primeiros_bloqueios": bloq[:3]}, ensure_ascii=False))
            if a.cmd == "baixar" or cod == 3:
                return cod
        if a.cmd == "tudo" and a.minutos:  # um prazo só para as duas etapas
            a.minutos = max(0.01, a.minutos - (time.monotonic() - t0) / 60)
        return cmd_processar(a)
    except PrazoEsgotado as e:
        print(json.dumps({"prazo_esgotado": str(e)}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
