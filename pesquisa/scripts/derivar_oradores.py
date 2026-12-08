#!/usr/bin/env python3
"""Deriva a cópia publicável de um resultado do benchmark do Senado, sem nome de convidado.

Uso:
    python pesquisa/scripts/derivar_oradores.py ORIGINAL.json DESTINO.json

O campo `oradores` de cada quarto lista quem falou no trecho, como o registro
taquigráfico escreve. Além de senadores, ali aparecem convidados de audiências
e sessões especiais, que são pessoas privadas. A cópia publicada troca cada
orador que não é parlamentar por "CONVIDADO n" (n conta os convidados do
quarto, na ordem em que aparecem); "PRESIDENTE: <nome>" fica igual quando o
nome é de parlamentar. Nenhum outro campo muda; a serialização é a da medição
(`indent=1`, `ensure_ascii=False`). O sha256 do original fica na ficha.

Parlamentar é quem está em `dados/cidades/senado.yaml` (nome parlamentar, nome civil
ou variação) ou em PARLAMENTARES_FORA_DO_CADASTRO, a lista dos senadores da
57ª legislatura que falam no benchmark e que o cadastro deste repositório não
traz.
"""
from __future__ import annotations

import argparse
import json
import unicodedata
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
class _DadosJson:
    """Lido de dados/ só no primeiro uso (importar o módulo não toca o disco)."""
    def __init__(self, rel, conv=None):
        self._rel, self._conv, self._v = rel, conv, None

    def _carregar(self):
        if self._v is None:
            import json as _j
            from pathlib import Path as _P
            v = _j.loads((_P(__file__).resolve().parents[2] / self._rel).read_text(encoding="utf-8"))
            self._v = self._conv(v) if self._conv else v
        return self._v

    def __getattr__(self, k):
        return getattr(self._carregar(), k)

    def __iter__(self):
        return iter(self._carregar())

    def __contains__(self, k):
        return k in self._carregar()

    def __getitem__(self, k):
        return self._carregar()[k]

    def __len__(self):
        return len(self._carregar())


PARLAMENTARES_FORA_DO_CADASTRO = _DadosJson("dados/cidades/senado-fora-do-cadastro.json", set)


def normalizar(s: str) -> str:
    sem_acento = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return " ".join(sem_acento.upper().split())


def parlamentares(cadastro: Path) -> set[str]:
    y = yaml.safe_load(cadastro.read_text(encoding="utf-8"))
    nomes = set(PARLAMENTARES_FORA_DO_CADASTRO)
    for v in y.get("vereadores") or []:
        for k in ("nome_parlamentar", "nome_civil"):
            if v.get(k):
                nomes.add(normalizar(v[k]))
        nomes.update(normalizar(x) for x in v.get("variacoes") or [])
    return nomes


def oradores_publicos(oradores: list[str], nomes: set[str]) -> list[str]:
    out, n = [], 0
    for o in oradores:
        prefixo, _, nome = o.partition(":") if o.startswith("PRESIDENTE:") else ("", "", o)
        if normalizar(nome) in nomes:
            out.append(o)
        else:
            n += 1
            out.append(f"{prefixo}: CONVIDADO {n}" if prefixo else f"CONVIDADO {n}")
    return out


def derivar(d: dict, nomes: set[str]) -> dict:
    for q in d.get("quartos", []):
        if "oradores" in q:
            q["oradores"] = oradores_publicos(q["oradores"], nomes)
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("original", type=Path)
    ap.add_argument("destino", type=Path)
    ap.add_argument("--cadastro", type=Path, default=RAIZ / "dados" / "cidades" / "senado.yaml")
    a = ap.parse_args(argv)
    d = derivar(json.loads(a.original.read_text(encoding="utf-8")), parlamentares(a.cadastro))
    a.destino.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
