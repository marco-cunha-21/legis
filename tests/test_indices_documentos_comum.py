"""Bloco comum dos coletores de coleta/indices/assembleias/{ma,ms,mt,pa}.py (robots, cliente, nomes, números, casamento).

As fixtures de documento real que este arquivo lia saíram do público (docs/fixtures.md); os testes que ficaram usam dados escritos no próprio teste, inventados.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
FORA = RAIZ / "coleta" / "indices" / "assembleias"
FIX = RAIZ / "tests" / "fixtures" / "indices_documentos"
UFS = ("ma", "ms", "mt", "pa")


def carregar(uf):
    spec = importlib.util.spec_from_file_location(f"documentos_{uf}", FORA / f"{uf}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def m():
    return carregar("ms")


def test_os_quatro_usam_o_mesmo_cliente():
    from coleta import _http
    for uf in UFS:
        assert carregar(uf).Cliente is _http.ClienteDocumentos, uf


def test_nenhum_coletor_desliga_tls_nem_disfarca_agente():
    for f in [FORA / f"{uf}.py" for uf in UFS] + [FORA / "documentos.py", RAIZ / "coleta" / "_http.py"]:
        s = f.read_text(encoding="utf-8")
        assert "CERT_NONE" not in s and "check_hostname = False" not in s and "_create_unverified" not in s
        assert "Mozilla" not in s
    from coleta import _http
    assert _http.AGENTE.startswith("legis-pesquisa/1.0 (dados abertos")


def test_robots_grupo_proprio_e_crawl_delay(m):
    r = m.Robots("User-agent: *\nAllow: /\n\nUser-agent: legis-pesquisa\nDisallow: /\nCrawl-delay: 20\n")
    assert not r.permite("/qualquer")
    assert r.crawl_delay == 20
    r2 = m.Robots("User-agent: *\nDisallow: /a\nAllow: /a/b\n")
    assert r2.permite("/a/b/c") and not r2.permite("/a/x")    # regra mais longa vence
    assert m.Robots("").permite("/tudo")


class Falso:
    """Rede de mentira: dict url -> (status, cabeçalhos, corpo)."""

    def __init__(self, respostas):
        self.respostas, self.pedidos = respostas, []

    def __call__(self, url, timeout):
        self.pedidos.append(url)
        st, cab, corpo = self.respostas.get(url, (404, {}, b""))
        return st, cab, corpo, url


def _cliente(m, tmp_path, respostas, **kw):
    rede = Falso(respostas)
    t = [0.0]
    cli = m.Cliente(tmp_path, minutos=kw.pop("minutos", 10), espera=kw.pop("espera", 3.0), abrir=rede,
                    log=lambda _m: None, dormir=lambda s: t.__setitem__(0, t[0] + s), relogio=lambda: t[0])
    return cli, rede, t


def test_cliente_para_antes_do_pedido_se_robots_proibe(m, tmp_path):
    cli, rede, _ = _cliente(m, tmp_path, {"https://x.br/robots.txt": (200, {}, b"User-agent: *\nDisallow: /docs/\n")})
    with pytest.raises(m.Bloqueio):
        cli.baixar("https://x.br/docs/1.pdf")
    assert rede.pedidos == ["https://x.br/robots.txt"]       # o documento nunca foi pedido


def test_cliente_403_e_captcha_sao_bloqueio(m, tmp_path):
    resp = {"https://x.br/robots.txt": (404, {}, b""), "https://x.br/a": (403, {}, b""),
            "https://x.br/b": (200, {"Content-Type": "text/html"}, b"<div class='g-recaptcha'></div>")}
    cli, _, _ = _cliente(m, tmp_path, resp)
    with pytest.raises(m.Bloqueio):
        cli.baixar("https://x.br/a")
    with pytest.raises(m.Bloqueio):
        cli.baixar("https://x.br/b")


def test_cliente_robots_5xx_e_tratado_como_proibicao(m, tmp_path):
    cli, rede, _ = _cliente(m, tmp_path, {"https://x.br/robots.txt": (503, {}, b"")})
    with pytest.raises(m.Bloqueio):
        cli.baixar("https://x.br/a")
    assert rede.pedidos == ["https://x.br/robots.txt"]


def test_cliente_respeita_crawl_delay_cache_e_prazo(m, tmp_path):
    resp = {"https://x.br/robots.txt": (200, {}, b"User-agent: *\nCrawl-delay: 10\n"),
            "https://x.br/1": (200, {}, b"um"), "https://x.br/2": (200, {}, b"dois")}
    cli, rede, t = _cliente(m, tmp_path, resp, minutos=1)
    cli.baixar("https://x.br/1")
    cli.baixar("https://x.br/2")
    assert t[0] >= 20                                         # robots, 1, 2 com 10 s entre cada
    cli.baixar("https://x.br/1")                              # cache: sem novo pedido
    assert rede.pedidos.count("https://x.br/1") == 1
    t[0] += 120
    with pytest.raises(m.PrazoEsgotado):
        cli.baixar("https://x.br/3")
    meta = next((tmp_path / "brutos").glob("*.meta.json")).read_text()
    assert '"sha256"' in meta and '"lido_em"' in meta


def test_id_do_portal(m):
    assert m.pid_estadual("MA", "Atipod Soares") == "ma-atipod-soares"
    assert m.pid_estadual("XX", "TESTE NOME - APELIDO") == "xx-teste-nome-apelido"


@pytest.mark.parametrize("txt,n", [("doze", 12), ("dezesseis", 16), ("quinze", 15), ("vinte e um", 21),
                                   ("nenhum", 0), ("15", 15), ("dois mil e sessenta e um", 2061)])
def test_numero_extenso(m, txt, n):
    assert m.numero_extenso(txt) == n


def test_numero_extenso_recusa_o_que_nao_e_numero(m):
    assert m.numero_extenso("muitos") is None


def test_data_extenso(m):
    import datetime as dt
    # literal da ata do Diário nº 050 da ALEMA, lido em 12/11/2026
    assert m.data_extenso("vinte e cinco de março de dois mil e sessenta e um") == dt.date(2061, 3, 25)
    assert m.data_extenso("trinta e um de fevereiro de dois mil e sessenta e um") is None


def test_mesmo_partido_federacao_e_sigla(m):
    assert m.mesmo_partido("FE UNIÃO PP", "UNIÃO")
    assert m.mesmo_partido("REPUBLICANOS", "REP")
    assert m.mesmo_partido("PODEMOS", "PODE")
    assert not m.mesmo_partido("PT", "PL")
    assert not m.mesmo_partido("sem partido", "PT")
    assert not m.mesmo_partido("FE PSDB CIDADANIA", "PT")
