#!/usr/bin/env python3
"""Compara o cadastro de cada cidade com os vereadores que o SAPL dela declara.

Para cada `dados/cidades/*.yaml` com a chave `sapl:` preenchida:
  1. lê mandatos e parlamentares da API pública do SAPL (robots.txt e
     intervalo de 60 s respeitados, por `legis/sapl.py`);
  2. guarda o que leu em `dados/<cidade>/sapl/vereadores-<data>.json`, com a
     URL de origem de cada registro;
  3. classifica cada vereador contra o cadastro (`comparar_com_cadastro`).

Não altera nenhum YAML. O relatório diz onde o cadastro diverge da câmara; a
correção, com procedência, fica para uma pessoa.

Saída: uma linha JSON por execução. Código 0 = mediu todas; 3 = alguma cidade
não pôde ser medida (o JSON diz qual e por quê). Conflito entre cadastro e SAPL
não muda o código, porque é resultado e não falha de medida, mas aparece em
`conflitos`: é o único estado que traz risco de erro do tipo 1.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from dataclasses import asdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from legis.cadastro import Cadastro  # noqa: E402
from legis.sapl import (ClienteSapl, ErroSapl, ProibidoPorRobots,  # noqa: E402
                      comparar_com_cadastro, vereadores_em)


def medir_cidade(caminho: Path, data: dt.date, cliente_de=ClienteSapl) -> dict:
    cad = Cadastro.carregar(caminho)
    base = cad.config.sapl
    nome = caminho.stem
    try:
        cli = cliente_de(base)
        vs = vereadores_em(cli, data)
    except ProibidoPorRobots as e:
        return {"cidade": nome, "mediu": False, "motivo": "robots_proibe",
                "detalhe": str(e)[:200]}
    except ErroSapl as e:
        return {"cidade": nome, "mediu": False, "motivo": "nao_consegui_olhar",
                "detalhe": str(e)[:200]}

    destino = RAIZ / "dados" / nome / "sapl" / f"vereadores-{data}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".json.parcial")
    tmp.write_text(json.dumps([asdict(v) for v in vs], ensure_ascii=False,
                              indent=1, default=str), encoding="utf-8")
    tmp.replace(destino)

    rel = comparar_com_cadastro(cad, vs, data)
    contagem: dict[str, int] = {}
    for r in rel:
        contagem[r["estado"]] = contagem.get(r["estado"], 0) + 1
    return {
        "cidade": nome, "mediu": True, "base": base,
        "vereadores_vigentes": len(vs), "requisicoes": cli.requisicoes,
        "estados": contagem,
        "conflitos": [r for r in rel if r["estado"] == "CONFLITO"],
        "apelidos_ausentes": [r["nome_parlamentar"] for r in rel
                              if r["estado"] == "apelido_ausente"],
        "fora_do_cadastro": [f'{r["nome_parlamentar"]} ({r["nome_completo"]})'
                             for r in rel if r["estado"] == "fora_do_cadastro"],
        "arquivo": str(destino.relative_to(RAIZ)),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=dt.date.today().isoformat())
    ap.add_argument("--cidade", help="só esta (nome do YAML, sem extensão)")
    a = ap.parse_args(argv)
    data = dt.date.fromisoformat(a.data)

    alvos = []
    for y in sorted((RAIZ / "dados" / "cidades").glob("*.yaml")):
        if a.cidade and y.stem != a.cidade:
            continue
        if Cadastro.carregar(y).config.sapl:
            alvos.append(y)
    if not alvos:
        print(json.dumps({"mediu": False, "motivo": "nenhuma cidade com sapl:"},
                         ensure_ascii=False))
        return 3

    res = [medir_cidade(y, data) for y in alvos]
    print(json.dumps({"quando": dt.datetime.now(dt.timezone.utc).isoformat(
        timespec="seconds"), "data": str(data), "cidades": res},
        ensure_ascii=False, default=str))
    return 0 if all(r["mediu"] for r in res) else 3


if __name__ == "__main__":
    raise SystemExit(main())
