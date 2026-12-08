#!/usr/bin/env python3
"""Gera dados/DICIONARIO.md a partir do dicionário de campos do empacotador
(coleta/dados_abertos/empacotar.py, `DIC`), que é a fonte única.

Uso: python scripts/gerar_dicionario.py [--conferir]
Com --conferir, não grava: sai com 1 se o arquivo estiver desatualizado.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DESTINO = RAIZ / "dados" / "DICIONARIO.md"


def texto() -> str:
    spec = importlib.util.spec_from_file_location("empacotar", RAIZ / "coleta" / "dados_abertos" / "empacotar.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    out = ["# Dicionário de dados", "",
           "Campos dos arquivos do pacote de dados abertos. A fonte deste texto é o dicionário do empacotador "
           "(`coleta/dados_abertos/empacotar.py`, `DIC`); depois de mudar o script, regere com "
           "`python scripts/gerar_dicionario.py`.", ""]
    for arq, (desc, campos) in m.DIC.items():
        out += [f"## {arq}", "", desc, "", "| campo | descrição |", "|---|---|"]
        out += [f"| `{k}` | {v} |" for k, v in campos.items()]
        out.append("")
    return "\n".join(out)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    novo = texto()
    if "--conferir" in argv:
        atual = DESTINO.read_text(encoding="utf-8") if DESTINO.exists() else ""
        if atual != novo:
            print("dados/DICIONARIO.md desatualizado: rode python scripts/gerar_dicionario.py", file=sys.stderr)
            return 1
        return 0
    DESTINO.write_text(novo, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
