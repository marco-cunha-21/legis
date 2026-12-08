#!/usr/bin/env python3
"""Mede o par nome de urna e nome civil em N municípios, comparando o TSE com o SAPL de cada câmara.

A pergunta: o par que o TSE publica bate com o par que o SAPL da própria câmara publica? As duas fontes são
independentes entre si e nenhuma gerou os cadastros de referência (o SAPL é o cadastro que a câmara mantém; o TSE,
o registro eleitoral). Cidade cujo cadastro saiu do TSE não pode ser validada contra o TSE; aqui nenhuma saiu.

Só entram municípios do nível A do censo, os que têm API do SAPL respondendo com esquema válido e, portanto, fonte
independente disponível.
"""
from __future__ import annotations
import argparse, csv, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from legis.cadastro import normalizar, similaridade  # noqa: E402
from legis.censo import Fetcher  # noqa: E402
from parear_tse import ELEITO  # noqa: E402


def indexar_brasil(alvos: list[tuple[str, str]]) -> dict[tuple, list[dict]]:
    """Uma passada no consolidado nacional, guardando só os municípios pedidos.

    O arquivo tem 243 MB; reabri-lo por município custaria minutos por cidade. Suplentes entram (ver ELEITO, em
    parear_tse.py).
    """
    quero = {(uf.upper(), normalizar(m)) for uf, m in alvos}
    # IBGE e TSE grafam municípios de formas diferentes: "Espigão D'Oeste" (IBGE)
    # contra "ESPIGÃO DO OESTE" (TSE). Casamento exato perde o município inteiro
    # e o relatório mostra `tse=0`, indistinguível de "não há dado". Fallback
    # aproximado dentro da mesma UF, com limiar alto: municípios homônimos
    # existem entre estados, não dentro deles.
    por_uf: dict[str, list[str]] = {}
    for uf, m in quero:
        por_uf.setdefault(uf, []).append(m)

    def resolver(uf: str, nome: str) -> str | None:
        if (uf, nome) in quero:
            return nome
        melhor, score = None, 0.0
        for cand in por_uf.get(uf, ()):
            s = similaridade(cand, nome)
            if s > score:
                melhor, score = cand, s
        return melhor if score >= 0.90 else None

    idx: dict[tuple, list[dict]] = {}
    with open("dados/tse/consulta_cand_2024_BRASIL.csv", encoding="latin-1") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if "VEREADOR" not in r["DS_CARGO"].upper():
                continue
            uf = r["SG_UF"].strip().upper()
            alvo = resolver(uf, normalizar(r["NM_UE"]))
            if alvo is None:
                continue
            k = (uf, alvo)
            sit = r["DS_SIT_TOT_TURNO"].strip().upper()
            if sit not in ELEITO and not sit.startswith("SUPLENTE"):
                continue
            idx.setdefault(k, []).append(
                {"civil": r["NM_CANDIDATO"].strip(),
                 "urna": r["NM_URNA_CANDIDATO"].strip(),
                 "eleito": sit in ELEITO})
    return idx


def sapl_ativos(fetch: Fetcher, dominio: str) -> list[dict] | None:
    """Parlamentares ATIVOS, com nome de urna e nome completo."""
    base = dominio if dominio.startswith("sapl.") else f"sapl.{dominio}"
    saida, url = [], f"https://{base}/api/parlamentares/parlamentar/?format=json&limit=200"
    for _ in range(5):
        r = fetch.get(url)
        if not r or r[0] != 200:
            return None
        try:
            d = json.loads(r[1])
        except Exception:
            return None
        for p in d.get("results", []):
            if p.get("ativo") and p.get("nome_parlamentar") and p.get("nome_completo"):
                saida.append({"urna": p["nome_parlamentar"].strip(),
                              "civil": p["nome_completo"].strip()})
        prox = ((d.get("pagination") or {}).get("links") or {}).get("next")
        if not prox:
            break
        url = prox.replace("http://", "https://")
    return saida


TSE_IDX: dict = {}


