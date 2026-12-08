#!/usr/bin/env python3
"""Sincroniza e confere o acervo da Câmara dos Deputados. Escreve uma linha de JSON no stdout.

    python coleta/congresso.py sincronizar --dias 30
    python coleta/congresso.py conferir
    python coleta/congresso.py historico --minutos 30   (arquivos anuais desde 1935)

Acervo bruto em dados/congresso/camara/ (fora do git); resumo versionado em
dados/congresso/resumo.json. Nada é publicado.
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

from legis.congresso import (cliente_camara, conferir, sincronizar,  # noqa: E402
                           sincronizar_pauta, sincronizar_temas)
from legis.sapl import ErroSapl  # noqa: E402
from legis.sapl_ingestao import Acervo  # noqa: E402

DIR = RAIZ / "dados" / "congresso"
ACERVO = DIR / "camara"
RESUMO = DIR / "resumo.json"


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
    s.add_argument("--legislaturas", help="ex.: 52-56; discursos de todos os deputados dessas "
                   "legislaturas, cada um só dentro dela")
    s.add_argument("--so-nominais", action="store_true",
                   help="detalhe só das votações com placar (as simbólicas ficam para depois)")
    sub.add_parser("conferir")
    pa = sub.add_parser("pauta")
    pa.add_argument("--dias", type=int, default=14)
    hi = sub.add_parser("historico")
    hi.add_argument("--minutos", type=float)
    te = sub.add_parser("temas")
    te.add_argument("--minutos", type=float)
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    ac = Acervo(ACERVO)
    if a.cmd == "sincronizar":
        fim = dt.date.today()
        inicio = dt.date.fromisoformat(a.desde) if a.desde else fim - dt.timedelta(days=a.dias)
        di = dt.date.fromisoformat(a.discursos_desde) if a.discursos_desde else None
        prazo = t0 + a.minutos * 60 if a.minutos else None
        try:
            if a.legislaturas:
                # só discursos: as votações antigas vêm dos arquivos anuais (`historico`)
                from collections import Counter
                from legis.congresso import _discursos_historicos
                r = Counter()
                _discursos_historicos(cliente_camara(), ac, _legs(a.legislaturas),
                                      di or inicio, fim, r,
                                      lambda: prazo is not None and time.monotonic() >= prazo)
                r = dict(r)
            else:
                r = sincronizar(cliente_camara(), ac, inicio, fim,
                                com_discursos=not a.sem_discursos,
                                inicio_discursos=di, prazo=prazo,
                                detalhe_sem_placar=not a.so_nominais)
        except ErroSapl as e:
            r = {"erro": str(e)[:300]}
    elif a.cmd == "pauta":
        r = sincronizar_pauta(cliente_camara(), ac, dt.date.today(), a.dias)
    elif a.cmd == "historico":
        from legis import congresso_historico as ch
        r = ch.baixar(ACERVO / "historico", prazo=t0 + a.minutos * 60 if a.minutos else None)
        r["acervo"] = ch.para_acervo(ACERVO / "historico", Acervo(DIR / "camara-historico"))
        res = ch.resumo_por_ano(ACERVO / "historico")
        (DIR / "historico-camara.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        # o manifesto (url, sha256, bytes, hora de cada arquivo) é a procedência: versionado
        (DIR / "historico-camara-manifesto.json").write_text(
            (ACERVO / "historico" / "manifesto.json").read_text(encoding="utf-8"), encoding="utf-8")
        r = {**r, "erros": r["erros"][:5], "total": res["total"],
             "anos": f"{min(res['anos'], default='-')}..{max(res['anos'], default='-')}"}
    elif a.cmd == "temas":
        r = sincronizar_temas(cliente_camara(), ac, prazo=t0 + a.minutos * 60 if a.minutos else None)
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
