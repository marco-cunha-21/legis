#!/usr/bin/env python3
"""Câmara dos Deputados: etapas de cada proposição, mudanças recentes e a conferência C3.

Uso: mudancas_camara.py <pasta da coleta (cache/<id>.json)> <proposicoes-2025-2026.json> <temas-2025-2026.json> <saida.json>

Para cada proposição: eventos na escala única (coleta/tramitacao/etapas.py), etapa mais avançada,
encerramento, e as mudanças (etapas em MUDANCA) com data, órgão, texto oficial e link. C3 (docs/portal.md):
proposição cuja situação mais recente é "Transformado em Norma Jurídica" deve ter evento norma_publicada.
"""
import argparse
import collections, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import etapas as E  # noqa: E402


def limpa(t, n=240):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def main(cache, props_arq, temas_arq, saida):
    P = json.load(open(props_arq, encoding="utf-8"))
    N = json.load(open(temas_arq, encoding="utf-8"))["temas_nomes"]
    out, desconhecidos, c3 = [], collections.Counter(), {"norma_situacao": 0, "com_evento": 0, "sem_evento": []}
    por_etapa = collections.Counter()
    for x in P["proposicoes"]:
        arq = Path(cache) / f"{x[0]}.json"
        if not arq.exists():
            continue
        # Ordem: o dia, e dentro do dia a sequência oficial. A hora não serve: a Redação Final vem com 00:00 (só a
        # data) e é o último ato da sessão
        ev = sorted(json.loads(arq.read_text(encoding="utf-8")), key=lambda e: ((e.get("dataHora") or "")[:10], e.get("sequencia") or 0, e.get("dataHora") or ""))
        # Objeto da votação: requerimento, emenda, destaque e preferência não mudam o destino da proposição; e no dia em
        # que o plenário aprovou o texto, nenhuma rejeição desse dia é rejeição da proposição (etapas.etapa_camara_evento)
        ets = [E.etapa_camara_evento(e.get("codTipoTramitacao"), e.get("despacho")) for e in ev]
        dias_aprov = {(e.get("dataHora") or "")[:10] for e, et in zip(ev, ets) if et == "aprovada_casa"}
        ets = ["em_analise" if et == "rejeitada" and (e.get("dataHora") or "")[:10] in dias_aprov else et for e, et in zip(ev, ets)]
        eventos = []
        for e, et in zip(ev, ets):
            cod = e.get("codTipoTramitacao")
            if not E.conhecido_camara(cod):
                desconhecidos[f"{cod} {e.get('descricaoTramitacao')}"] += 1
            if et in E.MUDANCA or et in ("apresentada", "parecer_comissao", "enviada_sancao", "enviada_outra_casa"):
                item = {"d": (e.get("dataHora") or "")[:10], "e": et, "org": e.get("siglaOrgao"),
                        "t": limpa(e.get("descricaoTramitacao"), 80), "txt": limpa(e.get("despacho")), "u": e.get("url")}
                if int(cod or 0) in E.PARECER_CONTRARIO:
                    item["sentido"] = "contrário"
                eventos.append(item)
                if int(cod or 0) in E.VETO_PARCIAL:
                    eventos.append({**item, "e": "vetada", "parcial": True})
        ultima_sit = (ev[-1].get("descricaoSituacao") if ev else None) or ""
        if "Transformado em Norma" in ultima_sit:
            c3["norma_situacao"] += 1
            if any(i["e"] == "norma_publicada" for i in eventos):
                c3["com_evento"] += 1
            else:
                c3["sem_evento"].append(x[0])
        avancos = [i["e"] for i in eventos if i["e"] in E.ORDEM]
        maior = max(avancos, key=lambda s: E.ORDEM[s]) if avancos else "apresentada"
        # Norma publicada é o fim que conta; arquivamento depois dela é rotina administrativa.
        # Rejeição só chega aqui quando o despacho nomeia a própria proposição e o texto não foi aprovado no mesmo dia
        # (acima); ainda assim só conta como fim se for a última mudança registrada
        ult_mud = next((i["e"] for i in reversed(eventos) if i["e"] in E.MUDANCA), None)
        fim = None if maior == "norma_publicada" else (ult_mud if ult_mud in ("encerrada_sem_norma", "rejeitada") else None)
        por_etapa[fim or maior] += 1
        out.append({"id": x[0], "sigla": x[1], "numero": x[2], "ano": x[3], "ementa": x[5],
                    "temas": [N[i] for i in x[6]], "situacao": ultima_sit, "ate": maior, "fim": fim,
                    "eventos": eventos, "u": x[9] if len(x) > 9 else None})
    c3["taxa"] = round(c3["com_evento"] / c3["norma_situacao"], 4) if c3["norma_situacao"] else None
    res = {"fonte": "dadosabertos.camara.leg.br /api/v2/proposicoes/{id}/tramitacoes", "n": len(out),
           "por_etapa": dict(por_etapa.most_common()), "c3": {**c3, "sem_evento": c3["sem_evento"][:50]},
           "codigos_fora_da_tabela": dict(desconhecidos.most_common(40)), "proposicoes": out}
    Path(saida).write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("n", "por_etapa", "c3")}, ensure_ascii=False)[:1500])
    print("códigos fora da tabela (top):", list(desconhecidos.most_common(12)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cache", help="pasta da coleta (cache/<id>.json)")
    ap.add_argument("proposicoes", help="proposicoes-2025-2026.json")
    ap.add_argument("temas", help="temas-2025-2026.json")
    ap.add_argument("saida")
    a = ap.parse_args()
    main(a.cache, a.proposicoes, a.temas, a.saida)
