"""Testes da ingestão pela fonte da Casa.

Todo detector tem o teste que o faz disparar, porque um detector visto só
calado pode estar certo por acaso: página HTML sob nome de MP3, download
truncado, 403, robots proibindo.
"""
from __future__ import annotations

import hashlib
import io
import json
import urllib.error
from pathlib import Path

import pytest

from legis import ingestao_casa as ic
from legis.armazenamento import Armazem, ErroArmazenamento
from legis.ingestao import BloqueioDeRede

MP3 = b"ID3\x04\x00" + bytes(range(256)) * 1200   # ~300 kB


class Resp(io.BytesIO):
    def __init__(self, corpo, tipo="audio/mpeg", tamanho=None):
        super().__init__(corpo)
        self.headers = {"Content-Type": tipo,
                        "Content-Length": str(len(corpo) if tamanho is None else tamanho)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def abrir_com(arquivo, robots=b"User-agent: *\nAllow: /\n", pedidos=None):
    def abrir(req, timeout):
        if pedidos is not None:
            pedidos.append(req.full_url)
        if req.full_url.endswith("/robots.txt"):
            if isinstance(robots, int):
                raise urllib.error.HTTPError(req.full_url, robots, "x", {}, None)
            return Resp(robots, "text/plain")
        if isinstance(arquivo, int):
            raise urllib.error.HTTPError(req.full_url, arquivo, "x", {}, None)
        return arquivo() if callable(arquivo) else arquivo
    return abrir


def _sessao(n=1, url="https://www.camara.example.leg.br/audios/integra.mp3"):
    return {"sessao_id": f"sapl-{n}", "sapl_id": n, "data": "2026-09-29",
            "titulo": "Ordinária", "url_audio": url, "fonte": "https://sapl/x",
            "sha256_pagina": "ab", "upload_ata": None, "url_video": None,
            "hora_inicio": "18:00"}


@pytest.fixture(autouse=True)
def _robots_limpo(monkeypatch):
    monkeypatch.setattr(ic, "_ROBOTS", {})


@pytest.fixture
def cidade(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dados" / "cidades").mkdir(parents=True)
    (tmp_path / "dados" / "cidades" / "teste.yaml").write_text(
        "cidade: Teste\nuf: RS\ncanal_youtube: ''\n"
        "ingestao: {fonte: casa, pausa_casa_s: 0}\n"
        "vereadores: [{id: a-b, nome_parlamentar: A B}]\n", encoding="utf-8")
    return "teste"


def test_baixa_preserva_bytes_e_sha256(cidade):
    reg = ic.baixar(cidade, _sessao(), abrir_com(Resp(MP3)))
    arq = Armazem(cidade).raiz / reg["original"]["arquivo"]
    assert arq.read_bytes() == MP3
    assert reg["original"]["sha256"] == hashlib.sha256(MP3).hexdigest()
    assert reg["original"]["ext"] == "mp3" and reg["origem"] == "casa"
    assert Armazem(cidade).verificar_integridade("sapl-1")


def test_idempotente_nao_pede_de_novo(cidade):
    ic.baixar(cidade, _sessao(), abrir_com(Resp(MP3)))
    pedidos = []
    ic.baixar(cidade, _sessao(), abrir_com(Resp(MP3), pedidos=pedidos))
    assert pedidos == []


def test_html_com_nome_de_mp3_e_recusado(cidade):
    pagina = Resp(b"<html><script>SHA1()</script></html>" * 10000, "text/html")
    with pytest.raises(ic.CorpoNaoEAudio):
        ic.baixar(cidade, _sessao(), abrir_com(pagina))
    assert not list((Armazem(cidade).dir_originais).glob("sapl-1*"))


def test_octet_stream_que_nao_e_audio_e_recusado(cidade):
    with pytest.raises(ic.CorpoNaoEAudio):
        ic.baixar(cidade, _sessao(), abrir_com(Resp(b"\x00" * 400_000, "application/octet-stream")))


def test_truncado_nao_vira_original(cidade):
    with pytest.raises(ErroArmazenamento):
        ic.baixar(cidade, _sessao(), abrir_com(Resp(MP3, tamanho=len(MP3) + 10)))
    assert not Armazem(cidade).existe_sessao("sapl-1")


@pytest.mark.parametrize("codigo", [403, 429, 503])
def test_recusa_do_servidor_para_o_lote(cidade, codigo):
    with pytest.raises(BloqueioDeRede):
        ic.baixar(cidade, _sessao(), abrir_com(codigo))


def test_robots_proibindo_para(cidade):
    proibe = b"User-agent: *\nDisallow: /audios/\n"
    with pytest.raises(BloqueioDeRede):
        ic.baixar(cidade, _sessao(), abrir_com(Resp(MP3), robots=proibe))
    # controle: outro caminho do mesmo host passa
    ic.baixar(cidade, _sessao(url="https://www.camara.example.leg.br/outro/integra.mp3"),
              abrir_com(Resp(MP3), robots=proibe))


def test_lote_respeita_maximo_e_pausa(cidade):
    esperas = []
    s = [_sessao(1), _sessao(2), _sessao(3)]
    r = ic.baixar_lote(cidade, s, 2, abrir_com(lambda: Resp(MP3)),
                       esperar=lambda c, p: esperas.append(p) or 0,
                       marcar=lambda c: None)
    assert [b["sessao"] for b in r["baixadas"]] == ["sapl-1", "sapl-2"]
    assert esperas == [0, 0]
    # a terceira, numa segunda rodada, e as duas primeiras contam como já baixadas
    r2 = ic.baixar_lote(cidade, s, 2, abrir_com(lambda: Resp(MP3)),
                        esperar=lambda c, p: 0, marcar=lambda c: None)
    assert [b["sessao"] for b in r2["baixadas"]] == ["sapl-3"] and r2["ja_tinha"] == 2


def test_lote_para_inteiro_em_bloqueio(cidade):
    marcas = []
    with pytest.raises(BloqueioDeRede):
        ic.baixar_lote(cidade, [_sessao(1), _sessao(2)], 5, abrir_com(403),
                       esperar=lambda c, p: 0, marcar=marcas.append)
    assert marcas == [cidade]


def test_lista_do_acervo_so_com_audio_e_mais_nova_primeiro(tmp_path):
    d = tmp_path / "1"
    d.mkdir()
    regs = [
        {"id": 1, "data_inicio": "2026-01-01", "url_audio": "https://x/a.mp3"},
        {"id": 2, "data_inicio": "2026-02-01", "url_audio": ""},
        {"id": 3, "data_inicio": "2026-03-01", "url_audio": "https://x/c.mp3"},
        {"id": 4, "data_inicio": "2025-12-01", "url_audio": "Reunião ordinária"},
    ]
    (d / "sessoes.jsonl").write_text(
        "\n".join(json.dumps({"registro": r, "fonte": "u", "sha256_pagina": "h"}) for r in regs))
    l = ic.sessoes_com_audio("1", tmp_path)
    assert [s["sapl_id"] for s in l] == [3, 1]
    import datetime as dt
    assert [s["sapl_id"] for s in ic.sessoes_com_audio("1", tmp_path, dt.date(2026, 2, 1))] == [3]


def test_compartilhamento_nextcloud_vira_download():
    assert ic.url_baixavel("https://n.leg.br/index.php/s/Ab12Cd") == "https://n.leg.br/index.php/s/Ab12Cd/download"
    assert ic.url_baixavel("https://n.leg.br/s/Ab12Cd/") == "https://n.leg.br/s/Ab12Cd/download"
    # link interno /f/ (exige login) não é reescrito: se vier página de login, é recusado
    assert ic.url_baixavel("https://n.leg.br/index.php/f/123") == "https://n.leg.br/index.php/f/123"


def test_lote_conta_falha_como_tentativa(cidade):
    # sem isso, uma Casa que serve HTML em toda sessão faria o lote pedir o
    # acervo inteiro numa rodada só
    s = [_sessao(i) for i in range(1, 6)]
    r = ic.baixar_lote(cidade, s, 2, abrir_com(lambda: Resp(b"<html>" * 1000, "text/html")),
                       esperar=lambda c, p: 0, marcar=lambda c: None)
    assert len(r["falhas"]) == 2 and r["baixadas"] == []


MP4 = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 1200


def test_legis_videos_resolve_pela_api_e_guarda_o_registro(cidade):
    api = {"id": 9409, "hash": "00000000000000000000000000009409", "titulo": "Sessões Ordinárias",
           "transcricao": "texto automático", "revisaoTranscricao": None}
    pedidos = []

    def abrir(req, timeout):
        u = req.full_url
        pedidos.append(u)
        if u.endswith("/robots.txt"):
            raise urllib.error.HTTPError(u, 404, "x", {}, None)
        if u == "https://api-legisvideos-cmp.al.rn.leg.br/video/9409":
            return Resp(json.dumps(api).encode(), "application/json")
        if u == "https://api-legisvideos-cmp.al.rn.leg.br/video/show/00000000000000000000000000009409.mp4":
            return Resp(MP4, "video/mp4")
        raise AssertionError(u)

    reg = ic.baixar(cidade, _sessao(url="https://cmp.al.rn.leg.br/video/9409"), abrir)
    assert reg["original"]["ext"] == "mp4"
    assert reg["plataforma"]["plataforma"] == "legis-videos"
    assert reg["plataforma"]["tem_transcricao"] is True
    assert "corpo" not in reg["plataforma"]
    arm = Armazem(cidade)
    assert json.loads((arm.dir_originais / "sapl-1.plataforma.json").read_text())["hash"] == api["hash"]
    assert arm.caminho_original("sapl-1").suffix == ".mp4"     # o .json não se passa por original
    # robots lido uma vez por host
    assert sum(u.endswith("robots.txt") for u in pedidos) == 2


def test_legis_videos_so_reconhece_o_padrao():
    assert ic._legis_videos("https://cmp.al.rn.leg.br/video/9409") == ("https://api-legisvideos-cmp.al.rn.leg.br/", "9409")
    assert ic._legis_videos("https://cmp.al.rn.leg.br/video/9409#transcription-box")[1] == "9409"
    assert ic._legis_videos("https://www.uruguaiana.rs.leg.br/video/9409") is None
    assert ic._legis_videos("https://cmp.al.rn.leg.br/videos") is None
