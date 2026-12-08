"""Testes da ingestão pelo YouTube: rodar duas vezes não faz trabalho repetido.

Sem rede: o yt-dlp é substituído por um dublê que conta chamadas. O que se
testa é a decisão de baixar ou não, que é onde mora a idempotência.
"""

from __future__ import annotations

import json
import shutil

import pytest

from legis import ingestao
from legis.armazenamento import Armazem, _rodar, sha256_arquivo

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg não instalado"
)


@pytest.fixture
def cenario(tmp_path, monkeypatch):
    """Cidade de teste + um yt-dlp falso que materializa um áudio de verdade."""
    (tmp_path / "dados" / "cidades").mkdir(parents=True)
    (tmp_path / "dados" / "cidades" / "cidadeteste.yaml").write_text("""
cidade: Testelândia
uf: GO
canal_youtube: "https://www.youtube.com/@teste"
vereadores:
  - id: tovelda-pesaz
    nome_parlamentar: "Tovelda Pesaz"
""", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    chamadas: list[list[str]] = []

    def falso_yt_dlp(args, cfg=None):
        chamadas.append(args)
        if "--flat-playlist" in args:
            return "\n".join(json.dumps(v) for v in [
                {"id": "aaa", "title": "02/03/2061 - Reunião de Teste",
                 "duration": 4321, "upload_date": "20610302"},
                {"id": "bbb", "title": "Outro vídeo", "duration": 900,
                 "upload_date": "20610301"},
            ])
        # simula o download: cria o áudio e o info.json acompanhante
        destino = args[args.index("-o") + 1]
        base = destino.replace(".%(ext)s", "")
        _rodar([
            "ffmpeg", "-nostdin", "-y", "-f", "lavfi",
            "-i", "sine=frequency=440:duration=3",
            "-c:a", "libopus", "-f", "webm", f"{base}.webm",
        ])
        with open(f"{base}.info.json", "w") as f:
            json.dump({"title": "02/03/2061 - Reunião de Teste", "duration": 4321,
                       "format_id": "251", "acodec": "opus",
                       "upload_date": "20610302"}, f)
        return ""

    monkeypatch.setattr(ingestao, "_yt_dlp", falso_yt_dlp)
    return chamadas


def _downloads(chamadas):
    return [c for c in chamadas if "--flat-playlist" not in c]


def test_baixar_duas_vezes_nao_rebaixa(cenario):
    ingestao.baixar("cidadeteste", "aaa")
    assert len(_downloads(cenario)) == 1

    ingestao.baixar("cidadeteste", "aaa")
    assert len(_downloads(cenario)) == 1, "rebaixou um arquivo que já estava íntegro"


def test_baixar_registra_procedencia_do_arquivo(cenario):
    s = ingestao.baixar("cidadeteste", "aaa")
    o = s["original"]
    assert s["status"] == "baixado"
    assert o["ext"] == "webm"           # e não "json" do acompanhante
    assert o["format_id"] == "251"
    assert len(o["sha256"]) == 64
    assert o["filesize"] > 1000
    assert o["baixado_em"].endswith("+00:00")
    assert s["info"]["upload_date"] == "20610302"   # info.json inteiro guardado


def test_sha_que_nao_confere_dispara_rebaixa(cenario):
    ingestao.baixar("cidadeteste", "aaa")
    arm = Armazem("cidadeteste")
    s = arm.carregar_sessao("aaa")
    s["original"]["sha256"] = "0" * 64
    arm.salvar_sessao(s)

    ingestao.baixar("cidadeteste", "aaa")
    assert len(_downloads(cenario)) == 2
    assert arm.verificar_integridade("aaa") is True


def test_listar_registra_video_sem_baixar(cenario):
    ingestao.listar_canal("cidadeteste", limite=10)
    arm = Armazem("cidadeteste")
    assert arm.listar_sessoes() == ["aaa", "bbb"]
    assert arm.carregar_sessao("bbb")["status"] == "listado"
    assert arm.caminho_original("bbb") is None
    assert not _downloads(cenario), "listar não pode baixar nada"


def test_listar_nao_rebaixa_status_de_quem_ja_baixou(cenario):
    """Ordem inversa: baixar e depois listar. `listado` não pode sobrescrever
    `baixado`, senão a próxima rodada reprocessa tudo."""
    ingestao.baixar("cidadeteste", "aaa")
    ingestao.listar_canal("cidadeteste", limite=10)
    assert Armazem("cidadeteste").carregar_sessao("aaa")["status"] == "baixado"


def test_listar_ordena_por_duracao(cenario):
    lista = ingestao.listar_canal("cidadeteste", limite=10)
    assert [i["video_id"] for i in lista] == ["aaa", "bbb"]


def test_wav_derivado_do_download(cenario):
    ingestao.baixar("cidadeteste", "aaa")
    arm = Armazem("cidadeteste")
    wav = arm.garantir_wav("aaa")
    antes = sha256_arquivo(wav)
    arm.limpar_tmp()
    assert sha256_arquivo(arm.garantir_wav("aaa")) == antes
