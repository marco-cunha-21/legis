"""Coletores de coleta/indices/assembleias (SP, MG, RJ, RS, GO, BA, SC, CE): o bloco comum e o cliente educado.

Rede simulada (nenhum pedido sai daqui). Cada detector tem controle positivo: robots que proíbe, 403, CAPTCHA,
prazo esgotado, nome ambíguo: o caso que precisa parar para, e o que precisa passar passa.
"""
import importlib.util
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
DIR = RAIZ / "coleta" / "indices" / "assembleias"
UFS = ("sp", "mg", "rj", "rs", "go", "ba", "sc", "ce")


def carregar(uf):
    nome = f"indices_assembleias_{uf}"
    if nome in sys.modules:
        return sys.modules[nome]
    s = importlib.util.spec_from_file_location(nome, DIR / f"{uf}.py")
    m = importlib.util.module_from_spec(s)
    sys.modules[nome] = m
    s.loader.exec_module(m)
    return m


class Resp:
    def __init__(self, status, tipo, corpo):
        self.status, self.headers, self._c = status, {"Content-Type": tipo}, corpo

    def read(self):
        return self._c

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Web:
    """url -> (status, content-type, corpo). Registra cada pedido com o User-Agent usado."""

    def __init__(self, rotas):
        self.rotas, self.pedidos = rotas, []

    def __call__(self, req, timeout):
        self.pedidos.append((req.full_url, req.get_header("User-agent")))
        st, tipo, corpo = self.rotas.get(req.full_url, (404, "text/html", b""))
        if st != 200:
            raise urllib.error.HTTPError(req.full_url, st, "x", {"Content-Type": tipo}, io.BytesIO(corpo))
        return Resp(st, tipo, corpo)


def cliente(m, host, rotas, tmp_path, minutos=5, **kw):
    web = Web(rotas)
    dormidas = []
    c = m.Cliente(host, tmp_path / "cache", m.Prazo(minutos), abrir=web, dormir=dormidas.append, **kw)
    return c, web, dormidas


def test_os_oito_usam_o_mesmo_cliente_e_as_mesmas_ferramentas():
    from coleta import _http
    from coleta.indices.assembleias import paginas
    for uf in UFS:
        m = carregar(uf)
        assert m.Cliente is _http.Cliente and m.normalizar_nome is paginas.normalizar_nome, uf


def test_so_biblioteca_padrao():
    padrao = set(sys.stdlib_module_names) | {"coleta", "legis"}
    fontes = [DIR / f"{uf}.py" for uf in UFS] + [DIR / "paginas.py", RAIZ / "coleta" / "_http.py"]
    for f in fontes:
        s = f.read_text(encoding="utf-8")
        mods = {l.split()[1].split(".")[0] for l in s.splitlines() if l.startswith(("import ", "from ")) and "__future__" not in l}
        assert mods <= padrao, (f.name, mods - padrao)


def test_robots_proibe_para_e_nao_pede(tmp_path):
    m = carregar("sp")
    c, web, _ = cliente(m, "x.gov.br", {"https://x.gov.br/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /dados\n")}, tmp_path)
    with pytest.raises(m.ProibidoPorRobots):
        c.get("https://x.gov.br/dados/a.xml")
    assert [u for u, _ in web.pedidos] == ["https://x.gov.br/robots.txt"]       # o dado nunca foi pedido


def test_robots_especifico_do_agente(tmp_path):
    m = carregar("sp")
    robots = b"User-agent: legis-pesquisa\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    c, web, _ = cliente(m, "x.gov.br", {"https://x.gov.br/robots.txt": (200, "text/plain", robots)}, tmp_path)
    assert not c.pode("https://x.gov.br/qualquer")


def test_crawl_delay_e_user_agent(tmp_path):
    m = carregar("sp")
    rotas = {"https://x.gov.br/robots.txt": (200, "text/plain", b"User-agent: *\nCrawl-delay: 30\n"),
             "https://x.gov.br/a": (200, "text/html", b"<p>a</p>"), "https://x.gov.br/b": (200, "text/html", b"<p>b</p>")}
    t = [0.0]
    web = Web(rotas)
    dormidas = []
    c = m.Cliente("x.gov.br", tmp_path / "c", m.Prazo(5, relogio=lambda: t[0]), abrir=web, dormir=dormidas.append, relogio=lambda: t[0])
    c.get("https://x.gov.br/a")
    c.get("https://x.gov.br/b")
    assert c.intervalo_s == 30
    assert dormidas and dormidas[-1] == pytest.approx(30)                       # esperou o Crawl-delay inteiro
    assert {ua for _, ua in web.pedidos} == {"legis-pesquisa/1.0 (dados abertos)"}


def test_sem_robots_permite(tmp_path):
    m = carregar("sp")
    c, web, _ = cliente(m, "x.gov.br", {"https://x.gov.br/a": (200, "text/html", b"ok")}, tmp_path)
    assert c.get("https://x.gov.br/a") == b"ok"
    assert c.robots_estado.startswith("ausente (404")


def test_403_e_captcha_viram_bloqueio(tmp_path):
    m = carregar("sp")
    rotas = {"https://x.gov.br/robots.txt": (404, "text/plain", b""),
             "https://x.gov.br/proibido": (403, "text/html", b""),
             "https://x.gov.br/captcha": (200, "text/html", b'<div class="g-recaptcha" data-sitekey="k"></div>'),
             "https://x.gov.br/limpo": (200, "text/html", b"<table><tr><td>Presente</td></tr></table>")}
    c, _, _ = cliente(m, "x.gov.br", rotas, tmp_path)
    with pytest.raises(m.Bloqueio):
        c.get("https://x.gov.br/proibido")
    with pytest.raises(m.Bloqueio):
        c.get("https://x.gov.br/captcha")
    assert c.get("https://x.gov.br/limpo")                                      # controle: página comum passa


