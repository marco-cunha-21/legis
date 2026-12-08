#!/usr/bin/env python3
"""Divide o pecs.json de trilha.py para o portal não baixar tudo em toda página.

Uso: fatiar_pecs.py <pecs.json de trilha.py> <pasta dados do portal> [--baldes 32]

Com as PECs de 1988 em diante o arquivo passa de 6 MB, metade só no texto oficial de cada etapa (a prova) e um
sexto nas palavras-chave da Câmara. A lista de PECs e a trilha de cada uma precisam só da etapa e da data.

Gera na pasta de dados:
  pecs.json              índice: cada PEC com número, ementa, autor, situação (texto, órgão, data), etapa mais
                         avançada, estado final ("fim", se alguma casa encerrou a PEC) e as etapas só com data (e
                         número da emenda, placar), mais ordem e rótulos
  pecs/<balde>.json      {id: registro completo de trilha.py}, balde = id % N: a página de uma PEC baixa um balde
  pecs-kw.json           {id: palavras-chave da Câmara}: baixado só quando o leitor procura
  pecs-dep/<balde>.json  {ordem, rotulos, pecs: {id: registro do índice}} das PECs cujo primeiro autor é deputado
                         do balde (código % N), e das principais a que elas estão apensadas: a ficha do deputado
                         baixa só isso

Confere antes de terminar: cada PEC está em exatamente um balde de detalhe, idêntica à de trilha.py; o índice tem
todas; cada PEC com autor deputado está no balde desse deputado. Falha alto se não fechar.
"""
from __future__ import annotations

import argparse, json, shutil
from pathlib import Path

ETAPA_CAMPOS = ("e", "d", "ec", "sim", "nao")


def _grava(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def indice(p: dict) -> dict:
    s = p.get("situacao") or {}
    out = {k: p[k] for k in ("s", "em", "apr", "autor", "assinaturas", "ate", "arquivada", "principal", "principal_id",
                             "apensadas", "outros_registros") if k in p}
    out["situacao"] = {k: s[k] for k in ("txt", "org", "d") if k in s}
    out["marcos"] = [{k: m[k] for k in ETAPA_CAMPOS if k in m} for m in p.get("marcos") or []]
    if p.get("fim"):          # estado final pela situação oficial (trilha.py, estado_final): a lista e o filtro precisam dele
        f = p["fim"]          # o da Câmara é a própria "situacao" do índice; o link e a data da deliberação ficam no balde
        out["fim"] = {"e": f["e"], "casa": f["casa"]} if f["casa"] == "CD" else {k: f[k] for k in ("e", "casa", "na", "d", "txt", "proc", "ec", "det", "d_det") if k in f}
    if p.get("agora"):        # situação mais recente, do Senado, de PEC que nenhuma casa encerrou
        out["agora"] = {k: v for k, v in p["agora"].items() if k != "u"}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("pecs"); ap.add_argument("dados"); ap.add_argument("--baldes", type=int, default=32)
    a = ap.parse_args(argv)
    j = json.loads(Path(a.pecs).read_text(encoding="utf-8")); D = Path(a.dados); n = a.baldes
    for d in ("pecs", "pecs-dep"):
        if (D / d).exists():
            shutil.rmtree(D / d)
    pecs = j["pecs"]
    cab = {k: v for k, v in j.items() if k != "pecs"}
    idx = {i: indice(p) for i, p in pecs.items()}
    _grava(D / "pecs.json", {**cab, "pecs": idx, "fatiado": {"baldes": n, "detalhe": "pecs/<balde>.json", "kw": "pecs-kw.json",
                                                              "por_deputado": "pecs-dep/<balde>.json"}})
    det = {}
    for i, p in pecs.items():
        det.setdefault(int(i) % n, {})[i] = p
    for b, g in det.items():
        _grava(D / "pecs" / f"{b}.json", g)
    _grava(D / "pecs-kw.json", {i: p["kw"] for i, p in pecs.items() if p.get("kw")})
    por_dep = {}
    for i, p in pecs.items():
        dep = (p.get("autor") or {}).get("dep")
        if dep:
            g = por_dep.setdefault(int(dep) % n, {})
            g[i] = idx[i]
            pr = p.get("principal_id")
            if pr and str(pr) in idx:
                g[str(pr)] = idx[str(pr)]
    for b, g in por_dep.items():
        _grava(D / "pecs-dep" / f"{b}.json", {"ordem": j["ordem"], "rotulos": j["rotulos"], "pecs": g})
    # conferência
    volta = {}
    for f in (D / "pecs").glob("*.json"):
        g = json.loads(f.read_text(encoding="utf-8"))
        if set(volta) & set(g):
            raise SystemExit("fatiamento recusado: PEC em dois baldes")
        volta.update(g)
    if volta != pecs:
        raise SystemExit("fatiamento recusado: os baldes não reconstituem as PECs")
    for i, p in pecs.items():
        dep = (p.get("autor") or {}).get("dep")
        if dep and i not in json.loads((D / "pecs-dep" / f"{int(dep) % n}.json").read_text(encoding="utf-8"))["pecs"]:
            raise SystemExit(f"fatiamento recusado: PEC {i} fora do balde do autor")
    tam = lambda f: (D / f).stat().st_size
    print(json.dumps({"pecs": len(pecs), "indice_bytes": tam("pecs.json"), "kw_bytes": tam("pecs-kw.json"),
                      "baldes_detalhe": len(det), "baldes_deputado": len(por_dep)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
