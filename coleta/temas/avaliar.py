#!/usr/bin/env python3
"""Avalia a regra de temas contra os temas oficiais da Câmara.

Uso: avaliar.py <temas-2025-2026.json> <proposicoes-2025-2026.json> [--teste]
Sem --teste, só a metade de desenvolvimento. O teste roda uma vez (pré-registro).
"""
import argparse, json, random, sys, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import temas as T

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("temas", help="temas-2025-2026.json")
ap.add_argument("proposicoes", help="proposicoes-2025-2026.json")
ap.add_argument("--teste", action="store_true", help="avalia a metade de teste (roda uma vez, pré-registro)")
ap.add_argument("--erros", metavar="TEMA", help="mostra até 25 falsos positivos e negativos do tema")
ap.add_argument("--saida", help="grava o resultado neste JSON")


def main():
    ARGS = ap.parse_args()
    t, p = json.load(open(ARGS.temas)), json.load(open(ARGS.proposicoes))
    N = t["temas_nomes"]
    P = [x for x in p["proposicoes"] if x[6]]
    ids = sorted(x[0] for x in P)
    rnd = random.Random(20261111); rnd.shuffle(ids)
    dev = set(ids[: len(ids) // 2])
    parte = "teste" if ARGS.teste else "desenvolvimento"
    amostra = [x for x in P if (x[0] in dev) == (parte == "desenvolvimento")]
    tp, fp, fn = collections.Counter(), collections.Counter(), collections.Counter()
    erros = collections.defaultdict(list)
    for x in amostra:
        ouro = {T.MAPA_OFICIAL[N[i]] for i in x[6] if N[i] in T.MAPA_OFICIAL}
        pred = set(T.temas(x[5]))
        for k in T.NOMES:
            if k in pred and k in ouro: tp[k] += 1
            elif k in pred: fp[k] += 1; erros[("fp", k)].append(x[5][:160])
            elif k in ouro: fn[k] += 1; erros[("fn", k)].append(x[5][:160])
    out = {"parte": parte, "n": len(amostra), "temas": {}}
    for k in T.NOMES:
        pr = tp[k] / (tp[k] + fp[k]) if tp[k] + fp[k] else None
        rc = tp[k] / (tp[k] + fn[k]) if tp[k] + fn[k] else None
        ok = pr is not None and rc is not None and pr >= 0.80 and rc >= 0.30
        out["temas"][k] = {"precisao": round(pr, 3) if pr is not None else None, "cobertura": round(rc, 3) if rc is not None else None,
                           "vp": tp[k], "fp": fp[k], "fn": fn[k], "passa": ok}
        print(f"{k:14} precisão {pr if pr is None else round(pr,3)!s:6} cobertura {rc if rc is None else round(rc,3)!s:6} vp {tp[k]:5} fp {fp[k]:5} fn {fn[k]:5} {'passa' if ok else 'NÃO'}")
    if ARGS.erros:
        k = ARGS.erros
        for tipo in ("fp", "fn"):
            print("\n==", tipo, k)
            for e in random.Random(1).sample(erros[(tipo, k)], min(25, len(erros[(tipo, k)]))): print(" -", e)
    if ARGS.saida:
        json.dump(out, open(ARGS.saida, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
