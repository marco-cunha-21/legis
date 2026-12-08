#!/usr/bin/env python3
"""Deriva a cópia publicável dos resultados do experimento 1.

Uso:
    python pesquisa/scripts/derivar_experimento1.py ORIGINAL.json DESTINO.json

Os arquivos que a medição gravou trazem duas coisas que não se publicam:

- trechos do registro taquigráfico em cada edição sintética (`original`,
  `texto_novo` e `novas`): é o texto dos taquígrafos, que cita particulares e
  só entra pelo depósito de dados depois da revisão de dado pessoal;
- o estado de energia da máquina (`energia_pmset_informativo`, a saída do
  `pmset`, com a lista de processos que estavam abertos), que a medição
  guardava só como informação;
- caminhos absolutos da máquina onde a medição rodou.

A cópia publicada é o original com só estas mudanças: as três chaves de texto
saem de cada edição, a chave de energia sai do topo, e cada caminho absoluto
vira o caminho relativo à raiz do repositório de trabalho (ou `~/` fora
dele). Nenhum número, chave ou
ordem muda; a serialização é a mesma da medição (`indent=1`,
`ensure_ascii=False`, sem quebra de linha no fim). O sha256 do original e o da
cópia estão na ficha do experimento.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

CHAVES_DE_TEXTO = ("original", "texto_novo", "novas")
CHAVES_DA_MAQUINA = ("energia_pmset_informativo",)
# Raiz do repositório de trabalho: o prefixo mais curto que antecede uma das pastas de primeiro nível dele.
_RAIZES = re.compile(r"/Users/[^/\"\s]+/(?:[^/\"\s]+/)*?(?=(?:scripts|src|cidades|dados|\.venv)/)")
_CASA = re.compile(r"/Users/[^/\"\s]+/")


def _caminho(s: str) -> str:
    return _CASA.sub("~/", _RAIZES.sub("", s))


def derivar(x, topo: bool = True):
    if isinstance(x, dict) and topo:
        x = {k: v for k, v in x.items() if k not in CHAVES_DA_MAQUINA}
    if isinstance(x, dict):
        if "tipo" in x and "id" in x and "janelas_editadas" in x:      # uma edição sintética
            x = {k: v for k, v in x.items() if k not in CHAVES_DE_TEXTO}
        return {k: derivar(v, False) for k, v in x.items()}
    if isinstance(x, list):
        return [derivar(v, False) for v in x]
    if isinstance(x, str):
        return _caminho(x)
    return x


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("original", type=Path, help="JSON gravado pela medição")
    ap.add_argument("destino", type=Path, help="cópia publicável")
    a = ap.parse_args(argv)
    d = derivar(json.loads(a.original.read_text(encoding="utf-8")))
    a.destino.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0

if __name__ == "__main__":
    sys.exit(main())
