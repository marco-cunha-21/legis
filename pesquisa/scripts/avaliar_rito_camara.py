#!/usr/bin/env python3
"""Mede o rito de anúncio da Câmara no conjunto de desenvolvimento (dados/camara-deputados/dev-rito/).

Uso: pesquisa/scripts/avaliar_rito_camara.py [--yaml dados/cidades/camara-deputados.yaml] [--notas DIR] [--mostrar 20]

Mesma conta de pesquisa/scripts/avaliar_rito_senado.py: em cada passagem da Presidência para um deputado do cadastro,
olha as últimas frases da Presidência e pergunta se o ritual reconhece quem foi chamado. Texto dos taquígrafos,
não do ASR: mede o ritual, não a escuta. É o único lugar onde o ritual da Câmara pode ser ajustado; o teste
(sessões de dados/camara-deputados/amostra.json, campo "teste") só é medido depois do ritual congelado, com
--notas apontando para as notas do teste.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis.benchmark_senado import turnos  # noqa: E402
from legis.cadastro import Cadastro  # noqa: E402
from legis.procedencia import anuncio_em  # noqa: E402

FRASES_FINAIS = 5


def avaliar(cad: Cadastro, notas_dir: Path) -> tuple[dict, list]:
    cont = {"transicoes_para_deputado": 0, "certo": 0, "errado": 0, "nada": 0, "fora_do_cadastro": 0}
    casos = []
    for p in sorted(notas_dir.glob("notas-*.json")):
        qs = json.loads(p.read_text(encoding="utf-8"))
        if not qs:
            continue
        data = (qs[0].get("inicio") or "2026-01-01")[:10]
        ts = turnos("\n".join(q["texto"] for q in qs))
        for a, b in zip(ts, ts[1:]):
            if (not a["orador"].upper().startswith("PRESIDENTE")
                    or b["orador"].upper().startswith("PRESIDENTE") or b["orador"] == "?"):
                continue
            esperado = cad.resolver_falante(b["orador"].title(), data)
            if not esperado:
                cont["fora_do_cadastro"] += 1
                continue
            cont["transicoes_para_deputado"] += 1
            frases = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", a["texto"]).strip())
            achou = None
            for f in frases[-FRASES_FINAIS:]:
                achou = anuncio_em(cad, f, data) or achou
            if achou == esperado[0]:
                cont["certo"] += 1
            elif achou:
                cont["errado"] += 1
                casos.append(("ERRADO", p.stem, b["orador"], achou, " ".join(frases[-2:])[-220:]))
            else:
                cont["nada"] += 1
                casos.append(("NADA", p.stem, b["orador"], None, frases[-1][-200:]))
    return cont, casos


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--yaml", default=str(RAIZ / "dados" / "cidades" / "camara-deputados.yaml"))
    ap.add_argument("--notas", default=str(RAIZ / "dados" / "camara-deputados" / "dev-rito"))
    ap.add_argument("--mostrar", type=int, default=0)
    a = ap.parse_args(argv)
    cont, casos = avaliar(Cadastro.carregar(Path(a.yaml)), Path(a.notas))
    print(json.dumps(cont, ensure_ascii=False))
    for c in [c for c in casos if c[0] == "ERRADO"][:a.mostrar] + [c for c in casos if c[0] == "NADA"][:a.mostrar]:
        print(c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
