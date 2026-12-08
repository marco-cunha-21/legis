#!/usr/bin/env python3
"""Mede o rito de anúncio do Senado no conjunto de desenvolvimento.

Uso: pesquisa/scripts/avaliar_rito_senado.py [--yaml dados/cidades/senado.yaml] [--mostrar 20]

O conjunto são as notas taquigráficas de sessões que NÃO estão no benchmark
(dados/senado/dev-rito/). Em cada passagem da Presidência para um senador do
cadastro, olha as últimas frases da Presidência e pergunta: o ritual reconhece
quem foi chamado? Texto dos taquígrafos, não do ASR: isto mede o ritual, não a
escuta.

É o único lugar onde o ritual pode ser ajustado. A medida de atribuição sobre
áudio usa sessões que não estão aqui (os blocos de atribuição).

Contagens:
  certo    o ritual devolveu o senador que de fato falou a seguir
  errado   devolveu OUTRO senador (candidato a erro tipo 1)
  nada     não reconheceu; muitas passagens não têm anúncio nenhum (aparte,
           pela ordem, fim de sessão), então "nada" não é só falha do ritual
  fora     quem falou não está no cadastro (convidado, deputado)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis import benchmark_senado as bs  # noqa: E402
from legis.cadastro import Cadastro  # noqa: E402
from legis.procedencia import anuncio_em  # noqa: E402

FRASES_FINAIS = 5


def avaliar(cad: Cadastro, notas_dir: Path) -> tuple[dict, list]:
    cont = {"transicoes_para_senador": 0, "certo": 0, "errado": 0, "nada": 0, "fora_do_cadastro": 0}
    casos = []
    for p in sorted(notas_dir.glob("notas-*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if not d:
            continue
        qs = bs.quartos_da_sessao(d)
        data = (qs[0].get("inicio") or "2026-01-01")[:10] if qs else "2026-01-01"
        ts = bs.turnos("\n".join(q["texto"] for q in sorted(qs, key=lambda q: q.get("sequencia", 0))))
        for a, b in zip(ts, ts[1:]):
            if (not a["orador"].upper().startswith("PRESIDENTE")
                    or b["orador"].upper().startswith("PRESIDENTE") or b["orador"] == "?"):
                continue
            esperado = cad.resolver_falante(b["orador"].title(), data)
            if not esperado:
                cont["fora_do_cadastro"] += 1
                continue
            cont["transicoes_para_senador"] += 1
            frases = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", a["texto"]).strip())
            achou = None
            for f in frases[-FRASES_FINAIS:]:
                achou = anuncio_em(cad, f, data) or achou
            if achou == esperado[0]:
                cont["certo"] += 1
            elif achou:
                cont["errado"] += 1
                casos.append(("ERRADO", p.stem, b["orador"], achou, " ".join(frases[-2:])[-200:]))
            else:
                cont["nada"] += 1
                casos.append(("NADA", p.stem, b["orador"], None, frases[-1][-200:]))
    return cont, casos


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--yaml", default=str(RAIZ / "dados" / "cidades" / "senado.yaml"))
    ap.add_argument("--notas", default=str(RAIZ / "dados" / "senado" / "dev-rito"))
    ap.add_argument("--mostrar", type=int, default=0)
    a = ap.parse_args(argv)
    cont, casos = avaliar(Cadastro.carregar(Path(a.yaml)), Path(a.notas))
    print(json.dumps(cont, ensure_ascii=False))
    for c in [c for c in casos if c[0] == "ERRADO"] + [c for c in casos if c[0] == "NADA"][:a.mostrar]:
        print(*c, sep=" | ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
