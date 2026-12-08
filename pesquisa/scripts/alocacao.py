#!/usr/bin/env python3
"""Teto do oráculo e curvas de política para a alocação da segunda passada.

Uso: pesquisa/scripts/alocacao.py [--transcricoes DIR] [--saida dados/pesquisa/alocacao.json]

Lê as transcrições do benchmark do Senado (uma por configuração e quarto) e as
referências congeladas, corta em regiões (legis/alocacao.py) e escreve:

  uniforme   cada configuração sozinha, na mesma soma por regiões
  oraculo    a melhor por região, olhando a referência  -> TETO, não resultado
  politicas  curvas de políticas que só veem a primeira passada, para todos os
             limiares (curva inteira, nada escolhido olhando o resultado)

Intervalos: bootstrap por SESSÃO (os quartos de uma sessão não são
independentes: mesmo presidente, mesma sala, mesmo assunto).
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

from legis import alocacao as al  # noqa: E402
from legis import benchmark_senado as bs  # noqa: E402
from legis.avaliacao import normalizar_wer  # noqa: E402

PRIMEIRA = "semprompt"
SEGUNDAS = ["hotwords", "hotwords-recuperado", "hotwords-pauta-recuperado"]
MODELO = "large-v3"


def carregar(transcricoes: Path, ref_dir: Path, cad=None):
    nomes = []
    if cad is not None:
        nomes = sorted({normalizar_wer(n) for v in cad for n in [v.nome_parlamentar, *(v.variacoes or [])]
                        if n and len(normalizar_wer(n)) >= 4})
    por_quarto = []
    for rp in sorted(ref_dir.glob("q*.json")):
        ref = json.loads(rp.read_text(encoding="utf-8"))
        qid = rp.stem
        hips = {}
        for c in [PRIMEIRA, *SEGUNDAS]:
            f = transcricoes / f"{qid}_{MODELO}_{c}.json"
            if f.exists():
                hips[c] = al.palavras_da_transcricao(json.loads(f.read_text(encoding="utf-8"))["segmentos"])
        if PRIMEIRA not in hips or len(hips) < 2:
            continue
        r = " ".join(x for x in (normalizar_wer(bs.falado(ref.get("texto_anterior") or "")),
                                 normalizar_wer(bs.falado(ref["texto"])),
                                 normalizar_wer(bs.falado(ref.get("texto_seguinte") or ""))) if x).split()
        por_quarto.append((qid, str(ref.get("sessao_codigo")), r, hips))
    return por_quarto, nomes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--transcricoes", default=str(RAIZ / "dados" / "senado" / "transcricoes"))
    ap.add_argument("--referencias", default=str(RAIZ / "dados" / "senado" / "referencia"))
    ap.add_argument("--saida", default=str(RAIZ / "dados" / "pesquisa" / "alocacao.json"))
    ap.add_argument("--bootstrap", type=int, default=2000)
    a = ap.parse_args(argv)

    from legis.cadastro import Cadastro
    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / "senado.yaml")
    quartos, nomes = carregar(Path(a.transcricoes), Path(a.referencias), cad)
    cfgs_comuns = set.intersection(*(set(h) for _, _, _, h in quartos)) if quartos else set()
    cfgs = [c for c in [PRIMEIRA, *SEGUNDAS] if c in cfgs_comuns]

    regs_por_sessao: dict[str, list] = defaultdict(list)
    fora_ref = total_ref = 0
    for qid, sess, r, hips in quartos:
        regs, fora = al.regioes(r, {c: hips[c] for c in cfgs}, PRIMEIRA, nomes)
        regs_por_sessao[sess].extend(regs)
        fora_ref += fora["ref"]
        total_ref += len(r)

    politicas: dict[str, al.Politica] = {f"uniforme:{c}": al.uniforme(c) for c in cfgs}
    for c in cfgs[1:]:
        politicas[f"oraculo:{c}"] = al.oraculo([PRIMEIRA, c], PRIMEIRA)
    politicas["oraculo:todas"] = al.oraculo(cfgs, PRIMEIRA)
    for c in cfgs[1:]:
        for m in (1, 2, 3, 5):
            politicas[f"gatilho>={m}:{c}"] = al.por_gatilho(c, PRIMEIRA, m)
        for lim in (-0.10, -0.15, -0.20, -0.25, -0.30, -0.40, -0.50):
            politicas[f"logprob<{lim}:{c}"] = al.por_confianca(c, PRIMEIRA, lim)

    todas = [r for rs in regs_por_sessao.values() for r in rs]
    sessoes = sorted(regs_por_sessao)
    rng = random.Random(20261106)
    amostras = [[rng.choice(sessoes) for _ in sessoes] for _ in range(a.bootstrap)]

    def ic(nome, pol):
        wers, recs = [], []
        for am in amostras:
            regs = [r for s in am for r in regs_por_sessao[s]]
            m = al.combinar(regs, pol, PRIMEIRA)
            wers.append(m["wer"])
            if m["recall_nomes"] is not None:
                recs.append(m["recall_nomes"])
        wers.sort(); recs.sort()
        q = lambda xs, p: xs[int(p * (len(xs) - 1))] if xs else None
        return {"wer_ic95": [q(wers, .025), q(wers, .975)], "recall_nomes_ic95": [q(recs, .025), q(recs, .975)]}

    res = {}
    for nome, pol in politicas.items():
        res[nome] = {**al.combinar(todas, pol, PRIMEIRA), **ic(nome, pol)}

    # Diferença pareada contra a primeira passada, por bootstrap de sessão:
    # é o que diz se uma política GANHA, não só se o número é menor.
    def delta(nome):
        dw, dn = [], []
        for am in amostras:
            regs = [r for s in am for r in regs_por_sessao[s]]
            m1 = al.combinar(regs, politicas[f"uniforme:{PRIMEIRA}"], PRIMEIRA)
            m2 = al.combinar(regs, politicas[nome], PRIMEIRA)
            dw.append(m2["wer"] - m1["wer"])
            dn.append(m2["nomes_certos"] - m1["nomes_certos"])
        dw.sort(); dn.sort()
        q = lambda xs, p: xs[int(p * (len(xs) - 1))]
        return {"delta_wer_ic95": [round(q(dw, .025), 4), round(q(dw, .975), 4)],
                "delta_nomes_ic95": [q(dn, .025), q(dn, .975)]}
    for nome in res:
        if not nome.startswith("uniforme:" + PRIMEIRA):
            res[nome].update(delta(nome))

    saida = {
        "o_que_e": "simulação de alocação da segunda passada; oráculo é TETO (olha a referência)",
        "limite": "região tirada de transcrição do quarto inteiro, não re-decodificada sozinha",
        "configuracoes": cfgs, "primeira_passada": PRIMEIRA,
        "quartos": len(quartos), "sessoes": len(sessoes), "regioes": len(todas),
        "palavras_referencia_total": total_ref, "palavras_referencia_fora_das_regioes": fora_ref,
        "parametros": {"corte_min": al.CORTE_MIN, "regiao_min": al.REGIAO_MIN, "bootstrap": a.bootstrap,
                       "semente": 20261106, "gatilhos": sorted(al.GATILHOS_NOME)},
        "resultados": res,
    }
    Path(a.saida).parent.mkdir(parents=True, exist_ok=True)
    Path(a.saida).write_text(json.dumps(saida, ensure_ascii=False, indent=1), encoding="utf-8")
    for nome, m in res.items():
        print(f"{nome:42s} WER {m['wer']:.4f} S {m['taxa_s']:.4f} D {m['taxa_d']:.4f} I {m['taxa_i']:.4f} "
              f"nomes {m['nomes_certos']}/{m['nomes']} redec {m['fracao_redecodificada']:.2f} "
              f"{m.get('delta_wer_ic95', '')} {m.get('delta_nomes_ic95', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
