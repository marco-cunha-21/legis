"""Fixtures que pulam o teste quando o acervo transcrito não está nesta cópia.

`dados/*/transcricoes/` fica fora do git: é derivado reprodutível e pesado.
Num clone limpo ele não existe, e os testes que dependem dele têm de pular com
motivo, e não falhar com um erro que não é de quem clonou.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

# A suíte não usa rede: com o huggingface_hub instalado (extra `datasets`, para a publicação), o tokenizer do Whisper
# não é baixado, e o teste que dependeria dele pula com motivo (tests/_deps.py). Quem quiser a rede define a variável.
os.environ.setdefault("HF_HUB_OFFLINE", "1")


def _tem_transcricao(cidade: str) -> bool:
    return any((RAIZ / "dados" / cidade / "transcricoes").glob("*.json"))


@pytest.fixture(scope="session")
def acervo():
    """Pula o teste quando o acervo transcrito não está neste ambiente.

    Pede as duas cidades porque os testes que dependem disto constroem o site
    inteiro, e um build com uma cidade só não exercita o cruzamento.
    """
    faltam = [c for c in ("goiania", "itaperuna") if not _tem_transcricao(c)]
    if faltam:
        pytest.skip(
            f"sem transcrição de {', '.join(faltam)} neste ambiente — "
            "derivado gitignored, reconstrua com `python -m legis.asr`"
        )
    return True


@pytest.fixture(scope="session")
def acervo_itaperuna():
    if not _tem_transcricao("itaperuna"):
        pytest.skip("sem transcrição de Itaperuna neste ambiente")
    return True


@pytest.fixture(autouse=True)
def _robots_sem_rede(request, monkeypatch):
    """Nos testes, o robots.txt das APIs vale como "sem regras", para nenhum teste pedir robots.txt à rede.

    Os testes de legis/rede.py marcados com `robots_real` usam a leitura de verdade, com a rede simulada."""
    from legis import rede
    monkeypatch.setattr(rede, "_PARADOS", {})
    if "robots_real" not in request.keywords:
        monkeypatch.setattr(rede, "_robots_de", lambda base: None)
