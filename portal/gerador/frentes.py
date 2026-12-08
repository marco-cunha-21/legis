#!/usr/bin/env python3
"""Frentes parlamentares da legislatura 57 para o portal.

Uso: portal/gerador/frentes.py --brutos <pasta com frentes.json e frentesDeputados.json> --saida dados/portal/frentes.json

Fonte: dadosabertos.camara.leg.br/arquivos/frentes e /frentesDeputados (JSON).
Regra: membro = deputado listado como membro ou coordenador. Telefone e o texto
de tramitação ficam de fora. Link de cada frente = o registro nos dados abertos
(a página "frentes-parlamentares/<id>" do site devolve 404, conferido em 10/11)
e o PDF de criação quando o registro traz.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

LEG = 57


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brutos", required=True)
    ap.add_argument("--saida", required=True)
    a = ap.parse_args(argv)
    b = Path(a.brutos)
    fr = json.loads((b / "frentes.json").read_bytes())["dados"]
    fd = json.loads((b / "frentesDeputados.json").read_bytes())["dados"]
    F = {}
    for f in fr:
        if f["idLegislatura"] != LEG:
            continue
        F[f["id"]] = {"id": f["id"], "t": re.sub(r"\s+", " ", f["titulo"]).strip(), "d": f.get("dataCriacao"),
                      "doc": (f.get("urlDocumento") or "").rstrip('"') or None, "coord": set(), "m": set(),
                      "u": f"https://dadosabertos.camara.leg.br/api/v2/frentes/{f['id']}"}
    for r in fd:
        f = F.get(r["id"]) if r["idLegislatura"] == LEG else None
        did = str(r.get("idDeputado") or "")
        if f and did:
            f["m"].add(did)
            if (r.get("tituloDeputado") or "").startswith("Coord"):   # a fonte grafa também "Coordernador"
                f["coord"].add(did)
    for f in F.values():
        f["m"], f["coord"] = sorted(f["m"]), sorted(f["coord"])
    out = {"meta": {"fonte": [f"https://dadosabertos.camara.leg.br/arquivos/{t}/json/{t}.json" for t in ("frentes", "frentesDeputados")],
                    "sha256": {t: hashlib.sha256((b / f"{t}.json").read_bytes()).hexdigest() for t in ("frentes", "frentesDeputados")},
                    "gerado_em": dt.date.today().isoformat(),
                    "regra": f"frentes registradas na legislatura {LEG}; membro = deputado listado como membro ou coordenador"},
           "frentes": sorted(F.values(), key=lambda f: f["t"])}
    Path(a.saida).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(len(F), "frentes,", sum(len(f["m"]) for f in F.values()), "adesões")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
