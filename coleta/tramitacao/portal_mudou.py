#!/usr/bin/env python3
"""Dados de "O que mudou" para o portal (federal): só as mudanças (escala de etapas), com prova.

Uso: portal_mudou.py <mudancas-camara.json> <saida mudou-federal.json> [--desde 2025-02-01]
Cada item: proposição (sigla, número, ano, ementa curta, temas do portal), etapa, data, órgão, descrição
oficial do evento e o link do documento do evento quando a Câmara publica. Quando a mesma proposição tem, no
mesmo dia, mais de um evento com a mesma etapa, órgão e descrição (ex.: aprovação preliminar do parecer,
aprovação do mérito e da redação final na mesma sessão), cada um leva também o despacho oficial (`txt`), que é
o que a Câmara registra de diferente entre eles; nenhum evento é descartado. Etapas de andamento
(apresentada, parecer, envio) entram só como contagem por semana, não como mudança.
"""
import argparse, collections, datetime as dt, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import etapas as E  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "temas"))
import temas as T  # noqa: E402


def chave_visivel(i):
    """O que a página mostra de um evento sem o despacho: dois eventos com a mesma chave aparecem iguais."""
    return (i["p"], i["d"], i["e"], i.get("org"), i.get("t"), bool(i.get("parcial")))


def semana(d):
    y, w, _ = dt.date.fromisoformat(d).isocalendar()
    return f"{y}-S{w:02d}"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("entrada"); ap.add_argument("saida"); ap.add_argument("--desde", default="2025-02-01")
    a = ap.parse_args(argv)
    M = json.load(open(a.entrada, encoding="utf-8"))
    itens, andamento, props, despachos = [], collections.Counter(), {}, []
    for p in M["proposicoes"]:
        tm = sorted({T.MAPA_OFICIAL[t] for t in p["temas"] if t in T.MAPA_OFICIAL})
        for e in p["eventos"]:
            if not e["d"] or e["d"] < a.desde:
                continue
            if e["e"] in E.MUDANCA or e["e"] == "vetada":
                props[p["id"]] = {"s": p["sigla"], "n": p["numero"], "a": p["ano"], "em": (p["ementa"] or "")[:220],
                                  "tm": tm, "u": p.get("u"), "ate": p["ate"], "fim": p["fim"]}
                item = {"p": p["id"], "d": e["d"], "e": e["e"], "org": e.get("org"), "t": e.get("t"), "u": e.get("u")}
                if e.get("parcial"):
                    item["parcial"] = True
                itens.append(item); despachos.append(e.get("txt"))
            else:
                andamento[(semana(e["d"]), e["e"])] += 1
    vezes = collections.Counter(chave_visivel(i) for i in itens)
    for i, txt in zip(itens, despachos):
        if vezes[chave_visivel(i)] > 1 and txt:
            i["txt"] = txt
    itens.sort(key=lambda i: (i["d"], i["p"]), reverse=True)
    out = {"fonte": M["fonte"], "desde": a.desde, "gerado_em": dt.date.today().isoformat(),
           "regra": "etapas da escala única (docs/portal.md); mudança = " + ", ".join(sorted(E.MUDANCA)),
           "proposicoes": props, "mudancas": itens,
           "andamento_por_semana": [[s, e, n] for (s, e), n in sorted(andamento.items())]}
    Path(a.saida).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    c = collections.Counter(i["e"] for i in itens)
    print(len(props), "proposições com mudança;", len(itens), "mudanças;", dict(c))


if __name__ == "__main__":
    main()
