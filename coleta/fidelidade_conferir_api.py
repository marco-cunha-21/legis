#!/usr/bin/env python3
"""Confere a contagem de votos do indicador de fidelidade contra a API da Câmara (caminho independente dos
arquivos anuais que o indicador usa).

Uso: fidelidade_conferir_api.py <federal.json> <saida.json> [--n 20] [--semente 20261111] [--por-ano 120]

Regra, escrita antes de rodar:
  - sorteio de 20 deputados do federal.json (semente 20261111) e, para cada um, um ano sorteado entre os anos
    em que ele tem votos;
  - para cada ano sorteado: lista das votações do Plenário na API (/votacoes?idOrgao=180), e amostra aleatória
    de até 120 delas (mesma semente); de cada uma, /votacoes/{id}/votos;
  - estimativa da API para o deputado no ano = (votações da amostra em que ele votou Sim/Não/Obstrução/Abstenção
    / tamanho da amostra) x número de votações nominais do Plenário no ano (as que têm votos na API);
  - divergência = a contagem do Legis fora do intervalo de 99% (binomial, Wilson) dessa estimativa;
  - controle positivo: a mesma conta com a contagem do Legis multiplicada por 0,8 tem de divergir.
A conta é estatística, não exata: pega erro sistemático de contagem, não um voto a mais ou a menos.
"""
import argparse, json, math, random, sys, time, urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from legis.rede import Bloqueio, abrir  # noqa: E402

API = "https://dadosabertos.camara.leg.br/api/v2"
VALIDOS = {"Sim", "Não", "Obstrução", "Abstenção"}


def get(url, pausa=0.6):
    for t in range(4):
        try:
            j = json.loads(abrir(url))
            time.sleep(pausa); return j
        except Bloqueio:
            raise
        except Exception:  # noqa: BLE001
            if t == 3:
                raise
            time.sleep(10 * (t + 1))


def todas(url):
    out = []
    while url:
        j = get(url); out += j.get("dados") or []
        url = next((l["href"] for l in j.get("links") or [] if l.get("rel") == "next"), None)
    return out


def wilson(k, n, z=2.576):
    if n == 0:
        return 0, 1
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0, c - m), min(1, c + m)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("federal"); ap.add_argument("saida")
    ap.add_argument("--n", type=int, default=20); ap.add_argument("--semente", type=int, default=20261111); ap.add_argument("--por-ano", type=int, default=120)
    a = ap.parse_args(argv)
    F = json.load(open(a.federal, encoding="utf-8"))
    rnd = random.Random(a.semente)
    deps = rnd.sample(F["deputados"], a.n)
    alvo = [(d, rnd.choice(sorted(d["anos"]))) for d in deps]
    anos = sorted({ano for _, ano in alvo})
    porano = {}
    for ano in anos:
        lista = []
        for m0, m1, d1 in ((1, 3, 31), (4, 6, 30), (7, 9, 30), (10, 12, 31)):   # a API aceita no máximo 3 meses por consulta
            lista += todas(f"{API}/votacoes?idOrgao=180&dataInicio={ano}-{m0:02d}-01&dataFim={ano}-{m1:02d}-{d1}&itens=200")
        ids = sorted({v["id"] for v in lista})
        am = rnd.sample(ids, min(a.por_ano, len(ids)))
        votos = {}
        for vid in am:
            try:
                vs = get(f"{API}/votacoes/{vid}/votos")["dados"]
            except urllib.error.HTTPError as e:   # votação listada sem recurso de votos na API
                if e.code != 404:
                    raise
                vs = []
            votos[vid] = {str((x.get("deputado_") or {}).get("id")): x.get("tipoVoto") for x in vs}
        nominais = [vid for vid in am if votos[vid]]
        frac_nom = len(nominais) / len(am) if am else 0
        porano[ano] = {"votacoes_plenario_api": len(ids), "amostra": len(am), "nominais_na_amostra": len(nominais),
                       "nominais_estimadas": round(frac_nom * len(ids)), "votos": votos, "nominais": nominais}
        print(ano, len(ids), "votações;", len(nominais), "nominais na amostra", flush=True)
    res = []
    for d, ano in alvo:
        P = porano[ano]; n = P["amostra"]
        k = sum(1 for vid in P["nominais"] if P["votos"][vid].get(str(d["id"])) in VALIDOS)
        lo, hi = wilson(k, n)
        N = P["votacoes_plenario_api"]
        legis = d["anos"][ano][1]
        dentro = lo * N <= legis <= hi * N
        controle = lo * N <= legis * 0.8 <= hi * N
        # Com poucas votações nominais na amostra a API não tem voto individual para conferir (anos antigos):
        # o resultado é "inconclusivo", não "confere" nem "diverge".
        conclusivo = len(P["nominais"]) >= 10
        res.append({"deputado": d["id"], "nome": d["n"], "ano": ano, "legis_votos": legis, "api_amostra": f"{k}/{n}",
                    "api_intervalo_99": [round(lo * N), round(hi * N)], "conclusivo": conclusivo,
                    "confere": dentro if conclusivo else None, "controle_0_8_confere": controle if conclusivo else None})
    out = {"regra": __doc__.split("Regra, escrita antes de rodar:")[1].strip(), "semente": a.semente,
           "anos": {k: {kk: v for kk, v in P.items() if kk not in ("votos", "nominais")} for k, P in porano.items()},
           "resultado": res, "conclusivos": sum(r["conclusivo"] for r in res),
           "divergencias": sum(r["confere"] is False for r in res),
           "controle_positivo_detectou": sum(r["controle_0_8_confere"] is False for r in res)}
    Path(a.saida).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("conclusivos", "divergencias", "controle_positivo_detectou")}), len(res), "deputados-ano")


if __name__ == "__main__":
    main()
