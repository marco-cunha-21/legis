"""A conferência de placar acusa a divergência nos dois sentidos: placar publicado menor que a soma dos votos
individuais, placar publicado maior, e voto virado (um total sobe e o outro desce). Vale para
coleta/votos_municipais/conferir.py (função `placar`) e para legis/conferencia_sapl.py. Todos os casos são inventados."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from legis.conferencia_sapl import conferir
from legis.sapl_ingestao import Acervo

RAIZ = Path(__file__).resolve().parents[1]

# Três vereadores inventados: dois Sim e um Não.
VOTOS = [[1, "Sim"], [2, "Sim"], [3, "Não"]]
CASOS = {
    "bate": {"sim": 2, "nao": 1, "abstencoes": 0},
    "publicado_menor": {"sim": 1, "nao": 1, "abstencoes": 0},
    "publicado_maior": {"sim": 3, "nao": 1, "abstencoes": 0},
    "voto_virado": {"sim": 1, "nao": 2, "abstencoes": 0},
    "abstencao_a_menos": {"sim": 2, "nao": 0, "abstencoes": 0},
    "sem_totais": {"sim": None, "nao": None, "abstencoes": None},
}


@pytest.fixture(scope="module")
def placares(tmp_path_factory):
    """`placar` de cada caso, calculado num processo à parte: conferir.py importa os coletores pelo nome curto."""
    tmp = tmp_path_factory.mktemp("placar")
    pasta = RAIZ / "coleta" / "votos_municipais"
    codigo = (f"import sys, json; sys.path.insert(0, {str(pasta)!r}); import conferir; "
              "casos = json.load(sys.stdin); "
              "print(json.dumps({k: conferir.placar({'totais': t, 'votos': casos['votos']}) "
              "for k, t in casos['casos'].items()}))")
    env = {**os.environ, "VOTOS_MUNICIPAIS_DIR": str(tmp / "trabalho"), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", codigo], input=json.dumps({"votos": VOTOS, "casos": CASOS}),
                       cwd=tmp, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


def test_placar_que_bate(placares):
    assert placares["bate"] == {"ok": True, "diverg": {}, "zerados": False}
    assert placares["sem_totais"] is None


def test_placar_publicado_menor_que_a_soma_dos_votos(placares):
    p = placares["publicado_menor"]
    assert p["ok"] is False
    assert p["diverg"] == {"sim": {"publicado": 1, "individuais": 2}}


def test_placar_publicado_maior_que_a_soma_dos_votos(placares):
    p = placares["publicado_maior"]
    assert p["ok"] is False
    assert p["diverg"] == {"sim": {"publicado": 3, "individuais": 2}}


def test_placar_com_voto_virado_diverge_nos_dois_totais(placares):
    p = placares["voto_virado"]
    assert p["ok"] is False
    assert p["diverg"] == {"sim": {"publicado": 1, "individuais": 2}, "nao": {"publicado": 2, "individuais": 1}}


def test_placar_com_total_a_menos_e_o_resto_certo(placares):
    p = placares["abstencao_a_menos"]
    assert p["ok"] is False
    assert p["diverg"] == {"nao": {"publicado": 0, "individuais": 1}}


# --------------------------------------------------------------------------- legis/conferencia_sapl.py

def _votacao(tmp_path, sim, nao, abst=0):
    """Votação nominal inventada, com presença e mandato em ordem: só a soma pode divergir."""
    tabelas = dict(
        sessoes=[{"id": 10, "data_inicio": "2026-05-28"}],
        presenca=[{"id": p, "sessao_plenaria": 10, "parlamentar": p} for p in (1, 2, 3)],
        mandatos=[{"id": p, "parlamentar": p, "data_inicio_mandato": "2025-01-01",
                   "data_fim_mandato": "2028-12-31"} for p in (1, 2, 3)],
        ordem_dia=[{"id": 100, "sessao_plenaria": 10, "materia": 7, "tipo_votacao": 2, "resultado": "Aprovado"}],
        registros_votacao=[{"id": 1, "ordem": 100, "numero_votos_sim": sim, "numero_votos_nao": nao,
                            "numero_abstencoes": abst}],
        votos=[{"id": p, "votacao": 1, "parlamentar": p, "voto": v} for p, v in VOTOS])
    ac = Acervo(tmp_path)
    for nome, regs in tabelas.items():
        ac.anexar(nome, ({"registro": r, "fonte": f"https://sapl.exemplo.invalid/api/{nome}", "sha256_pagina": "x",
                          "coletado_em": "t"} for r in regs))
    return [f for f in conferir(ac)["fatos"] if f.tipo == "votacao"][0]


def _somas(f):
    return sorted(m for m in f.motivos if "soma diverge" in m)


def test_sapl_soma_que_bate_e_conferida(tmp_path):
    f = _votacao(tmp_path, sim=2, nao=1)
    assert f.estado == "conferido" and f.motivos == []


def test_sapl_registro_menor_que_a_soma_dos_votos(tmp_path):
    f = _votacao(tmp_path, sim=1, nao=1)
    assert f.estado == "inconsistente"
    assert _somas(f) == ["soma diverge em sim: registro diz 1, votos individuais somam 2"]


def test_sapl_registro_maior_que_a_soma_dos_votos(tmp_path):
    f = _votacao(tmp_path, sim=3, nao=1)
    assert f.estado == "inconsistente"
    assert _somas(f) == ["soma diverge em sim: registro diz 3, votos individuais somam 2"]


def test_sapl_voto_virado_diverge_nos_dois_totais(tmp_path):
    f = _votacao(tmp_path, sim=1, nao=2)
    assert f.estado == "inconsistente"
    assert _somas(f) == ["soma diverge em nao: registro diz 2, votos individuais somam 1",
                         "soma diverge em sim: registro diz 1, votos individuais somam 2"]
