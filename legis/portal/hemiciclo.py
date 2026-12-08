"""Desenha o plenário em SVG: cada cadeira um ponto, colorido pelo voto.

A forma vem do próprio Congresso: no prédio de Niemeyer a cúpula da Câmara é
uma tigela (aberta para cima) e a do Senado é uma cúpula (fechada). Aqui o
plenário da Câmara, das câmaras municipais e das assembleias é desenhado como
tigela; o do Senado, como cúpula.

As cadeiras são ordenadas pelo ângulo e preenchidas na ordem do voto (Sim,
Não, abstenção, outros), então cada voto forma uma fatia: a proporção se lê
de longe, e cada ponto tem o nome no <title>.
"""
from __future__ import annotations

import html
import math
from typing import Iterable, Optional

ORDEM = ("sim", "nao", "abstencao", "obstrucao", "art17", "outro", "nao_votou")
CLASSE = {"sim": "s", "nao": "n", "abstencao": "a", "obstrucao": "a"}


def fileiras(n: int) -> int:
    if n <= 25:
        return 1
    return max(2, round(math.sqrt(n) / 2))


def cadeiras(n: int, raio_interno: float = 0.42) -> list[tuple[float, float, float]]:
    """(ângulo em radianos de pi a 0, raio normalizado, tamanho do ponto) de n cadeiras."""
    if n <= 0:
        return []
    r = fileiras(n)
    raios = [raio_interno + (1 - raio_interno) * (i / (r - 1) if r > 1 else 1) for i in range(r)]
    total = sum(raios)
    por = [max(1, round(n * x / total)) for x in raios]
    while sum(por) > n:
        por[por.index(max(por))] -= 1
    while sum(por) < n:
        por[-1] += 1
    passo = (1 - raio_interno) / max(1, r - 1) if r > 1 else 0.5
    out = []
    for raio, k in zip(raios, por):
        for j in range(k):
            ang = math.pi * (1 - (j + 0.5) / k) if k > 1 else math.pi / 2
            out.append((ang, raio))
    out.sort(key=lambda t: (-t[0], t[1]))
    # o ponto cabe no menor espaço entre vizinhos (na fileira e entre fileiras),
    # e nunca fica gigante numa câmara de nove vereadores
    vizinho = min(math.pi * raio / max(k - 1, 1) for raio, k in zip(raios, por))
    tam = min(passo * 0.40 if r > 1 else 1, vizinho * 0.40, 0.055)
    return [(a, rr, tam) for a, rr in out]


def svg(votos: Iterable[tuple[str, str]], forma: str = "tigela", titulo: str = "",
        largura: int = 420) -> str:
    """`votos`: (chave do voto, rótulo para o <title>). forma: 'tigela' ou 'cupula'."""
    vs = sorted(votos, key=lambda v: ORDEM.index(v[0]) if v[0] in ORDEM else len(ORDEM))
    pos = cadeiras(len(vs))
    escala = 100
    circ = []
    for (chave, rot), (ang, raio, tam) in zip(vs, pos):
        x = escala * (1 + raio * math.cos(ang))
        y = escala * raio * math.sin(ang)
        y = (escala - y) if forma == "cupula" else y
        cls = CLASSE.get(chave, "o")
        circ.append(f"<circle class='{cls}' cx='{x:.2f}' cy='{y:.2f}' r='{escala * tam:.2f}'>"
                    f"<title>{html.escape(rot)}</title></circle>")
    # o chão: a laje horizontal sobre a qual as duas cúpulas assentam
    chao = f"<line class='chao' x1='-6' y1='{escala + 6}' x2='206' y2='{escala + 6}'/>"
    vb = "-8 -8 216 116"
    return (f"<svg class='hemiciclo {forma}' viewBox='{vb}' role='img' aria-label='{html.escape(titulo)}' "
            f"preserveAspectRatio='xMidYMid meet'>{chao}{''.join(circ)}</svg>")


def medidor(sim: int, nao: int, outros: int = 0, forma: str = "tigela") -> str:
    """Miniatura: meia-volta dividida na proporção do placar."""
    tot = max(1, sim + nao + outros)
    r = 16
    comp = math.pi * r
    if forma == "cupula":
        d = f"M2 {r + 2} A{r} {r} 0 0 1 {2 * r + 2} {r + 2}"
        vb = f"0 0 {2 * r + 4} {r + 4}"
    else:
        d = f"M2 2 A{r} {r} 0 0 0 {2 * r + 2} 2"
        vb = f"0 0 {2 * r + 4} {r + 4}"
    partes = []
    ini = 0.0
    for cls, val in (("s", sim), ("n", nao), ("o", outros)):
        if not val:
            continue
        l = comp * val / tot
        partes.append(f"<path class='{cls}' d='{d}' pathLength='{comp:.3f}' "
                      f"stroke-dasharray='{l:.3f} {comp:.3f}' stroke-dashoffset='{-ini:.3f}'/>")
        ini += l
    return (f"<svg class='medidor' viewBox='{vb}' aria-hidden='true'>"
            f"<path class='trilho' d='{d}'/>{''.join(partes)}</svg>")
