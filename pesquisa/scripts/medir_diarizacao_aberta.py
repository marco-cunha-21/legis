#!/usr/bin/env python3
"""Mede a diarização aberta contra a R2, pelo protocolo pré-registrado.

    calibrar            R1 -> limiar (EER). NÃO abre a R2: o caminho dela nem
                        é construído neste subcomando.
    medir --limiar X    R2 -> Fase 1 re-rodada, diarização aberta com o limiar
                        congelado, teto (diarização perfeita), e a faixa
                        observada do limiar, marcada como não-escolha.

Protocolo: pesquisa/protocolos/diarizacao-aberta.md (no commit que pré-registrou o protocolo, escrito antes
de qualquer número). Saída: JSON. Código 0 mediu; 3 não conseguiu medir.
Nada é publicado.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

SESSAO = "TM1KSh7XQ9Y"
CIDADE = "itaperuna"
DATA = "2026-05-28"
AUDIO = RAIZ / "dados" / CIDADE / "originais" / f"{SESSAO}.webm"
DEV = {
    "referencia": RAIZ / "dados" / CIDADE / "referencia" / f"{SESSAO}_0.txt",
    "transcricao": RAIZ / "dados" / CIDADE / "transcricoes"
                   / f"{SESSAO}_large-v3_0-532_hotwords.json",
}


def _teste():
    # Função, não constante de módulo: o subcomando `calibrar` nunca a chama,
    # então o caminho da R2 nem existe enquanto se calibra.
    return {
        "referencia": RAIZ / "dados" / CIDADE / "referencia" / f"{SESSAO}_627.txt",
        "transcricao": RAIZ / "dados" / CIDADE / "transcricoes"
                       / f"{SESSAO}_large-v3_627-1466_hotwords.json",
    }


def _agora():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def falhou(motivo, **extra):
    print(json.dumps({"quando": _agora(), "mediu": False, "motivo": motivo,
                      **extra}, ensure_ascii=False))
    return 3


def _segmentos(caminho):
    d = json.loads(Path(caminho).read_text(encoding="utf-8"))
    s = d.get("segmentos") if isinstance(d, dict) else d
    if not s:
        raise SystemExit(falhou(f"transcrição sem segmentos: {caminho.name}"))
    return s


def _codificador():
    try:
        from resemblyzer import VoiceEncoder
    except ImportError as e:
        raise SystemExit(falhou(
            f"Resemblyzer ausente: {e}",
            nota=("pip install --no-deps resemblyzer webrtcvad-wheels librosa "
                  "(o pacote declara 'typing' e 'webrtcvad', que não "
                  "compilam no Python >= 3.11)")))
    return VoiceEncoder("cpu", verbose=False)


def _falante_por_segmento(segs, janelas):
    """Ponto médio do segmento -> `esperado` da janela que o contém."""
    out = []
    for s in segs:
        meio = (float(s["inicio"]) + float(s["fim"])) / 2
        alvo = None
        for j in janelas:
            if j.inicio_s <= meio < j.fim_s:
                alvo = j.esperado
                break
        out.append(alvo)
    return out


def calibrar(_args):
    from legis.cadastro import Cadastro
    from legis.avaliacao_atribuicao import janelas_da_referencia
    from legis.diarizacao_aberta import (calibrar_limiar_eer, carregar_audio,
                                       vetores_por_segmento)

    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / f"{CIDADE}.yaml")
    segs = _segmentos(DEV["transcricao"])
    janelas = janelas_da_referencia(cad, DEV["referencia"], DATA)
    wav = carregar_audio(AUDIO)
    vet = vetores_por_segmento(wav, segs, _codificador())
    fal = _falante_por_segmento(segs, janelas)
    c = calibrar_limiar_eer(vet, fal)
    usados = sum(1 for v, f in zip(vet, fal) if v is not None and f is not None)
    print(json.dumps({
        "quando": _agora(), "mediu": True, "material": "R1 (desenvolvimento)",
        "segmentos": len(segs), "segmentos_na_calibracao": usados,
        "por_falante": {k: fal.count(k) for k in sorted({f for f in fal if f})},
        "limiar": round(c.limiar, 6),
        "taxa_erro_igual": round(c.taxa_erro_igual, 4),
        "faixa_sem_erro": c.faixa_sem_erro,
        "pares_mesma_voz": c.pares_mesma_voz,
        "pares_vozes_diferentes": c.pares_vozes_diferentes,
        "falantes": c.falantes,
        "nota": "Congelar este limiar num commit ANTES de rodar `medir`.",
    }, ensure_ascii=False, default=float))
    return 0


def _placar(r):
    return {"palavras_referencia": r.palavras_referencia, "certas": r.certas,
            "tipo_1": r.tipo_1, "tipo_2": r.tipo_2,
            "desconhecido": r.desconhecido,
            "cobertura": round(r.cobertura, 4) if r.cobertura is not None else None,
            "precisao": round(r.precisao, 4) if r.precisao is not None else None}


def medir(args, material=None, rotulo="R2 (teste) — lida UMA vez, pelo protocolo pré-registrado"):
    from legis.cadastro import Cadastro
    from legis.avaliacao_atribuicao import (comparar, janelas_da_referencia,
                                          pontuar, pontuar_por_segmento,
                                          recorte)
    from legis.diarizacao import (TurnoDeVoz, atribuir_por_voz,
                                nomear_clusters)
    from legis.diarizacao_aberta import (agrupar, carregar_audio, turnos,
                                       vetores_por_segmento)
    from legis.procedencia import atribuir

    teste = material if material is not None else _teste()
    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / f"{CIDADE}.yaml")
    segs = _segmentos(teste["transcricao"])
    janelas = janelas_da_referencia(cad, teste["referencia"], DATA)
    wav = carregar_audio(AUDIO)
    vet = vetores_por_segmento(wav, segs, _codificador())

    presentes = None  # protocolo: não há lista de 28/05 (a da R1 é de 26/05)
    presidencia = json.loads((Path(__file__).resolve().parents[2] / "dados" / "cidades" / "itaperuna-pesquisa.json").read_text(encoding="utf-8"))["presidencia_r2"]

    from legis.diarizacao import CRITERIOS

    def rodar(limiar, criterio):
        vozes = turnos(segs, agrupar(vet, limiar))
        a = atribuir_por_voz(cad, vozes, segs, DATA, criterio=criterio)
        nom, nao_ev = nomear_clusters(cad, vozes, segs, DATA, criterio=criterio)
        return vozes, a, nom, nao_ev

    a_f1 = atribuir(cad, segs, DATA)
    r_f1 = pontuar(a_f1, janelas, presentes=presentes)

    # TETO: diarização perfeita derivada da própria referência. Não é medição
    # do diarizador: é o limite do desenho, para separar "a inversão
    # resolve?" de "o diarizador é bom o bastante?".
    fal = _falante_por_segmento(segs, janelas)
    rot_perf = [f"REF_{f}" if f else f"SEMREF_{i:03d}" for i, f in enumerate(fal)]
    vozes_perf = turnos(segs, rot_perf)

    por_criterio = {}
    for crit in CRITERIOS:
        vozes, a_voz, nom, nao_ev = rodar(args.limiar, crit)
        r_voz = pontuar(a_voz, janelas, presentes=presentes)
        r_teto = pontuar(atribuir_por_voz(cad, vozes_perf, segs, DATA, criterio=crit),
                         janelas, presentes=presentes)
        faixa = []
        for t in (0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50):
            vz_t, a_t, _, _ = rodar(t, crit)
            r_t = pontuar(a_t, janelas, presentes=presentes)
            faixa.append({"limiar": t,
                          "agrupamentos": len({v.cluster for v in vz_t if v.cluster.startswith("VOZ_")}),
                          "tipo_1": r_t.tipo_1, "certas": r_t.certas,
                          "desconhecido": r_t.desconhecido})
        a_teto_c = atribuir_por_voz(cad, vozes_perf, segs, DATA, criterio=crit)
        por_criterio[crit] = {
            "regua_por_segmento": {
                "aberta": pontuar_por_segmento(a_voz, janelas),
                "teto": pontuar_por_segmento(a_teto_c, janelas),
                "fase_1": pontuar_por_segmento(a_f1, janelas)},
            "nomeacoes": {k: {"vereador": x.vereador_id, "apoios": x.apoios,
                              "conflito": x.conflito} for k, x in nom.items()},
            "nao_eventos": len(nao_ev),
            "diarizacao_aberta": _placar(r_voz),
            "teto_diarizacao_perfeita": _placar(r_teto),
            "presidencia_aberta": _placar(recorte(r_voz, [presidencia])),
            "mcnemar_aberta_vs_fase1": comparar(r_voz, r_f1, "aberta", "fase1"),
            "faixa_observada_do_limiar": faixa,
        }

    print(json.dumps({
        "quando": _agora(), "mediu": True, "publicou": False,
        "material": rotulo,
        "limiar_congelado": args.limiar,
        "turnos_de_voz": len(turnos(segs, agrupar(vet, args.limiar))),
        "agrupamentos": len({v.cluster for v in turnos(segs, agrupar(vet, args.limiar)) if v.cluster.startswith("VOZ_")}),
        "curtos": sum(1 for v in vet if v is None),
        "fase_1_re_rodada": _placar(r_f1),
        "presidencia_fase_1": _placar(recorte(r_f1, [presidencia])),
        "por_criterio": por_criterio,
        "faixa_nao_e_escolha": ("O limiar congelado veio da R1. Se o "
                                "resultado só fica bom noutro ponto da faixa, "
                                "isso é fracasso do congelado, não sucesso do "
                                "outro."),
        "tipo_2_nota": "None: não há lista de presença de 28/05.",
    }, ensure_ascii=False, default=str))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("calibrar")
    m = sub.add_parser("medir")
    m.add_argument("--limiar", type=float, required=True)
    d = sub.add_parser("dev", help="o pipeline inteiro na R1 — checagem antes de gastar a R2")
    d.add_argument("--limiar", type=float, required=True)
    a = ap.parse_args(argv)
    for p in (AUDIO,):
        if not p.exists():
            return falhou(f"insumo ausente: {p.name}")
    if a.cmd == "calibrar":
        return calibrar(a)
    if a.cmd == "dev":
        return medir(a, material=DEV, rotulo="R1 (desenvolvimento) — checagem, NÃO resultado")
    return medir(a)


if __name__ == "__main__":
    raise SystemExit(main())
