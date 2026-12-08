#!/usr/bin/env python3
"""Grava o tema estimado (`tm`) em cada votação dos arquivos municipais por UF.

Uso: aplicar_municipal.py <pasta com votos-municipais-<UF>.json> <resultado-teste.json> [--amostra saida.csv]
Só entram os temas que passaram no teste (pré-registro em docs/verificacoes.md).
--amostra: 200 ementas municipais sorteadas (Random(20261111)), sem o tema do
sistema, para rotulagem humana às cegas.
"""
import argparse, csv, glob, json, os, random, sys, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import temas as T

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("pasta", help="pasta com votos-municipais-<UF>.json")
ap.add_argument("teste", help="resultado-teste.json da avaliação dos temas")
ap.add_argument("--amostra", help="grava 200 ementas sorteadas neste CSV, para rotulagem às cegas")


def main():
    ARGS = ap.parse_args()
    pasta, teste = ARGS.pasta, json.load(open(ARGS.teste))
    aceitos = [k for k, v in teste["temas"].items() if v["passa"]]
    cont, n, com, ementas = collections.Counter(), 0, 0, {}
    for f in sorted(glob.glob(os.path.join(pasta, "votos-municipais-[A-Z][A-Z].json"))):
        d = json.load(open(f, encoding="utf-8"))
        for v in d["votacoes"]:
            e = (v.get("materia") or {}).get("ementa") or ""
            tw = {t: w for t, w in T.por_que(e).items() if t in aceitos}
            tm = list(tw)
            v.pop("tm", None)
            if tw:
                v["tw"] = {t: [x.strip() for x in w] for t, w in tw.items()}   # tema -> palavras achadas na ementa
                com += 1
            else:
                v.pop("tw", None)
            n += 1
            cont.update(tm)
            if e:
                ementas[(v["c"], v["id"])] = (e, (v.get("materia") or {}).get("u"))
        d.setdefault("meta", {})["temas"] = {"aceitos": aceitos, "regra": "docs/verificacoes.md",
                                              "teste": {k: teste["temas"][k] for k in aceitos}}
        tmp = f + ".tmp"
        with open(tmp, "w", encoding="utf-8") as o:
            json.dump(d, o, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, f)
    print(f"{n} votações; {com} com tema ({com/n:.1%}); por tema:", dict(cont.most_common()))
    if ARGS.amostra:
        chaves = sorted(ementas)
        sel = random.Random(20261111).sample(chaves, 200)
        with open(ARGS.amostra, "w", newline="", encoding="utf-8") as o:
            w = csv.writer(o)
            w.writerow(["camara_ibge", "votacao", "ementa", "link"] + [T.NOMES[k] for k in T.NOMES] + ["nenhum"])
            for c, i in sel:
                e, u = ementas[(c, i)]
                w.writerow([c, i, e, u] + [""] * (len(T.NOMES) + 1))


if __name__ == "__main__":
    main()
