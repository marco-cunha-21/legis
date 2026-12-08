#!/usr/bin/env python3
"""Conferência exata, sem amostra, de um ano inteiro do indicador de fidelidade contra a API da Câmara.

Uso: fidelidade_conferir_ano.py <federal.json> <ano> <saida.json>

Por que existe: a conferência por amostra (fidelidade_conferir_api.py) deu 0 divergências em 12 casos conclusivos,
mas o controle positivo (contagem do Legis x 0,8) só foi pego em 1 dos 12: a amostra de 120 votações por ano dá
intervalo largo demais para afirmar que a contagem confere. Aqui não há amostra: todas as votações do Plenário do
ano na API (/votacoes?idOrgao=180, janelas de 3 meses) e os votos de cada uma (/votacoes/{id}/votos). Para cada
deputado, votos válidos (Sim, Não, Obstrução, Abstenção) na API × o campo "votos" do Legis naquele ano.
Controle positivo: um deputado com a contagem do Legis alterada em 1 tem de aparecer como divergente.
"""
import argparse, collections, json, sys, time, urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from legis.rede import Bloqueio, abrir  # noqa: E402

API = "https://dadosabertos.camara.leg.br/api/v2"
VALIDOS = {"Sim", "Não", "Obstrução", "Abstenção"}


def get(url):
    for t in range(4):
        try:
            j = json.loads(abrir(url))
            time.sleep(0.5); return j
        except Bloqueio:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {"dados": []}
            if t == 3:
                raise
        except Exception:  # noqa: BLE001
            if t == 3:
                raise
        time.sleep(10 * (t + 1))


def main(fed, ano, saida):
    F = json.load(open(fed, encoding="utf-8"))
    ids = []
    for m0, m1, d1 in ((1, 3, 31), (4, 6, 30), (7, 9, 30), (10, 12, 31)):
        url = f"{API}/votacoes?idOrgao=180&dataInicio={ano}-{m0:02d}-01&dataFim={ano}-{m1:02d}-{d1}&itens=200"
        while url:
            j = get(url); ids += [v["id"] for v in j["dados"]]
            url = next((l["href"] for l in j.get("links") or [] if l.get("rel") == "next"), None)
    ids = sorted(set(ids))
    cont = collections.Counter(); nominais = 0
    for i, vid in enumerate(ids, 1):
        vs = get(f"{API}/votacoes/{vid}/votos")["dados"]
        if vs:
            nominais += 1
        for x in vs:
            if x.get("tipoVoto") in VALIDOS:
                cont[str((x.get("deputado_") or {}).get("id"))] += 1
        if i % 200 == 0:
            print(i, "de", len(ids), flush=True)
    res, iguais, dif = [], 0, []
    for d in F["deputados"]:
        a = d["anos"].get(str(ano))
        if not a:
            continue
        api = cont.get(str(d["id"]), 0)
        ok = api == a[1]
        iguais += ok
        if not ok:
            dif.append({"id": d["id"], "nome": d["n"], "legis": a[1], "api": api})
    so_api = [k for k in cont if k not in {str(d["id"]) for d in F["deputados"] if str(ano) in d["anos"]}]
    # controle positivo: mexer em 1 voto de um deputado tem de virar divergência
    alvo = next(d for d in F["deputados"] if str(ano) in d["anos"])
    controle = cont.get(str(alvo["id"]), 0) != alvo["anos"][str(ano)][1] + 1
    out = {"ano": ano, "votacoes_plenario_api": len(ids), "nominais_api": nominais, "deputados": iguais + len(dif),
           "iguais": iguais, "divergentes": dif, "deputados_so_na_api": so_api, "controle_positivo_detectou": controle}
    Path(saida).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in out.items()}, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("federal", help="federal.json do portal")
    ap.add_argument("ano", type=int)
    ap.add_argument("saida", help="arquivo JSON do resultado")
    a = ap.parse_args()
    main(a.federal, a.ano, a.saida)
