"""Rascunho do site nacional: só câmara com votação conferida ganha página."""
from __future__ import annotations

from legis.sapl_ingestao import Acervo
from legis.sitio_nacional import construir
from tests.test_pagina_sapl import _ac


def test_capa_e_pagina_so_com_conferida(tmp_path):
    acervo = tmp_path / "acervo"
    _ac(acervo / "111")                       # votação coerente -> conferida
    _ac(acervo / "222", sim=3)                # soma diverge -> sem página
    for d in ("111", "222"):
        Acervo(acervo / d).gravar_estado({})
    desc = {"111": {"ibge": "111", "municipio": "Alfa", "uf": "GO", "presente": True},
            "222": {"ibge": "222", "municipio": "Beta", "uf": "GO", "presente": True}}
    vita = {"111": {"ibge": "111", "municipio": "Alfa", "uf": "GO", "medido": True,
                    "vivo_90d": True, "populacao": 10, "votacoes": 5},
            "222": {"ibge": "222", "municipio": "<b>Beta</b>", "uf": "GO", "medido": True,
                    "vivo_90d": True, "populacao": 5, "votacoes": 3}}
    r = construir(tmp_path / "site", acervo, desc, vita)
    assert r["camaras_com_pagina"] == 1 and r["votacoes_conferidas"] == 1
    capa = (tmp_path / "site" / "index.html").read_text()
    assert "camara/111/index.html" in capa and "camara/222" not in capa
    assert "&lt;b&gt;Beta&lt;/b&gt;" in capa, "nome vindo de fora é escapado"
    assert "Rascunho, não publicado" in capa
    assert (tmp_path / "site" / "camara" / "111" / "sessao-10.html").exists()


def test_modo_artefato_sem_esqueleto_e_sem_iframe(tmp_path):
    acervo = tmp_path / "acervo"
    _ac(acervo / "111")
    Acervo(acervo / "111").gravar_estado({})
    desc = {"111": {"ibge": "111", "municipio": "Alfa", "uf": "GO", "presente": True}}
    vita = {"111": {"ibge": "111", "municipio": "Alfa", "uf": "GO", "medido": True,
                    "vivo_90d": True, "populacao": 10, "votacoes": 5}}
    construir(tmp_path / "site", acervo, desc, vita, artefato=True)
    capa = (tmp_path / "site" / "index.html").read_text()
    assert not capa.startswith("<!doctype") and capa.startswith("<title>")
    sess = (tmp_path / "site" / "camara" / "111" / "sessao-10.html").read_text()
    assert "<iframe" not in sess and "youtube.com/watch?v=ABCDEFGHIJK" in sess
    assert sess.startswith("<!doctype html>")
