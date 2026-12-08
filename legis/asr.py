"""Transcreve com faster-whisper e grava os parâmetros de cada execução.

O texto gravado é o que o modelo produziu, com marca de baixa confiança onde
ele hesitou; nada é limpo nem reescrito, porque a reescrita fluente de fala é
onde a invenção entra sem deixar rastro.

Cada saída registra os parâmetros exatos e o prompt usado, para que duas
execuções possam ser comparadas.
"""

from __future__ import annotations

import argparse
import json
import logging
import platform
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from legis.armazenamento import Armazem, ErroArmazenamento, agora_utc
from legis import cobertura, eco_vies
from legis.cadastro import Cadastro, contar_tokens

log = logging.getLogger(__name__)

MODELO_PADRAO = "large-v3"

# Mecanismos de viés de vocabulário. Ver pesquisa/experimentos/vies-no-decodificador/README.md: `comprompt`
# alcança só a primeira janela de 30 s neste pipeline; `hotwords` alcança todas.
VIESES = ("comprompt", "semprompt", "hotwords")

# Fronteira do "candidato a alucinação". Não descarta nada: marca, e a marca
# vira fila de revisão humana.
LIMIAR_LOGPROB = -1.0
LIMIAR_SEM_FALA = 0.6

PARAMETROS_FIXOS: dict[str, Any] = {
    "language": "pt",
    "vad_filter": True,
    "vad_parameters": {"min_silence_duration_ms": 700},
    # sem isto o modelo entra em loop de repetição em trecho longo de silêncio
    # ou de ruído de plenário, e loop vira "fala" que ninguém disse.
    "condition_on_previous_text": False,
    # necessário para casar com a diarização: o Whisper corta por
    # pausa, o pyannote por locutor, e as fronteiras não coincidem.
    "word_timestamps": True,
    "beam_size": 5,
}


def caminho_cadastro(cidade: str) -> Path:
    return Path("dados/cidades") / f"{cidade}.yaml"


def nome_saida(sessao_id: str, modelo: str, vies: str,
               inicio: float | None, duracao: float | None) -> str:
    """Nome que distingue tudo que muda o resultado.

    Modelo entra no nome: sem isso uma passada exploratória com `tiny`
    sobrescreve a medição com `large-v3` e a comparação A/B vira ficção.
    """
    partes = [sessao_id, modelo.replace("/", "-")]
    if inicio is not None:
        partes.append(f"{int(inicio)}-{int(duracao or 0)}")
    partes.append(vies)
    return "_".join(partes)


