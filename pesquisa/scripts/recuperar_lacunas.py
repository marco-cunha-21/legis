#!/usr/bin/env python3
"""Aplica a recuperação de lacunas a uma transcrição que já existe.

Uso: pesquisa/scripts/recuperar_lacunas.py <casa> <sessao_id> [--vies hotwords] [--modelo large-v3]

Lê `<sessao_id>_<modelo>_<vies>.json`, mede a cobertura contra o VAD
(`legis/cobertura.py`) e escreve `<sessao_id>_<modelo>_<vies>-recuperado.json`:
os mesmos segmentos, mais os re-decodificados SEM lista de nomes nas lacunas,
cada um com `origem: "recuperado_sem_vies"`. A transcrição original não é
tocada.

Sem lacuna, o arquivo `-recuperado` sai igual ao original mais o bloco
`cobertura`, e o modelo nem é carregado. Assim a medição pareada tem as três
versões em todos os trechos.

Precisa do faster-whisper e dos pesos do modelo.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from legis import asr, cobertura  # noqa: E402
from legis.armazenamento import Armazem, agora_utc  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("casa")
    ap.add_argument("sessao_id")
    ap.add_argument("--vies", default="hotwords")
    ap.add_argument("--modelo", default=asr.MODELO_PADRAO)
    a = ap.parse_args(argv)

    arm = Armazem(a.casa)
    origem = arm.dir_transcricoes / f"{a.sessao_id}_{a.modelo}_{a.vies}.json"
    destino = arm.dir_transcricoes / f"{a.sessao_id}_{a.modelo}_{a.vies}-recuperado.json"
    if destino.exists():
        print(json.dumps({"sessao": a.sessao_id, "ja_existe": destino.name}))
        return 0
    t = json.loads(origem.read_text(encoding="utf-8"))
    if t.get("trecho"):
        print("transcrição de recorte: não suportado aqui", file=sys.stderr)
        return 2
    sinal = cobertura.carregar_audio(str(arm.garantir_wav(a.sessao_id)))
    duracao = len(sinal) / cobertura.TAXA
    fala = cobertura.fala_vad(sinal)
    cob = cobertura.resumo(fala, t["segmentos"], duracao)
    novos = []
    if cob["lacunas"]:
        from faster_whisper import WhisperModel
        m = WhisperModel(a.modelo, device=t["execucao"].get("device", "cpu"),
                         compute_type=t["execucao"].get("compute_type", "int8"))
        novos = cobertura.recuperar(m, sinal, cob["lacunas"], asr.PARAMETROS_FIXOS,
                                    limiar_logprob=asr.LIMIAR_LOGPROB,
                                    limiar_sem_fala=asr.LIMIAR_SEM_FALA)
    segs = sorted(t["segmentos"] + novos, key=lambda s: s["inicio"])
    cob["recuperados"] = len(novos)
    cob["apos_recuperacao"] = cobertura.resumo(fala, segs, duracao)
    t["segmentos"] = segs
    t["cobertura"] = cob
    t["execucao"] = {**t["execucao"], "recuperar_lacunas": True,
                     "recuperado_em": agora_utc(), "recuperado_de": origem.name}
    destino.write_text(json.dumps(t, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"sessao": a.sessao_id, "lacunas": len(cob["lacunas"]),
                      "fala_nas_lacunas_s": sum(x["fala_s"] for x in cob["lacunas"]),
                      "recuperados": len(novos),
                      "lacunas_restantes": len(cob["apos_recuperacao"]["lacunas"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
