#!/usr/bin/env python3
"""Experimento 3: registro alinhado ao áudio, com controle positivo sintético.

Uso: pesquisa/scripts/registro.py --refs DIR --transcricoes DIR [--L 8 | --varrer] [--saida arq.json]

Para cada quarto: alinha o registro (só o texto do próprio quarto) às palavras
ouvidas; depois repete com UMA edição sintética por tipo e confere se a
divergência do tipo certo cobre metade ou mais da edição.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis import registro_alinhado as ra  # noqa: E402
from legis.benchmark_senado import falado, tem_audio_sem_taquigrafia  # noqa: E402

SEMENTE = 20261110


def frases(texto: str) -> list[str]:
    return [f.strip() for f in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", falado(texto))) if f.strip()]


def carregar(refs: Path, trans: Path):
    out = []
    for rf in sorted(refs.glob("q*.json")):
        t = trans / f"{rf.stem}_large-v3_semprompt.json"
        if not t.exists():
            continue
        ref = json.loads(rf.read_text(encoding="utf-8"))
        if tem_audio_sem_taquigrafia(ref["texto"]):
            continue
        segs = json.loads(t.read_text(encoding="utf-8"))["segmentos"]
        out.append((rf.stem, str(ref.get("sessao_codigo")), ref, ra.palavras_ouvidas(segs),
                    float(segs[-1]["fim"]) if segs else 0.0))
    return out


def cobre(d, a, b, lado):
    x, y = d[lado]
    inter = max(0, min(y, b) - max(x, a))
    return inter * 2 >= (b - a)


def avaliar(quartos, L: int, rng: random.Random):
    tot = {"palavras_no_trecho": 0, "palavras_com_tempo": 0, "segundos": 0.0,
           "nat_escrito_nao_ouvido": 0, "nat_falado_nao_registrado": 0,
           "ins_tentadas": 0, "ins_detectadas": 0, "rem_tentadas": 0, "rem_detectadas": 0}
    outras = [q for q in quartos]
    for qid, sess, ref, ouvidas, dur in quartos:
        reg = ra.palavras_do_registro(ref["texto"])
        base = ra.alinhar(reg, ouvidas, L)
        tot["palavras_no_trecho"] += base["palavras_no_trecho"]
        tot["palavras_com_tempo"] += base["palavras_com_tempo"]
        tot["segundos"] += dur
        for d in base["divergencias"]:
            tot["nat_" + d["tipo"]] += 1
        a0, a1 = base["ancorado"]
        # INSERÇÃO: frase de 15 a 40 palavras de outra sessão, no meio do trecho ancorado
        doadoras = [f for (_, s2, r2, _, _) in outras if s2 != sess for f in frases(r2["texto"])
                    if 15 <= len(ra.palavras_do_registro(f)) <= 40]
        if doadoras and a1 - a0 > 60:
            f = rng.choice(doadoras)
            fw = ra.palavras_do_registro(f)
            pos = rng.randrange(a0 + 20, a1 - 20)
            novo = reg[:pos] + fw + reg[pos:]
            r = ra.alinhar(novo, ouvidas, L)
            tot["ins_tentadas"] += 1
            if any(d["tipo"] == "escrito_nao_ouvido" and cobre(d, pos, pos + len(fw), "registro")
                   for d in r["divergencias"]):
                tot["ins_detectadas"] += 1
        # REMOÇÃO: trecho de 15 a 40 palavras do registro, inteiro ancorado, longe das bordas
        cands = []
        for b in base["blocos"]:
            if b.size >= 15 and b.a > a0 + 10 and b.a + b.size < a1 - 10:
                n = min(b.size, rng.randint(15, 40))
                if n >= 15:
                    cands.append((b.a, b.a + n, b.b, b.b + n))
        if cands:
            s0, s1, h0, h1 = rng.choice(cands)
            novo = reg[:s0] + reg[s1:]
            r = ra.alinhar(novo, ouvidas, L)
            tot["rem_tentadas"] += 1
            if any(d["tipo"] == "falado_nao_registrado" and cobre(d, h0, h1, "fala") for d in r["divergencias"]):
                tot["rem_detectadas"] += 1
    n = tot["palavras_no_trecho"] or 1
    h = tot["segundos"] / 3600 or 1
    return {**tot, "fracao_com_tempo": round(tot["palavras_com_tempo"] / n, 4),
            "recall_insercao": round(tot["ins_detectadas"] / tot["ins_tentadas"], 4) if tot["ins_tentadas"] else None,
            "recall_remocao": round(tot["rem_detectadas"] / tot["rem_tentadas"], 4) if tot["rem_tentadas"] else None,
            "naturais_por_hora": round((tot["nat_escrito_nao_ouvido"] + tot["nat_falado_nao_registrado"]) / h, 2)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refs", required=True)
    ap.add_argument("--transcricoes", required=True)
    ap.add_argument("--L", type=int, default=None)
    ap.add_argument("--varrer", action="store_true")
    ap.add_argument("--saida", default=None)
    a = ap.parse_args(argv)
    qs = carregar(Path(a.refs), Path(a.transcricoes))
    res = {}
    for L in (range(3, 16) if a.varrer else [a.L]):
        res[L] = avaliar(qs, L, random.Random(SEMENTE))
        r = res[L]
        print(f"L={L:2d} quartos={len(qs)} com_tempo={r['fracao_com_tempo']:.3f} "
              f"ins={r['ins_detectadas']}/{r['ins_tentadas']} rem={r['rem_detectadas']}/{r['rem_tentadas']} "
              f"naturais/h={r['naturais_por_hora']} (escrito-nao-ouvido {r['nat_escrito_nao_ouvido']}, "
              f"falado-nao-registrado {r['nat_falado_nao_registrado']})")
    if a.saida:
        Path(a.saida).write_text(json.dumps({"quartos": len(qs), "semente": SEMENTE, "resultados": res},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
