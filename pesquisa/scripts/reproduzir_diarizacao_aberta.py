#!/usr/bin/env python3
"""Repete a medição da diarização aberta na R2 noutra máquina e compara com o resultado gravado.

O resultado saiu de uma máquina (Linux, CPU). Versão do torch, do librosa, do
ffmpeg e a ordem de soma em ponto flutuante podem mexer no agrupamento na
borda do limiar, onde a auditoria mostrou que o método é frágil. Rodar o mesmo
protocolo, com o mesmo limiar congelado, noutra máquina responde se o número
é do método ou da máquina.

Não é avaliação nova da R2: nenhum parâmetro muda, e a única saída é
"reproduziu" ou "não reproduziu".

Grava `dados/itaperuna/resultados/reproducao-<maquina>-r2.json` e não roda de
novo se o arquivo existir (apague-o para repetir).

Códigos: 0 reproduziu; 2 rodou e não reproduziu (resultado, não erro); 3 não
conseguiu rodar.
"""
from __future__ import annotations

import datetime as dt
import json
import platform
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
REFERENCIA = RAIZ / "dados" / "itaperuna" / "resultados" / "diarizacao-aberta-r2.json"
LIMIAR = "0.229172"  # congelado na emenda 1 do protocolo (pesquisa/PROVENANCE.md)


def _chave(d: dict) -> dict:
    """O que tem de bater: Fase 1 e as duas configurações abertas."""
    return {"fase_1": d["fase_1_re_rodada"],
            **{c: v["diarizacao_aberta"] for c, v in d["por_criterio"].items()},
            "agrupamentos": d["agrupamentos"], "turnos": d["turnos_de_voz"]}


def main() -> int:
    import argparse
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()
    maquina = f"{platform.system().lower()}-{platform.machine()}"
    destino = RAIZ / "dados" / "itaperuna" / "resultados" / f"reproducao-{maquina}-r2.json"
    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    def sair(cod, **c):
        out = {"quando": agora, "maquina": maquina, **c}
        print(json.dumps(out, ensure_ascii=False, default=str))
        return cod

    if destino.exists():
        anterior = json.loads(destino.read_text(encoding="utf-8"))
        return sair(0 if anterior.get("reproduziu") else 2, rodou=False,
                    motivo="já reproduzido antes — apague o arquivo para repetir",
                    reproduziu=anterior.get("reproduziu"))
    if not REFERENCIA.exists():
        return sair(3, rodou=False, motivo=f"referência ausente: {REFERENCIA.name}")

    proc = subprocess.run(
        [sys.executable, str(RAIZ / "pesquisa" / "scripts" / "medir_diarizacao_aberta.py"),
         "medir", "--limiar", LIMIAR],
        capture_output=True, text=True, timeout=1800)
    linhas = [l for l in proc.stdout.splitlines() if l.strip().startswith("{")]
    if proc.returncode != 0 or not linhas:
        return sair(3, rodou=True, motivo="medição não produziu resultado",
                    codigo=proc.returncode,
                    saida=(linhas[-1] if linhas else proc.stderr[-400:]))
    novo = json.loads(linhas[-1])
    if not novo.get("mediu"):
        return sair(3, rodou=True, motivo=novo.get("motivo"), detalhe=novo)

    ref = _chave(json.loads(REFERENCIA.read_text(encoding="utf-8")))
    mac = _chave(novo)
    diferencas = {k: {"gravado": ref[k], "esta_maquina": mac.get(k)}
                  for k in ref if ref[k] != mac.get(k)}
    resultado = {"quando": agora, "maquina": maquina, "limiar": float(LIMIAR),
                 "reproduziu": not diferencas, "diferencas": diferencas,
                 "esta_maquina": mac}
    tmp = destino.with_suffix(".json.parcial")
    tmp.write_text(json.dumps(resultado, ensure_ascii=False, indent=1,
                              default=str), encoding="utf-8")
    tmp.replace(destino)
    return sair(0 if not diferencas else 2, rodou=True,
                reproduziu=not diferencas, n_diferencas=len(diferencas),
                arquivo=str(destino.relative_to(RAIZ)))


if __name__ == "__main__":
    raise SystemExit(main())
