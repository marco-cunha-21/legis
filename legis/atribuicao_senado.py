"""Mede a atribuição de falante contra as notas taquigráficas do Senado.

O Whisper não diz quem falou; o sistema atribui pelo rito de anúncio
(`legis/procedencia.py`), e aqui se mede quanto acerta.

Referência. As notas marcam cada troca de orador ("O SR. FULANO (PARTIDO -
UF) –"), mas não têm relógio dentro do quarto. O rótulo de cada palavra da
referência é levado ao segmento do reconhecimento por alinhamento de texto:
cada segmento recebe o orador da maioria das palavras da referência casadas
com as dele. Segmento com menos de `MIN_CASADAS` palavras casadas, ou sem
maioria, fica sem rótulo e sai da conta. O texto reconhecido serve só para
achar a posição; o rótulo vem dos taquígrafos.

Amostra. O anúncio de um orador pode estar no quarto anterior, então a medida
usa blocos de quartos consecutivos, não os quartos sorteados do benchmark.

Contas, por palavra reconhecida, separadas por tipo de erro
(docs/invariantes.md):
  certo           o falante atribuído é o da referência
  tipo_1          atribuído a outro parlamentar
  desconhecido    sem atribuição (tipo 3, tolerado)
  sem_cadastro    a referência diz que é alguém fora do cadastro (convidado);
                  qualquer nome de senador ali é tipo 1
Duas leituras: `publicavel` (só `ritual` e `voz`, o que o site mostraria) e
`maquina` (inclui `propagado`, que nunca vai ao leitor). Tipo 2 (quem não
estava na sessão) exige lista de presença e fica `None`.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Any, Sequence

from legis.avaliacao import normalizar_wer
from legis.benchmark_senado import turnos

MIN_CASADAS = 3


def _nome_do_orador(orador: str) -> str | None:
    if not orador or orador == "?":
        return None
    if ":" in orador:  # "PRESIDENTE: <nome>"
        orador = orador.split(":", 1)[1]
    return orador.strip()


def palavras_rotuladas(texto: str) -> list[tuple[str, str | None]]:
    """(palavra normalizada, nome do orador) para cada palavra da referência."""
    out = []
    for t in turnos(texto):
        nome = _nome_do_orador(t["orador"])
        for w in normalizar_wer(t["texto"]).split():
            out.append((w, nome))
    return out


def palavras_da_hipotese(segmentos: Sequence[dict]) -> list[tuple[str, int]]:
    out = []
    for i, s in enumerate(segmentos):
        for w in normalizar_wer(s.get("texto") or "").split():
            out.append((w, i))
    return out


def rotular_segmentos(ref: list[tuple[str, str | None]], hip: list[tuple[str, int]],
                      n_segmentos: int) -> list[str | None]:
    """Orador da referência para cada segmento, pela maioria das palavras casadas."""
    sm = difflib.SequenceMatcher(None, [w for w, _ in ref], [w for w, _ in hip], autojunk=False)
    votos: list[Counter] = [Counter() for _ in range(n_segmentos)]
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            votos[hip[b + k][1]][ref[a + k][1]] += 1
    out: list[str | None] = []
    for c in votos:
        total = sum(c.values())
        if total < MIN_CASADAS:
            out.append(None)
            continue
        nome, n = c.most_common(1)[0]
        out.append(nome if n * 2 > total else None)
    return out


def pontuar(atribs: Sequence[Any], rotulos: Sequence[str | None], segmentos: Sequence[dict],
            resolver) -> dict[str, Any]:
    """`resolver(nome)` devolve o id do cadastro ou None (fora do cadastro)."""
    res = {k: Counter() for k in ("publicavel", "maquina")}
    rotulados = 0
    for at, rot, seg in zip(atribs, rotulos, segmentos):
        if rot is None:
            continue
        n = len(normalizar_wer(seg.get("texto") or "").split())
        rotulados += n
        esperado = resolver(rot)
        for leitura, quem in (("publicavel", at.falante), ("maquina", at.falante or at.suposicao)):
            c = res[leitura]
            if quem is None:
                c["desconhecido"] += n
            elif esperado is None:
                c["tipo_1"] += n
                c["sem_cadastro_atribuido"] += n
            elif quem == esperado:
                c["certo"] += n
            else:
                c["tipo_1"] += n
    out: dict[str, Any] = {"palavras_rotuladas": rotulados, "tipo_2": None}
    for leitura, c in res.items():
        atrib = c["certo"] + c["tipo_1"]
        out[leitura] = {**dict(c), "atribuidas": atrib,
                        "cobertura": round(atrib / rotulados, 4) if rotulados else None,
                        "precisao": round(c["certo"] / atrib, 4) if atrib else None}
    return out


def alinhar_bloco(referencias: Sequence[dict], segmentos: Sequence[dict]) -> list[str | None]:
    """Referências (quartos consecutivos, em ordem) e segmentos (ordem de tempo)."""
    texto = "\n".join(r["texto"] for r in referencias)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return rotular_segmentos(palavras_rotuladas(texto), palavras_da_hipotese(segmentos), len(segmentos))


def escolher_bloco(quartos: Sequence[dict], n: int, semente: int) -> list[dict]:
    """n quartos consecutivos da sessão, começo sorteado com semente fixa.

    Só entram janelas em que todo quarto tem fala (>= 30 palavras): bloco de
    intervalo ou de chamada nominal mediria silêncio.
    """
    import random
    qs = sorted(quartos, key=lambda q: int(q.get("sequencia") or 0))
    validas = [i for i in range(len(qs) - n + 1)
               if all(q.get("palavras", 0) >= 30 for q in qs[i:i + n])]
    if not validas:
        return []
    i = random.Random(semente).choice(validas)
    return qs[i:i + n]


def concatenar(transcricoes: Sequence[dict]) -> list[dict]:
    """Segmentos de quartos consecutivos num relógio só (deslocamento acumulado)."""
    out, desloc = [], 0.0
    for t in transcricoes:
        for s in t["segmentos"]:
            out.append({**s, "inicio": s["inicio"] + desloc, "fim": s["fim"] + desloc})
        desloc += float(t.get("duracao_audio_s") or (t["segmentos"][-1]["fim"] if t["segmentos"] else 0))
    return out
