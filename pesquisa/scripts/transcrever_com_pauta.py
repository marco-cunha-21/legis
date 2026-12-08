#!/usr/bin/env python3
"""Transcreve um quarto do Senado com o vocabulário da sessão (legis/vocabulario_sessao.py).

Uso: pesquisa/scripts/transcrever_com_pauta.py <quarto> [--modelo large-v3]

Lê a referência do quarto só para saber a SESSÃO (código), nunca o texto. O
vocabulário vem de dados/senado/encontros/<sessao>.json (o que o Senado
publicou antes da sessão: inscritos e pauta). Saída:
<quarto>_<modelo>_hotwords-pauta-recuperado.json, com a recuperação de lacunas
ligada e a cobertura registrada.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis import asr, vocabulario_sessao as vs  # noqa: E402
from legis.cadastro import Cadastro  # noqa: E402


def localizar_referencia(quarto: str) -> Path:
    for p in [RAIZ / "dados/senado/referencia" / f"{quarto}.json",
              *(RAIZ / "dados/senado/referencia-blocos").glob(f"*/{quarto}.json")]:
        if p.exists():
            return p
    raise SystemExit(f"sem referência para {quarto}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("quarto")
    ap.add_argument("--modelo", default=asr.MODELO_PADRAO)
    a = ap.parse_args(argv)
    sessao = str(json.loads(localizar_referencia(a.quarto).read_text(encoding="utf-8"))["sessao_codigo"])
    enc_p = RAIZ / "dados/senado/encontros" / f"{sessao}.json"
    if not enc_p.exists():
        raise SystemExit(f"sem dados/senado/encontros/{sessao}.json")
    enc = vs.ler(enc_p)
    cad = Cadastro.carregar(RAIZ / "dados/cidades/senado.yaml")
    ids = vs.ids_do_cadastro(cad, vs.inscritos(enc), (enc.get("dataPrevista") or "")[:10])
    extra = ", ".join(vs.termos(enc)) or None
    asr.transcrever("senado", a.quarto, modelo=a.modelo, vies="hotwords",
                    apenas_ids=ids, vocab_extra=extra, rotulo="pauta",
                    recuperar_lacunas=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
