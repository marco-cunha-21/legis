"""Alinha o registro dos taquígrafos ao tempo do áudio e acha onde os dois divergem.

Experimento 3 (pesquisa/protocolos/pergunta-e-hipoteses.md). Não roda modelo: usa a transcrição sem viés,
que já tem o tempo de cada palavra, como régua de tempo, e o texto dos
taquígrafos como o texto que vai ao leitor.

Saída por quarto:
  - cada palavra do registro com `inicio`/`fim` quando cai num bloco de pelo
    menos `BLOCO_MIN` palavras iguais às ouvidas (senão `None`: não se chuta);
  - divergências: trechos de pelo menos `L` palavras que só existem de um lado:
      "escrito_nao_ouvido"   no registro, sem correspondência na fala
      "falado_nao_registrado" na fala, sem correspondência no registro
    só dentro do trecho ancorado (entre o primeiro e o último bloco comum):
    fora dele é fronteira de quarto, não divergência.
"""
from __future__ import annotations

import difflib
from typing import Any, Sequence

from legis.avaliacao import normalizar_wer
from legis.benchmark_senado import falado

BLOCO_MIN = 3


def palavras_ouvidas(segmentos: Sequence[dict[str, Any]]) -> list[tuple[str, float, float]]:
    out = []
    for s in segmentos:
        ps = s.get("palavras")
        if ps:
            for p in ps:
                for w in normalizar_wer(p.get("palavra") or "").split():
                    out.append((w, float(p["inicio"]), float(p["fim"])))
        else:
            ws = normalizar_wer(s.get("texto") or "").split()
            ini, fim = float(s.get("inicio") or 0), float(s.get("fim") or 0)
            passo = (fim - ini) / max(len(ws), 1)
            out += [(w, ini + k * passo, ini + (k + 1) * passo) for k, w in enumerate(ws)]
    return out


def palavras_do_registro(texto: str) -> list[str]:
    return normalizar_wer(falado(texto)).split()


def alinhar(registro: Sequence[str], ouvidas: Sequence[tuple[str, float, float]], L: int) -> dict[str, Any]:
    h = [w for w, _, _ in ouvidas]
    blocos = [b for b in difflib.SequenceMatcher(None, list(registro), h, autojunk=False).get_matching_blocks()
              if b.size >= BLOCO_MIN]
    tempos: list[tuple[float, float] | None] = [None] * len(registro)
    for b in blocos:
        for k in range(b.size):
            _, t0, t1 = ouvidas[b.b + k]
            tempos[b.a + k] = (t0, t1)
    div = []
    for x, y in zip(blocos, blocos[1:]):
        ra, rb = x.a + x.size, y.a          # registro entre os blocos
        ha, hb = x.b + x.size, y.b          # fala entre os blocos
        t0, t1 = ouvidas[x.b + x.size - 1][2], ouvidas[y.b][1]
        if rb - ra >= L:
            div.append({"tipo": "escrito_nao_ouvido", "registro": (ra, rb), "fala": (ha, hb), "inicio": t0, "fim": t1})
        if hb - ha >= L:
            div.append({"tipo": "falado_nao_registrado", "registro": (ra, rb), "fala": (ha, hb), "inicio": t0, "fim": t1})
    ancorado = (blocos[0].a, blocos[-1].a + blocos[-1].size) if blocos else (0, 0)
    dentro = ancorado[1] - ancorado[0]
    com_tempo = sum(1 for i in range(*ancorado) if tempos[i] is not None)
    return {"tempos": tempos, "divergencias": div, "ancorado": ancorado,
            "palavras_no_trecho": dentro, "palavras_com_tempo": com_tempo, "blocos": blocos}
