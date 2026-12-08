#!/usr/bin/env python3
"""Mede o par nome de urna e nome civil dos vereadores contra o arquivo de candidaturas do TSE.

O TSE é independente dos dois cadastros de referência: nenhum deles saiu do TSE. Itaperuna veio da ata lida em voz
alta (nome civil); Goiânia, do site oficial da câmara (nome de urna). Por isso o número medido é estimativa, não
teto: uma cidade cujo cadastro saísse do TSE não poderia ser validada contra o TSE.

Os dois cadastros testam direções opostas do mesmo par:

    Itaperuna  tem civil (13/13)  -> ganha urna
    Goiânia    tem urna  (37/37)  -> ganha civil

O casamento usa `resolver_falante`, com o veto de ambiguidade do projeto: casamento exato reprovaria a ata
transcrita de ouvido, que erra uma letra ("Sousa"/"Souza", "Luiz"/"Luis").
"""
from __future__ import annotations
import argparse, csv, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from legis.cadastro import Cadastro, normalizar  # noqa: E402

ELEITO = ("ELEITO", "ELEITO POR QP", "ELEITO POR MÉDIA", "ELEITO POR MEDIA")

# Suplente entra. O par nome de urna e nome civil dele existe no arquivo e vale
# tanto quanto o de quem se elegeu: o par não muda com posse, licença ou cassação.
# Sem suplentes, perdia-se quem é suplente no TSE e está em exercício na
# câmara.
#
# Quem está em exercício hoje vem de outra fonte (ata e SAPL): o TSE registra a
# eleição, não a composição do dia.
SUPLENTE = ("SUPLENTE", "2º SUPLENTE", "3º SUPLENTE")


def eleitos_tse(uf: str, municipio: str,
                incluir_suplentes: bool = True) -> list[dict]:
    alvo = normalizar(municipio)
    aceitos = ELEITO + (SUPLENTE if incluir_suplentes else ())
    saida = []
    with open(f"dados/tse/consulta_cand_2024_{uf}.csv", encoding="latin-1") as f:
        for r in csv.DictReader(f, delimiter=";"):
            sit = r["DS_SIT_TOT_TURNO"].strip().upper()
            if (normalizar(r["NM_UE"]) == alvo
                    and "VEREADOR" in r["DS_CARGO"].upper()
                    and (sit in aceitos or sit.startswith("SUPLENTE"))):
                saida.append({"civil": r["NM_CANDIDATO"].strip(),
                              "urna": r["NM_URNA_CANDIDATO"].strip(),
                              "partido": r["SG_PARTIDO"].strip(),
                              "situacao": sit,
                              "eleito": sit in ELEITO})
    return saida


def medir(cidade: str, uf: str, municipio: str) -> dict:
    cad = Cadastro.carregar(f"dados/cidades/{cidade}.yaml")
    tse = eleitos_tse(uf, municipio)

    # O veto é por vereador, não por entrada do TSE. Iterar sobre o TSE e
    # resolver cada linha independentemente deixa duas pessoas diferentes
    # casarem com o mesmo vereador (aconteceu, com dois pares trocados numa
    # cidade). Par trocado entre pessoas é tipo 1 na origem.
    #
    # Incluir suplentes multiplica o conjunto por ~13x (472 contra 37 em
    # Goiânia) e é justamente o que expõe essa colisão.
    candidatos: dict[str, list[dict]] = {}
    for e in tse:
        achados = set()
        for lado in ("civil", "urna"):
            r = cad.resolver_falante(e[lado])
            if r:
                achados.add(r[0])
        if len(achados) == 1:
            candidatos.setdefault(achados.pop(), []).append(e)
        elif len(achados) > 1:
            ambiguos_tse = sorted(achados)

    casados, ambiguos, desempatados = [], [], []
    for v in cad:
        cands = candidatos.get(v.id, [])
        if len(cands) == 1:
            casados.append((v, cands[0], "unico"))
        elif len(cands) > 1:
            eleitos = [c for c in cands if c["eleito"]]
            if len(eleitos) == 1:
                # desempate por ELEITO: entre um eleito e suplentes de nome
                # parecido, o eleito é quem está na Casa. Registrado como
                # desempate, não como casamento limpo.
                casados.append((v, eleitos[0], "desempate_eleito"))
                desempatados.append((v, cands))
            else:
                ambiguos.append((v, cands))

    vistos = {v.id for v, _, _ in casados}
    casados_e = {id(c) for _, c, _ in casados}
    return {"cad": cad, "tse": tse, "casados": casados, "ambiguos": ambiguos,
            "desempatados": desempatados,
            "sem_par": [v for v in cad if v.id not in vistos],
            "so_no_tse": [e for e in tse if id(e) not in casados_e and e["eleito"]]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cidade"); ap.add_argument("uf"); ap.add_argument("municipio")
    a = ap.parse_args()
    r = medir(a.cidade, a.uf, a.municipio)
    cad = r["cad"]

    print(f"=== {a.municipio}/{a.uf} ===")
    print(f"vereadores no cadastro     : {len(cad)}")
    el=[e for e in r["tse"] if e["eleito"]]
    print(f"eleitos no TSE 2024        : {len(el)}")
    print(f"  + suplentes no arquivo   : {len(r['tse'])-len(el)}")
    print(f"casados                    : {len(r['casados'])}")
    print(f"  casamento único          : {sum(1 for _,_,m in r['casados'] if m=='unico')}")
    print(f"AMBÍGUOS (vetados p/ humano): {len(r['ambiguos'])}  {[v.id for v,_ in r['ambiguos']]}")
    print(f"desempatados por ELEITO    : {len(r['desempatados'])}  {[v.id for v,_ in r['desempatados']]}")
    print(f"no cadastro, ausentes do TSE: {len(r['sem_par'])}  {[v.id for v in r['sem_par']]}")
    print(f"ELEITOS ausentes do cadastro: {len(r['so_no_tse'])}  {[e['urna'] for e in r['so_no_tse']]}")
    sup=[(v,e) for v,e,_ in r["casados"] if not e["eleito"]]
    print(f"casados que são SUPLENTES   : {len(sup)}  {[(v.id,e['situacao']) for v,e in sup]}")

    ganha_urna = [(v, e) for v, e, _ in r["casados"]
                  if normalizar(v.nome_parlamentar) != normalizar(e["urna"])]
    ganha_civil = [(v, e) for v, e, _ in r["casados"] if not v.nome_civil]
    print(f"\nganham nome de URNA novo   : {len(ganha_urna)} de {len(r['casados'])}")
    for v, e in ganha_urna[:40]:
        print(f"    {(v.nome_civil or v.nome_parlamentar)[:40]:<41} -> {e['urna']} ({e['partido']})")
    print(f"\nganham nome CIVIL novo     : {len(ganha_civil)} de {len(r['casados'])}")
    for v, e in ganha_civil[:40]:
        print(f"    {v.nome_parlamentar:<28} -> {e['civil']}")
