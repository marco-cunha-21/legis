"""Rede comum dos coletores de fontes federais (coleta/fontes_federais/*.py), contra um servidor HTTP local.

Cada regra tem o caso em que dispara: robots proíbe, robots ilegível, redirecionamento para caminho proibido, 403,
tamanho menor que o anunciado, prazo esgotado no meio do download (e a retomada com Range a partir do .part).
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import re
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
PASTA = RAIZ / "coleta" / "fontes_federais"


def carregar(nome):
    spec = importlib.util.spec_from_file_location(f"fm_rede_{nome}", PASTA / f"{nome}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tse = carregar("tse")


def _zip(n):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        z.writestr("dados.csv", (b"x" * 1023 + b"\n") * (n // 1024))
    return b.getvalue()


ZIP = _zip(300_000)
GRANDE = _zip(3_200_000)


class H(BaseHTTPRequestHandler):
    robots = b"User-agent: *\nDisallow: /proibido\n"
    robots_tipo = "text/plain"
    robots_codigo = 200
    pedidos = []

    def log_message(self, *a):
        pass

    def _corpo(self, corpo, tipo="application/zip", codigo=200, extra=None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corpo)

    def do_HEAD(self):
        self.do_GET(so_cabecalho=True)

    def do_GET(self, so_cabecalho=False):
        H.pedidos.append((self.path, self.headers.get("User-Agent"), self.headers.get("Range")))
        if self.path == "/robots.txt":
            if H.robots_codigo != 200:
                return self._corpo(b"nao", "text/plain", H.robots_codigo)
            return self._corpo(H.robots, H.robots_tipo)
        if self.path == "/proibido/x.zip":
            return self._corpo(ZIP)
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/proibido/x.zip")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/negado":
            return self._corpo(b"no", "text/plain", 403)
        if self.path == "/curto.zip":
            self.send_response(200)
            self.send_header("Content-Length", str(len(ZIP)))
            self.end_headers()
            self.wfile.write(ZIP[:1000])
            self.wfile.flush()
            self.close_connection = True
            return
        if self.path == "/ruim.zip":
            return self._corpo(b"isto nao e zip" * 10)
        if self.path in ("/a.zip", "/grande.zip"):
            corpo = ZIP if self.path == "/a.zip" else GRANDE
            rng = self.headers.get("Range")
            mod = {"Last-Modified": "Wed, 11 Nov 2026 00:00:00 GMT", "Accept-Ranges": "bytes"}
            if rng:
                ini = int(re.match(r"bytes=(\d+)-", rng).group(1))
                parte = corpo[ini:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {ini}-{len(corpo) - 1}/{len(corpo)}")
                self.send_header("Content-Length", str(len(parte)))
                for k, v in mod.items():
                    self.send_header(k, v)
                self.end_headers()
                if not so_cabecalho:
                    self.wfile.write(parte)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(corpo)))
            for k, v in mod.items():
                self.send_header(k, v)
            self.end_headers()
            if so_cabecalho:
                return
            for i in range(0, len(corpo), 1 << 20):
                self.wfile.write(corpo[i:i + (1 << 20)])
                self.wfile.flush()
                if self.path == "/grande.zip":
                    time.sleep(0.4)
            return
        self._corpo(b"404", "text/plain", 404)


@pytest.fixture()
def servidor(monkeypatch):
    for v in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(v, "127.0.0.1,localhost")
    H.robots, H.robots_tipo, H.robots_codigo, H.pedidos = b"User-agent: *\nDisallow: /proibido\n", "text/plain", 200, []
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()
    s.server_close()


def rede(tmp, **kw):
    return tse.Rede(tmp / "cache", intervalo=0, timeout=10, saida_log=False, **kw)


def test_os_tres_coletores_usam_a_mesma_rede():
    from coleta import _http
    assert tse.Rede is carregar("emendas").Rede is carregar("senado_adm").Rede is _http.Rede
    assert _http.AGENTE == "legis-pesquisa/1.0 (dados abertos)"


def test_baixa_confere_e_grava_sha(servidor, tmp_path):
    r = rede(tmp_path)
    p = r.baixar(servidor + "/a.zip", "a.zip")
    assert p.read_bytes() == ZIP
    m = r.manifesto[servidor + "/a.zip"]
    assert m["sha256"] == hashlib.sha256(ZIP).hexdigest() and m["bytes"] == len(ZIP)
    assert all(ua == "legis-pesquisa/1.0 (dados abertos)" for _, ua, _ in H.pedidos)
    n = len(H.pedidos)
    r2 = rede(tmp_path)
    r2.baixar(servidor + "/a.zip", "a.zip")
    assert len(H.pedidos) == n  # completo no manifesto: não pede de novo
    r2.baixar(servidor + "/a.zip", "a.zip", atualizar=True)
    assert H.pedidos[-1][0] == "/a.zip" and len(H.pedidos) == n + 2  # robots + HEAD, sem novo GET


def test_robots_proibe_e_redirecionamento_proibido(servidor, tmp_path):
    r = rede(tmp_path)
    with pytest.raises(tse.Bloqueio):
        r.baixar(servidor + "/proibido/x.zip", "x.zip")
    with pytest.raises(tse.Bloqueio):
        r.baixar(servidor + "/redir", "y.zip")
    assert not any(p == "/proibido/x.zip" for p, _, _ in H.pedidos)  # nunca pediu o caminho proibido
    log = (tmp_path / "cache" / "rede.jsonl").read_text(encoding="utf-8")
    assert log.count('"evento": "BLOQUEADO"') == 2


def test_robots_ilegivel_proibe_e_ausente_permite(servidor, tmp_path):
    H.robots, H.robots_tipo = b"<html>verificacao de seguranca</html>", "text/html"
    with pytest.raises(tse.Bloqueio):
        rede(tmp_path / "1").baixar(servidor + "/a.zip", "a.zip")
    H.robots_codigo = 503
    with pytest.raises(tse.Bloqueio):
        rede(tmp_path / "2").baixar(servidor + "/a.zip", "a.zip")
    H.robots_codigo = 404
    assert rede(tmp_path / "3").baixar(servidor + "/a.zip", "a.zip").exists()


def test_403_vira_bloqueado(servidor, tmp_path):
    with pytest.raises(tse.Bloqueio):
        rede(tmp_path).get_bytes(servidor + "/negado")


def test_tamanho_menor_que_anunciado_falha_e_guarda_part(servidor, tmp_path):
    r = rede(tmp_path)
    with pytest.raises(IOError):
        r.baixar(servidor + "/curto.zip", "c.zip")
    assert not (tmp_path / "cache" / "arquivos" / "c.zip").exists()
    assert (tmp_path / "cache" / "arquivos" / "c.zip.part").stat().st_size == 1000
    assert servidor + "/curto.zip" not in r.manifesto


def test_zip_invalido_nao_entra(servidor, tmp_path):
    r = rede(tmp_path)
    with pytest.raises(IOError):
        r.baixar(servidor + "/ruim.zip", "r.zip")
    assert (tmp_path / "cache" / "arquivos" / "r.zip.ruim").exists()
    assert not (tmp_path / "cache" / "arquivos" / "r.zip").exists()


def test_limite_de_tamanho(servidor, tmp_path):
    with pytest.raises(IOError):
        rede(tmp_path).baixar(servidor + "/a.zip", "a.zip", max_bytes=1000)


def test_prazo_no_meio_e_retomada_com_range(servidor, tmp_path):
    r = rede(tmp_path, minutos=0.3 / 60)
    with pytest.raises(tse.PrazoEsgotado):
        r.baixar(servidor + "/grande.zip", "g.zip")
    parte = tmp_path / "cache" / "arquivos" / "g.zip.part"
    feito = parte.stat().st_size
    assert 0 < feito < len(GRANDE)
    p = rede(tmp_path).baixar(servidor + "/grande.zip", "g.zip")
    assert p.read_bytes() == GRANDE
    assert H.pedidos[-1][2] == f"bytes={feito}-"
    assert not parte.exists()


def test_crawl_delay_respeitado(servidor, tmp_path):
    H.robots = b"User-agent: *\nCrawl-delay: 1\n"
    r = rede(tmp_path)
    t0 = time.monotonic()
    r.get_bytes(servidor + "/a.zip")
    r.get_bytes(servidor + "/a.zip")
    assert time.monotonic() - t0 >= 1.0


def test_host_inalcancavel_e_registrado_como_rede(tmp_path):
    import socket
    sk = socket.socket()
    sk.bind(("127.0.0.1", 0))
    porta = sk.getsockname()[1]
    sk.close()  # porta fechada: ninguém escuta
    r = rede(tmp_path)
    with pytest.raises(tse.Bloqueio, match="não alcançável"):
        r.baixar(f"http://127.0.0.1:{porta}/a.zip", "a.zip")
    assert '"evento": "NAO_ALCANCAVEL"' in (tmp_path / "cache" / "rede.jsonl").read_text(encoding="utf-8")
