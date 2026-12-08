#!/usr/bin/env python3
"""Partição pré-registrada das câmaras para a regra municipal de etapas (docs/portal.md).

Uso: municipal_particao.py <indice.json da coleta de tramitação municipal> <saida particao.json>

Universo: câmaras com status "ok" e pelo menos uma tramitação coletada. Ordem: código IBGE crescente.
Sorteio: random.Random(20261111).shuffle da lista; a primeira metade (arredondada para cima) é desenvolvimento,
o resto é teste. A regra é escrita olhando só os textos de status das câmaras de desenvolvimento e roda uma vez
nas de teste.
"""
import argparse, hashlib, json, random

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("indice", help="indice.json da coleta de tramitação municipal")
ap.add_argument("saida", help="particao.json")


def main():
    ARGS = ap.parse_args()
    ind = json.load(open(ARGS.indice, encoding="utf-8"))
    universo = sorted(c["ibge"] for c in ind["camaras"] if c.get("status") == "ok" and (c.get("n") or {}).get("tramitacoes", 0) > 0)
    L = list(universo); random.Random(20261111).shuffle(L)
    meio = (len(L) + 1) // 2
    out = {"semente": 20261111, "regra": "sorted(ibge) -> Random(20261111).shuffle -> primeira metade (teto) desenvolvimento",
           "universo": len(universo), "sha256_universo": hashlib.sha256("\n".join(universo).encode()).hexdigest(),
           "desenvolvimento": sorted(L[:meio]), "teste": sorted(L[meio:])}
    json.dump(out, open(ARGS.saida, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print({k: (len(v) if isinstance(v, list) else v) for k, v in out.items() if k != "regra"})


if __name__ == "__main__":
    main()
