#!/usr/bin/env python3
"""Tramitações das proposições da Câmara (API v2 /proposicoes/{id}/tramitacoes), com cache e retomada.

Uso: camara.py <proposicoes-2025-2026.json do portal> <pasta de saída> [--por-segundo 2]
Grava <saida>/cache/<id>.json (a resposta como veio, sem campos pessoais: a API não traz) e, no fim,
<saida>/tramitacoes-camara.jsonl (uma linha por proposição: id, sigla, numero, ano, eventos[]).
Pedidos educados: no máximo N por segundo, um de cada vez; erro vira linha em falhas.jsonl e a proposição
fica para a próxima execução.
"""
import argparse, json, os, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.rede import Bloqueio, abrir  # noqa: E402

def pegar(url):
    return json.loads(abrir(url))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("proposicoes"); ap.add_argument("saida"); ap.add_argument("--por-segundo", type=float, default=2.0)
    ap.add_argument("--parte", default="0/1", help="k/n: esta execução coleta só os ids na posição k módulo n (execuções em paralelo)")
    a = ap.parse_args(argv)
    P = json.load(open(a.proposicoes, encoding="utf-8"))["proposicoes"]
    out = Path(a.saida); cache = out / "cache"; cache.mkdir(parents=True, exist_ok=True)
    falhas = open(out / "falhas.jsonl", "a", encoding="utf-8")
    pausa = 1.0 / a.por_segundo
    feitos = 0
    k, n = (int(v) for v in a.parte.split("/"))
    for i, x in enumerate(P):
        if i % n != k:
            continue
        pid = x[0]; arq = cache / f"{pid}.json"
        if arq.exists():
            continue
        t0 = time.time()
        try:
            d = pegar(f"https://dadosabertos.camara.leg.br/api/v2/proposicoes/{pid}/tramitacoes")
            arq.write_text(json.dumps(d["dados"], ensure_ascii=False), encoding="utf-8")
            feitos += 1
        except Bloqueio as e:
            # 401, 403, 429 ou robots: a coleta para aqui, sem seguir para o próximo id
            falhas.write(json.dumps({"id": pid, "erro": str(e)[:200], "em": time.strftime("%FT%T")}) + "\n")
            print("parou:", e, flush=True)
            break
        except Exception as e:  # noqa: BLE001
            falhas.write(json.dumps({"id": pid, "erro": str(e)[:200], "em": time.strftime("%FT%T")}) + "\n")
        time.sleep(max(0, pausa - (time.time() - t0)))
        if feitos and feitos % 500 == 0:
            print(feitos, "coletadas", flush=True)
    if n > 1 and k != 0:
        return
    with open(out / "tramitacoes-camara.jsonl", "w", encoding="utf-8") as f:
        n = 0
        for x in P:
            arq = cache / f"{x[0]}.json"
            if arq.exists():
                f.write(json.dumps({"id": x[0], "sigla": x[1], "numero": x[2], "ano": x[3],
                                    "eventos": json.loads(arq.read_text(encoding="utf-8"))}, ensure_ascii=False) + "\n")
                n += 1
    print("proposições com tramitação:", n, "de", len(P))


if __name__ == "__main__":
    main()
