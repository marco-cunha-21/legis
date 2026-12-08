#!/usr/bin/env python3
"""Eleitos de 2024 (prefeito, vice e vereadores) em todos os municípios, do arquivo de candidaturas do TSE.

Uso: eleitos_municipais.py <eleitos-2024-min.csv> <municipal.json> <saida pasta dados/eleitos>

Entrada: recorte de consulta_cand_2024_BRASIL.csv, feito na máquina de coleta, só com colunas públicas de candidatura (sem CPF,
e-mail, título, nascimento, gênero, cor/raça, instrução, ocupação). Aqui só sai nome de urna, partido, cargo e
situação (eleito por QP, por média, suplente).

Regra: por município e cargo vale a eleição mais recente que tem eleito (a suplementar substitui a ordinária).
Código do TSE -> IBGE pelo nome do município na UF (normalizado); 13 nomes que mudaram de grafia estão na
tabela PARES abaixo, cada um conferido à mão. O que não parear sai listado em "sem_par" e não entra calado.

Lembrete que vai junto para a página: a lista é da eleição. Quem exerce hoje muda com posse, licença, renúncia,
cassação e morte; isso vem dos mandatos (SAPL) e da presença nas sessões, não do TSE.
"""
import argparse
import csv, collections, json, re, sys, unicodedata
from pathlib import Path

PARES = {  # (UF, nome no TSE) -> nome no IBGE
    ("PA", "SANTA ISABEL DO PARÁ"): "Santa Izabel do Pará", ("MG", "DONA EUSÉBIA"): "Dona Euzébia",
    ("RN", "BOA SAÚDE"): "Januário Cicco", ("RR", "SÃO LUIZ"): "São Luiz do Anauá",
    ("RO", "ESPIGÃO DO OESTE"): "Espigão D'Oeste", ("MG", "BARÃO DE MONTE ALTO"): "Barão do Monte Alto",
    ("SE", "AMPARO DE SÃO FRANCISCO"): "Amparo do São Francisco", ("MG", "SÃO THOMÉ DAS LETRAS"): "São Tomé das Letras",
    ("SP", "SÃO LUÍS DO PARAITINGA"): "São Luiz do Paraitinga", ("MT", "SANTO ANTÔNIO DO LEVERGER"): "Santo Antônio de Leverger",
    ("BA", "CAMACÃ"): "Camacan", ("RO", "ALVORADA DO OESTE"): "Alvorada D'Oeste", ("PA", "ELDORADO DOS CARAJÁS"): "Eldorado do Carajás",
}


def nz(s):
    s = unicodedata.normalize("NFKD", s.upper())
    return re.sub(r"[^A-Z0-9]+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip()


MIN = {"de", "da", "do", "das", "dos", "e", "di", "du"}


def nome_proprio(s):
    """Caixa de nome próprio sem capitalizar preposição ("General Fulano e Sicrano", "Fulano da Farmácia")."""
    ps = s.lower().split()
    return " ".join(p if (i and p in MIN) else p[:1].upper() + p[1:] for i, p in enumerate(ps))


def data_iso(d):
    dd, mm, aa = d.split("/")
    return f"{aa}-{mm}-{dd}"


def main(entrada, municipal, saida):
    M = json.load(open(municipal, encoding="utf-8"))["municipios"]
    idx = {(m["uf"], nz(m["m"])): m for m in M}
    por = collections.defaultdict(list)   # (ibge, cargo) -> linhas
    sem_par = set()
    for x in csv.DictReader(open(entrada, encoding="utf-8")):
        nome = PARES.get((x["SG_UF"], x["NM_UE"]), x["NM_UE"])
        m = idx.get((x["SG_UF"], nz(nome)))
        if not m:
            sem_par.add((x["SG_UF"], x["SG_UE"], x["NM_UE"])); continue
        por[(m["ibge"], x["DS_CARGO"])].append(x)
    out = collections.defaultdict(dict)
    cont = collections.Counter()
    for (ibge, cargo), linhas in por.items():
        eleicoes = sorted({(data_iso(l["DT_ELEICAO"]), l["NM_TIPO_ELEICAO"]) for l in linhas if l["DS_SIT_TOT_TURNO"].startswith("ELEITO")}, reverse=True)
        if not eleicoes:
            continue
        dt, tipo = eleicoes[0]
        ls = [l for l in linhas if data_iso(l["DT_ELEICAO"]) == dt]
        el = [l for l in ls if l["DS_SIT_TOT_TURNO"].startswith("ELEITO")]
        reg = out[ibge]
        info = {"eleicao": dt, "tipo": tipo.title()}
        if cargo == "VEREADOR":
            info["eleitos"] = sorted([[nome_proprio(l["NM_URNA_CANDIDATO"]), l["SG_PARTIDO"], "QP" if "QP" in l["DS_SIT_TOT_TURNO"] else "média"] for l in el])
            info["suplentes"] = sum(1 for l in ls if "SUPLENTE" in l["DS_SIT_TOT_TURNO"])
            reg["vereadores"] = info; cont["vereadores"] += len(el)
        elif cargo in ("PREFEITO", "VICE-PREFEITO"):
            l = el[0]
            info.update({"nome": nome_proprio(l["NM_URNA_CANDIDATO"]), "partido": l["SG_PARTIDO"], "turno": int(l["NR_TURNO"])})
            reg["prefeito" if cargo == "PREFEITO" else "vice"] = info; cont[cargo] += 1
    O = Path(saida); O.mkdir(parents=True, exist_ok=True)
    uf_de = {m["ibge"]: m["uf"] for m in M}
    por_uf = collections.defaultdict(dict)
    for ibge, reg in out.items():
        por_uf[uf_de[ibge]][ibge] = reg
    for uf, regs in por_uf.items():
        (O / f"eleitos-2024-{uf}.json").write_text(json.dumps({"fonte": "TSE, consulta_cand_2024 (candidaturas), recorte sem dados pessoais",
            "regra": "eleição mais recente com eleito por município e cargo; suplementar substitui ordinária", "municipios": regs},
            ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    sem = [m for m in M if m["ibge"] not in out]
    resumo = {"gerado_em": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"), "municipios_com_eleitos": len(out), "vereadores_eleitos": cont["vereadores"], "prefeitos": cont["PREFEITO"],
              "suplementares": sum(1 for r in out.values() for k in ("vereadores", "prefeito") if k in r and "Suplementar" in r[k]["tipo"]),
              "sem_par_no_tse": sorted(sem_par), "municipios_sem_eleitos_no_arquivo": [[m["uf"], m["m"]] for m in sem]}
    (O / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in resumo.items()}, ensure_ascii=False)[:800])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("entrada", help="eleitos-2024-min.csv")
    ap.add_argument("municipal", help="municipal.json do portal")
    ap.add_argument("saida", help="pasta dados/eleitos")
    a = ap.parse_args()
    main(a.entrada, a.municipal, a.saida)
