#!/usr/bin/env python3
"""Registra, num arquivo versionado, os nomes que a ata traz e o cadastro não tem.

O build já contava `nomes_da_ata_fora_do_cadastro` e o ciclo já imprimia a lista, mas um número no log não é
conferido por ninguém: no dia seguinte outro log imprime a mesma lista e não se sabe se ela cresceu. Aqui cada
lacuna vira uma linha datada num arquivo dentro do git. `git log` mostra quando cada nome apareceu, o diff mostra
quando entra um novo, e a lista é finita, para uma pessoa conferir e riscar.

A ata é fonte de nomes independente do áudio. A sessão transcrita só mostra quem falou; a ata mostra quem propôs, e
quem propõe muitas matérias pode não ter falado em nenhuma sessão transcrita: um autor de muitas matérias pode estar
fora do cadastro, ou estar nele com uma grafia mais curta.

O script não conserta o cadastro. Casar nome parecido é o erro que o projeto trata como o mais grave, e aqui ele
viria com a assinatura de um documento oficial. Quem decide se a grafia mais longa da ata é a pessoa do cadastro é uma
pessoa, olhando a fonte.

Códigos de saída:

    0  havia lacuna nova, e ela foi registrada
    2  rodou e não havia lacuna nova (resultado, não falha)
    3  não conseguiu medir
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ARQUIVO = Path("dados") / "lacunas-de-cadastro.jsonl"


def carregar_ja_vistas(caminho: Path) -> set[tuple[str, str]]:
    """`{(cidade, nome)}` já registrados. Linha ilegível não apaga o arquivo."""
    vistas: set[tuple[str, str]] = set()
    if not caminho.exists():
        return vistas
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha:
            continue
        try:
            d = json.loads(linha)
            vistas.add((d["cidade"], d["nome"]))
        except Exception:
            # Linha corrompida é ignorada para leitura, mas não é reescrita
            # nem removida: o arquivo é append-only e mexer nele aqui poderia
            # apagar registro de alguém.
            continue
    return vistas


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arquivo", type=Path, default=ARQUIVO)
    ap.add_argument("--cidade", action="append", dest="cidades")
    a = ap.parse_args(argv)

    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    hoje = dt.date.today().isoformat()

    try:
        from legis.cadastro import Cadastro
        from legis.sitio import carregar_decisoes, cidades_disponiveis
    except ImportError as e:
        print(json.dumps({"quando": agora, "mediu": False,
                          "erro": f"{type(e).__name__}: {str(e)[:160]}"},
                         ensure_ascii=False))
        return 3

    slugs = a.cidades or cidades_disponiveis()
    ja = carregar_ja_vistas(a.arquivo)
    novas: list[dict[str, str]] = []
    por_cidade: dict[str, int] = {}
    mediu = False

    for slug in slugs:
        try:
            cad = Cadastro.carregar(Path("dados/cidades") / f"{slug}.yaml")
            decisoes = carregar_decisoes(cad, slug)
        except Exception as e:
            por_cidade[slug] = -1
            print(f"erro em {slug}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        mediu = True
        nomes: dict[str, int] = {}
        for ses in decisoes:
            for nome in ses.leitura.nomes_sem_cadastro:
                nomes[nome] = nomes.get(nome, 0) + 1
        por_cidade[slug] = len(nomes)
        for nome, quantas in sorted(nomes.items()):
            if (slug, nome) in ja:
                continue
            novas.append({
                "primeira_vez": hoje, "cidade": slug, "nome": nome,
                # Quantas matérias essa assinatura tem hoje. É a régua de
                # prioridade: 13 matérias importam mais que 1.
                "materias": quantas,
                "resolvido": False,
            })

    if not mediu:
        print(json.dumps({"quando": agora, "mediu": False,
                          "nota": "nenhuma cidade pôde ser lida"},
                         ensure_ascii=False))
        return 3

    if novas:
        a.arquivo.parent.mkdir(parents=True, exist_ok=True)
        with a.arquivo.open("a", encoding="utf-8") as fh:
            for d in novas:
                fh.write(json.dumps(d, ensure_ascii=False) + "\n")

    print(json.dumps({
        "quando": agora, "mediu": True,
        "lacunas_por_cidade": por_cidade,
        "novas": [f"{d['cidade']}:{d['nome']}" for d in novas],
        "total_no_arquivo": len(ja) + len(novas),
    }, ensure_ascii=False))
    return 0 if novas else 2


if __name__ == "__main__":
    raise SystemExit(main())
