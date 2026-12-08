#!/usr/bin/env python3
"""Gera o índice do dataset legis-asr-senado a partir dos dados do benchmark.

Uso:
    python scripts/gerar_asr_senado.py PASTA_SENADO DESTINO
    python scripts/gerar_asr_senado.py PASTA_SENADO DESTINO --com-texto --aprovacao "TEXTO"

PASTA_SENADO tem `sessoes/*.json` (um por quarto: link do áudio baixado,
sha256 e tamanho do arquivo original), `referencia/*.json` (o trecho das notas
taquigráficas do quarto, com início, fim e link para a fonte) e
`benchmark.json` (contagens de erro por quarto e configuração).

O áudio não entra no dataset: só o link oficial, o sha256 e o tamanho do
arquivo que foi medido, e os tempos de início e fim. Quem baixa o áudio pelo
link confere o sha256.

O texto das notas taquigráficas só entra com `--com-texto`, que exige
`--aprovacao`: as notas são fala pública, mas citam particulares, e o texto
espera a mesma revisão de dado pessoal do resto do acervo. Sem `--com-texto`,
cada quarto leva o link da nota oficial e o sha256 do texto usado como
referência, para quem refizer a medida conferir que tem o mesmo texto.

As contagens de erro por quarto (`data/resultados.parquet`) só saem com
`--com-resultados`: elas são de uma medição que ainda não está entre os
resultados congelados do repositório do código, e um número publicado aqui tem
de bater com um arquivo de lá.

Saídas em DESTINO: data/quartos.parquet (e data/resultados.parquet),
manifesto.json e SHA256SUMS. Requer pyarrow.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

CONFIGURACOES = ("semprompt", "hotwords")
CAMPOS_ERRO = ("palavras_referencia", "substituicoes", "remocoes", "insercoes", "nomes_na_referencia", "nomes_acertados")


class Recusa(Exception):
    pass


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


PUBLICADO = Path(__file__).resolve().parents[2] / "pesquisa" / "resultados" / "senado" / "benchmark.json"


def _entrada_benchmark(arq: Path) -> dict:
    """O sha256 só vale se for o do arquivo publicado; senão a entrada diz que é uma cópia não publicada."""
    h = sha256_bytes(arq.read_bytes())
    if PUBLICADO.exists() and sha256_bytes(PUBLICADO.read_bytes()) == h:
        return {"sha256": h, "publicado_em": "pesquisa/resultados/senado/benchmark.json"}
    return {"sha256": None, "nota": "não publicada: cópia de trabalho do benchmark, com textos; o publicado em "
                                    "pesquisa/resultados/senado/benchmark.json é outro arquivo e não serve para conferir este"}


def _ler(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def quartos(pasta: Path, com_texto: bool) -> list[dict]:
    linhas = []
    for p in sorted((pasta / "referencia").glob("*.json")):
        r = _ler(p)
        q = p.stem
        s_arq = pasta / "sessoes" / f"{q}.json"
        if not s_arq.is_file():
            raise Recusa(f"{q}: referência sem sessoes/{q}.json")
        orig = _ler(s_arq).get("original") or {}
        if not orig.get("sha256"):
            raise Recusa(f"{q}: sem sha256 do áudio original")
        texto = r.get("texto") or ""
        linha = {
            "quarto": q, "sessao_codigo": str(r.get("sessao_codigo")), "sessao_descricao": r.get("sessao_descricao"),
            "sequencia": int(r["sequencia"]) if str(r.get("sequencia", "")).isdigit() else None,
            "inicio": r.get("inicio"), "fim": r.get("fim"),
            "audio_url": r.get("link_audio"), "audio_url_arquivo": orig.get("url_baixada"),
            "audio_sha256": orig["sha256"], "audio_bytes": orig.get("filesize"),
            "notas_url": r.get("fonte"), "referencia_palavras": int(r["palavras"]) if str(r.get("palavras", "")).isdigit() else None,
            "referencia_sha256": sha256_bytes(texto.encode("utf-8")),
        }
        if com_texto:
            linha["referencia_texto"] = texto
        linhas.append(linha)
    if not linhas:
        raise Recusa("nenhum referencia/*.json na pasta")
    return linhas


def resultados(pasta: Path) -> tuple[list[dict], dict]:
    b = _ler(pasta / "benchmark.json")
    linhas = []
    for q in b["quartos"]:
        for cfg in CONFIGURACOES:
            r = q.get(cfg)
            if not r or r.get("audio_sem_taquigrafia"):
                continue
            linhas.append({"quarto": q["quarto"], "configuracao": cfg, **{k: r.get(k) for k in CAMPOS_ERRO},
                           "wer": r.get("wer")})
    return linhas, {"medido_em": b.get("medido_em"), "modelo": b.get("modelo")}


ESQ_QUARTOS = [("quarto", "string"), ("sessao_codigo", "string"), ("sessao_descricao", "string"),
               ("sequencia", "int64"), ("inicio", "string"), ("fim", "string"), ("audio_url", "string"),
               ("audio_url_arquivo", "string"), ("audio_sha256", "string"), ("audio_bytes", "int64"),
               ("notas_url", "string"), ("referencia_palavras", "int64"), ("referencia_sha256", "string")]
ESQ_RESULTADOS = [("quarto", "string"), ("configuracao", "string"), *[(k, "int64") for k in CAMPOS_ERRO],
                  ("wer", "float64")]


def _gravar(linhas, esquema, destino: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq
    sch = pa.schema([(n, pa.string() if t == "string" else getattr(pa, t)()) for n, t in esquema])
    pq.write_table(pa.Table.from_pylist(linhas, schema=sch), destino, compression="zstd")


def gerar(pasta: Path, destino: Path, com_texto: bool, aprovacao: str | None, com_resultados: bool = False) -> dict:
    qs = quartos(pasta, com_texto)
    rs, origem = resultados(pasta)
    (destino / "data").mkdir(parents=True, exist_ok=True)
    esq_q = ESQ_QUARTOS + ([("referencia_texto", "string")] if com_texto else [])
    saidas = []
    tabelas = [("quartos", qs, esq_q)] + ([("resultados", rs, ESQ_RESULTADOS)] if com_resultados else [])
    for nome, linhas, esq in tabelas:
        arq = destino / "data" / f"{nome}.parquet"
        _gravar(linhas, esq, arq)
        saidas.append({"arquivo": f"data/{nome}.parquet", "linhas": len(linhas), "bytes": arq.stat().st_size,
                       "sha256": sha256_bytes(arq.read_bytes())})
    m = {"dataset": "legis-asr-senado", "com_texto": com_texto, "aprovacao": aprovacao, "licenca": "CC BY 4.0 (índice e contagens)",
         "audio": "não incluído: só link oficial, sha256, tamanho e tempos",
         "medicao": origem if com_resultados else None,
         "entradas": {"benchmark.json": _entrada_benchmark(pasta / "benchmark.json"), "quartos": len(qs)},
         "saidas": saidas}
    (destino / "manifesto.json").write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    linhas = [f"{s['sha256']}  {s['arquivo']}" for s in saidas]
    linhas.append(f"{sha256_bytes((destino / 'manifesto.json').read_bytes())}  manifesto.json")
    (destino / "SHA256SUMS").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pasta", type=Path)
    ap.add_argument("destino", type=Path)
    ap.add_argument("--com-texto", action="store_true", help="inclui o texto das notas; exige --aprovacao")
    ap.add_argument("--aprovacao", help="qual aprovação da revisão de dado pessoal autoriza o texto")
    ap.add_argument("--com-resultados", action="store_true", help="inclui as contagens de erro por quarto")
    a = ap.parse_args(argv)
    if a.com_texto and not a.aprovacao:
        ap.error("--com-texto exige --aprovacao")
    try:
        m = gerar(a.pasta, a.destino, a.com_texto, a.aprovacao, a.com_resultados)
    except Recusa as e:
        print(f"recusado: {e}", file=sys.stderr)
        return 1
    for s in m["saidas"]:
        print(f"{s['arquivo']}: {s['linhas']} linhas, sha256 {s['sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
