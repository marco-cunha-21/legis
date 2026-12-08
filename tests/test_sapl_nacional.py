"""coleta/sapl_nacional.py: descoberta, sincronização e conferência, offline."""
from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path

import pytest

from legis.sapl import ErroSapl, ProibidoPorRobots

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def nac(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("sapl_nacional",
                                                  RAIZ / "coleta" / "sapl_nacional.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "DIR", tmp_path / "sn")
    monkeypatch.setattr(mod, "DESCOBERTA", tmp_path / "sn" / "descoberta.jsonl")
    monkeypatch.setattr(mod, "ACERVO", tmp_path / "sn" / "acervo")
    monkeypatch.setattr(mod, "RESUMO", tmp_path / "sn" / "resumo.json")
    monkeypatch.setattr(mod, "VITALIDADE", tmp_path / "sn" / "vitalidade.jsonl")
    return mod


M = {"ibge": "5210406", "municipio": "Ipameri", "uf": "GO", "slug": "ipameri",
     "populacao": 27000}


def test_host_no_padrao_do_interlegis(nac):
    assert nac.host_de(M) == "sapl.ipameri.go.leg.br"


def test_dns_que_nao_resolve_nao_e_sem_sapl(nac, monkeypatch):
    monkeypatch.setattr(nac, "_resolver", lambda h: [])
    r = nac.sondar(M)
    assert r["presente"] is None and r["motivo"] == "nao_achado_no_padrao"


def test_robots_que_proibe_nao_e_sem_sapl(nac, monkeypatch):
    monkeypatch.setattr(nac, "_resolver", lambda h: ["1.2.3.4"])

    class Cli:
        def __init__(self, base): pass
        def get(self, *a, **k): raise ProibidoPorRobots("robots proíbe")
    r = nac.sondar(M, cliente_de=Cli)
    assert r["presente"] is None and r["motivo"] == "robots_proibe"


def test_schema_conferido_marca_presente(nac, monkeypatch):
    monkeypatch.setattr(nac, "_resolver", lambda h: ["1.2.3.4"])

    class Cli:
        def __init__(self, base): self.base = base
        def get(self, *a, **k):
            return {"pagination": {"total_entries": 11}, "results": [{"id": 1}]}
    r = nac.sondar(M, cliente_de=Cli)
    assert r["presente"] is True and r["parlamentares_no_sapl"] == 11
    assert r["ips"] == ["1.2.3.4"]


def test_200_sem_cara_de_sapl_nao_e_presente(nac, monkeypatch):
    monkeypatch.setattr(nac, "_resolver", lambda h: ["1.2.3.4"])

    class Cli:
        def __init__(self, base): pass
        def get(self, *a, **k): return {"html": "portal Joomla"}
    assert nac.sondar(M, cliente_de=Cli)["presente"] is False


def test_descoberta_e_retomavel_e_resonda_so_erro_de_rede(nac, monkeypatch, tmp_path):
    uni = [dict(M, ibge=str(i), slug=f"c{i}") for i in range(5)]
    monkeypatch.setattr(nac, "RAIZ", tmp_path)
    (tmp_path / "dados" / "censo").mkdir(parents=True)
    (tmp_path / "dados" / "censo" / "universo.json").write_text(json.dumps(uni))
    sondados = []

    def sondar(m):
        sondados.append(m["ibge"])
        motivo = "nao_consegui_olhar" if m["ibge"] == "0" else "nao_achado_no_padrao"
        return {"ibge": m["ibge"], "motivo": motivo, "presente": None}
    monkeypatch.setattr(nac, "sondar", sondar)
    nac.descobrir(10, 2, 5)
    assert sorted(sondados) == ["0", "1", "2", "3", "4"]
    sondados.clear()
    nac.descobrir(10, 2, 5)
    assert sondados == ["0"], "só o erro de rede é sondado de novo"


def test_concorrencia_limitada_por_ip(nac, monkeypatch):
    """Oito câmaras no mesmo IP, limite 2: nunca mais de 2 conexões juntas."""
    DIRd = nac.DIR
    DIRd.mkdir(parents=True)
    for i in range(8):
        nac._anexar_descoberta({"ibge": str(i), "host": f"sapl.c{i}.go.leg.br",
                                "ips": ["9.9.9.9"], "presente": True, "populacao": i})
    ativos = {"agora": 0, "max": 0}
    trava = threading.Lock()

    import legis.sapl_ingestao as ing

    def sincronizar_camara(cli, acervo, orc):
        with trava:
            ativos["agora"] += 1
            ativos["max"] = max(ativos["max"], ativos["agora"])
        time.sleep(0.05)
        with trava:
            ativos["agora"] -= 1
        return {"requisicoes": 1}
    monkeypatch.setattr(ing, "sincronizar_camara", sincronizar_camara)

    class Cli:
        def __init__(self, base): pass
    r = nac.sincronizar(camaras=8, orcamento=5, trabalhadores=8, por_ip=2,
                        minutos=5, cliente_de=Cli)
    assert r["camaras"] == 8
    assert ativos["max"] <= 2, f"{ativos['max']} conexões simultâneas no mesmo IP"


def test_camara_ja_comecada_tem_prioridade(nac, monkeypatch):
    nac.DIR.mkdir(parents=True)
    nac._anexar_descoberta({"ibge": "grande", "host": "h1", "ips": ["1"], "presente": True,
                            "populacao": 10**6})
    nac._anexar_descoberta({"ibge": "comecada", "host": "h2", "ips": ["2"], "presente": True,
                            "populacao": 10})
    (nac.ACERVO / "comecada").mkdir(parents=True)
    (nac.ACERVO / "comecada" / "estado.json").write_text("{}")
    ordem = []
    import legis.sapl_ingestao as ing
    monkeypatch.setattr(ing, "sincronizar_camara",
                        lambda cli, ac, orc: ordem.append(ac.raiz.name) or {"requisicoes": 0})

    class Cli:
        def __init__(self, base): pass
    nac.sincronizar(camaras=1, orcamento=1, trabalhadores=1, por_ip=1, minutos=5,
                    cliente_de=Cli)
    assert ordem == ["comecada"], "terminar o que começou antes de abrir câmara nova"


@pytest.mark.parametrize("url,esperado", [
    ("https://www.youtube.com/watch?v=abc", "youtube"),
    ("http://youtu.be/abc", "youtube"),
    ("https://www.facebook.com/camara/videos/1", "facebook"),
    ("https://sapl.quatis.rj.leg.br/media/sessao/1.mp4", "proprio_dominio_publico"),
    ("https://www.camaramedina.mg.gov.br/tv/sessao.mp4", "proprio_dominio_publico"),
    ("https://vimeo.com/123", "outro"),
    ("", "sem_link"),
])
def test_hospedagem_da_midia(nac, url, esperado):
    assert nac._hospedagem(url) == esperado


def test_conferir_tudo_mede_midia_e_escreve_conferencia(nac):
    from legis.sapl_ingestao import Acervo
    ac = Acervo(nac.ACERVO / "123")
    ac.anexar("sessoes", ({"registro": r, "fonte": "f", "sha256_pagina": "x", "coletado_em": "t"}
                          for r in [{"id": 1, "url_video": "https://youtube.com/watch?v=a"},
                                    {"id": 2, "url_video": "https://sapl.x.go.leg.br/a.mp4",
                                     "url_audio": ""}]))
    ac.gravar_estado({})
    r = nac.conferir_tudo()
    assert r["camaras"] == 1
    assert r["midia_por_sessao"]["video"] == {"youtube": 1, "proprio_dominio_publico": 1}
    assert r["camaras_com_midia_no_proprio_servidor"] == 1
    assert (nac.ACERVO / "123" / "conferencia.json").exists()


def test_paginas_so_escreve_em_disco_e_nao_publica(nac):
    from legis.sapl_ingestao import Acervo
    ac = Acervo(nac.ACERVO / "123")
    ac.anexar("sessoes", [{"registro": {"id": 1, "data_inicio": "2026-01-01"},
                           "fonte": "f", "sha256_pagina": "x", "coletado_em": "t"}])
    ac.gravar_estado({})
    nac._anexar_descoberta({"ibge": "123", "municipio": "Ipameri", "uf": "GO", "presente": True})
    r = nac.gerar_paginas()
    assert r["publicado"] is False and r["camaras"] == 1
    assert (nac.DIR / "paginas" / "123" / "index.html").read_text().startswith(
        "<h1>Câmara Municipal de Ipameri (GO)</h1>")


def test_orcamento_da_camara_cabe_no_prazo(nac, monkeypatch):
    """Câmara iniciada perto do fim recebe só as requisições que cabem."""
    nac.DIR.mkdir(parents=True)
    nac._anexar_descoberta({"ibge": "1", "host": "h", "ips": ["1"], "presente": True,
                            "populacao": 1})
    recebido = []
    import legis.sapl_ingestao as ing
    monkeypatch.setattr(ing, "sincronizar_camara",
                        lambda cli, ac, orc: recebido.append(orc) or {"requisicoes": orc})

    class Cli:
        intervalo_s = 60.0
        def __init__(self, base): pass
    nac.sincronizar(camaras=1, orcamento=40, trabalhadores=1, por_ip=1, minutos=5,
                    cliente_de=Cli)
    assert recebido and recebido[0] <= 5, recebido


# --- vitalidade: câmara cadastrada não é câmara com registro vivo ---------
import datetime as _dt  # noqa: E402

HOJE = _dt.date(2026, 10, 22)


def _cli_votacao(data_hora, total=10):
    class Cli:
        def __init__(self, base): pass
        def get(self, caminho, **p):
            assert caminho == "api/sessao/registrovotacao/" and p.get("o") == "-id"
            res = [{"id": 9, "data_hora": data_hora}] if total else []
            return {"pagination": {"total_entries": total}, "results": res}
    return Cli


def test_vitalidade_viva_morta_e_vazia(nac):
    d = {"ibge": "1", "host": "h"}
    v = nac.medir_vitalidade(d, _cli_votacao("2026-10-21T15:15:36-03:00"), HOJE)
    assert v["vivo_90d"] and v["dias_desde"] == 1
    m = nac.medir_vitalidade(d, _cli_votacao("2021-11-22T10:00:00-03:00"), HOJE)
    assert m["medido"] and not m["vivo_90d"]
    z = nac.medir_vitalidade(d, _cli_votacao(None, total=0), HOJE)
    assert z["medido"] and z["votacoes"] == 0 and not z["vivo_90d"]


def test_vitalidade_robots_nao_e_morta(nac):
    class Cli:
        def __init__(self, base): pass
        def get(self, *a, **k): raise ProibidoPorRobots("x")
    v = nac.medir_vitalidade({"ibge": "1", "host": "h"}, Cli, HOJE)
    assert v["medido"] is False and v["motivo"] == "robots_proibe"


def test_vitalidade_pula_recente_e_sapl_vazio(nac):
    nac.DIR.mkdir(parents=True)
    for i, n in (("a", 10), ("b", 10), ("vazio", 0)):
        nac._anexar_descoberta({"ibge": i, "host": f"h{i}", "ips": ["1"], "presente": True,
                                "parlamentares_no_sapl": n, "populacao": 1})
    nac.VITALIDADE.write_text(json.dumps({"ibge": "a", "medido": True,
                                          "quando": "2026-10-20T00:00:00+00:00"}) + "\n")
    r = nac.vitalidade(5, 2, 2, _cli_votacao("2026-10-21T15:15:36-03:00"), HOJE)
    assert r["medidos_nesta_volta"] == 1, "só 'b': 'a' é recente e 'vazio' não tem vereador"


def test_fixture_isola_todo_arquivo_de_saida(nac):
    """Um teste escreveu vitalidade.jsonl no dados/ real (22/10/2026): toda
    constante de caminho do módulo tem de apontar para o tmp do teste."""
    for nome in dir(nac):
        v = getattr(nac, nome)
        if isinstance(v, Path) and nome.isupper() and nome != "RAIZ":
            assert str(v).startswith(str(nac.DIR)), f"{nome} aponta para fora do tmp: {v}"


def test_camara_viva_vem_antes_de_camara_maior_porem_parada(nac, monkeypatch):
    nac.DIR.mkdir(parents=True)
    nac._anexar_descoberta({"ibge": "grande_parada", "host": "h1", "ips": ["1"],
                            "presente": True, "populacao": 10**6})
    nac._anexar_descoberta({"ibge": "pequena_viva", "host": "h2", "ips": ["2"],
                            "presente": True, "populacao": 10})
    nac.VITALIDADE.write_text(json.dumps({"ibge": "pequena_viva", "medido": True,
                                          "vivo_90d": True, "quando": "2026-10-24"}) + "\n")
    ordem = []
    import legis.sapl_ingestao as ing
    monkeypatch.setattr(ing, "sincronizar_camara",
                        lambda cli, ac, orc: ordem.append(ac.raiz.name) or {"requisicoes": 0})

    class Cli:
        def __init__(self, base): pass
    nac.sincronizar(camaras=1, orcamento=1, trabalhadores=1, por_ip=1, minutos=5,
                    cliente_de=Cli)
    assert ordem == ["pequena_viva"]
