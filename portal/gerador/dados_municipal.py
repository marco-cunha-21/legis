#!/usr/bin/env python3
"""Exporta o catálogo municipal e os vereadores em exercício para o portal.

Uso (na máquina onde está o acervo do SAPL): portal/gerador/dados_municipal.py [--saida dados/portal/municipal.json]

Regras (10/11/2026):
  - catálogo: um registro por município sondado (descoberta.jsonl, o último por
    IBGE), com a medida de vitalidade mais recente e, quando há acervo, as
    contagens por registro único: o acervo guarda páginas repetidas (336.715
    linhas eram 147.938 registros);
  - vereador "em exercício" = presença registrada em sessão da própria câmara a
    partir de 01/02/2025. Nem o campo `ativo` do SAPL nem os mandatos servem:
    João Pessoa teria 458 vereadores com mandato 2025-2028 (tem 29 cadeiras);
  - só campos públicos de identificação: nome parlamentar, foto oficial, link
    para a página na câmara. Telefone, e-mail e endereço ficam de fora.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
BASE = RAIZ / "dados" / "sapl-nacional"
DESDE = "2025-02-01"


def registros(p: Path):
    vistos = set()
    if not p.exists():
        return
    for linha in p.open(encoding="utf-8"):
        r = json.loads(linha)["registro"]
        if r.get("id") in vistos:
            continue
        vistos.add(r.get("id"))
        yield r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", default=str(RAIZ / "dados" / "portal" / "municipal.json"))
    a = ap.parse_args(argv)
    desc, vit = {}, {}
    for l in (BASE / "descoberta.jsonl").open(encoding="utf-8"):
        r = json.loads(l); desc[r["ibge"]] = r
    for l in (BASE / "vitalidade.jsonl").open(encoding="utf-8"):
        r = json.loads(l); vit[r["ibge"]] = r
    municipios, vereadores = [], []
    for ibge, d in desc.items():
        v = vit.get(ibge, {})
        host = d.get("host") if d.get("presente") else None
        m = {"ibge": ibge, "m": d["municipio"], "uf": d["uf"], "pop": d.get("populacao"), "sapl": bool(d.get("presente")),
             "host": host, "vot": v.get("votacoes"), "ult": v.get("ultima_gravacao"), "viva": v.get("vivo_90d")}
        ac = BASE / "acervo" / ibge
        if ac.is_dir():
            conf = {}
            try:
                conf = json.loads((ac / "conferencia.json").read_text(encoding="utf-8")).get("resumo", {})
            except (FileNotFoundError, ValueError):
                pass
            m["acervo"] = {k: sum(1 for _ in registros(ac / f"{f}.jsonl")) for k, f in
                           (("sessoes", "sessoes"), ("materias", "materias"), ("votacoes", "registros_votacao"),
                            ("votos", "votos"), ("parlamentares", "parlamentares"))}
            m["acervo"]["conf"] = {k: conf.get("votacao", {}).get(k, 0) for k in ("conferido", "inconsistente", "nao_conferivel")}
            datas = {r["id"]: (r.get("data_inicio") or "")[:10] for r in registros(ac / "sessoes.jsonl")}
            pres = collections.defaultdict(set)
            for r in registros(ac / "presenca.jsonl"):
                dtx = datas.get(r.get("sessao_plenaria"), "")
                if dtx >= DESDE:
                    pres[r.get("parlamentar")].add(dtx)
            for r in registros(ac / "parlamentares.jsonl"):
                if r["id"] not in pres:
                    continue
                foto = r.get("fotografia") or None
                if foto and foto.startswith("http://"):
                    foto = "https://" + foto[7:]
                vereadores.append({"c": ibge, "id": r["id"], "n": (r.get("nome_parlamentar") or "").strip(), "f": foto,
                                   "sess": len(pres[r["id"]]), "ult": max(pres[r["id"]]),
                                   "u": f"https://{host}/parlamentar/{r['id']}"})
        municipios.append(m)
    out = {"gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "municipios": municipios,
           "vereadores": vereadores, "vereadores_regra": f"presença registrada em sessão da própria câmara a partir de {DESDE} (SAPL)",
           "notas": ["acervo com páginas repetidas: contagens por registro único"]}
    Path(a.saida).parent.mkdir(parents=True, exist_ok=True)
    Path(a.saida).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(len(municipios), "municípios,", len(vereadores), "vereadores em exercício")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
