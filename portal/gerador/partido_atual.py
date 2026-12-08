#!/usr/bin/env python3
"""Partido de hoje na ficha do deputado federal, em vez do partido com mais votos no último ano.

Uso: partido_atual.py <federal.json> <dados/cadastros/camara.json> [<situacao-camara.json> [<perfil/camara.json>]]

O campo `p` do federal.json era o partido com mais votos no último ano, e 60 deputados apareciam com um partido
que já tinham deixado. Para quem está na lista oficial de deputados em exercício, `p` passa a ser o partido dessa
lista (data em `p_em`, que marca "em exercício hoje"); a tabela ano a ano continua com o partido de cada ano.

Quem está fora da lista (suplência, vacância e outros afastamentos) ficava com o partido do último ano com voto, e
alguns deputados apareciam com um partido que já tinham deixado. Com o terceiro argumento, o situacao-camara.json (portal/gerador/situacao_camara.py, último
status oficial de /deputados/{id} e /historico), `p` passa a ser o partido desse status, com a data da troca em
`p_desde` e a origem em `p_fonte` = "situacao"; `p_em` não é gravado, porque a pessoa não está em exercício.
Com o quarto argumento (perfil/camara.json, carreira.partidos de /deputados/{id}/historico), o status só vale quando
o último partido do histórico é o mesmo: as duas fontes oficiais discordando (caso visto: status num partido,
histórico em outro desde a troca), o partido fica como estava. Na dúvida, não troca.
Ordem na rotina: partido_atual.py (lista) -> situacao_camara.py -> partido_atual.py (lista + situação).
"""
import json, sys


def aplicar(F, C, S=None, P=None):
    atual = {str(m["id"]): m.get("partido") for m in C["membros"]}
    sit = (S or {}).get("deputados") or {}
    hist = {k: ((v.get("carreira") or {}).get("partidos") or []) for k, v in ((P or {}).get("pessoas") or {}).items()}
    mud = mud_sit = 0
    for d in F["deputados"]:
        p = atual.get(str(d["id"]))
        if p:
            if p != d.get("p"):
                mud += 1
            d["p"], d["p_em"] = p, C["coletado_em"][:10]
            d.pop("p_desde", None); d.pop("p_fonte", None)
            continue
        s = sit.get(str(d["id"]))
        h = hist.get(str(d["id"]))
        if s and s.get("p") and (P is None or not h or h[-1][1] == s["p"]):
            if s["p"] != d.get("p"):
                mud_sit += 1
            d["p"], d["p_fonte"] = s["p"], "situacao"
            if s.get("p_desde"):
                d["p_desde"] = s["p_desde"]
            d.pop("p_em", None)
    return mud, mud_sit


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("federal", help="federal.json do portal, reescrito no lugar")
    ap.add_argument("camara", help="dados/cadastros/camara.json (lista em exercício)")
    ap.add_argument("situacao", nargs="?", help="situacao-camara.json")
    ap.add_argument("perfil", nargs="?", help="perfil/camara.json")
    a = ap.parse_args()
    fed_arq = a.federal
    F = json.load(open(fed_arq, encoding="utf-8"))
    C = json.load(open(a.camara, encoding="utf-8"))
    S = json.load(open(a.situacao, encoding="utf-8")) if a.situacao else None
    P = json.load(open(a.perfil, encoding="utf-8")) if a.perfil else None
    mud, mud_sit = aplicar(F, C, S, P)
    json.dump(F, open(fed_arq, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(mud, "deputados com o partido trocado para o de hoje (lista em exercício);", mud_sit,
          "fora da lista, pelo último status oficial")
