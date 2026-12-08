#!/usr/bin/env python3
"""Votações nominais das assembleias (SAPL) para o portal: dados/votos/votos-estaduais.json.

Uso: portal_estaduais.py <votos-municipais.json da coleta estadual> <dados/cadastros> <saida>

Mesmo coletor das câmaras (coleta/votos_municipais/coletar.py) apontado para os SAPL das assembleias.
Os nomes e partidos vêm do cadastro da própria Casa (dados/cadastros/al-<uf>.json), partido de hoje,
não necessariamente o da data do voto. Quem votou e não está no cadastro atual sai com o nome que o
SAPL publica e sem partido.
"""
import argparse
import json, sys, datetime as dt
from pathlib import Path


def main(entrada, cadastros, saida):
    E = json.load(open(entrada, encoding="utf-8"))
    nomes = {}
    for x in E.get("parlamentares_fora_da_lista") or []:
        nomes[(x["c"], str(x["id"]))] = (x["n"], None)
    casas = {}
    for c in E["camaras"]:
        uf = c["uf"]
        arq = Path(cadastros) / f"al-{uf.lower()}.json"
        cad = json.load(open(arq, encoding="utf-8")) if arq.exists() else {"membros": []}
        for m in cad["membros"]:
            nomes[(c["ibge"], str(m["id"]))] = (m["nome"], m.get("partido"))
        casas[uf] = {"host": c["host"], "n_nominais": c.get("n_votacoes_nominais", 0), "n_simbolicas": c.get("n_simbolicas"),
                     "cap_atingido": c.get("cap_atingido"), "status": c["status"], "cadastro_em": (cad.get("coletado_em") or "")[:10]}
    por = {}
    for v in E["votacoes"]:
        uf = v["c"].split("-", 1)[1]
        m = v.get("materia") or {}
        t = v.get("totais") or {}
        votos = []
        for pid, x in v["votos"]:
            n, p = nomes.get((v["c"], str(pid)), (f"parlamentar {pid} do SAPL", None))
            votos.append([n, p, x])
        s = sum(1 for *_, x in votos if x == "Sim"); n_ = sum(1 for *_, x in votos if x == "Não"); a = sum(1 for *_, x in votos if x == "Abstenção")
        por.setdefault(uf, []).append({"id": v["id"], "data": v["data"], "tipo_sessao": v.get("tipo_sessao"),
            "materia": {"sigla": m.get("sigla"), "numero": m.get("numero"), "ano": m.get("ano"), "ementa": m.get("ementa"), "u": m.get("u")},
            "resultado": v.get("resultado"), "totais": t, "u": v.get("u"), "votos": votos,
            "bate": (s, n_, a) == (t.get("sim"), t.get("nao"), t.get("abstencoes"))})
    for uf in por:
        por[uf].sort(key=lambda v: (v["data"] or "", v["id"]), reverse=True)
    out = {"gerado_em": dt.date.today().isoformat(), "fonte": "API REST do SAPL de cada assembleia", "desde": "2025-02-01",
           "regra": "votações nominais de plenário; até 150 por Casa; partido = cadastro atual da Casa",
           "casas": casas, "votacoes": por}
    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    Path(saida).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({uf: len(v) for uf, v in por.items()}, "| placar não bate:", sum(not v["bate"] for l in por.values() for v in l))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("entrada", help="votos-municipais.json da coleta estadual")
    ap.add_argument("cadastros", help="pasta dados/cadastros")
    ap.add_argument("saida")
    a = ap.parse_args()
    main(a.entrada, a.cadastros, a.saida)
