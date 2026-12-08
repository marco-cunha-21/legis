"""Acha fala que o detector de voz ouviu e a transcrição não cobriu.

No benchmark do Senado, a transcrição com lista de nomes (`hotwords`) pulou
janelas inteiras de 20 a 30 s de fala clara sem nenhum segmento marcado como
suspeito. O detector de `suspeito` olha cada segmento, e o que falta não gera
segmento; este módulo olha o contrário: onde há fala segundo o VAD e não há
segmento.

Medido nos 19 trechos pareados do Senado (Silero VAD, o mesmo do pipeline,
silêncio mínimo de 700 ms):

| | maior fala descoberta |
|---|---|
| as 5 janelas puladas conhecidas (`hotwords`) | 21,6 a 29,5 s |
| maior caso fora delas (`hotwords`) | 5,2 s |
| maior caso sem viés (`semprompt`) | 2,6 s |

O limiar de 10 s fica no meio do vão. Foi escolhido olhando esses 19 trechos,
então é calibração e não validação; a amostra ampliada é que confirma ou
derruba.

Detectar não muda o texto. Recuperar (re-decodificar a lacuna sem lista) é
opcional, e cada segmento recuperado sai marcado com a origem.
"""

from __future__ import annotations

import subprocess
from typing import Any, Iterable, Sequence

TAXA = 16000
MINIMO_LACUNA_S = 10.0
SILENCIO_MINIMO_MS = 700  # o mesmo de asr.PARAMETROS_FIXOS["vad_parameters"]


def carregar_audio(caminho: str) -> Any:
    """Áudio mono a 16 kHz como float32, do jeito que o faster-whisper usa.

    Tenta o decodificador do próprio faster-whisper (é o que `transcribe(path)`
    usaria por dentro); se a versão do PyAV não casar, cai no ffmpeg com os
    mesmos parâmetros.
    """
    try:
        from faster_whisper import decode_audio
        return decode_audio(str(caminho), sampling_rate=TAXA)
    except TypeError:
        import numpy as np
        bruto = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", str(caminho),
             "-f", "s16le", "-ac", "1", "-ar", str(TAXA), "-"],
            capture_output=True, check=True).stdout
        return np.frombuffer(bruto, np.int16).astype(np.float32) / 32768.0


def fala_vad(audio: Any, silencio_minimo_ms: int = SILENCIO_MINIMO_MS) -> list[tuple[float, float]]:
    """Intervalos de fala (s) segundo o Silero VAD que vem com o faster-whisper."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    ts = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=silencio_minimo_ms))
    return [(t["start"] / TAXA, t["end"] / TAXA) for t in ts]


def _intersecao(fala: Iterable[tuple[float, float]], a: float, b: float) -> float:
    return sum(max(0.0, min(f1, b) - max(f0, a)) for f0, f1 in fala)


def lacunas(fala: Sequence[tuple[float, float]], segmentos: Sequence[dict],
            duracao: float, minimo_s: float = MINIMO_LACUNA_S,
            deslocamento: float = 0.0) -> list[dict]:
    """Vãos entre segmentos com pelo menos `minimo_s` de fala dentro.

    `fala` está no relógio do áudio analisado; `segmentos` no relógio do vídeo
    (`inicio`/`fim` já somados de `deslocamento`, como em asr.py). O resultado
    sai no relógio do vídeo.
    """
    segs = sorted((s["inicio"] - deslocamento, s["fim"] - deslocamento) for s in segmentos)
    bordas = [0.0] + [f for _, f in segs]
    inicios = [i for i, _ in segs] + [duracao]
    out = []
    for a, b in zip(bordas, inicios):
        if b <= a:
            continue
        f = _intersecao(fala, a, b)
        if f >= minimo_s:
            out.append({"inicio": round(a + deslocamento, 2), "fim": round(b + deslocamento, 2),
                        "fala_s": round(f, 1)})
    return out


def resumo(fala: Sequence[tuple[float, float]], segmentos: Sequence[dict], duracao: float,
           minimo_s: float = MINIMO_LACUNA_S, deslocamento: float = 0.0) -> dict:
    """O que vai no JSON da transcrição: quanto da fala ficou coberto e onde não."""
    total = sum(b - a for a, b in fala)
    descoberta = 0.0
    segs = sorted((s["inicio"] - deslocamento, s["fim"] - deslocamento) for s in segmentos)
    bordas = [0.0] + [f for _, f in segs]
    inicios = [i for i, _ in segs] + [duracao]
    for a, b in zip(bordas, inicios):
        if b > a:
            descoberta += _intersecao(fala, a, b)
    lac = lacunas(fala, segmentos, duracao, minimo_s, deslocamento)
    return {
        "detector": "silero_vad (faster-whisper)",
        "silencio_minimo_ms": SILENCIO_MINIMO_MS,
        "minimo_lacuna_s": minimo_s,
        "fala_s": round(total, 1),
        "fala_descoberta_s": round(descoberta, 1),
        "lacunas": lac,
    }


def recuperar(modelo: Any, audio: Any, lacs: Sequence[dict], parametros: dict,
              deslocamento: float = 0.0, limiar_logprob: float = -1.0,
              limiar_sem_fala: float = 0.6) -> list[dict]:
    """Re-decodifica cada lacuna sem lista de nomes e devolve os segmentos.

    Cada segmento sai com `origem: "recuperado_sem_vies"` e o índice da lacuna,
    para quem lê o JSON saber que aquele texto não veio da passada principal.
    """
    novos = []
    for k, lac in enumerate(lacs):
        a = int((lac["inicio"] - deslocamento) * TAXA)
        b = int((lac["fim"] - deslocamento) * TAXA)
        if b - a < TAXA:
            continue
        base = lac["inicio"]
        segs, _ = modelo.transcribe(audio[a:b], initial_prompt=None, hotwords=None, **parametros)
        for s in segs:
            novos.append({
                "inicio": round(s.start + base, 3),
                "fim": round(s.end + base, 3),
                "texto": s.text.strip(),
                "avg_logprob": round(s.avg_logprob, 4),
                "no_speech_prob": round(s.no_speech_prob, 4),
                "suspeito": bool(s.avg_logprob < limiar_logprob
                                 or s.no_speech_prob > limiar_sem_fala),
                "origem": "recuperado_sem_vies",
                "lacuna": k,
                "palavras": [
                    {"palavra": w.word.strip(), "inicio": round(w.start + base, 3),
                     "fim": round(w.end + base, 3), "prob": round(w.probability, 4)}
                    for w in (s.words or [])
                ],
            })
    return novos
