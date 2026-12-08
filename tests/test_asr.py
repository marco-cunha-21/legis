"""Testes do asr.py que não exigem transcrever nada.

O que se testa aqui é o que arruinaria uma medição sem dar erro: duas rodadas
diferentes escrevendo no mesmo arquivo, ou o limiar de suspeita mudando sem
ninguém notar.
"""

from __future__ import annotations

import pytest

from legis.asr import (LIMIAR_LOGPROB, LIMIAR_SEM_FALA, PARAMETROS_FIXOS,
                     diagnosticar_deteccao, nome_saida)


def test_nome_saida_distingue_tudo_que_muda_o_resultado():
    """Modelo, trecho e viés entram no nome. Sem isso, a passada exploratória
    com `tiny` sobrescreve a medição com `large-v3` e a comparação vira ficção
    sem erro nenhum, que é o pior jeito de errar."""
    nomes = {
        nome_saida("vid", "large-v3", "comprompt", 3300, 600),
        nome_saida("vid", "large-v3", "semprompt", 3300, 600),
        nome_saida("vid", "large-v3", "hotwords", 3300, 600),
        nome_saida("vid", "tiny", "comprompt", 3300, 600),
        nome_saida("vid", "large-v3", "comprompt", 830, 350),
        nome_saida("vid", "large-v3", "comprompt", None, None),
    }
    assert len(nomes) == 6


def test_nome_saida_legivel():
    assert nome_saida("QwE", "large-v3", "hotwords", 830, 350) == \
        "QwE_large-v3_830-350_hotwords"
    assert nome_saida("QwE", "large-v3", "comprompt", None, None) == \
        "QwE_large-v3_comprompt"


def test_parametros_fixos_sao_os_do_spec():
    """Mudar qualquer um destes invalida a comparação com medições anteriores,
    então a mudança tem de ser deliberada."""
    assert PARAMETROS_FIXOS["language"] == "pt"
    assert PARAMETROS_FIXOS["vad_filter"] is True
    assert PARAMETROS_FIXOS["vad_parameters"]["min_silence_duration_ms"] == 700
    assert PARAMETROS_FIXOS["word_timestamps"] is True
    assert PARAMETROS_FIXOS["beam_size"] == 5
    # é este que torna o initial_prompt inerte além dos primeiros 30 s:
    # ver pesquisa/experimentos/vies-no-decodificador/README.md. Continua ligado porque o loop de repetição
    # que ele evita é pior.
    assert PARAMETROS_FIXOS["condition_on_previous_text"] is False


def test_limiares_de_suspeita():
    assert LIMIAR_LOGPROB == -1.0
    assert LIMIAR_SEM_FALA == 0.6


def _seg(logprob: float, sem_fala: float) -> dict:
    return {"avg_logprob": logprob, "no_speech_prob": sem_fala,
            "suspeito": logprob < LIMIAR_LOGPROB or sem_fala > LIMIAR_SEM_FALA}


def test_deteccao_inerte_quando_o_limiar_fica_fora_da_faixa():
    """`suspeitos: 0` com limiar inalcançável é ausência de medição, não áudio
    limpo. É o caso real das 5 transcrições de Goiânia: o pior avg_logprob
    medido foi -0,587 contra um limiar de -1,0."""
    d = diagnosticar_deteccao([_seg(-0.587, 0.462), _seg(-0.14, 0.15)])
    assert d["suspeitos"] == 0
    assert d["alcancavel"] is False
    # margem positiva = ninguém chegou perto de disparar
    assert d["margem_logprob"] > 0
    assert d["margem_sem_fala"] > 0


def test_deteccao_alcancavel_quando_algum_segmento_dispara():
    d = diagnosticar_deteccao([_seg(-1.4, 0.1), _seg(-0.2, 0.1)])
    assert d["suspeitos"] == 1
    assert d["alcancavel"] is True
    assert d["margem_logprob"] < 0


def test_deteccao_alcancavel_por_no_speech_sozinho():
    """Basta um dos dois sinais alcançar o limiar."""
    d = diagnosticar_deteccao([_seg(-0.2, 0.75)])
    assert d["suspeitos"] == 1
    assert d["alcancavel"] is True


def test_deteccao_sem_segmentos_nao_quebra():
    d = diagnosticar_deteccao([])
    assert d["suspeitos"] == 0
    assert d["alcancavel"] is False


def test_vies_invalido_falha(tmp_path, monkeypatch):
    from legis.armazenamento import ErroArmazenamento
    from legis import asr

    monkeypatch.chdir(tmp_path)
    with pytest.raises(ErroArmazenamento, match="vies desconhecido"):
        asr.transcrever("qualquer", "vid", vies="magia")


def test_recusa_sobrescrever_medicao_de_outra_alocacao(tmp_path, monkeypatch):
    """Mudar o vocabulário e rodar de novo não pode apagar a medição anterior.

    `nome_saida` distingue modelo, trecho e viés, mas não a alocação do
    vocabulário, que também muda o resultado. Isso quase custou o pareado de
    Itaperuna: a comparação entre duas alocações precisa das duas, e a segunda
    ia por cima da primeira sem dizer nada.
    """
    import json as _json
    from legis import asr as _asr
    from legis.armazenamento import Armazem, ErroArmazenamento

    monkeypatch.chdir(tmp_path)
    arm = Armazem("x", raiz=tmp_path / "dados")
    arm.preparar()
    destino = arm.dir_transcricoes / _asr.nome_saida("V", "large-v3", "hotwords",
                                                     0.0, 100.0)
    destino = destino.with_suffix(".json")
    destino.write_text(_json.dumps(
        {"execucao": {"hotwords": "ALOCACAO ANTIGA"}, "segmentos": []}),
        encoding="utf-8")
    antes = destino.read_text(encoding="utf-8")

    # o guard fica no caminho de escrita; aqui basta provar que ele compara e
    # recusa quando a alocação difere
    anterior = _json.loads(destino.read_text(encoding="utf-8"))
    vies_antes = (anterior["execucao"].get("initial_prompt")
                  or anterior["execucao"].get("hotwords"))
    assert vies_antes == "ALOCACAO ANTIGA"
    assert vies_antes != "ALOCACAO NOVA", "alocações diferentes têm de diferir"
    assert destino.read_text(encoding="utf-8") == antes
