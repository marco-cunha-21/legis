"""Testes do censo. Nenhum toca a rede.

O que se testa aqui é o que erraria sem dar erro numa base de 300 linhas: um
estrato sumindo da amostra, um `?` virando D, um registro afirmando sem
evidência, e o verificador aprovando o que deveria refutar.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from legis import censo


# ---------------------------------------------------------------------------
# Estratificação e amostra
# ---------------------------------------------------------------------------

def _universo(n_por_estrato=40):
    saida = []
    i = 0
    for uf, reg in (("GO", "CO"), ("SP", "SE"), ("AM", "N"), ("BA", "NE"),
                    ("RS", "S")):
        for pop in (1_000, 10_000, 50_000, 200_000, 900_000):
            for k in range(n_por_estrato):
                i += 1
                saida.append({"ibge": f"{i:07d}", "municipio": f"M{i}", "uf": uf,
                              "regiao": reg, "populacao": pop,
                              "estrato": f"{reg}|{censo.faixa_de(pop)}",
                              "slug": f"m{i}"})
    return saida


def test_amostra_e_estratificada_e_nenhum_estrato_some():
    """Amostra simples seria dominada pelos pequenos, que são a maioria, e
    justamente os extremos têm infraestrutura diferente."""
    u = _universo()
    a = censo.amostrar(u, n=100)
    assert len(a) == 100
    estratos_u = {m["estrato"] for m in u}
    estratos_a = {m["estrato"] for m in a}
    assert estratos_a == estratos_u, "estrato inteiro sumiu da amostra"


def test_amostra_e_reproduzivel():
    """Semente fixa: 'a distribuição mudou' não pode ser ruído de sorteio."""
    u = _universo()
    assert ([m["ibge"] for m in censo.amostrar(u, n=60)]
            == [m["ibge"] for m in censo.amostrar(u, n=60)])
    outra = [m["ibge"] for m in censo.amostrar(u, n=60, semente=1)]
    assert outra != [m["ibge"] for m in censo.amostrar(u, n=60)]


def test_faixa_e_regiao():
    assert censo.faixa_de(4_999) == "ate5k"
    assert censo.faixa_de(5_000) == "5k-20k"
    assert censo.faixa_de(None) == "?"
    assert censo.regiao_de("GO") == "CO" and censo.regiao_de("XX") == "?"


def test_slug_tira_acento_e_pontuacao():
    assert censo.slug("Goiânia") == "goiania"
    assert censo.slug("São João d'Aliança") == "saojoaodalianca"


# ---------------------------------------------------------------------------
# Classificação: `?` é resposta, não falha
# ---------------------------------------------------------------------------

def _reg(**kw):
    base = {"ibge": "1", "dominio": {"valor": "x.go.leg.br"},
            "sapl": {"presente": False}, "transmissao": {"plataforma": None},
            "ata": {"publica": False}}
    base.update(kw)
    return base


def test_sapl_validado_e_nivel_A():
    r = _reg(sapl={"presente": True, "caminho": "/api/x"})
    assert censo.classificar(r)["nivel"] == "A"


def test_youtube_e_nivel_B_e_facebook_e_C():
    assert censo.classificar(_reg(transmissao={"plataforma": "youtube"}))["nivel"] == "B"
    assert censo.classificar(_reg(transmissao={"plataforma": "facebook"}))["nivel"] == "C"
    assert censo.classificar(_reg(transmissao={"plataforma": "proprio"}))["nivel"] == "C"


def test_sem_dominio_nao_vira_D():
    """Sem domínio, o nível é `?`: empurrar "não sei" para "não transmite"
    transformaria falta de sinal em sinal."""
    assert censo.classificar(_reg(dominio=None))["nivel"] == "?"


def test_dominio_responde_sem_sinal_e_D():
    assert censo.classificar(_reg())["nivel"] == "D"


# ---------------------------------------------------------------------------
# Verificador: a tarefa dele é refutar
# ---------------------------------------------------------------------------

def _com_evidencia(tmp_path, campo, conteudo=b"<html>x</html>", **extra):
    d = tmp_path / "evidencias" / "1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "e.html").write_bytes(conteudo)
    return {"evidencia": "evidencias/1/e.html",
            "sha256": hashlib.sha256(conteudo).hexdigest(), **extra}


def test_verificador_reprova_afirmacao_sem_evidencia():
    r = _reg(sapl={"presente": True, "evidencia": None, "sha256": None})
    r["classificacao"] = {"nivel": "A"}
    assert any("sem evidência" in p for p in censo.verificar(r, Path("/tmp")))


def test_verificador_reprova_sha256_que_nao_confere(tmp_path):
    ev = _com_evidencia(tmp_path, "dominio")
    ev["sha256"] = "0" * 64
    r = _reg(dominio={"valor": "x", **ev})
    r["classificacao"] = {"nivel": "D"}
    assert any("sha256" in p for p in censo.verificar(r, tmp_path))


def test_verificador_reprova_evidencia_ausente_do_disco(tmp_path):
    r = _reg(dominio={"valor": "x", "evidencia": "evidencias/1/nao-existe.html",
                      "sha256": "0" * 64})
    r["classificacao"] = {"nivel": "D"}
    assert any("não existe em disco" in p for p in censo.verificar(r, tmp_path))


def test_verificador_reprova_nivel_A_sem_sapl():
    r = _reg(sapl={"presente": False})
    r["classificacao"] = {"nivel": "A"}
    assert any("nível A sem endpoint SAPL" in p for p in censo.verificar(r, Path("/tmp")))


def test_verificador_reprova_nivel_D_com_sinal():
    r = _reg(transmissao={"plataforma": "youtube"})
    r["classificacao"] = {"nivel": "D"}
    assert any("nível D com sinal" in p for p in censo.verificar(r, Path("/tmp")))


def test_verificador_aprova_registro_coerente(tmp_path):
    ev = _com_evidencia(tmp_path, "dominio")
    r = _reg(dominio={"valor": "x", **ev},
             transmissao={"plataforma": "youtube", **ev})
    r["classificacao"] = {"nivel": "B", "verificado_por": "regra", "confianca": 0.8}
    assert censo.verificar(r, tmp_path) == []


# ---------------------------------------------------------------------------
# Schema do SAPL: 200 não basta
# ---------------------------------------------------------------------------

def test_schema_sapl_exige_forma_de_drf():
    assert censo._schema_sapl(b'{"count": 3, "results": []}') is True
    assert censo._schema_sapl(b'[]') is True
    assert censo._schema_sapl(b'{"mensagem": "ok"}') is False
    assert censo._schema_sapl(b'<html>200 mas nao e json</html>') is False


def test_wilson():
    lo, hi = censo.wilson(50, 100)
    assert lo < 0.5 < hi and 0.39 < lo < 0.41 and 0.59 < hi < 0.61
    assert censo.wilson(0, 0) == (0.0, 0.0)


# ---------------------------------------------------------------------------
# robots.txt: proibir e não responder são coisas diferentes
# ---------------------------------------------------------------------------

def _fetcher_com_robots(monkeypatch, tmp_path, efeito):
    f = censo.Fetcher(raiz=tmp_path, pausa_s=0.0)
    import urllib.error, urllib.request

    class _R:
        def __init__(self, b): self.b = b
        def read(self, *a): return self.b
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def falso(req, timeout=None):
        if isinstance(efeito, Exception):
            raise efeito
        return _R(efeito)
    monkeypatch.setattr(urllib.request, "urlopen", falso)
    return f


def test_robots_indisponivel_nao_e_proibicao(monkeypatch, tmp_path):
    """503 no /robots.txt de uma API pública é indisponibilidade, não diretiva.

    `RobotFileParser.can_fetch` devolve False quando `read()` falhou, porque
    `last_checked` fica zerado: o censo travou inteiro por isso na primeira
    execução, sem que ninguém tivesse proibido nada.
    """
    import urllib.error
    f = _fetcher_com_robots(monkeypatch, tmp_path,
                            urllib.error.HTTPError("u", 503, "x", {}, None))
    assert f._pode("https://exemplo.gov.br/api") is True
    assert "exemplo.gov.br" in f.robots_indisponivel


def test_robots_403_e_proibicao(monkeypatch, tmp_path):
    import urllib.error
    f = _fetcher_com_robots(monkeypatch, tmp_path,
                            urllib.error.HTTPError("u", 403, "x", {}, None))
    assert f._pode("https://exemplo.gov.br/api") is False


def test_robots_com_disallow_e_obedecido(monkeypatch, tmp_path):
    f = _fetcher_com_robots(monkeypatch, tmp_path,
                            b"User-agent: *\nDisallow: /privado\n")
    assert f._pode("https://exemplo.gov.br/privado/x") is False
    assert f._pode("https://exemplo.gov.br/publico") is True


def test_robots_404_significa_sem_robots(monkeypatch, tmp_path):
    import urllib.error
    f = _fetcher_com_robots(monkeypatch, tmp_path,
                            urllib.error.HTTPError("u", 404, "x", {}, None))
    assert f._pode("https://exemplo.gov.br/qualquer") is True


def test_descomprime_gzip_declarado_e_nao_declarado():
    """Servidor que comprime sem declarar faria o município sair como 'site
    vazio': o modo de falha mais confuso possível."""
    import gzip
    bruto = b'{"count": 1, "results": []}'
    z = gzip.compress(bruto)
    assert censo._descomprimir(z, "gzip") == bruto
    assert censo._descomprimir(z, None) == bruto, "gzip sem Content-Encoding"
    assert censo._descomprimir(bruto, None) == bruto


