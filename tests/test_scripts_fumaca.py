"""Teste de fumaça: todo script de coleta/, portal/gerador/ e pesquisa/scripts/
responde a --help sem erro e sem fazer o trabalho.

Roda cada um num processo à parte, com o proxy apontado para uma porta
fechada, para que um script que ignore --help e tente a rede falhe na hora
em vez de coletar. O que hoje quebra está listado com o motivo e marcado
xfail estrito: quando for consertado, o teste falha até sair da lista.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
PASTAS = ("coleta", "portal/gerador", "pesquisa/scripts")

def _scripts():
    for pasta in PASTAS:
        for p in sorted((RAIZ / pasta).rglob("*.py")):
            rel = p.relative_to(RAIZ).as_posix()
            if "__pycache__" not in p.parts and p.name != "__init__.py":
                yield rel


SEM_REDE = {k: "http://127.0.0.1:9" for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}


@pytest.mark.parametrize("rel", list(_scripts()))
def test_script_responde_a_help(rel, tmp_path):
    r = subprocess.run([sys.executable, str(RAIZ / rel), "--help"], capture_output=True, text=True, timeout=60,
                       cwd=tmp_path, env={**os.environ, **SEM_REDE, "NO_PROXY": ""})
    assert r.returncode == 0, (r.stdout + r.stderr)[-800:]

