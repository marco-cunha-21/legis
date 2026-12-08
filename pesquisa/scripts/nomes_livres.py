#!/usr/bin/env python3
"""Mede o recall de nome próprio que o cadastro não cobre (rua, escola, autoridade de fora).

Rua, praça, escola, autoridade de fora. São a maioria dos nomes ditos numa
sessão e o cadastro não ajuda em nenhum: não há lista fechada para "rua Arlete
Lichote Tinoco". O que o ASR escrever é o que se publica.

Por isso a medição é separada da de vereador. Lá, o casamento aproximado
recupera o que o Whisper erra; aqui não há segundo estágio: o recall bruto é
o recall final. Somar os dois esconderia justamente a metade sem rede.

Casamento é por presença literal do nome normalizado na hipótese, como
`avaliacao._contem`: não se está adivinhando, está se contando o que foi dito.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.avaliacao import _contem, texto_da_hipotese  # noqa: E402
from legis.cadastro import normalizar  # noqa: E402


def medir(nomes: list[str], transcricao: Path) -> dict:
    t = json.loads(transcricao.read_text(encoding="utf-8"))
    hip = normalizar(texto_da_hipotese(t["segmentos"], 0, 10**9))
    achados = [n for n in nomes if _contem(normalizar(n), hip)]
    perdidos = [n for n in nomes if n not in achados]
    return {"total": len(nomes), "acertos": len(achados),
            "recall": round(len(achados) / len(nomes), 4) if nomes else None,
            "perdidos": perdidos}


def medir_com_toponimia(cad, transcricao: Path, max_n: int = 5) -> dict:
    """Recall DEPOIS da pós-correção por `resolver_toponimo`.

    Mesmo desenho do estágio 2 que recupera nome de vereador: varre n-gramas da
    hipótese e pergunta se ALGUM resolve para o topônimo esperado. A pergunta é
    por topônimo, nunca "qual o melhor da janela": foi a cascata que essa
    formulação causou em `recall_nomes`.

    Falso positivo é id resolvido que NÃO foi dito. Topônimo resolvido errado é
    o risco do tipo 1 aplicado a lugar: publicar que o vereador pediu asfalto
    numa rua que ele não citou é afirmação falsa, mesmo sem nome de pessoa.
    """
    t = json.loads(transcricao.read_text(encoding="utf-8"))
    pal = texto_da_hipotese(t["segmentos"], 0, 10**9).split()
    achados: dict[str, float] = {}
    for n in range(1, max_n + 1):
        for i in range(len(pal) - n + 1):
            r = cad.resolver_toponimo(" ".join(pal[i:i + n]))
            if r and r[1] > achados.get(r[0], 0.0):
                achados[r[0]] = r[1]
    return achados


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("lista", help="arquivo com um nome por linha")
    ap.add_argument("transcricoes", nargs="+")
    a = ap.parse_args()
    nomes = [l.strip() for l in Path(a.lista).read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    for t in a.transcricoes:
        r = medir(nomes, Path(t))
        print(f"{Path(t).stem}")
        print(f"  {r['acertos']}/{r['total']} = {r['recall']}")
        for p in r["perdidos"]:
            print(f"    perdido: {p}")
