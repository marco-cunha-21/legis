#!/usr/bin/env python3
"""Colheita noturna de atas das câmaras: baixa as atas novas e escreve uma linha de JSON no stdout.

Antes deste script, nenhuma rotina procurava ata nova: as 50 atas de Goiânia foram baixadas à mão em agosto, e em
29/09 a mais recente era a da 56ª sessão, de 12/08. O portal continuava gerado com o que tinha e ninguém notou as
sete semanas sem ata.

Teto por noite. Um lote de 56 pedidos seguidos fez o portal da câmara servir reCAPTCHA no lugar do índice, e 49
arquivos de 4,7 KB entraram no disco como se fossem atas. Por isso há um limite por noite (`--limite`), e o que
sobra fica para as noites seguintes e aparece no relatório.

Desafio anti-robô. Se o portal responde com reCAPTCHA ou outro desafio, o script para e registra que parou. Não
espera, não tenta por outro caminho e não pede de outra máquina: o projeto fiscaliza órgão público e não contorna o
controle de acesso do próprio órgão. Quando o desafio persiste, o caminho é a Lei de Acesso à Informação; o pedido
já foi protocolado.

Códigos de saída:

    0  colheu ata nova
    2  rodou e não havia ata nova (resultado, não falha)
    3  não conseguiu medir (desafio anti-robô, rede, configuração)

O 3 é separado do 2 porque "não consegui olhar" é diferente de "olhei e não tinha": com o mesmo código, o
relatório da noite diria "nada novo" num dia em que o portal estava fechado.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Teto por noite. Quatro é deliberado: a Casa publica ~2 sessões por semana,
# então 4 por noite drena qualquer atraso em poucos dias e, em regime, nunca
# chega perto do teto.
LIMITE_PADRAO = 4


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limite", type=int, default=LIMITE_PADRAO)
    ap.add_argument("--ano", type=int, default=None)
    ap.add_argument("--cidade", action="append", dest="cidades")
    a = ap.parse_args(argv)

    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    ano = a.ano or dt.date.today().year

    try:
        from legis.cadastro import Cadastro
        from legis.gabarito import BloqueioDeCaptcha, ErroGabarito, baixar_atas
        from legis.sitio import cidades_disponiveis
    except ImportError as e:
        print(json.dumps({"quando": agora, "mediu": False,
                          "erro": f"{type(e).__name__}: {str(e)[:160]}",
                          "nota": "biblioteca ausente — não medido"},
                         ensure_ascii=False))
        return 3

    slugs = a.cidades or cidades_disponiveis()
    saida: dict[str, object] = {"quando": agora, "ano": ano, "cidades": {}}
    novas = 0
    mediu_alguma = False

    for slug in slugs:
        try:
            cad = Cadastro.carregar(Path("dados/cidades") / f"{slug}.yaml")
        except Exception as e:
            saida["cidades"][slug] = {"mediu": False,
                                      "erro": f"cadastro: {str(e)[:120]}"}
            continue

        # Cidade sem índice de atas declarado ainda não tem essa fonte
        # configurada; não conta como falha. Itaperuna está nesse estado hoje.
        if not (cad.config.atas and cad.config.atas.indice):
            saida["cidades"][slug] = {"mediu": False,
                                      "sem_indice_de_atas": True}
            continue

        try:
            c = baixar_atas(slug, ano, limite=a.limite)
        except BloqueioDeCaptcha as e:
            saida["cidades"][slug] = {
                "mediu": False, "desafio_anti_robo": True,
                "detalhe": str(e)[:240],
                "nota": ("Parado: o desafio anti-robô não é contornado. "
                         "O caminho é a LAI, já protocolada."),
            }
            continue
        except ErroGabarito as e:
            # `baixar_atas` levanta isto quando o índice não lista nada, e a
            # mensagem já distingue desafio de mudança de URL.
            saida["cidades"][slug] = {"mediu": False,
                                      "erro": str(e)[:240]}
            continue
        except Exception as e:
            saida["cidades"][slug] = {
                "mediu": False, "erro": f"{type(e).__name__}: {str(e)[:160]}"}
            continue

        mediu_alguma = True
        novas += c["baixadas"]
        saida["cidades"][slug] = {"mediu": True, **c}

    saida["atas_novas"] = novas
    saida["mediu"] = mediu_alguma
    print(json.dumps(saida, ensure_ascii=False))

    if not mediu_alguma:
        return 3
    return 0 if novas else 2


if __name__ == "__main__":
    raise SystemExit(main())
