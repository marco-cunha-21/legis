#!/usr/bin/env python3
"""Mede a atribuição por voz (Fase 4) contra a R2, pareada com a atribuição só pelo rito (Fase 1).

Não publica: imprime JSON e para. Nada da atribuição por voz entra no site
antes de a medição ser lida por uma pessoa.

Não calibra nada: `TOLERANCIA_S` fica no padrão. Há uma só sessão rotulada,
e ajustar um limiar nela para depois reportar nela mediria o ajuste contra ele
mesmo. `varrer_tolerancia` entra no relatório como faixa observada, marcada
como "não é escolha", porque a varredura mostra que o resultado não é estável
nela.

Não compara com número de documento: a Fase 1 é re-rodada aqui, na mesma
transcrição e no mesmo commit, e as duas vão lado a lado. A linha de base se
move a cada conserto de resolução de nome, e comparar contra um número escrito
compararia com um estado que não existe mais.

Códigos de saída:

    0  mediu as duas
    3  não conseguiu medir (portão do modelo fechado, modelo ausente, áudio ausente)

Resultado ruim é resultado e vai no JSON; o 3 é só para "não consegui olhar".
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# A janela rotulada da R2 de Itaperuna. Não é escolha livre: é o recorte que
# tem rótulo humano de falante, lido da placa no vídeo.
SESSAO = "TM1KSh7XQ9Y"
CIDADE = "itaperuna"
DATA_SESSAO = "2026-05-28"
TRANSCRICAO = "TM1KSh7XQ9Y_large-v3_627-1466_hotwords.json"
REFERENCIA = "TM1KSh7XQ9Y_627.txt"


def falhou(motivo: str, **extra) -> int:
    saida = {
        "quando": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "mediu": False,
        "motivo": motivo,
    }
    saida.update(extra)
    print(json.dumps(saida, ensure_ascii=False))
    return 3


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dispositivo", default="mps")
    ap.add_argument("--varrer", action="store_true",
                    help="inclui a faixa de tolerância observada (lento)")
    a = ap.parse_args(argv)

    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    try:
        from legis.avaliacao_atribuicao import janelas_da_referencia, pontuar
        from legis.cadastro import Cadastro
        from legis.diarizacao import (
            TOLERANCIA_S,
            atribuir_por_voz,
            carregar_pipeline,
            diarizar,
            impressoes_gravaveis,
            nomear_clusters,
            verificar_credencial,
        )
        from legis.procedencia import atribuir
    except ImportError as e:
        # O bloco acima importa duas coisas de naturezas diferentes: o núcleo
        # (cadastro, procedência, avaliação: pydantic, PyYAML) e o extra de
        # diarização (torch, pyannote, faster-whisper). Um `except` só não
        # distingue, e dizer "falta o extra de diarização" quando o que falta é
        # pydantic manda o leitor consertar a coisa errada: o diagnóstico certo
        # ali é "este interpretador não é o do projeto".
        #
        # A mensagem distingue os casos para que ninguém suponha a causa: o
        # nome do módulo ausente está na exceção.
        faltou = getattr(e, "name", None) or ""
        raiz_mod = faltou.split(".")[0]
        EXTRA_DIARIZACAO = {"torch", "torchaudio", "pyannote",
                            "faster_whisper", "ctranslate2", "speechbrain"}
        NUCLEO = {"pydantic", "yaml", "pypdf", "jiwer", "num2words"}
        if raiz_mod in EXTRA_DIARIZACAO:
            nota = ("extra de diarização não instalado neste interpretador. "
                    "Esperado em máquina sem o extra; não é defeito.")
        elif raiz_mod in NUCLEO:
            nota = ("falta dependência de NÚCLEO, não o extra de diarização: "
                    "este interpretador não é o do projeto. "
                    "Rodar com o .venv do repositório.")
        else:
            nota = ("módulo ausente não classificado — não suponha a causa, "
                    "olhe o campo modulo_ausente.")
        return falhou(f"biblioteca ausente: {type(e).__name__}: {str(e)[:160]}",
                      modulo_ausente=faltou or None, nota=nota)

    # --- eixo 1: a credencial, antes de qualquer tentativa -----------------
    try:
        cred = verificar_credencial()
    except Exception as e:
        return falhou(f"verificar_credencial falhou: {str(e)[:160]}")
    if not cred.get("pronto"):
        return falhou("portão fechado", credencial=cred,
                      nota=("falta aceite de formulário por repositório. "
                            "Não é contornável e não é para ser tentado."))

    # --- eixo 2: os insumos existem ----------------------------------------
    raiz = Path(__file__).resolve().parents[2]
    audio = raiz / "dados" / CIDADE / "originais" / f"{SESSAO}.webm"
    transcricao = raiz / "dados" / CIDADE / "transcricoes" / TRANSCRICAO
    referencia = raiz / "dados" / CIDADE / "referencia" / REFERENCIA
    for p, nome in ((audio, "áudio"), (transcricao, "transcrição"),
                    (referencia, "referência")):
        if not p.exists():
            return falhou(f"{nome} ausente: {p.name}")

    cad = Cadastro.carregar(raiz / "dados" / "cidades" / f"{CIDADE}.yaml")
    segmentos = json.loads(transcricao.read_text(encoding="utf-8"))
    if isinstance(segmentos, dict):
        segmentos = segmentos.get("segmentos") or segmentos.get("segments") or []
    if not segmentos:
        return falhou("transcrição sem segmentos")

    # --- eixo 3: instanciar e diarizar -------------------------------------
    try:
        pipe = carregar_pipeline(a.dispositivo)
    except Exception as e:
        return falhou(f"pipeline não instanciou: {type(e).__name__}: {str(e)[:200]}",
                      credencial=cred)
    try:
        vozes = diarizar(audio, pipeline=pipe)
    except Exception as e:
        return falhou(f"diarização falhou: {type(e).__name__}: {str(e)[:200]}")
    if not vozes:
        # Diarização vazia é indistinguível de "ninguém falou" e produziria uma
        # sessão inteira `desconhecido` que PARECE resultado. É erro.
        return falhou("diarização devolveu zero turnos de voz",
                      nota="vazio aqui é erro, não 'ninguém falou'")

    # --- as duas configurações, re-rodadas no mesmo commit ----------------
    por_voz = atribuir_por_voz(cad, vozes, segmentos, DATA_SESSAO)
    fase1 = atribuir(cad, segmentos, DATA_SESSAO)

    janelas = janelas_da_referencia(cad, referencia, DATA_SESSAO)
    # Presença: NÃO HÁ LISTA para 28/05, e por isso `None`.
    #
    # Presença é `None`, e não uma lista tirada das janelas: lista vazia seria
    # lida por `pontuar` como "ninguém estava presente" e contaria toda
    # atribuição nomeada como tipo 2. "Quem aparece na referência" também não
    # serve, porque vereador presente e calado não aparece. A lista lida na R1
    # é a ata de 26/05, não a chamada de 28/05.
    presentes = None

    r_voz = pontuar(por_voz, janelas, presentes=presentes)
    r_um = pontuar(fase1, janelas, presentes=presentes)

    nomeacoes, nao_eventos = nomear_clusters(cad, vozes, segmentos, DATA_SESSAO)
    impressoes = impressoes_gravaveis(nomeacoes)

    def placar(r) -> dict:
        return {
            "palavras_referencia": r.palavras_referencia,
            "certas": r.certas,
            "tipo_1": r.tipo_1,
            "tipo_2": r.tipo_2,
            "desconhecido": r.desconhecido,
            "cobertura": r.cobertura,
            "precisao": r.precisao,
        }

    saida = {
        "quando": agora,
        "mediu": True,
        "publicou": False,
        "sessao": SESSAO,
        "transcricao": TRANSCRICAO,
        "tolerancia_s": TOLERANCIA_S,
        "tolerancia_calibrada": False,
        "turnos_de_voz": len(vozes),
        "agrupamentos": len({v.cluster for v in vozes}),
        "fase_4_por_voz": placar(r_voz),
        "fase_1_re_rodada": placar(r_um),
        "nao_eventos": len(nao_eventos),
        "impressoes_gravaveis": len(impressoes),
        "nomeacoes_em_conflito": sum(1 for n in nomeacoes.values() if n.conflito),
        "nota": ("As duas linhas foram re-rodadas neste commit, sobre a mesma "
                 "transcrição. Não comparar com número de documento. "
                 "Nada disto foi publicado."),
    }

    if a.varrer:
        from legis.diarizacao import varrer_tolerancia
        try:
            saida["faixa_de_tolerancia_observada"] = varrer_tolerancia(
                cad, vozes, segmentos, DATA_SESSAO)
            saida["faixa_nao_e_escolha"] = (
                "Existe UMA sessão rotulada no projeto. Escolher a tolerância "
                "que dá o melhor número aqui e reportar aqui é vazamento de "
                "padrão-ouro. A faixa é observação, não calibração.")
        except Exception as e:
            saida["faixa_de_tolerancia_observada"] = f"falhou: {str(e)[:120]}"

    print(json.dumps(saida, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