def test_robots_403_para_a_casa(tmp_path):
    m = carregar("sp")
    c, _, _ = cliente(m, "x.gov.br", {"https://x.gov.br/robots.txt": (403, "text/plain", b"")}, tmp_path)
    with pytest.raises(m.Bloqueio):
        c.iniciar()


def test_cache_torna_retomavel(tmp_path):
    m = carregar("sp")
    rotas = {"https://x.gov.br/a": (200, "application/xml", b"<a/>")}
    c, web, _ = cliente(m, "x.gov.br", rotas, tmp_path)
    c.get("https://x.gov.br/a")
    c2, web2, _ = cliente(m, "x.gov.br", rotas, tmp_path)
    assert c2.get("https://x.gov.br/a") == b"<a/>"
    assert [u for u, _ in web2.pedidos] == []                                   # segunda rodada não pediu nada
    assert c2.do_cache == 1
    c3, web3, _ = cliente(m, "x.gov.br", rotas, tmp_path)
    c3.get("https://x.gov.br/a", fresco=True)
    assert "https://x.gov.br/a" in [u for u, _ in web3.pedidos]                 # controle: fresco pede de novo


def test_host_e_esquema_conferidos(tmp_path):
    m = carregar("sp")
    c, _, _ = cliente(m, "x.gov.br", {}, tmp_path)
    with pytest.raises(m.ErroFonte):
        c.get("https://outro.gov.br/a")
    with pytest.raises(m.ErroFonte):
        c.get("http://x.gov.br/a")


def test_prazo_esgotado_para(tmp_path):
    m = carregar("sp")
    c, web, _ = cliente(m, "x.gov.br", {"https://x.gov.br/a": (200, "text/html", b"a")}, tmp_path, minutos=0)
    with pytest.raises(m.PrazoEsgotado):
        c.get("https://x.gov.br/a")
    assert web.pedidos == []
    rel = {}
    assert m.no_prazo(rel, "x", c.get, "https://x.gov.br/a") is None
    assert "x" in rel["incompleto"]


def test_normalizar_nome():
    m = carregar("sc")
    assert m.normalizar_nome("Deputado Dr. Fulano Cagotugom") == "DR FULANO CAGOTUGOM"
    assert m.normalizar_nome("CIDU BEPODAS") == m.normalizar_nome("Cidu Bepodas") == "CIDU BEPODAS"


def test_proposta_de_mapa_nao_desempata_e_nao_e_aplicada():
    m = carregar("sc")
    cad = [{"uf": "SC", "nome": "Quelvio Tarmuz", "u": "https://www.alesc.sc.gov.br/deputado/quelvio-tarmuz/"},
           {"uf": "SC", "nome": "Silva", "u": "https://www.alesc.sc.gov.br/deputado/silva-1/"},
           {"uf": "SC", "nome": "Silva", "u": "https://www.alesc.sc.gov.br/deputado/silva-2/"}]
    p = m.propor_mapa(["Quelvio Tarmuz", "Silva", "Fulano"], cad)
    assert p["Quelvio Tarmuz"]["id"] == "quelvio-tarmuz"
    assert p["Silva"] == {"id": None, "nome_cadastro": None, "motivo": "ambíguo"}       # controle: ambíguo não casa
    assert p["Fulano"]["id"] is None
    blocos = {"Quelvio Tarmuz": {"presenca": {"sessoes": 2, "presente": 1}}, "Fulano": {"presenca": {"sessoes": 1, "presente": 1}}}
    pessoas, sem = m.distribuir(blocos, {})                                            # sem mapa conferido: nada casa
    assert pessoas == {} and set(sem) == {"Quelvio Tarmuz", "Fulano"}
    pessoas, sem = m.distribuir(blocos, {m.normalizar_nome("Quelvio Tarmuz"): "quelvio-tarmuz"})
    assert pessoas == {"quelvio-tarmuz": {"presenca": {"sessoes": 2, "presente": 1}}} and set(sem) == {"Fulano"}


def test_id_cadastro():
    m = carregar("rj")
    assert m.id_cadastro({"u": "https://www.alerj.rj.gov.br/Deputados/PerfilDeputado/990599?Legislatura=20"}) == "990599"
    assert m.id_cadastro({"u": "https://www.al.ba.gov.br/deputados/deputado-legislatura-atual/990629"}) == "990629"
    assert m.id_cadastro({"id": 990880, "u": "x"}) == "990880"
    assert m.id_cadastro({"u": None}) is None


def test_decodificar_respeita_charset():
    m = carregar("rj")
    b = '<meta charset="ISO-8859-1"><p>Presenças</p>'.encode("latin-1")
    assert "Presenças" in m.decodificar(b)
    assert "Presenças" in m.decodificar("<p>Presenças</p>".encode("utf-8"))


def test_indice_tem_as_chaves_do_formato():
    m = carregar("ba")
    i = m.montar_indice("al-ba", "x", "2023-02-01", "2026-11-11", {"presenca": "u"}, {"presenca": "r"}, ["votos"], {"1": {}})
    assert {"casa", "nome_casa", "gerado_em", "janela", "fontes", "regras", "nao_publicado", "pessoas"} <= set(i)
    json.dumps(i)