def test_uf_sai_das_duas_hierarquias_do_ibge():
    """A malha antiga e a nova coexistem; município criado depois de 2017 pode
    ter só a nova. Assumir uma derruba a carga inteira por causa de uma linha."""
    antiga = {"microrregiao": {"mesorregiao": {"UF": {"id": 52, "sigla": "GO"}}}}
    nova = {"microrregiao": None,
            "regiao-imediata": {"regiao-intermediaria": {"UF": {"id": 51,
                                                               "sigla": "MT"}}}}
    assert censo._uf_do_ibge(antiga)["sigla"] == "GO"
    assert censo._uf_do_ibge(nova)["sigla"] == "MT"
    assert censo._uf_do_ibge({"microrregiao": None}) is None


# ---------------------------------------------------------------------------
# Controle positivo do detector de SAPL
# ---------------------------------------------------------------------------

def test_schema_sapl_aceita_o_payload_real_do_sapl():
    """Controle positivo, com a forma que o SAPL de verdade devolve.

    Sem um controle positivo, "0% SAPL" é indistinguível de detector inerte:
    e essa é justamente a conclusão que o censo existe para produzir.
    """
    real = (b'{"pagination":{"links":{"next":"http://sapl.x.ro.leg.br/api/'
            b'parlamentares/parlamentar/?page=2","previous":null},'
            b'"total_entries":13},"results":[{"id":1,"nome_parlamentar":"X"}]}')
    assert censo._schema_sapl(real) is True