def medir_cidade(fetch, municipio, uf, dominio) -> dict:
    sapl = sapl_ativos(fetch, dominio)
    if not sapl:
        return {"municipio": municipio, "uf": uf, "erro": "SAPL sem parlamentares ativos"}
    tse = TSE_IDX.get((uf.upper(), normalizar(municipio)), [])
    por_civil: dict[str, list[dict]] = {}
    for e in tse:
        por_civil.setdefault(normalizar(e["civil"]), []).append(e)

    ok = parcial = divergem = sem_par = ambiguo = ganha = 0
    ganhos = []
    exemplos = []
    for p in sapl:
        cands = [e for k, v in por_civil.items()
                 for e in v if similaridade(k, normalizar(p["civil"])) >= 0.90]
        alvos = {normalizar(c["civil"]) for c in cands}
        if not cands:
            sem_par += 1
        elif len(alvos) > 1:
            ambiguo += 1
        else:
            a, b = normalizar(p["urna"]), normalizar(cands[0]["urna"])
            if a == b:
                ok += 1
            elif a in b or b in a or similaridade(a, b) >= 0.80:
                parcial += 1
            elif similaridade(a, normalizar(p["civil"])) >= 0.85:
                # o SAPL repete o nome civil no campo de nome parlamentar: a
                # câmara não preencheu o nome de urna. Isso não conta como
                # divergência: é a lacuna que o TSE existe para fechar, e a mesma
                # situação dos 10 de 13 em Itaperuna.
                ganha += 1
                if len(ganhos) < 3:
                    ganhos.append(f"{p['urna'][:26]} -> {cands[0]['urna']}")
            else:
                divergem += 1
                if len(exemplos) < 3:
                    exemplos.append(f"{p['urna']} | TSE: {cands[0]['urna']}")
    return {"municipio": municipio, "uf": uf, "sapl": len(sapl), "tse": len(tse),
            "ok": ok, "parcial": parcial, "divergem": divergem, "ganha": ganha,
            "sem_par": sem_par, "ambiguo": ambiguo, "exemplos": exemplos,
            "ganhos": ganhos}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limite", type=int, default=None)
    a = ap.parse_args()

    base = json.loads(Path("dados/censo/base.json").read_text(encoding="utf-8"))
    alvos = [r for r in base.values()
             if (r.get("classificacao") or {}).get("nivel") == "A"]
    alvos.sort(key=lambda x: (x["uf"], x["municipio"]))
    if a.limite:
        alvos = alvos[:a.limite]
    print(f"{len(alvos)} municípios nível A no censo, "
          f"{len({x['uf'] for x in alvos})} UFs\n", flush=True)

    TSE_IDX.update(indexar_brasil([(x["uf"], x["municipio"]) for x in alvos]))
    print(f"TSE indexado: {len(TSE_IDX)} municípios encontrados no consolidado\n",
          flush=True)

    fetch = Fetcher(pausa_s=2.0)
    tot = {"sapl": 0, "ok": 0, "parcial": 0, "divergem": 0, "ganha": 0,
           "sem_par": 0, "ambiguo": 0}
    com_sapl = 0
    for r in alvos:
        try:
            m = medir_cidade(fetch, r["municipio"], r["uf"], r["dominio"]["valor"])
        except Exception as e:
            m = {"municipio": r["municipio"], "uf": r["uf"], "erro": type(e).__name__}
        if "erro" in m:
            print(f"  {m['municipio'][:24]:<25}{m['uf']}  — {m['erro']}", flush=True)
            continue
        com_sapl += 1
        for k in tot:
            tot[k] += m.get(k, 0)
        print(f"  {m['municipio'][:24]:<25}{m['uf']}  sapl={m['sapl']:>3} tse={m['tse']:>3}"
              f" | =={m['ok']:>3} ~{m['parcial']:>2} +{m['ganha']:>2} x{m['divergem']:>2}"
              f" sem_par={m['sem_par']:>3}", flush=True)

    n = tot["sapl"]
    casados = tot["ok"] + tot["parcial"] + tot["ganha"] + tot["divergem"]
    print(f"\n=== {com_sapl} municípios com SAPL respondendo, "
          f"{n} registros ativos ===")
    if casados:
        print(f"  par IDÊNTICO ao TSE           : {tot['ok']:>4}  ({tot['ok']/casados:.1%} dos casados)")
        print(f"  mesma pessoa, forma diferente : {tot['parcial']:>4}  ({tot['parcial']/casados:.1%})")
        print(f"  SAPL sem urna, TSE fornece    : {tot['ganha']:>4}  ({tot['ganha']/casados:.1%})  <- GANHO")
        print(f"  DIVERGE de verdade            : {tot['divergem']:>4}  ({tot['divergem']/casados:.1%})")
        print(f"  ambíguo (vetado)              : {tot['ambiguo']:>4}")
        print(f"  sem par no TSE 2024           : {tot['sem_par']:>4}  (ruído do campo `ativo` do SAPL)")
        conc = tot['ok'] + tot['parcial'] + tot['ganha']
        print(f"\n  CONCORDAM ou GANHAM          : {conc}/{casados} = {conc/casados:.1%}")
