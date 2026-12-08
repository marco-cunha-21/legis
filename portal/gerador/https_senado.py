#!/usr/bin/env python3
"""Troca para https os endereços do Senado gravados em http no federal.json.

Uso: https_senado.py <federal.json>

A lista de senadores do federal.json veio do serviço /dadosabertos/senador/lista/atual, que publica
UrlPaginaParlamentar e UrlFotoParlamentar em http://. O Senado responde em https nos mesmos endereços
(coleta/cadastros/atualizar.py já grava assim em dados/cadastros/senado.json), e a página do portal só usa
link https. Esta etapa troca http:// por https:// em `u` (página oficial) e `f` (foto) de cada senador, só para
hosts do Senado (*.senado.leg.br). Endereço http de outro host fica como está, para a página descartá-lo.
"""
import argparse
import json, re, sys

SENADO_HTTP = re.compile(r"^http://([A-Za-z0-9-]+\.)*senado\.leg\.br/")


def para_https(u):
    return "https://" + u[len("http://"):] if isinstance(u, str) and SENADO_HTTP.match(u) else u


def normalizar(fed: dict) -> int:
    """Devolve quantos campos mudaram."""
    n = 0
    for s in fed.get("senadores") or []:
        for k in ("u", "f"):
            novo = para_https(s.get(k))
            if novo != s.get(k):
                s[k] = novo; n += 1
    return n


def main(argv=None):
    arq = (argv or sys.argv[1:])[0]
    fed = json.load(open(arq, encoding="utf-8"))
    n = normalizar(fed)
    json.dump(fed, open(arq, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(n, "endereços do Senado trocados para https")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("federal", help="federal.json do portal, reescrito no lugar")
    raise SystemExit(main([ap.parse_args().federal]))
