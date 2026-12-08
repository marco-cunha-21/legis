#!/usr/bin/env python3
"""Sincroniza e confere as assembleias legislativas que usam o SAPL. Escreve uma linha de JSON no stdout.

    python coleta/assembleias.py sincronizar --minutos 60
    python coleta/assembleias.py conferir

Descoberta (27/10/2026): sapl.al.<uf>.leg.br responde com votações recentes no
Amazonas, Paraíba, Piauí e Rondônia. É o mesmo SAPL das câmaras municipais:
mesmo conector, mesma conferência, mesmo ritmo (o Crawl-delay do robots.txt
de cada uma). Acervo em dados/assembleias/<UF>/ (fora do git); resumo
versionado em dados/assembleias/resumo.json. Nada é publicado.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import threading
import time
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from legis.assembleias import ASSEMBLEIAS, SO_COLETA  # noqa: E402
from legis.conferencia_sapl import conferir  # noqa: E402
from legis.sapl import ClienteSapl, ErroSapl  # noqa: E402
from legis.sapl_ingestao import Acervo, sincronizar_camara  # noqa: E402

DIR = RAIZ / "dados" / "assembleias"
RESUMO = DIR / "resumo.json"
LOTE = 10   # requisições por chamada; o laço repete até o prazo
TODAS = {**ASSEMBLEIAS, **SO_COLETA}   # SO_COLETA só com --ufs: coletadas, fora do portal


def sincronizar(minutos: float, ufs: list[str] | None = None) -> dict:
    prazo = time.monotonic() + minutos * 60
    rel: dict = {}

    def uma(uf: str) -> None:
        base, _ = TODAS[uf]
        cli = ClienteSapl(base)
        ac = Acervo(DIR / uf)
        r = {"requisicoes": 0, "voltas": 0, "erros": {}}
        rel[uf] = r   # já no começo: casa lenta (Crawl-delay 60) pode passar do join, e o resumo saía vazio (12/11/2026)
        while time.monotonic() < prazo:
            try:
                x = sincronizar_camara(cli, ac, LOTE)
            except ErroSapl as e:
                r["erros"]["geral"] = str(e)[:200]
                break
            r["requisicoes"] += x.get("requisicoes", 0)
            r["voltas"] += 1
            r["erros"].update(x.get("erros") or {})
            if x.get("requisicoes", 0) == 0:
                break
        rel[uf] = r

    ts = [threading.Thread(target=uma, args=(uf,), daemon=True) for uf in (ufs or list(ASSEMBLEIAS))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=max(1.0, prazo - time.monotonic() + 180))
    return rel


def conferir_todas() -> dict:
    out = {}
    for uf in ASSEMBLEIAS:
        if not (DIR / uf / "estado.json").exists():
            continue
        r = conferir(Acervo(DIR / uf))
        out[uf] = dict(Counter(f.estado for f in r["fatos"] if f.tipo == "votacao"))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sincronizar")
    s.add_argument("--minutos", type=float, default=60)
    s.add_argument("--ufs", help="lista separada por vírgula (padrão: as do portal); aceita também " + ",".join(SO_COLETA))
    sub.add_parser("conferir")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    ufs = [u.strip().upper() for u in a.ufs.split(",")] if getattr(a, "ufs", None) else None
    if ufs and set(ufs) - set(TODAS):
        ap.error(f"UF sem SAPL conhecido: {sorted(set(ufs) - set(TODAS))}")
    r = sincronizar(a.minutos, ufs) if a.cmd == "sincronizar" else conferir_todas()
    r = {"quando": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "modo": a.cmd,
         "segundos": round(time.monotonic() - t0), "por_uf": r}
    DIR.mkdir(parents=True, exist_ok=True)
    resumo = json.loads(RESUMO.read_text()) if RESUMO.exists() else {}
    resumo[a.cmd if not ufs else f"{a.cmd}:{','.join(ufs)}"] = r   # execução parcial não apaga a das outras casas
    RESUMO.write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
