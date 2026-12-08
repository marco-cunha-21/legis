"""ALEPE (PE) e ALRN (RN): cadastro, proposições com tramitação e presença em plenário.

As fixtures de documento real que este arquivo lia saíram do público (docs/fixtures.md); os testes que ficaram usam dados escritos no próprio teste, inventados.
"""
import importlib.util
import io
import json
import ssl
import sys
import urllib.error
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
FX = RAIZ / "tests" / "fixtures" / "assembleias_api"


def _mod(nome, caminho):
    s = importlib.util.spec_from_file_location(nome, caminho)
    m = importlib.util.module_from_spec(s)
    sys.modules[nome] = m          # dataclass com anotações adiadas procura o módulo aqui
    s.loader.exec_module(m)
    return m


C = _mod("cad_api", RAIZ / "coleta" / "cadastros" / "atualizar.py")
A = _mod("assembleias_api", RAIZ / "coleta" / "assembleias_api.py")


def fx(nome):
    return (FX / nome).read_text(encoding="utf-8")


def fxj(nome):
    return json.loads(fx(nome))


# =================================================================================================================
# Parte 1: deputados


def test_novas_casas_ligadas_na_rotina_com_as_cadeiras_certas():
    """PE e RN entram no cadastro diário depois da conferência contra a página pública (49/49 e 24/24)."""
    assert C.CASAS["al-pe"][1] == 49 and C.CASAS["al-rn"][1] == 24
    assert C.CASAS["al-rn"][0] is C.alrn
    assert {"al-pe", "al-rn"} <= set(C.POSSES)


# =================================================================================================================
# Cliente educado


class _Resp(io.BytesIO):
    def __init__(self, corpo, status=200, tipo="application/json"):
        super().__init__(corpo)
        self.status = status
        self.headers = {"Content-Type": tipo}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _servidor(rotas):
    """rotas: {url: (status, tipo, corpo)}; registra os pedidos."""
    pedidos = []

    def abrir(req, timeout):
        pedidos.append(req)
        st, tipo, corpo = rotas.get(req.full_url, (404, "text/html", b""))
        if st >= 400:
            raise urllib.error.HTTPError(req.full_url, st, "x", {"Content-Type": tipo}, None)
        return _Resp(corpo, st, tipo)
    return abrir, pedidos


def _cli(rotas, host="h.example", **kw):
    abrir, pedidos = _servidor(rotas)
    t = [0.0]
    dormiu = []

    def dormir(s):
        dormiu.append(s)
        t[0] += s
    c = A.Cliente(host, abrir=abrir, relogio=lambda: t[0], dormir=dormir, **kw)
    return c, pedidos, dormiu


def test_cliente_user_agent_fixo_e_tls_verificado():
    c, ped, _ = _cli({"https://h.example/x": (200, "application/json", b"{}")})
    c.get("https://h.example/x")
    assert {p.get_header("User-agent") for p in ped} == {"legis-pesquisa/1.0 (dados abertos)"}
    ctx = A._contexto_tls()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    with pytest.raises(A.ErroFonte, match="HTTPS"):
        c._baixar("http://h.example/x", "*/*")


def test_cliente_403_encerra_sem_insistir():
    c, ped, _ = _cli({"https://h.example/ok": (200, "application/json", b"{}"),
                      "https://h.example/x": (403, "text/html", b"")})
    c.get("https://h.example/ok")                                  # controle: 200 passa
    n = len(ped)
    with pytest.raises(A.Bloqueio, match="403"):
        c.get("https://h.example/x")
    assert len(ped) == n + 1                                       # uma tentativa, nenhuma repetição


def test_cliente_captcha_e_robots_encerram():
    c, _, _ = _cli({"https://h.example/x": (200, "text/html", b"<html><div class='g-recaptcha'></div></html>")})
    with pytest.raises(A.Bloqueio, match="CAPTCHA"):
        c.get("https://h.example/x")
    rob = b"User-agent: *\nDisallow: /privado/\nCrawl-delay: 7\n"
    c, _, dormiu = _cli({"https://h.example/robots.txt": (200, "text/plain", rob),
                         "https://h.example/a": (200, "application/json", b"{}"),
                         "https://h.example/b": (200, "application/json", b"{}")})
    with pytest.raises(A.ProibidoPorRobots):
        c.get("https://h.example/privado/1")
    c.get("https://h.example/a")
    c.get("https://h.example/b")
    assert c.intervalo_s == 7 and dormiu and all(d <= 7 for d in dormiu) and max(dormiu) == pytest.approx(7)


def test_cliente_robots_negado_e_bloqueio():
    c, _, _ = _cli({"https://h.example/robots.txt": (403, "text/html", b"")})
    with pytest.raises(A.Bloqueio):
        c.get("https://h.example/a")


# =================================================================================================================
# Parte 2: proposições e tramitação


# =================================================================================================================
# Parte 3: presença em plenário (RN)


def test_resumo_nao_regrava_quando_so_a_data_mudaria(tmp_path, monkeypatch):
    """Resumo regravado só com gerado_em novo deixava a árvore suja e o ciclo das 3h recusava rodar."""
    (tmp_path / "PE").mkdir(); (tmp_path / "RN").mkdir()
    monkeypatch.setattr(A, "resumo_pe", lambda d: {"n": 1})
    monkeypatch.setattr(A, "resumo_rn", lambda d: {"n": 2})
    A.atualizar_resumo(dir_=tmp_path)
    p = tmp_path / "resumo-api.json"; primeiro = p.read_text()
    monkeypatch.setattr(A, "agora", lambda: "2099-01-01T00:00:00Z")
    A.atualizar_resumo(dir_=tmp_path)
    assert p.read_text() == primeiro                         # nada novo: arquivo intacto
    monkeypatch.setattr(A, "resumo_rn", lambda d: {"n": 3})
    A.atualizar_resumo(dir_=tmp_path)
    assert p.read_text() != primeiro                         # controle: dado novo grava
