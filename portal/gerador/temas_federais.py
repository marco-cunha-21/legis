#!/usr/bin/env python3
"""Recontagem dos temas oficiais da Câmara (dados/temas-2025-2026.json, página #/temas) a partir de
dados/proposicoes-2025-2026.json, a mesma entrada de derivar_dados.py (temas-contagens.json, página #/lugar).

Uso: temas_federais.py <pasta dados do portal>

Por que existe: até 12/11/2026, "Saúde" aparecia como 2.597 em #/temas e 2.602 em #/lugar. O temas-2025-2026.json era
montado por um script fora do repositório, a partir dos arquivos anuais da Câmara, e nenhum script do portal o
regerava. Depois dele, complementar_proposicoes.py acrescenta ao proposicoes-2025-2026.json as
proposições que a API lista e os arquivos anuais não têm; as duas páginas passaram a contar conjuntos diferentes.

Regra (a mesma do script anterior, agora sobre o arquivo do portal): n_proposicoes de um tema = proposições de
proposicoes-2025-2026.json (tipos PL, PLP, PEC, MPV, PDL com número de 2025 ou 2026) que têm o tema entre os temas
oficiais; uma proposição pode ter mais de um tema; por_tipo = a mesma conta por sigla. cod e oficial_na_referencia vêm
do arquivo anterior (lista oficial /referencias/proposicoes/codTema); tema que só a API trouxe entra com cod e
oficial_na_referencia nulos (nada é inventado). Tema da lista anterior sem nenhuma proposição fica, com 0.
Grava arquivo NOVO (temporário + troca de nome), nunca reescreve no lugar.
"""
import argparse
import collections, datetime, json, os, sys
from pathlib import Path


def recontar(props, antigo):
    N = props["temas_nomes"]
    n, tipo = collections.Counter(), collections.defaultdict(collections.Counter)
    for r in props["proposicoes"]:
        for nome in {N[i] for i in (r[6] or [])}:
            n[nome] += 1
            tipo[nome][r[1]] += 1
    ant = {t["nome"]: t for t in (antigo or {}).get("temas") or []}
    nomes = list(ant) + [x for x in N if x not in ant]
    temas = [{"cod": (ant.get(x) or {}).get("cod"), "nome": x,
              "oficial_na_referencia": (ant.get(x) or {}).get("oficial_na_referencia"),
              "n_proposicoes": n.get(x, 0), "por_tipo": dict(tipo.get(x, {}))} for x in nomes]
    temas.sort(key=lambda t: -t["n_proposicoes"])
    meta = {"gerado_em": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "fontes": ((antigo or {}).get("meta") or {}).get("fontes") or (props.get("meta") or {}).get("fontes") or {},
            "calculado_de": "proposicoes-2025-2026.json", "proposicoes": len(props["proposicoes"]),
            "regra": "proposições com número de 2025 ou 2026 (PL, PLP, PEC, MPV, PDL) de proposicoes-2025-2026.json, já com as "
                     "que complementar_proposicoes.py acrescenta pela API; uma proposição pode ter mais de um tema"}
    return {"meta": meta, "temas_nomes": list(N), "temas": temas}


def main(argv=None):
    a = argv if argv is not None else sys.argv[1:]
    D = Path(a[0])
    props = json.loads((D / "proposicoes-2025-2026.json").read_text(encoding="utf-8"))
    alvo = D / "temas-2025-2026.json"
    antigo = json.loads(alvo.read_text(encoding="utf-8")) if alvo.exists() else None
    out = recontar(props, antigo)
    tmp = alvo.with_name(alvo.name + ".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, alvo)
    antes = {t["nome"]: t["n_proposicoes"] for t in (antigo or {}).get("temas") or []}
    mud = {t["nome"]: [antes.get(t["nome"]), t["n_proposicoes"]] for t in out["temas"] if antes.get(t["nome"]) != t["n_proposicoes"]}
    print(json.dumps({"temas": len(out["temas"]), "proposicoes": out["meta"]["proposicoes"], "mudaram": mud}, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dados", help="pasta dados do portal")
    main([ap.parse_args().dados])