def diagnosticar_deteccao(segmentos: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """O detector de `suspeito` chegou a ter chance de disparar?

    Com o limiar fora da faixa observada, o detector não podia achar nada,
    e a fila de revisão vazia que ele produz
    não é prova de áudio limpo. Sem isto, `suspeitos: 0` é lido como alívio,
    que é exatamente o erro contra o qual `pesquisa/experimentos/vies-no-decodificador/README.md` adverte.

    `margem_*` é positiva quando nenhum segmento chegou perto de disparar; é a
    distância entre o pior caso observado e o limiar. `alcancavel` é falso
    quando os dois limiares ficaram fora do alcance dos dados.

    Os limiares não são recalibrados a partir daqui de propósito: a única
    sessão medida é a leitura de ata, o trecho acusticamente mais fácil da
    sessão, e ajustar a ela produziria um limiar calibrado no caso errado.
    Quem decide é a referência humana em debate real.
    """
    base: dict[str, Any] = {
        "limiar_logprob": LIMIAR_LOGPROB,
        "limiar_sem_fala": LIMIAR_SEM_FALA,
        "suspeitos": sum(bool(s["suspeito"]) for s in segmentos),
    }
    if not segmentos:
        return {**base, "alcancavel": False}
    pior_logprob = min(s["avg_logprob"] for s in segmentos)
    pior_sem_fala = max(s["no_speech_prob"] for s in segmentos)
    return {
        **base,
        "pior_logprob": pior_logprob,
        "pior_sem_fala": pior_sem_fala,
        "margem_logprob": round(pior_logprob - LIMIAR_LOGPROB, 4),
        "margem_sem_fala": round(LIMIAR_SEM_FALA - pior_sem_fala, 4),
        "alcancavel": bool(pior_logprob <= LIMIAR_LOGPROB
                           or pior_sem_fala >= LIMIAR_SEM_FALA),
    }


def transcrever(
    cidade: str,
    sessao_id: str,
    modelo: str = MODELO_PADRAO,
    vies: str = "hotwords",
    inicio_s: float | None = None,
    duracao_s: float | None = None,
    apenas_ids: Sequence[str] | None = None,
    device: str = "cpu",
    compute_type: str = "int8",
    cpu_threads: int = 0,
    forcar: bool = False,
    recuperar_lacunas: bool = False,
    vocab_extra: str | None = None,
    rotulo: str | None = None,
) -> dict[str, Any]:
    """Transcreve a sessão (ou um trecho) e salva o JSON canônico.

    `vies` escolhe o mecanismo de viés de vocabulário:

    - `comprompt` : `initial_prompt`. Atenção: com
      `condition_on_previous_text=False` ele só alcança a primeira janela de
      30 s (o faster-whisper zera o prompt depois de cada janela). Fica
      disponível como controle da medição A/B; não é para uso corrente, e por
      isso não é o default: o caminho de menor esforço não pode ser o
      combinado que `docs/invariantes.md` lista como proibido.
    - `semprompt` : controle da medição A/B.
    - `hotwords`  : injetado em toda janela, não sofre o reset. É o mecanismo
      que de fato vale numa sessão inteira, e é o default. A escolha é
      provisória: o McNemar contra sem viés dá p = 0,180 e ainda não paga os
      ~60% de CPU a mais. Ver `pesquisa/experimentos/vies-no-decodificador/README.md`.

    Toda transcrição registra `cobertura`: fala que o VAD ouviu e nenhum
    segmento cobre (`legis/cobertura.py`). Detectar não muda o texto.
    `recuperar_lacunas` re-decodifica cada lacuna sem lista de nomes; os
    segmentos recuperados saem com `origem: "recuperado_sem_vies"` e o arquivo
    leva `-recuperado` no nome, para não sobrescrever a passada sem recuperação.
    """
    # antes de qualquer trabalho caro: carregar cadastro, extrair wav e
    # carregar 3 GB de modelo pra só então descobrir um typo é desperdício.
    if vies not in VIESES:
        raise ErroArmazenamento(f"vies desconhecido: {vies!r}; use um de {VIESES}")

    from faster_whisper import WhisperModel, __version__ as fw_versao

    arm = Armazem(cidade)
    arm.preparar()
    cad = Cadastro.carregar(caminho_cadastro(cidade))

    if inicio_s is not None:
        audio = arm.extrair_trecho_wav(sessao_id, inicio_s, duracao_s or 600)
    else:
        audio = arm.garantir_wav(sessao_id)

    prompt = cad.gerar_initial_prompt(apenas_ids=apenas_ids) if vies == "comprompt" else None
    hotwords = cad.gerar_hotwords(apenas_ids=apenas_ids) if vies == "hotwords" else None
    if vies == "hotwords" and vocab_extra:
        # termos da própria sessão (siglas da pauta, legis/vocabulario_sessao.py)
        # vão na frente: o faster-whisper corta hotwords pelo fim
        hotwords = f"{vocab_extra}, {hotwords}" if hotwords else vocab_extra
    if hotwords == "":
        hotwords = None
    for nome_vies, texto in (("initial_prompt", prompt), ("hotwords", hotwords)):
        if texto:
            log.info("%s: %d tokens", nome_vies, contar_tokens(texto))

    log.info("carregando %s (%s/%s)...", modelo, device, compute_type)
    m = WhisperModel(modelo, device=device, compute_type=compute_type,
                     cpu_threads=cpu_threads)

    # o mesmo decodificador que transcribe(caminho) usaria por dentro; o array
    # é reaproveitado pelo VAD da cobertura e pela recuperação de lacunas.
    sinal = cobertura.carregar_audio(str(audio))
    t0 = time.monotonic()
    segs, info = m.transcribe(sinal, initial_prompt=prompt,
                              hotwords=hotwords, **PARAMETROS_FIXOS)

    segmentos: list[dict[str, Any]] = []
    deslocamento = inicio_s or 0.0
    for s in segs:
        suspeito = (s.avg_logprob < LIMIAR_LOGPROB
                    or s.no_speech_prob > LIMIAR_SEM_FALA)
        segmentos.append({
            # timestamps já no relógio do vídeo, não do recorte: é isso que
            # faz o link ?t= apontar pro segundo certo.
            "inicio": round(s.start + deslocamento, 3),
            "fim": round(s.end + deslocamento, 3),
            "texto": s.text.strip(),
            "avg_logprob": round(s.avg_logprob, 4),
            "no_speech_prob": round(s.no_speech_prob, 4),
            "suspeito": bool(suspeito),
            "palavras": [
                {"palavra": w.word.strip(),
                 "inicio": round(w.start + deslocamento, 3),
                 "fim": round(w.end + deslocamento, 3),
                 "prob": round(w.probability, 4)}
                for w in (s.words or [])
            ],
        })
        if len(segmentos) % 25 == 0:
            log.info("  %d segmentos, t=%.0fs", len(segmentos), s.end)

    duracao_audio = info.duration
    fala = cobertura.fala_vad(sinal)
    cob = cobertura.resumo(fala, segmentos, duracao_audio, deslocamento=deslocamento)
    if cob["lacunas"]:
        log.warning("%d lacuna(s) de fala sem transcrição (%.0f s de fala): %s",
                    len(cob["lacunas"]), sum(x["fala_s"] for x in cob["lacunas"]),
                    ", ".join(f"{x['inicio']:.0f}-{x['fim']:.0f}s" for x in cob["lacunas"]))
    if recuperar_lacunas:
        novos = cobertura.recuperar(m, sinal, cob["lacunas"], PARAMETROS_FIXOS,
                                    deslocamento=deslocamento,
                                    limiar_logprob=LIMIAR_LOGPROB,
                                    limiar_sem_fala=LIMIAR_SEM_FALA)
        segmentos = sorted(segmentos + novos, key=lambda s: s["inicio"])
        cob["recuperados"] = len(novos)
        cob["apos_recuperacao"] = cobertura.resumo(fala, segmentos, duracao_audio,
                                                   deslocamento=deslocamento)
    decorrido = time.monotonic() - t0

    # Lista de viés impressa como fala (legis/eco_vies.py): marca, não descarta.
    n_eco = eco_vies.marcar(segmentos, hotwords or prompt)
    if n_eco:
        log.warning("%d segmento(s) com a lista de viés impressa como fala (eco_do_vies)", n_eco)

    deteccao = diagnosticar_deteccao(segmentos)
    n_susp = deteccao["suspeitos"]
    if not deteccao["alcancavel"] and segmentos:
        log.warning(
            "detector de `suspeito` INERTE nesta rodada: nenhum segmento "
            "chegou aos limiares (pior logprob %.3f vs %.1f; pior no_speech "
            "%.3f vs %.1f). `suspeitos=0` aqui NÃO é evidência de áudio limpo "
            "— é ausência de medição.",
            deteccao["pior_logprob"], LIMIAR_LOGPROB,
            deteccao["pior_sem_fala"], LIMIAR_SEM_FALA)
    saida = {
        "video_id": sessao_id,
        "cidade": cidade,
        "trecho": None if inicio_s is None else {
            "inicio_s": inicio_s, "duracao_s": duracao_s},
        "duracao_audio_s": round(duracao_audio, 2),
        "transcrito_em": agora_utc(),
        # tudo que precisa bater pra duas rodadas serem comparáveis
        "execucao": {
            "modelo": modelo,
            "faster_whisper": fw_versao,
            "device": device,
            "compute_type": compute_type,
            "plataforma": platform.platform(),
            "parametros": PARAMETROS_FIXOS,
            "vies": vies,
            "recuperar_lacunas": recuperar_lacunas,
            "apenas_ids": list(apenas_ids) if apenas_ids else None,
            "vocab_extra": vocab_extra,
            "rotulo": rotulo,
            "com_prompt": vies == "comprompt",
            "initial_prompt": prompt,
            "hotwords": hotwords,
            "vies_tokens": contar_tokens(prompt or hotwords) if (prompt or hotwords) else 0,
            "segundos_de_processamento": round(decorrido, 1),
            "fator_tempo_real": round(decorrido / max(duracao_audio, 1e-9), 2),
            "probabilidade_idioma": round(info.language_probability, 4),
        },
        "deteccao_suspeito": deteccao,
        "eco_do_vies": n_eco,
        "cobertura": cob,
        "segmentos": segmentos,
    }

    destino = arm.dir_transcricoes / (
        nome_saida(sessao_id, modelo,
                   vies + (f"-{rotulo}" if rotulo else "") + ("-recuperado" if recuperar_lacunas else ""),
                   inicio_s, duracao_s) + ".json")

    # O nome do arquivo distingue modelo, trecho e viés, mas não a alocação do
    # vocabulário, que também muda o resultado. Mudar o YAML da cidade e rodar
    # de novo sobrescrevia a medição anterior sem aviso, que é exatamente o
    # acidente que `nome_saida` existe para evitar (ver
    # test_nome_saida_distingue_tudo_que_muda_o_resultado).
    #
    # Falhar alto é melhor que renomear tudo: quem quer comparar duas
    # alocações precisa guardar a primeira de propósito, e agora é obrigado a
    # perceber isso.
    if destino.exists() and not forcar:
        try:
            anterior = json.loads(destino.read_text(encoding="utf-8"))
            vies_antes = (anterior.get("execucao") or {}).get(
                "initial_prompt") or (anterior.get("execucao") or {}).get("hotwords")
        except Exception:
            vies_antes = None
        vies_agora = prompt or hotwords
        if vies_antes != vies_agora:
            raise ErroArmazenamento(
                f"{destino.name} já existe com OUTRA alocação de vocabulário. "
                f"Sobrescrever apagaria a medição anterior sem aviso. Guarde-a "
                f"antes e rode com forcar=True.")

    destino.write_text(json.dumps(saida, ensure_ascii=False, indent=2),
                       encoding="utf-8")

    marca = "" if deteccao["alcancavel"] else " [detector inerte]"
    log.info("%d segmentos (%d suspeitos, %.1f%%)%s em %.0fs (%.2fx tempo real) → %s",
             len(segmentos), n_susp,
             100 * n_susp / max(len(segmentos), 1), marca,
             decorrido, decorrido / max(duracao_audio, 1e-9), destino)
    return saida


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cidade")
    ap.add_argument("sessao_id")
    ap.add_argument("--modelo", default=MODELO_PADRAO)
    ap.add_argument("--vies", default="hotwords",
                    choices=list(VIESES),
                    help="mecanismo de viés de vocabulário (padrão: hotwords)")
    ap.add_argument("--inicio", type=float, help="segundo inicial do recorte")
    ap.add_argument("--duracao", type=float, default=600.0)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--compute-type", default="int8")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--recuperar-lacunas", action="store_true",
                    help="re-decodifica sem lista a fala que a passada principal não cobriu")
    ap.add_argument("--forcar", action="store_true",
                    help="sobrescreve transcrição de outra alocação de vocabulário")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        transcrever(
            args.cidade, args.sessao_id, modelo=args.modelo,
            vies=args.vies,
            inicio_s=args.inicio, duracao_s=args.duracao,
            device=args.device, compute_type=args.compute_type,
            cpu_threads=args.threads,
            forcar=args.forcar,
            recuperar_lacunas=args.recuperar_lacunas,
        )
    except ErroArmazenamento as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
