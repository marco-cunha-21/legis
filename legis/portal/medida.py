"""Lê o benchmark de transcrição do Senado para a página "Como medimos".

    resumo(json.loads(Path("dados/senado/benchmark.json").read_text()))

Só reorganiza o que `pesquisa/scripts/benchmark_senado.py medir` já mediu: não recalcula
WER, não toca na referência. Três regras que a página herda do docs/invariantes.md:

- comparação entre configurações é sempre pareada: só entra o trecho que tem as
  duas versões, e o trecho de áudio sem taquigrafia (vídeo) fica de fora;
- palavras trocadas, perdidas e a mais saem separadas, nunca só o erro somado;
- trecho sem transcrição aparece na contagem, não some.
"""
from __future__ import annotations

from typing import Any, Optional

# ordem em que as configurações aparecem; a primeira é a linha de base
NOMES = {
    "semprompt": "Whisper puro",
    "hotwords": "Lista dos 81 senadores",
    "hotwords-recuperado": "Lista + recuperação de lacunas",
    "hotwords-pauta-recuperado": "Vocabulário da sessão + recuperação",
    "semprompt-corrigido": "Whisper puro + correção pelo som",
}
BASE = "semprompt"
CAMPOS = ("palavras_referencia", "substituicoes", "remocoes", "insercoes", "nomes_na_referencia", "nomes_acertados")


def _soma(ms: list[dict]) -> dict[str, Any]:
    s = {k: sum(int(m.get(k) or 0) for m in ms) for k in CAMPOS}
    ref = s["palavras_referencia"]
    s["wer"] = round((s["substituicoes"] + s["remocoes"] + s["insercoes"]) / ref, 4) if ref else None
    return s


def _valido(m: Optional[dict]) -> bool:
    return bool(m) and not m.get("audio_sem_taquigrafia") and (m.get("palavras_referencia") or 0) > 0


def resumo(bench: dict) -> dict[str, Any]:
    quartos = bench.get("quartos") or []
    configs = [c for c in NOMES if any(q.get(c) for q in quartos)]
    trechos = []
    for q in quartos:
        base = q.get(BASE) or {}
        linha = {"quarto": q.get("quarto"), "sessao": q.get("sessao") or "",
                 "sem_taquigrafia": bool(base.get("audio_sem_taquigrafia")),
                 "palavras_referencia": base.get("palavras_referencia"), "config": {}}
        for c in configs:
            m = q.get(c)
            if m:
                linha["config"][c] = {k: m.get(k) for k in ("wer", *CAMPOS)}
        trechos.append(linha)
    pares = []
    for c in configs:
        if c == BASE:
            continue
        par = [q for q in quartos if _valido(q.get(BASE)) and _valido(q.get(c))]
        if not par:
            continue
        pares.append({"id": c, "nome": NOMES[c], "n": len(par),
                      "base": _soma([q[BASE] for q in par]), "outra": _soma([q[c] for q in par])})
    medidos = [q for q in quartos if _valido(q.get(BASE))]
    return {
        "medido_em": bench.get("medido_em"), "modelo": bench.get("modelo"),
        "referencia": bench.get("referencia"),
        "n_trechos": len(quartos),
        "n_medidos": len(medidos),
        "n_sem_taquigrafia": sum(1 for t in trechos if t["sem_taquigrafia"]),
        "n_sem_transcricao": sum(1 for q in quartos if not q.get(BASE)),
        "base": _soma([q[BASE] for q in medidos]) if medidos else None,
        "configs": [{"id": c, "nome": NOMES[c]} for c in configs],
        "pares": pares,
        "trechos": trechos,
    }
