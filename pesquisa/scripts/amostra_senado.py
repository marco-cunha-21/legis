#!/usr/bin/env python3
"""Escolhe e baixa a amostra ampliada de sessões deliberativas do benchmark do Senado.

A regra está em `legis/amostra_senado.py`. Dois modos, retomáveis e com
orçamento de tempo:

  escolher   examina as sessões do arquivo local de discursos na ordem do
             sorteio (semente fixa), fica com as deliberativas que têm quartos
             com fala suficiente, sorteia os quartos (semente = código da
             sessão, como `benchmark_senado.py coletar`) e grava tudo no
             manifesto `dados/senado/amostra-deliberativas.json`. Não baixa
             áudio nem escreve referência.
  baixar     para cada quarto escolhido, baixa o áudio oficial e escreve a
             referência em `dados/senado/referencia/`
             (`benchmark_senado.baixar_quarto`, idempotente). A referência só
             aparece junto com o áudio.

Depois, a transcrição e a medida são as de sempre (`python -m legis.asr` e
`benchmark_senado.py medir`).

Excluídas: sessões já no benchmark, no desenvolvimento do rito, nos blocos de
atribuição e as 9 do experimento 2b (`pesquisa/protocolos/pergunta-e-hipoteses.md`).

Rede: só legis.senado.leg.br, pelos clientes de `legis/senado.py` e
`legis/benchmark_senado.py`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import sys
import time
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis import amostra_senado as am  # noqa: E402
from legis import benchmark_senado as bs  # noqa: E402

DISCURSOS = RAIZ / "dados" / "congresso" / "senado" / "sf_discursos.jsonl"
MANIFESTO = RAIZ / "dados" / "senado" / "amostra-deliberativas.json"
SEMENTE = 20261111
# experimento 2b (pesquisa/protocolos/pergunta-e-hipoteses.md): já usadas como amostra às cegas
SESSOES_2B = {"552089", "586335", "574665", "575392", "574592", "588590", "583371", "587381", "586477"}


def excluidas(raiz: Path = RAIZ) -> set[str]:
    s = set(SESSOES_2B)
    for f in (raiz / "dados" / "senado" / "referencia").glob("q*.json"):
        s.add(str(json.loads(f.read_text(encoding="utf-8")).get("sessao_codigo")))
    for f in (raiz / "dados" / "senado" / "dev-rito").glob("notas-*.json"):
        s.add(f.stem.removeprefix("notas-"))
    blocos = raiz / "dados" / "senado" / "referencia-blocos"
    if blocos.exists():
        s |= {d.name for d in blocos.iterdir() if d.is_dir()}
    return s


def candidatas() -> list[str]:
    vistas = set()
    for linha in DISCURSOS.open(encoding="utf-8"):
        s = str(json.loads(linha)["registro"].get("sessao") or "")
        if s:
            vistas.add(s)
    return sorted(vistas)


def _carregar() -> dict | None:
    return json.loads(MANIFESTO.read_text(encoding="utf-8")) if MANIFESTO.exists() else None


def _gravar(m: dict) -> None:
    MANIFESTO.parent.mkdir(parents=True, exist_ok=True)
    MANIFESTO.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


def escolher(args) -> int:
    from legis.sapl import ErroSapl
    from legis.senado import _get, cliente_senado
    m = _carregar()
    if m is None:
        excl = excluidas()
        m = {
            "pre_registro": {
                "escrito_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "semente": args.semente,
                "meta_sessoes_novas": args.sessoes,
                "quartos_por_sessao": args.por_sessao,
                "criterio": ("sessão deliberativa (nunca 'Não Deliberativa'), fora das excluídas, "
                             f"com pelo menos {args.por_sessao} quartos de >= {bs.MIN_PALAVRAS} palavras; "
                             "quartos sorteados com semente = código da sessão"),
                "excluidas": sorted(excl),
            },
            "ordem": am.ordem_de_sorteio(candidatas(), excl, args.semente),
            "examinadas": {},
            "escolhidas": {},
        }
        _gravar(m)
    elif m["pre_registro"]["semente"] != args.semente:
        print(json.dumps({"erro": "manifesto existente com outra semente; a amostra não muda no meio"}))
        return 2
    cli = cliente_senado()
    rel: Counter = Counter()
    fim = time.monotonic() + args.minutos * 60
    meta = m["pre_registro"]["meta_sessoes_novas"]
    k = m["pre_registro"]["quartos_por_sessao"]
    for sessao in m["ordem"]:
        if len(m["escolhidas"]) >= meta or time.monotonic() >= fim:
            break
        if sessao in m["examinadas"]:
            continue
        try:
            notas = _get(cli, f"dadosabertos/taquigrafia/notas/sessao/{sessao}", rel)
        except ErroSapl as e:
            m["examinadas"][sessao] = {"resultado": "erro", "erro": str(e)[:200]}
            _gravar(m)
            continue
        qs = bs.quartos_da_sessao(notas)
        desc = qs[0]["sessao_descricao"] if qs else ""
        if not qs:
            res = "sem quartos com texto e áudio"
        elif not am.e_deliberativa(desc):
            res = "não deliberativa"
        else:
            escolhidos = bs.amostrar(qs, k, semente=int(sessao))
            if len(escolhidos) < k:
                res = f"só {len(escolhidos)} quartos com fala"
            else:
                res = "escolhida"
                m["escolhidas"][sessao] = {"descricao": desc, "quartos": escolhidos}
        m["examinadas"][sessao] = {"resultado": res, "descricao": desc}
        _gravar(m)
    print(json.dumps({"escolhidas": len(m["escolhidas"]), "meta": meta,
                      "examinadas": len(m["examinadas"]), "requisicoes": dict(rel)}, ensure_ascii=False))
    return 0 if len(m["escolhidas"]) >= meta else 1


def baixar(args) -> int:
    from legis.armazenamento import Armazem, ErroArmazenamento
    m = _carregar()
    if not m:
        print(json.dumps({"erro": "sem manifesto; rode escolher antes"}))
        return 2
    arm = Armazem(bs.CASA)
    fim = time.monotonic() + args.minutos * 60
    feitos, falhas, pendentes = [], [], 0
    for sessao, e in m["escolhidas"].items():
        for q in e["quartos"]:
            sid = bs.sessao_id(q)
            ref = RAIZ / bs.RAIZ_REF / f"{sid}.json"
            if ref.exists() and arm.existe_sessao(sid) and arm.carregar_sessao(sid).get("original"):
                continue
            if time.monotonic() >= fim:
                pendentes += 1
                continue
            try:
                reg = bs.baixar_quarto(q)
                feitos.append({"quarto": sid, "bytes": reg["original"]["filesize"],
                               "sha256": reg["original"]["sha256"]})
            except (ErroArmazenamento, OSError, http.client.HTTPException) as ex:
                falhas.append({"quarto": sid, "erro": str(ex)[:200]})
                pendentes += 1
            time.sleep(bs.PAUSA_S)
    print(json.dumps({"baixados": len(feitos), "falhas": falhas, "pendentes": pendentes},
                     ensure_ascii=False))
    return 0 if not pendentes else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="modo", required=True)
    e = sub.add_parser("escolher")
    e.add_argument("--sessoes", type=int, default=6)
    e.add_argument("--por-sessao", type=int, default=4)
    e.add_argument("--semente", type=int, default=SEMENTE)
    e.add_argument("--minutos", type=float, default=2.0)
    b = sub.add_parser("baixar")
    b.add_argument("--minutos", type=float, default=2.0)
    a = ap.parse_args(argv)
    return {"escolher": escolher, "baixar": baixar}[a.modo](a)


if __name__ == "__main__":
    sys.exit(main())
