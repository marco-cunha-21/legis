#!/usr/bin/env python3
"""Sincroniza e confere o acervo do Senado Federal. Escreve uma linha de JSON no stdout.

    python coleta/senado.py sincronizar --dias 30
    python coleta/senado.py conferir

O Senado recusa pedidos de endereços de provedores de nuvem: rode de uma conexão comum.
Acervo bruto em dados/congresso/senado/ (fora do git); resumo versionado em
dados/congresso/resumo-senado.json. Nada é publicado.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from legis.senado import cliente_senado, conferir, sincronizar  # noqa: E402
from legis.sapl import ErroSapl  # noqa: E402
from legis.sapl_ingestao import Acervo  # noqa: E402

DIR = RAIZ / "dados" / "congresso"
ACERVO = DIR / "senado"
RESUMO = DIR / "resumo-senado.json"


def _legs(txt):
    if not txt:
        return None
    a, _, b = txt.partition("-")
    return list(range(int(b or a), int(a) - 1, -1))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sincronizar")
    s.add_argument("--dias", type=int, default=30)
    s.add_argument("--desde", help="AAAA-MM-DD; vence --dias")
    s.add_argument("--discursos-desde", help="AAAA-MM-DD; padrão: o mesmo início")
    s.add_argument("--minutos", type=float, help="prazo da volta; encerra limpo")
    s.add_argument("--sem-discursos", action="store_true")
    s.add_argument("--legislaturas", help="ex.: 48-57; discursos de todos os senadores dessas "
                   "legislaturas (não só os em exercício), cada um no próprio período")
    sub.add_parser("conferir")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    ac = Acervo(ACERVO)
    if a.cmd == "sincronizar":
        fim = dt.date.today()
        inicio = dt.date.fromisoformat(a.desde) if a.desde else fim - dt.timedelta(days=a.dias)
        di = dt.date.fromisoformat(a.discursos_desde) if a.discursos_desde else None
        prazo = t0 + a.minutos * 60 if a.minutos else None
        try:
            r = sincronizar(cliente_senado(), ac, inicio, fim,
                            com_discursos=not a.sem_discursos,
                            inicio_discursos=di, prazo=prazo,
                            legislaturas=_legs(a.legislaturas))
        except ErroSapl as e:
            r = {"erro": str(e)[:300]}
    else:
        c = conferir(ac)
        r = {"resumo": c["resumo"]}
    r = {"quando": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
         "modo": a.cmd, "segundos": round(time.monotonic() - t0), **r}
    DIR.mkdir(parents=True, exist_ok=True)
    resumo = json.loads(RESUMO.read_text()) if RESUMO.exists() else {}
    resumo[a.cmd] = r
    RESUMO.write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
