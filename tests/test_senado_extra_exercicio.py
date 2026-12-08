"""senado_extra.py: presença em comissão só conta para quem estava em exercício no dia da reunião.

Causa do defeito que isto cobre: a ata de uma reunião lista um senador em "Deixam de comparecer"; a API ainda o dá como
titular da comissão e com mandato vigente, mas o exercício dele tinha terminado antes. A segunda chave do
casamento confere o mandato, não o exercício, e a apuração contava a falta de quem já não ocupava a cadeira.

As fixtures de documento real que este arquivo lia saíram do público (docs/fixtures.md); os testes que ficaram usam dados escritos no próprio teste, inventados."""
from __future__ import annotations

import importlib.util, json, sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("senado_extra_ex", RAIZ / "coleta/indices/senado_extra.py")
X = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(X)

SAIU = "990752"


def _ld(p):
    return json.loads(p.read_text(encoding="utf-8"))


