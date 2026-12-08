#!/usr/bin/env python3
"""Amostra cega de eventos de tramitação para rotulagem humana (docs/portal.md).

Uso: amostra_rotulo.py <cache da Câmara> <saida.csv> [--n 200] [--semente 20261111]

Estratificada pela etapa que o sistema deu, para as etapas raras aparecerem; a planilha não mostra a
etapa do sistema (fica num arquivo separado, <saida>.chave.json, para cruzar depois). Quem rotula vê só
o que a Câmara publicou: data, órgão, descrição do evento, despacho, situação e o link.
Colunas a preencher: muda_a_lei (sim/não) e etapa (uma da escala, ou "outra").
"""
import argparse, csv, json, random, sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import etapas as E  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cache"); ap.add_argument("saida"); ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--semente", type=int, default=20261111)
    a = ap.parse_args(argv)
    por = defaultdict(list)
    for arq in sorted(Path(a.cache).glob("*.json")):
        for e in json.loads(arq.read_text(encoding="utf-8")):
            por[E.etapa_camara(e.get("codTipoTramitacao"))].append((arq.stem, e))
    rnd = random.Random(a.semente)
    cota = max(1, a.n // len(por))
    amostra = []
    for et in sorted(por):
        amostra += [(et, x) for x in rnd.sample(por[et], min(cota, len(por[et])))]
    rnd.shuffle(amostra)
    chave = []
    with open(a.saida, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["linha", "proposicao_id", "data", "orgao", "evento", "despacho", "situacao", "link", "muda_a_lei", "etapa", "observacao"])
        for i, (et, (pid, e)) in enumerate(amostra, 1):
            w.writerow([i, pid, (e.get("dataHora") or "")[:10], e.get("siglaOrgao"), e.get("descricaoTramitacao"),
                        (e.get("despacho") or "")[:500], e.get("descricaoSituacao"), e.get("url") or "", "", "", ""])
            chave.append({"linha": i, "etapa_sistema": et, "populacao_da_etapa": len(por[et])})
    Path(a.saida + ".chave.json").write_text(json.dumps({"semente": a.semente, "cota_por_etapa": cota, "linhas": chave}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(amostra), "eventos;", {k: len(v) for k, v in sorted(por.items())})


if __name__ == "__main__":
    main()
