"""Diariza sem modelo de acesso restrito, para a atribuição por voz.

A atribuição por voz (`legis/diarizacao.py`) recebe a diarização por interface,
`Sequence[TurnoDeVoz]`. O pyannote, que entregava isso, exige aceite de
formulário nos dois modelos. Diarizar é duas coisas, transformar cada trecho
de fala num vetor de voz e agrupar vetores parecidos, e nenhuma exige modelo
restrito. Este módulo faz as duas:

  onde há fala   os segmentos do reconhecimento, que já têm relógio
  quem é igual   um codificador de voz (Resemblyzer, GE2E, pesos dentro do
                 pacote do PyPI: sem conta, sem formulário, sem rede)
  agrupar        aglomerativo, distância de cosseno, ligação média, um limiar

e entrega `list[TurnoDeVoz]`, o mesmo que o pyannote entregaria. O núcleo da
atribuição por voz (`nomear_clusters`, `atribuir_por_voz`, a regra do
não-evento, o conflito explícito, os dois apoios da impressão vocal) roda sem
mudança.

## O detalhe que decide se isto funciona: fundir antes de entregar

Um turno por segmento do ASR parece natural e quebra a regra 1. A janela de
`_primeira_troca_apos` procura um turno que comece logo depois do anúncio; com
um turno por segmento, o segmento seguinte sempre começa ali: inclusive quando
é a mesma pessoa continuando a frase. Quem lê a ata em voz alta recitando
"concedeu a palavra ao vereador X" seria batizado de X: erro tipo 1, pelo
caminho exato que a regra 1 existe para fechar.

Por isso `turnos()` funde segmentos consecutivos do mesmo agrupamento num turno
só. Turno novo só nasce onde a voz troca, que é a semântica do pyannote, e a
que o núcleo pressupõe. Há teste para isso.

## O que este módulo não resolve

Troca de voz dentro de um segmento do ASR. A unidade é o segmento (mediana
6,4 s na R2, máximo 48 s). Se presidente e orador couberem no mesmo segmento, o
vetor sai misturado. O Whisper tende a cortar em pausa, e troca de orador
costuma ter pausa, mas "tende" não é garantia, e isto é limitação declarada,
não resolvida.

Segmento curto demais. Abaixo de `DURACAO_MINIMA_S` não se calcula vetor:
o GE2E foi treinado em janelas de 1,6 s, e um vetor de meio segundo é ruído
com cara de medida. Segmento curto recebe agrupamento próprio e único
(`CURTO_<n>`), que por construção nunca acumula anúncio de outro trecho e sai
`desconhecido`. Tipo 3 no lugar de chute: a troca que o projeto sempre aceita.

## Nenhum parâmetro é ajustado na R2

`limiar` é argumento, não constante, de propósito: ele é calibrado em material
de desenvolvimento (`calibrar_limiar_eer`) e passado congelado para a
medição. Ver `pesquisa/protocolos/diarizacao-aberta.md`, escrito e commitado antes
de qualquer número na R2.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Sequence

import numpy as np

from legis.diarizacao import TurnoDeVoz

TAXA = 16_000

# Abaixo disto não se calcula vetor de voz. Não calibrado: vem da janela de
# treino do GE2E (160 quadros de 10 ms = 1,6 s). Com 1,0 s o codificador ainda
# vê ~60% de uma janela; abaixo disso o vetor descreve mais o ruído do trecho
# que a voz.
DURACAO_MINIMA_S = 1.0

# Normalização de volume do próprio Resemblyzer (`preprocess_wav`): -30 dBFS,
# só aumentando. Usada como o pacote usa, sem ajuste.
VOLUME_ALVO_DBFS = -30.0


class ErroDiarizacao(Exception):
    """Falha que não pode virar lista vazia: vazio seria lido como silêncio."""


class Codificador(Protocol):
    def embed_utterance(self, wav: np.ndarray) -> np.ndarray: ...


# --------------------------------------------------------------------------
# áudio
# --------------------------------------------------------------------------

def carregar_audio(caminho: Path | str) -> np.ndarray:
    """Áudio inteiro -> float32 mono 16 kHz, via ffmpeg. Falha levanta."""
    caminho = Path(caminho)
    if not caminho.exists():
        raise ErroDiarizacao(f"áudio não encontrado: {caminho}")
    # Caminho absoluto quando o ambiente dá um: o PATH de um agendador costuma
    # ser mais curto que o do terminal (docs/operacao.md), e `ffmpeg` pelo nome
    # quebraria com FileNotFoundError, um traceback no lugar de "não consegui
    # medir".
    ffmpeg = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
    if not ffmpeg or not Path(ffmpeg).exists():
        raise ErroDiarizacao(
            "ffmpeg ausente (nem $FFMPEG nem no PATH). Sem ele não há áudio "
            "para comparar vozes — é erro de ambiente, não resultado.")
    proc = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(caminho),
         "-ac", "1", "-ar", str(TAXA), "-f", "f32le", "-"],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise ErroDiarizacao(
            f"ffmpeg falhou ({proc.returncode}): "
            f"{proc.stderr.decode(errors='replace')[:300]}")
    wav = np.frombuffer(proc.stdout, dtype=np.float32)
    if wav.size == 0:
        raise ErroDiarizacao(
            "ffmpeg devolveu zero amostras — áudio vazio é indistinguível de "
            "falha de decodificação, e por isso levanta.")
    return wav


def _normalizar_volume(wav: np.ndarray) -> np.ndarray:
    rms = float(np.sqrt(np.mean(wav.astype(np.float64) ** 2)))
    if rms <= 0:
        return wav
    dbfs = 20 * np.log10(rms)
    ganho_db = VOLUME_ALVO_DBFS - dbfs
    if ganho_db < 0:  # só aumenta, como o Resemblyzer
        return wav
    return (wav * (10 ** (ganho_db / 20))).astype(np.float32)


def recorte(wav: np.ndarray, inicio: float, fim: float) -> np.ndarray:
    a = max(0, int(round(inicio * TAXA)))
    b = min(len(wav), int(round(fim * TAXA)))
    return wav[a:b]


# --------------------------------------------------------------------------
# vetores
# --------------------------------------------------------------------------

def vetores_por_segmento(wav: np.ndarray, segmentos: Sequence[dict[str, Any]],
                         codificador: Codificador,
                         minimo_s: float = DURACAO_MINIMA_S,
                         ) -> list[np.ndarray | None]:
    """Um vetor de voz por segmento do ASR; `None` para o que é curto demais.

    `None` declara que o trecho não tem voz suficiente para comparar. O
    vetor sai normalizado (norma 1), então cosseno = produto.
    """
    saida: list[np.ndarray | None] = []
    for seg in segmentos:
        ini, fim = float(seg["inicio"]), float(seg["fim"])
        if fim - ini < minimo_s:
            saida.append(None)
            continue
        trecho = recorte(wav, ini, fim)
        if trecho.size < int(minimo_s * TAXA):
            # Segmento que passa do fim do áudio: o relógio do ASR e o áudio
            # discordam. Tratar como voz curta esconderia o dado inconsistente.
            raise ErroDiarizacao(
                f"segmento {ini:.1f}-{fim:.1f}s fora do áudio "
                f"({len(wav) / TAXA:.1f}s): relógio do ASR e áudio discordam")
        v = np.asarray(codificador.embed_utterance(_normalizar_volume(trecho)),
                       dtype=np.float64)
        n = np.linalg.norm(v)
        if not np.isfinite(n) or n == 0:
            raise ErroDiarizacao(f"vetor degenerado no segmento {ini:.1f}s")
        saida.append(v / n)
    return saida


# --------------------------------------------------------------------------
# agrupar
# --------------------------------------------------------------------------

def agrupar(vetores: Sequence[np.ndarray | None], limiar: float) -> list[str]:
    """Rótulo opaco por segmento. Curtos recebem rótulo próprio e único.

    Aglomerativo, ligação média, distância de cosseno (1 - cos). Dois
    segmentos ficam juntos se a distância média entre os grupos for <= limiar.

    Não existe direção segura para o limiar. Esta docstring dizia "limiar
    menor = mais conservador", e a R1 desmentiu: com a regra `janela`, limiar
    0,10 deu 17 agrupamentos e 541 palavras de tipo 1. Separar demais a voz
    de uma pessoa cria troca de voz falsa logo depois de um anúncio recitado,
    e o leitor é batizado com o nome que só leu. Juntar demais funde duas
    pessoas e espalha um nome. As duas direções quebram o invariante.

    A proteção vem da regra de nomear, mais que do limiar: com `ultima_fala` a
    R1 falhou para o lado seguro nas duas direções (protocolo, emenda 1).
    """
    from scipy.cluster.hierarchy import fcluster, linkage

    idx = [i for i, v in enumerate(vetores) if v is not None]
    rotulos: list[str] = [""] * len(vetores)

    if len(idx) == 1:
        rotulos[idx[0]] = "VOZ_00"
    elif len(idx) > 1:
        m = np.vstack([vetores[i] for i in idx])
        z = linkage(m, method="average", metric="cosine")
        grupos = fcluster(z, t=limiar, criterion="distance")
        # Rótulos estáveis por ordem de primeira aparição: opacos, mas
        # reprodutíveis entre execuções.
        mapa: dict[int, str] = {}
        for i, g in zip(idx, grupos):
            if g not in mapa:
                mapa[g] = f"VOZ_{len(mapa):02d}"
            rotulos[i] = mapa[g]

    curto = 0
    for i, v in enumerate(vetores):
        if v is None:
            rotulos[i] = f"CURTO_{curto:03d}"
            curto += 1
    return rotulos


def turnos(segmentos: Sequence[dict[str, Any]],
           rotulos: Sequence[str]) -> list[TurnoDeVoz]:
    """Funde segmentos consecutivos do mesmo agrupamento num turno só.

    Ver o cabeçalho: sem fusão, todo segmento seguinte a um anúncio vira
    "troca de voz", e a regra 1 deixa de distinguir ritual citado de
    executado.

    O turno fundido vai do início do primeiro segmento ao início do próximo
    turno (ou ao fim do último segmento), para que pausas internas do orador
    continuem dentro do turno dele em `_voz_em`.
    """
    if len(segmentos) != len(rotulos):
        raise ErroDiarizacao("segmentos e rótulos com tamanhos diferentes")
    ordem = sorted(range(len(segmentos)),
                   key=lambda i: float(segmentos[i]["inicio"]))
    blocos: list[list[Any]] = []  # [inicio, fim, rotulo]
    for i in ordem:
        ini, fim = float(segmentos[i]["inicio"]), float(segmentos[i]["fim"])
        r = rotulos[i]
        if blocos and blocos[-1][2] == r:
            blocos[-1][1] = max(blocos[-1][1], fim)
        else:
            blocos.append([ini, fim, r])
    saida: list[TurnoDeVoz] = []
    for k, (ini, fim, r) in enumerate(blocos):
        if k + 1 < len(blocos):
            fim = max(fim, blocos[k + 1][0])
        saida.append(TurnoDeVoz(ini, fim, r))
    return saida


def diarizar_aberto(wav: np.ndarray, segmentos: Sequence[dict[str, Any]],
                    codificador: Codificador, limiar: float,
                    ) -> list[TurnoDeVoz]:
    """Segmentos do ASR + áudio -> turnos de voz, sem modelo restrito."""
    if not segmentos:
        raise ErroDiarizacao("sem segmentos: não há onde procurar voz")
    vetores = vetores_por_segmento(wav, segmentos, codificador)
    if all(v is None for v in vetores):
        raise ErroDiarizacao(
            "nenhum segmento longo o bastante para vetor de voz — vazio aqui "
            "seria lido como 'ninguém falou'")
    return turnos(segmentos, agrupar(vetores, limiar))


# --------------------------------------------------------------------------
# calibração: só em material de desenvolvimento
# --------------------------------------------------------------------------

@dataclass
class Calibracao:
    limiar: float
    taxa_erro_igual: float
    pares_mesma_voz: int
    pares_vozes_diferentes: int
    falantes: int
    faixa_sem_erro: tuple[float, float] | None


def calibrar_limiar_eer(vetores: Sequence[np.ndarray | None],
                        falantes: Sequence[str | None]) -> Calibracao:
    """Limiar no ponto de erro igual (EER) entre pares mesma-voz/diferentes.

    Regra pré-registrada (pesquisa/protocolos/diarizacao-aberta.md):
    - pares de segmentos com vetor e com falante conhecido na referência;
    - se as distribuições se separam sem erro, o limiar é o ponto médio da
      faixa sem erro (não a borda, que seria ajuste ao acaso deste material);
    - senão, o ponto onde falso-aceite = falso-rejeite.

    Esta função recebe rótulo humano e nunca pode ser chamada sobre o
    material em que se reporta: o limiar ficaria ajustado à própria medida.
    """
    pontos = [(v, f) for v, f in zip(vetores, falantes)
              if v is not None and f is not None]
    if len({f for _, f in pontos}) < 2:
        raise ErroDiarizacao("calibração exige ao menos duas vozes rotuladas")
    mesma: list[float] = []
    dif: list[float] = []
    for a in range(len(pontos)):
        for b in range(a + 1, len(pontos)):
            d = 1.0 - float(np.dot(pontos[a][0], pontos[b][0]))
            (mesma if pontos[a][1] == pontos[b][1] else dif).append(d)
    mesma_a, dif_a = np.array(mesma), np.array(dif)
    falantes_n = len({f for _, f in pontos})

    if mesma_a.max() < dif_a.min():
        lo, hi = float(mesma_a.max()), float(dif_a.min())
        return Calibracao((lo + hi) / 2, 0.0, len(mesma), len(dif),
                          falantes_n, (lo, hi))

    candidatos = np.unique(np.concatenate([mesma_a, dif_a]))
    melhor = None
    for t in candidatos:
        frr = float(np.mean(mesma_a > t))   # mesma voz separada
        far = float(np.mean(dif_a <= t))    # vozes diferentes fundidas
        gap = abs(frr - far)
        if melhor is None or gap < melhor[0]:
            melhor = (gap, float(t), (frr + far) / 2)
    _, t, eer = melhor
    return Calibracao(t, eer, len(mesma), len(dif), falantes_n, None)


# --------------------------------------------------------------------------
# codificador mais forte: WeSpeaker, pelo pyannote
# --------------------------------------------------------------------------

class CodificadorWeSpeaker:
    """ResNet34 treinada no VoxCeleb (WeSpeaker), sem formulário de aceite.

    O GE2E do Resemblyzer tem taxa de erro igual de 16% na R1 e fundiu quem
    preside com um orador na R2. Este repositório de pesos baixa sem aceite.

    API conferida no pyannote.audio 4.0.7:
    `Model.from_pretrained(checkpoint, token=...)`, `Inference(model,
    window="whole")`, entrada `{"waveform": (canal, tempo), "sample_rate"}`,
    saída `np.ndarray` (o primeiro do lote).

    Importa o pyannote só aqui dentro: o resto do módulo e os testes rodam
    sem ele.
    """

    REPO = "pyannote/wespeaker-voxceleb-resnet34-LM"

    def __init__(self, dispositivo: str = "cpu"):
        try:
            import torch
            from pyannote.audio import Inference, Model
        except ImportError as e:
            raise ErroDiarizacao(f"pyannote/torch ausentes: {e}") from e
        modelo = Model.from_pretrained(self.REPO)
        if modelo is None:
            # O pyannote já engoliu erro de acesso e devolveu None (ver
            # `carregar_pipeline`). None adiante viraria vetor nenhum, e a
            # falha apareceria longe da causa.
            raise ErroDiarizacao(f"from_pretrained({self.REPO}) devolveu None")
        self._torch = torch
        self._inf = Inference(modelo, window="whole")
        self._inf.to(torch.device(dispositivo))

    def embed_utterance(self, wav: np.ndarray) -> np.ndarray:
        t = self._torch.from_numpy(
            np.ascontiguousarray(wav, dtype=np.float32))[None]
        v = self._inf({"waveform": t, "sample_rate": TAXA})
        return np.asarray(v, dtype=np.float64).reshape(-1)


CODIFICADORES = ("resemblyzer", "wespeaker")


def criar_codificador(nome: str) -> Codificador:
    if nome == "resemblyzer":
        try:
            from resemblyzer import VoiceEncoder
        except ImportError as e:
            raise ErroDiarizacao(f"Resemblyzer ausente: {e}") from e
        return VoiceEncoder("cpu", verbose=False)
    if nome == "wespeaker":
        return CodificadorWeSpeaker()
    raise ErroDiarizacao(f"codificador desconhecido: {nome!r} (use {CODIFICADORES})")


# --------------------------------------------------------------------------
# pureza dos agrupamentos: mede o diarizador, independente de nomear
# --------------------------------------------------------------------------

def pureza(segmentos: Sequence[dict[str, Any]], rotulos: Sequence[str],
           falantes: Sequence[str | None]) -> dict[str, Any]:
    """Mede quanto de cada agrupamento é de outro falante que não o majoritário.

    `palavras_fora_da_maioria` é a soma, sobre os agrupamentos de voz, das
    palavras de falantes que não são o majoritário daquele agrupamento. É a
    fusão de vozes medida diretamente: na R2 com GE2E, VOZ_03 tinha 636
    palavras de quem preside e 222 de outro vereador, ou seja, 222 fora da
    maioria. Não depende de nenhum anúncio resolver; é essa independência que
    a medida por anúncio não tinha.

    `agrupamentos_por_falante` mede o contrário: separar demais: em quantos
    agrupamentos de voz cada falante foi espalhado.
    """
    from collections import Counter, defaultdict
    por_grupo: dict[str, Counter] = defaultdict(Counter)
    for seg, r, f in zip(segmentos, rotulos, falantes):
        if f is None or not r.startswith("VOZ_"):
            continue
        por_grupo[r][f] += len((seg.get("texto") or "").split())
    fora = 0
    impuros = []
    for g, c in por_grupo.items():
        total = sum(c.values())
        maior = c.most_common(1)[0][1]
        if total - maior:
            fora += total - maior
            impuros.append({"agrupamento": g, "falantes": dict(c)})
    espalhamento: dict[str, int] = defaultdict(int)
    for g, c in por_grupo.items():
        for f in c:
            espalhamento[f] += 1
    return {"agrupamentos": len(por_grupo), "palavras_fora_da_maioria": fora,
            "agrupamentos_impuros": impuros,
            "agrupamentos_por_falante": dict(espalhamento)}
