"""legis/rede.py: identificação com contato, robots.txt antes do primeiro pedido e parada do host em 401, 403 e 429.

A rede é simulada trocando urllib.request.urlopen; nenhum pedido sai daqui."""
import io
import urllib.error

import pytest

from legis import rede


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _rede(monkeypatch, respostas):
    """respostas: url -> bytes, ou (código, cabeçalhos) para erro HTTP. Devolve a lista de pedidos."""
    pedidos = []

    def falso(req, timeout=None):
        pedidos.append((req.full_url, req.get_header("User-agent")))
        r = respostas.get(req.full_url, (404, {}))
        if isinstance(r, tuple):
            raise urllib.error.HTTPError(req.full_url, r[0], "x", r[1], None)
        return _Resp(r)
    monkeypatch.setattr(rede.urllib.request, "urlopen", falso)
    monkeypatch.setattr(rede, "_ROBOTS", {})
    return pedidos


def test_agente_leva_o_contato_quando_definido(monkeypatch):
    monkeypatch.delenv("LEGIS_CONTATO", raising=False)
    assert rede.agente() == "legis-pesquisa/1.0 (dados abertos)"
    monkeypatch.setenv("LEGIS_CONTATO", "contato@exemplo.invalid")
    assert rede.agente() == "legis-pesquisa/1.0 (dados abertos; contato@exemplo.invalid)"


@pytest.mark.robots_real
def test_robots_proibe_e_o_pedido_nao_sai(monkeypatch):
    p = _rede(monkeypatch, {"https://api.exemplo.invalid/robots.txt": b"User-agent: *\nDisallow: /privado\n",
                            "https://api.exemplo.invalid/ok": b"{}"})
    assert rede.abrir("https://api.exemplo.invalid/ok") == b"{}"
    with pytest.raises(rede.Bloqueio, match="robots"):
        rede.abrir("https://api.exemplo.invalid/privado/x")
    assert [u for u, _ in p] == ["https://api.exemplo.invalid/robots.txt", "https://api.exemplo.invalid/ok"]


@pytest.mark.robots_real
def test_robots_4xx_e_sem_regras_e_5xx_para(monkeypatch):
    _rede(monkeypatch, {"https://a.exemplo.invalid/x": b"1", "https://b.exemplo.invalid/robots.txt": (503, {})})
    assert rede.abrir("https://a.exemplo.invalid/x") == b"1"          # robots.txt 404: sem regras
    with pytest.raises(rede.Bloqueio, match="robots.txt respondeu 503"):
        rede.abrir("https://b.exemplo.invalid/x")


def test_429_para_o_host_sem_repetir_e_respeita_retry_after(monkeypatch):
    p = _rede(monkeypatch, {"https://c.exemplo.invalid/a": (429, {"Retry-After": "120"}),
                            "https://c.exemplo.invalid/b": b"ok", "https://d.exemplo.invalid/b": b"ok"})
    with pytest.raises(rede.Bloqueio) as e:
        rede.abrir("https://c.exemplo.invalid/a")
    assert e.value.retry_after_s == 120
    with pytest.raises(rede.Bloqueio, match="parado"):
        rede.abrir("https://c.exemplo.invalid/b")                       # o mesmo host não recebe outro pedido
    assert rede.abrir("https://d.exemplo.invalid/b") == b"ok"            # controle: outro host segue
    assert [u for u, _ in p] == ["https://c.exemplo.invalid/a", "https://d.exemplo.invalid/b"]


def test_retry_after_em_segundos_e_em_data():
    assert rede.retry_after("30") == 30
    assert rede.retry_after("Wed, 21 Oct 2015 07:28:30 GMT", agora=1445412480) == 30
    assert rede.retry_after(None) is None and rede.retry_after("amanhã") is None


def test_coletores_das_apis_nao_repetem_bloqueio(monkeypatch, tmp_path):
    """discursos/camara.py e pec/coletar.py tentavam 4 vezes com 10, 20 e 30 s, inclusive depois de 429."""
    import importlib.util
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    esperas = []
    monkeypatch.setattr("time.sleep", esperas.append)
    _rede(monkeypatch, {"https://dadosabertos.camara.leg.br/x": (429, {})})
    for rel in ("coleta/discursos/camara.py", "coleta/pec/coletar.py"):
        spec = importlib.util.spec_from_file_location("m_" + Path(rel).stem, raiz / rel)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        monkeypatch.setattr(rede, "_PARADOS", {})
        pegar = m.pegar if hasattr(m, "pegar") else m.Cliente(1).get
        with pytest.raises(rede.Bloqueio):
            pegar("https://dadosabertos.camara.leg.br/x")
    assert esperas == []


def test_agente_com_tarefa_e_contato(monkeypatch):
    monkeypatch.delenv("LEGIS_CONTATO", raising=False)
    assert rede.agente("censo") == "legis-pesquisa/1.0 (dados abertos; censo)"
    monkeypatch.setenv("LEGIS_CONTATO", "contato@exemplo.invalid")
    assert rede.agente("censo") == "legis-pesquisa/1.0 (dados abertos; censo; contato@exemplo.invalid)"


def _literais_de_agente(fonte: str) -> list[str]:
    import ast
    return [n.value for n in ast.walk(ast.parse(fonte)) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and any(n.value.startswith(p) for p in ("legis-pesquisa/", "legis/0.", "CamaraAberta/"))]


def test_um_so_user_agent_no_codigo():
    """O User-Agent é escrito só em legis/rede.py; todo o resto o pede a rede.agente()."""
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    achados = {}
    for p in raiz.rglob("*.py"):
        rel = p.relative_to(raiz).as_posix()
        if rel.startswith(("tests/", ".")) or "__pycache__" in rel:
            continue
        lits = _literais_de_agente(p.read_text(encoding="utf-8"))
        if lits:
            achados[rel] = lits
    assert set(achados) == {"legis/rede.py"}, achados


def test_controle_positivo_literal_de_agente_e_achado():
    assert _literais_de_agente('UA = "legis/0.1 (x)"\nA = "CamaraAberta/0.1"\nB = "outra coisa"\n') == \
        ["legis/0.1 (x)", "CamaraAberta/0.1"]


@pytest.mark.robots_real
@pytest.mark.parametrize("modulo", ["legis.benchmark_senado", "legis.benchmark_camara"])
def test_download_do_benchmark_obedece_robots_e_para_em_403(monkeypatch, modulo):
    import importlib
    import urllib.request
    m = importlib.import_module(modulo)
    p = _rede(monkeypatch, {"https://a.exemplo.invalid/robots.txt": b"User-agent: *\nDisallow: /fechado\n",
                            "https://a.exemplo.invalid/aberto": b"ok",
                            "https://a.exemplo.invalid/bloqueia": (403, {})})
    abrir = lambda u: m._abrir_padrao(urllib.request.Request(u, headers={"User-Agent": rede.agente()}), 5)
    with abrir("https://a.exemplo.invalid/aberto") as r:
        assert r.read() == b"ok"
    with pytest.raises(rede.Bloqueio, match="robots"):
        abrir("https://a.exemplo.invalid/fechado/x")
    with pytest.raises(rede.Bloqueio, match="HTTP 403"):
        abrir("https://a.exemplo.invalid/bloqueia")
    with pytest.raises(rede.Bloqueio, match="parado"):
        abrir("https://a.exemplo.invalid/aberto")
    assert [u for u, _ in p] == ["https://a.exemplo.invalid/robots.txt", "https://a.exemplo.invalid/aberto",
                                 "https://a.exemplo.invalid/bloqueia"]
