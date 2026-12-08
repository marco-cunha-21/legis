#!/usr/bin/env python3
"""Experimento 2: vocabulário depois da decodificação (legis/correcao_lexica.py).

Uso: pesquisa/scripts/correcao.py --conjunto dev|teste [--saida ...]

  dev    os dois blocos de 12 quartos da medida de atribuição (sessões que não
         estão no benchmark): é o ÚNICO lugar onde limiar e regra podem mudar
  teste  os quartos do benchmark do Senado: rodado depois de a regra estar
         congelada, e o número que conta é este

Para cada quarto: Whisper puro, e Whisper puro + correção. Mede S/D/I, nomes,
e audita cada troca: a forma escrita pela troca aparece na referência do
quarto (com os vizinhos)? Sim = troca confirmada; não = troca sem apoio
(candidata a erro introduzido pela correção).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis import benchmark_senado as bs  # noqa: E402
from legis import correcao_lexica as cl  # noqa: E402
from legis.avaliacao import normalizar_wer  # noqa: E402
from legis.cadastro import Cadastro  # noqa: E402
from legis.vocabulario_sessao import ler  # noqa: E402


def quartos(conjunto: str, refs_dev: Path, refs_teste: Path):
    if conjunto == "dev":
        return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(refs_dev.glob("*/q*.json"))]
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(refs_teste.glob("q*.json"))]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--conjunto", choices=["dev", "teste"], required=True)
    ap.add_argument("--refs-dev", default=str(RAIZ / "dados" / "senado" / "referencia-blocos"))
    ap.add_argument("--refs-teste", default=str(RAIZ / "dados" / "senado" / "referencia"))
    ap.add_argument("--transcricoes", action="append", default=[])
    ap.add_argument("--encontros", default=str(RAIZ / "dados" / "senado" / "encontros"))
    ap.add_argument("--saida", default=None)
    ap.add_argument("--mostrar", type=int, default=40)
    a = ap.parse_args(argv)

    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / "senado.yaml")
    nomes = sorted({n for v in cad for n in [v.nome_parlamentar, *(v.variacoes or [])] if n})
    dirs = [Path(d) for d in (a.transcricoes or [str(RAIZ / "dados" / "senado" / "transcricoes")])]
    medidas = []
    trocas = []
    for ref in quartos(a.conjunto, Path(a.refs_dev), Path(a.refs_teste)):
        qid = f"q{ref['codigo']}"
        f = next((d / f"{qid}_large-v3_semprompt.json" for d in dirs
                  if (d / f"{qid}_large-v3_semprompt.json").exists()), None)
        if f is None:
            continue
        segs = json.loads(f.read_text(encoding="utf-8"))["segmentos"]
        sess = str(ref.get("sessao_codigo"))
        enc_p = Path(a.encontros) / f"{sess}.json"
        enc = ler(enc_p) if enc_p.exists() else None
        idx = cl.indice(cl.entradas_do_senado(cad, enc, sess))
        corr = cl.corrigir(segs, idx)
        janela = normalizar_wer(" ".join(ref.get(k) or "" for k in ("texto_anterior", "texto", "texto_seguinte")))
        for s in corr:
            for t in s.get("correcoes", []):
                ok = f" {normalizar_wer(t['para'])} " in f" {janela} "
                trocas.append({"quarto": qid, **t, "na_referencia": ok})
        m = {}
        for nome, ss in (("puro", segs), ("corrigido", corr)):
            hip = " ".join(x["texto"] for x in ss)
            m[nome] = bs.medir_quarto(ref["texto"], hip, nomes, ref.get("texto_anterior") or "",
                                      ref.get("texto_seguinte") or "")
        sem_taq = m["puro"]["audio_sem_taquigrafia"]
        medidas.append({"quarto": qid, "sessao": sess, "audio_sem_taquigrafia": sem_taq, **m})

    principal = [x for x in medidas if not x["audio_sem_taquigrafia"]]

    def soma(xs, k):
        t = defaultdict(int)
        for x in xs:
            for c in ("palavras_referencia", "substituicoes", "remocoes", "insercoes",
                      "nomes_na_referencia", "nomes_acertados"):
                t[c] += x[k][c]
        n = t["palavras_referencia"] or 1
        return {**t, "wer": round((t["substituicoes"] + t["remocoes"] + t["insercoes"]) / n, 4)}

    res = {k: soma(principal, k) for k in ("puro", "corrigido")}
    por_sessao = defaultdict(list)
    for x in principal:
        por_sessao[x["sessao"]].append(x)
    sess = sorted(por_sessao)
    rng = random.Random(20261108)
    dw, dn = [], []
    for _ in range(2000):
        am = [q for s in [rng.choice(sess) for _ in sess] for q in por_sessao[s]]
        p, c = soma(am, "puro"), soma(am, "corrigido")
        dw.append(c["wer"] - p["wer"])
        dn.append(c["nomes_acertados"] - p["nomes_acertados"])
    dw.sort(); dn.sort()
    conf = sum(t["na_referencia"] for t in trocas)
    saida = {"conjunto": a.conjunto, "quartos": len(principal), "sessoes": len(sess),
             "parametros": {"zipf_comum": cl.ZIPF_COMUM, "min_consoantes": cl.MIN_CONSOANTES},
             "resultado": res,
             "delta_wer_ic95": [round(dw[50], 4), round(dw[1949], 4)],
             "delta_nomes_ic95": [dn[50], dn[1949]],
             "trocas": len(trocas), "trocas_confirmadas_na_referencia": conf, "lista_trocas": trocas}
    if a.saida:
        Path(a.saida).parent.mkdir(parents=True, exist_ok=True)
        Path(a.saida).write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, r in res.items():
        print(f"{k:10s} WER {r['wer']:.4f} S {r['substituicoes']} D {r['remocoes']} I {r['insercoes']} "
              f"nomes {r['nomes_acertados']}/{r['nomes_na_referencia']}")
    print("dWER IC95", saida["delta_wer_ic95"], "dNomes IC95", saida["delta_nomes_ic95"],
          f"| trocas {len(trocas)}, confirmadas na referência {conf}", f"| {len(principal)} quartos, {len(sess)} sessões")
    for t in trocas[:a.mostrar]:
        print(("  OK " if t["na_referencia"] else "  ?? ") + f"{t['quarto']} {t['de']!r} -> {t['para']!r} ({t['fonte']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
