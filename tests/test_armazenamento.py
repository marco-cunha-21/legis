"""Testes do armazenamento: o original é fonte, o wav é descartável.

A garantia que interessa é poder apagar `tmp/` sem pensar. Isso só vale se a
regeneração for byte a byte idêntica e se a corrupção do original for
detectável antes de virar transcrição errada.
"""

from __future__ import annotations

import json
import shutil

import pytest

from legis.armazenamento import Armazem, ErroArmazenamento, _rodar, sha256_arquivo

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg não instalado"
)


@pytest.fixture
def arm(tmp_path):
    """Armazém com um 'original' sintético: opus em webm, como o YouTube serve."""
    a = Armazem("cidadeteste", raiz=tmp_path)
    a.preparar()
    origem = a.dir_originais / "vid123.webm"
    _rodar([
        "ffmpeg", "-nostdin", "-y", "-f", "lavfi",
        "-i", "sine=frequency=440:duration=8",
        "-c:a", "libopus", "-b:a", "64k", "-f", "webm", str(origem),
    ])
    a.salvar_sessao({
        "video_id": "vid123",
        "cidade": "cidadeteste",
        "status": "baixado",
        "original": {
            "arquivo": "originais/vid123.webm",
            "ext": "webm",
            "sha256": sha256_arquivo(origem),
        },
    })
    return a


# ---------------------------------------------------------------------------
# Aceite: apagar o wav e regenerar dá áudio idêntico
# ---------------------------------------------------------------------------

def test_wav_regenerado_e_identico(arm):
    wav = arm.garantir_wav("vid123")
    antes = sha256_arquivo(wav)

    apagados = arm.limpar_tmp()
    assert apagados == 1
    assert not wav.exists()

    wav2 = arm.garantir_wav("vid123")
    assert sha256_arquivo(wav2) == antes, (
        "conversão não determinística: comparar WER entre rodadas deixa de valer"
    )


def test_wav_tem_o_formato_que_o_whisper_quer(arm):
    wav = arm.garantir_wav("vid123")
    saida = _rodar([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=sample_rate,channels,codec_name",
        "-of", "default=noprint_wrappers=1", str(wav),
    ])
    assert "sample_rate=16000" in saida
    assert "channels=1" in saida
    assert "codec_name=pcm_s16le" in saida


def test_garantir_wav_nao_reconverte_a_toa(arm):
    wav = arm.garantir_wav("vid123")
    marca = wav.stat().st_mtime_ns
    assert arm.garantir_wav("vid123").stat().st_mtime_ns == marca


def test_extrair_trecho(arm):
    trecho = arm.extrair_trecho_wav("vid123", 2.0, 3.0)
    assert 2.9 < arm.duracao_audio(trecho) < 3.1


# ---------------------------------------------------------------------------
# Aceite: corrupção de 1 byte é detectada
# ---------------------------------------------------------------------------

def test_integridade_ok(arm):
    assert arm.verificar_integridade("vid123") is True


def test_integridade_detecta_um_byte_trocado(arm):
    original = arm.caminho_original("vid123")
    dados = bytearray(original.read_bytes())
    meio = len(dados) // 2
    dados[meio] ^= 0x01          # exatamente um bit, num único byte
    original.write_bytes(bytes(dados))
    assert arm.verificar_integridade("vid123") is False


def test_integridade_detecta_arquivo_sumido(arm):
    arm.caminho_original("vid123").unlink()
    assert arm.verificar_integridade("vid123") is False


def test_integridade_sem_sha_registrado_falha_alto(arm):
    s = arm.carregar_sessao("vid123")
    del s["original"]["sha256"]
    arm.salvar_sessao(s)
    with pytest.raises(ErroArmazenamento, match="sem sha256"):
        arm.verificar_integridade("vid123")


# ---------------------------------------------------------------------------
# Regressão: acompanhante do yt-dlp não é o original
# ---------------------------------------------------------------------------

def test_info_json_nao_e_confundido_com_o_original(arm):
    """Já aconteceu: o glob casou com o .info.json e o sha256 registrado
    passou a ser o de um metadado. O arquivo existe, a verificação passa, e
    só a transcrição descobre."""
    (arm.dir_originais / "vid123.info.json").write_text(json.dumps({"id": "x"}))
    (arm.dir_originais / "vid123.webm.part").write_bytes(b"parcial")
    assert arm.caminho_original("vid123").name == "vid123.webm"


def test_original_ausente_falha_com_mensagem_util(tmp_path):
    a = Armazem("cidadeteste", raiz=tmp_path)
    a.preparar()
    a.salvar_sessao({"video_id": "vazio", "status": "listado"})
    with pytest.raises(ErroArmazenamento, match="original ausente"):
        a.garantir_wav("vazio")


def test_sessao_salva_e_atomica(arm):
    arm.salvar_sessao({"video_id": "novo", "status": "listado"})
    assert arm.carregar_sessao("novo")["status"] == "listado"
    assert not list(arm.dir_sessoes.glob("*.parcial"))
