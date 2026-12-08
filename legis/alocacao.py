"""Simula onde vale gastar uma segunda passada de reconhecimento de fala.

No benchmark do Senado o Whisper sem viés tem o menor WER e a configuração com
`hotwords` acerta mais nomes: o viés ajuda onde há nome e atrapalha no resto. A
pergunta é se uma política barata, escolhendo trecho a trecho onde fazer a
segunda passada, daria o melhor dos dois re-decodificando só parte do áudio.

Este módulo não roda modelo. Ele:

  1. corta a sessão em regiões nos pontos em que a referência e todas as
     configurações concordam (pelo menos `CORTE_MIN` palavras iguais
     seguidas), o que deixa o erro de cada configuração bem definido dentro da
     região e a soma das regiões muito perto do erro do quarto inteiro;
  2. conta, por região, substituições, remoções, inserções e nomes acertados
     de cada configuração;
  3. combina: uniforme (sempre a mesma configuração), oráculo (a melhor de
     cada região, olhando a referência; é teto, nunca resultado) e políticas
     que só olham a primeira passada.

A região é tirada de uma transcrição feita no quarto inteiro, o que não é o
mesmo que re-decodificar só aquela região. O número diz se vale a pena
construir a re-decodificação por região, não quanto ela acerta.

A referência entra só na pontuação: uma política recebe `Regiao.sinais`,
tirado da primeira passada, e nada que venha da referência.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from legis.avaliacao import normalizar_wer

CORTE_MIN = 3          # palavras iguais seguidas, em todas as configurações, para cortar
REGIAO_MIN = 40        # palavras da referência por região, no mínimo (≈ 15–20 s de fala)


@dataclass
class Palavra:
    texto: str
    inicio: float
    fim: float
    logprob: float | None = None   # avg_logprob do segmento de origem
    origem: str | None = None      # "recuperado_sem_vies" etc.


def palavras_da_transcricao(segmentos: Sequence[Mapping[str, Any]]) -> list[Palavra]:
    """Texto normalizado como o benchmark mede, com o tempo do segmento
    repartido igualmente entre as palavras (o corte de região não usa o tempo;
    o tempo serve só para custo e para os sinais da política)."""
    out: list[Palavra] = []
    for s in segmentos:
        ws = normalizar_wer(s.get("texto") or "").split()
        if not ws:
            continue
        ini, fim = float(s.get("inicio") or 0), float(s.get("fim") or 0)
        passo = (fim - ini) / len(ws)
        for k, w in enumerate(ws):
            out.append(Palavra(w, ini + k * passo, ini + (k + 1) * passo,
                               s.get("avg_logprob"), s.get("origem")))
    return out


def _mapa(ref: Sequence[str], hip: Sequence[str]) -> dict[int, int]:
    """índice da referência -> índice da hipótese, só nas palavras casadas."""
    m: dict[int, int] = {}
    sm = difflib.SequenceMatcher(None, list(ref), list(hip), autojunk=False)
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            m[a + k] = b + k
    return m


def cortes_comuns(ref: Sequence[str], hips: Mapping[str, Sequence[str]],
                  corte_min: int = CORTE_MIN, regiao_min: int = REGIAO_MIN) -> list[dict[str, int]]:
    """Pontos de corte: {"ref": i, cfg: j, ...}, em ordem, espaçados de pelo
    menos `regiao_min` palavras da referência.

    i é corte se ref[i:i+corte_min] casa, em sequência, com as mesmas posições
    consecutivas em cada hipótese.
    """
    mapas = {c: _mapa(ref, h) for c, h in hips.items()}
    out: list[dict[str, int]] = []
    ultimo = -10**9
    for i in range(len(ref) - corte_min + 1):
        if i - ultimo < regiao_min and out:
            continue
        ok = True
        for m in mapas.values():
            j = m.get(i)
            if j is None or any(m.get(i + k) != j + k for k in range(1, corte_min)):
                ok = False
                break
        if ok:
            out.append({"ref": i, **{c: mapas[c][i] for c in mapas}})
            ultimo = i
    return out


@dataclass
class Regiao:
    ref: list[str]
    hips: dict[str, list[Palavra]]
    inicio: float                      # tempo, pela primeira passada
    fim: float
    sinais: dict[str, Any] = field(default_factory=dict)
    medidas: dict[str, dict[str, int]] = field(default_factory=dict)


def _ops(ref: Sequence[str], hip: Sequence[str]) -> dict[str, int]:
    import jiwer
    if not ref:
        return {"s": 0, "d": 0, "i": len(hip), "n": 0}
    if not hip:
        return {"s": 0, "d": len(ref), "i": 0, "n": len(ref)}
    o = jiwer.process_words(" ".join(ref), " ".join(hip))
    return {"s": o.substitutions, "d": o.deletions, "i": o.insertions, "n": len(ref)}


def _nomes(ref: Sequence[str], hip: Sequence[str], nomes: Sequence[str]) -> tuple[int, int]:
    r, h = " ".join(ref), " ".join(hip)
    tot = ac = 0
    for alvo in nomes:
        p = re.compile(rf"\b{re.escape(alvo)}\b")
        rn = len(p.findall(r))
        if rn:
            tot += rn
            ac += min(rn, len(p.findall(h)))
    return tot, ac


# Palavras da primeira passada que costumam vir com nome próprio por perto:
# rito de concessão da palavra, vocativo, aparte. Lista curta, escrita antes de
# medir, e igual para qualquer Casa (é o vocabulário do regimento, não de cidade).
GATILHOS_NOME = {"senador", "senadora", "senadores", "vereador", "vereadora", "deputado", "deputada",
                 "presidente", "palavra", "concedo", "aparte", "excelencia", "relator", "relatora",
                 "lider", "requerimento", "projeto", "sigla"}


def sinais(primeira: Sequence[Palavra]) -> dict[str, Any]:
    """O que uma política pode ver: só a primeira passada."""
    lps = [p.logprob for p in primeira if p.logprob is not None]
    dur = (primeira[-1].fim - primeira[0].inicio) if primeira else 0.0
    return {
        "palavras": len(primeira),
        "logprob_medio": sum(lps) / len(lps) if lps else None,
        "logprob_min": min(lps) if lps else None,
        "gatilhos": sum(1 for p in primeira if p.texto in GATILHOS_NOME),
        "palavras_por_s": len(primeira) / dur if dur > 0 else None,
    }


def regioes(ref: Sequence[str], hips: Mapping[str, Sequence[Palavra]], primeira: str,
            nomes: Sequence[str] = (), **kw) -> tuple[list[Regiao], dict[str, int]]:
    """Corta e pontua. Devolve as regiões entre o primeiro e o último corte, e
    quanto ficou fora (borda do quarto: mesma regra para toda configuração)."""
    txt = {c: [p.texto for p in h] for c, h in hips.items()}
    cs = cortes_comuns(ref, txt, **kw)
    out: list[Regiao] = []
    for a, b in zip(cs, cs[1:]):
        r = list(ref[a["ref"]:b["ref"]])
        hs = {c: list(hips[c][a[c]:b[c]]) for c in hips}
        p1 = hs[primeira]
        reg = Regiao(r, hs, p1[0].inicio if p1 else 0.0, p1[-1].fim if p1 else 0.0, sinais(p1))
        for c, h in hs.items():
            ops = _ops(r, [p.texto for p in h])
            tn, an = _nomes(r, [p.texto for p in h], nomes)
            reg.medidas[c] = {**ops, "nomes": tn, "nomes_certos": an}
        out.append(reg)
    fora = {"ref": len(ref) - (cs[-1]["ref"] - cs[0]["ref"] if len(cs) > 1 else 0)}
    return out, fora


Politica = Callable[[Regiao], str]


def combinar(regs: Sequence[Regiao], escolha: Politica, primeira: str) -> dict[str, Any]:
    """Soma as regiões com a configuração que a política escolheu em cada uma.

    `fracao_redecodificada`: segundos (da primeira passada) mandados para a
    segunda, sobre o total. É o custo, independente de modelo e de máquina.
    """
    tot = {"s": 0, "d": 0, "i": 0, "n": 0, "nomes": 0, "nomes_certos": 0}
    seg_total = seg_2 = 0.0
    usos: dict[str, int] = {}
    for r in regs:
        c = escolha(r)
        usos[c] = usos.get(c, 0) + 1
        for k in tot:
            tot[k] += r.medidas[c][k]
        dur = max(0.0, r.fim - r.inicio)
        seg_total += dur
        if c != primeira:
            seg_2 += dur
    n = tot["n"] or 1
    return {**tot, "wer": round((tot["s"] + tot["d"] + tot["i"]) / n, 4),
            "taxa_s": round(tot["s"] / n, 4), "taxa_d": round(tot["d"] / n, 4),
            "taxa_i": round(tot["i"] / n, 4),
            "recall_nomes": round(tot["nomes_certos"] / tot["nomes"], 4) if tot["nomes"] else None,
            "fracao_redecodificada": round(seg_2 / seg_total, 4) if seg_total else 0.0,
            "regioes": len(regs), "usos": usos}


def uniforme(cfg: str) -> Politica:
    return lambda r: cfg


def oraculo(cfgs: Sequence[str], primeira: str, peso_nome: float = 1.0) -> Politica:
    """Teto. Escolhe, olhando a referência, a configuração com menos erros
    (cada nome perdido conta `peso_nome` erros a mais). Empate fica com a
    primeira passada, que não custa nada a mais."""
    def f(r: Regiao) -> str:
        def custo(c):
            m = r.medidas[c]
            return m["s"] + m["d"] + m["i"] + peso_nome * (m["nomes"] - m["nomes_certos"])
        melhor = min(custo(c) for c in cfgs)
        return primeira if custo(primeira) == melhor else min(cfgs, key=custo)
    return f


def por_gatilho(segunda: str, primeira: str, minimo: int = 1) -> Politica:
    return lambda r: segunda if r.sinais["gatilhos"] >= minimo else primeira


def por_confianca(segunda: str, primeira: str, limiar: float) -> Politica:
    def f(r: Regiao) -> str:
        lp = r.sinais["logprob_min"]
        return segunda if lp is not None and lp < limiar else primeira
    return f