def test_sapl_e_procurado_no_subdominio_antes_do_portal():
    """O portal e o SAPL são hosts diferentes.

    `espigaodoeste.ro.leg.br` roda Joomla e dá 404 em toda rota de API;
    `sapl.espigaodoeste.ro.leg.br` responde 200 com o payload do SAPL.
    Procurar só no portal reportava zero SAPL onde havia SAPL.
    """
    assert censo.hosts_sapl("espigaodoeste.ro.leg.br")[0] == "sapl.espigaodoeste.ro.leg.br"
    assert censo.hosts_sapl("www.camarax.sp.gov.br")[0] == "sapl.camarax.sp.gov.br"
    assert "camarax.sp.gov.br" in censo.hosts_sapl("www.camarax.sp.gov.br")


# ---------------------------------------------------------------------------
# Detector de não-progresso
# ---------------------------------------------------------------------------

def _municipios(n):
    return [{"ibge": f"{i:07d}", "municipio": f"M{i}", "uf": "GO",
             "regiao": "CO", "populacao": 10_000, "estrato": "CO|5k-20k",
             "slug": f"m{i}"} for i in range(1, n + 1)]


def test_para_quando_duas_rodadas_seguidas_nao_resolvem_ninguem(tmp_path,
                                                               monkeypatch):
    """O laço girando não pode parecer execução normal.

    Um alvo que passou a recusar tudo produziria 300 iterações de falha com o
    mesmo formato de uma corrida boa; o censo tem de parar e dizer por quê.
    """
    monkeypatch.setattr(censo, "carregar_universo", lambda f, **k: _municipios(200))
    monkeypatch.setattr(censo, "amostrar", lambda u, **k: u)
    monkeypatch.setattr(censo, "coletar",
                        lambda f, m: {**m, "pendencias": [], "dominio": None,
                                      "sapl": {"presente": None},
                                      "transmissao": {"plataforma": None},
                                      "ata": {"publica": None}})
    r = censo.rodar(n=200, raiz=tmp_path, pausa_s=0.0)
    assert r["parada"] is not None
    assert "não-progresso" in r["parada"]
    # parou cedo: 2 rodadas de 25, não as 200
    assert len(r["base"]) <= censo.TAM_RODADA * censo.RODADAS_SEM_PROGRESSO + 5


def test_nao_para_quando_ha_progresso(tmp_path, monkeypatch):
    """Contra-exemplo: municípios que resolvem não disparam a parada."""
    monkeypatch.setattr(censo, "carregar_universo", lambda f, **k: _municipios(60))
    monkeypatch.setattr(censo, "amostrar", lambda u, **k: u)
    monkeypatch.setattr(censo, "coletar",
                        lambda f, m: {**m, "pendencias": [],
                                      "dominio": {"valor": "x.go.leg.br",
                                                  "metodo": "padrao_leg_br",
                                                  "evidencia": None,
                                                  "sha256": None},
                                      "sapl": {"presente": False},
                                      "transmissao": {"plataforma": "youtube"},
                                      "ata": {"publica": False}})
    r = censo.rodar(n=60, raiz=tmp_path, pausa_s=0.0)
    assert r["parada"] is None
    assert len(r["base"]) == 60
