"""Marcadores para testes que dependem de pacote opcional ou de dado externo.

Pular com motivo escrito é o comportamento normal de quem instalou só o
núcleo. No CI, `EXIGIR_DEPENDENCIAS=jiwer,num2words,...` desliga o pulo para
esses módulos: se a instalação falhar, o teste falha em vez de sumir.
"""
from __future__ import annotations

import importlib.util
import os

import pytest


def _estritos() -> set[str]:
    return {m.strip() for m in os.environ.get("EXIGIR_DEPENDENCIAS", "").split(",") if m.strip()}


def exige(*modulos: str):
    """`@exige("jiwer")`: pula com motivo se o módulo não está instalado."""
    falta = [m for m in modulos if importlib.util.find_spec(m) is None]
    pular = bool(falta) and not (set(falta) & _estritos())
    return pytest.mark.skipif(
        pular,
        reason=f"precisa de {', '.join(falta)}, que não está instalado (ver extras em pyproject.toml)",
    )


def exige_tokenizer(modelo: str):
    """O tokenizer do Whisper vem do Hugging Face na primeira vez; sem rede e
    sem cópia local, o teste pula com motivo."""
    falta = [m for m in ("huggingface_hub", "tokenizers") if importlib.util.find_spec(m) is None]
    if falta:
        return exige(*falta)
    offline = os.environ.get("HF_HUB_OFFLINE", "").lower() in ("1", "true", "yes")
    em_cache = False
    if offline:
        from huggingface_hub import try_to_load_from_cache
        em_cache = isinstance(try_to_load_from_cache(modelo, "tokenizer.json"), str)
    return pytest.mark.skipif(
        offline and not em_cache and "huggingface_hub" not in _estritos(),
        reason=f"tokenizer de {modelo} fora do cache e sem rede (HF_HUB_OFFLINE=1)",
    )


def exige_dado(*caminhos: str):
    """`@exige_dado("dados/itaperuna/referencia")`: pula com motivo se o dado do
    acervo não está nesta cópia. O repositório público traz só a amostra; o
    resto vem do depósito listado em dados/manifesto.json."""
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    falta = [c for c in caminhos if not (raiz / c).exists()]
    return pytest.mark.skipif(
        bool(falta) and "dados" not in _estritos(),
        reason=f"precisa de {', '.join(falta)}, que vem do depósito de dados (ver dados/README.md)",
    )

