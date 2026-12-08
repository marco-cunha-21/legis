"""Escolhe a amostra ampliada de sessões deliberativas do benchmark do Senado.

A primeira amostra tinha 13 sessões e 56 quartos, mas só 5 sessões
deliberativas; as outras 8 eram sessões especiais, de homenagem, com outra
acústica (convidado, leitura, sigla de instituição). A ampliada pede pelo
menos 15 sessões, na maioria deliberativas, com semente fixa.

Aqui fica a parte que não usa rede:

- `e_deliberativa`: "Sessão Não Deliberativa" contém a palavra "Deliberativa",
  então um teste de substring a aceitaria; a regra exclui a negação (a mesma
  de `legis/congresso.py` para a Câmara).
- `ordem_de_sorteio`: candidatas menos as excluídas, ordenadas antes de
  embaralhar com a semente. Sem ordenar, a amostra dependeria da ordem das
  linhas do arquivo local de discursos, que muda a cada sincronização.

A semente fica gravada no manifesto (`dados/senado/amostra-deliberativas.json`)
antes de existir qualquer transcrição das sessões novas.
"""
from __future__ import annotations

import random
import unicodedata
from typing import Iterable


def _sem_acento(s: str) -> str:
    t = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def e_deliberativa(descricao: str | None) -> bool:
    """Sessão deliberativa (ordinária ou extraordinária); nunca a 'Não Deliberativa'."""
    d = _sem_acento(descricao or "")
    if "deliberativa" not in d:
        return False
    return "nao deliberativa" not in d and "nao-deliberativa" not in d


def ordem_de_sorteio(candidatas: Iterable[str], excluir: Iterable[str], semente: int) -> list[str]:
    """Ordem reprodutível em que as candidatas são examinadas."""
    fora = {str(x) for x in excluir}
    c = sorted({str(x) for x in candidatas if str(x)} - fora, key=lambda s: (len(s), s))
    random.Random(semente).shuffle(c)
    return c
