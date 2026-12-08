"""Detecta quando o modelo imprime a lista de viés como se fosse fala.

No benchmark do Senado, com o vocabulário da sessão no decodificador, o
Whisper escreveu num quarto, a 216 s, cinco nomes de senadores seguidos.
Ninguém os disse: a taquigrafia do quarto e dos vizinhos não tem nenhum deles.
Era a lista de `hotwords` (os inscritos da sessão) impressa como texto, na
ordem alfabética da lista e com dois nomes fundidos. É nome no registro sem ter
sido dito, e o WER quase não vê: cinco inserções num quarto de quatrocentas
palavras.

O controle negativo é do mesmo lote: noutro quarto o presidente leu em voz alta
a lista de inscritos, e a taquigrafia tem a frase. Três nomes da lista num
segmento não bastam para chamar de eco.

A assinatura tem duas partes, tiradas desses dois casos e por isso provisórias
até medidas em dado novo:
  1. pelo menos `MINIMO_NOMES` entradas da lista no segmento, na ordem em que
     estão na lista (o eco copia o prompt; quem lê em plenário segue a ordem de
     inscrição);
  2. quase só nome: das palavras de conteúdo do segmento, pelo menos
     `COBERTURA_MINIMA` são das entradas casadas.

A ordem não basta. Rodado em todo o acervo, o detector disparou também em
Goiânia e Itaperuna, e ali era fala: a ata lida em plenário lista os
vereadores presentes em ordem alfabética. O que separa é a passada sem viés do
mesmo áudio: em Goiânia ela também ouviu os nomes; no Senado, não. Por isso
`confirmar`: só é eco confirmado quando a passada sem viés não sustenta os
nomes. Sem passada sem viés, o segmento fica marcado como provável e vai para
revisão.

O segmento marcado não some (invariante 7): ganha `eco_do_vies: true` e
`suspeito: true`, e o nome dele não pode virar menção publicada.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Sequence

MINIMO_NOMES = 3
COBERTURA_MINIMA = 0.7
_VAZIAS = {"e", "o", "a", "os", "as", "do", "da", "dos", "das", "de", "senador", "senadora",
           "vereador", "vereadora", "deputado", "deputada", "sr", "sra"}


def _norm(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def entradas(vies: str | None) -> list[str]:
    """A lista de `hotwords` como foi passada ao modelo, na ordem, normalizada."""
    return [e for e in (_norm(x) for x in (vies or "").split(",")) if len(e) > 3]


def eh_eco(texto: str, lista: Sequence[str]) -> bool:
    t = _norm(texto)
    achados = []
    for i, e in enumerate(lista):
        m = re.search(rf"\b{re.escape(e)}\b", t)
        if m:
            achados.append((m.start(), i, e))
    if len(achados) < MINIMO_NOMES:
        return False
    achados.sort()
    ordem = [i for _, i, _ in achados]
    if ordem != sorted(ordem):
        return False
    conteudo = [w for w in t.split() if w not in _VAZIAS]
    cobertas = sum(len([w for w in e.split() if w not in _VAZIAS]) for _, _, e in achados)
    return bool(conteudo) and cobertas / len(conteudo) >= COBERTURA_MINIMA


def marcar(segmentos: Iterable[dict[str, Any]], vies: str | None) -> int:
    """Marca os segmentos-eco no lugar; devolve quantos."""
    lista = entradas(vies)
    if len(lista) < MINIMO_NOMES:
        return 0
    n = 0
    for s in segmentos:
        if eh_eco(s.get("texto") or "", lista):
            s["eco_do_vies"] = True
            s["suspeito"] = True
            n += 1
    return n


JANELA_S = 20.0


def confirmar(segmentos: Iterable[dict[str, Any]], vies: str | None,
              sem_vies: Sequence[dict[str, Any]] | None) -> dict[str, int]:
    """Decide os segmentos marcados olhando a passada sem viés do mesmo áudio.

    Para cada segmento com `eco_do_vies`, conta quantos dos nomes casados
    aparecem no texto sem viés a até `JANELA_S` segundos. Metade ou mais:
    era fala, a marca sai (`eco_descartado_por`). Menos: `eco_confirmado`.
    Sem passada sem viés: `eco_provavel`, continua suspeito.
    """
    lista = entradas(vies)
    out = {"confirmados": 0, "descartados": 0, "provaveis": 0}
    for s in segmentos:
        if not s.get("eco_do_vies"):
            continue
        if not sem_vies:
            s["eco_provavel"] = True
            out["provaveis"] += 1
            continue
        t = _norm(s.get("texto") or "")
        nomes = [e for e in lista if re.search(rf"\b{re.escape(e)}\b", t)]
        perto = _norm(" ".join(x.get("texto") or "" for x in sem_vies
                               if abs(float(x.get("inicio") or 0) - float(s.get("inicio") or 0)) <= JANELA_S))
        apoio = sum(1 for e in nomes if re.search(rf"\b{re.escape(e)}\b", perto))
        if nomes and apoio * 2 >= len(nomes):
            s.pop("eco_do_vies", None)
            s["eco_descartado_por"] = f"passada sem viés ouviu {apoio}/{len(nomes)} nomes"
            out["descartados"] += 1
        else:
            s["eco_confirmado"] = True
            out["confirmados"] += 1
    return out
