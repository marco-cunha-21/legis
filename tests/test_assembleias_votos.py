"""ALRN (RN): votos nominais de plenário (`assembleias_api.py rn votos`).

As fixtures de documento real que este arquivo lia saíram do público (docs/fixtures.md); os testes que ficaram usam dados escritos no próprio teste, inventados.
"""
import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
FX = RAIZ / "tests" / "fixtures" / "assembleias_api"


def _mod(nome, caminho):
    s = importlib.util.spec_from_file_location(nome, caminho)
    m = importlib.util.module_from_spec(s)
    sys.modules[nome] = m
    s.loader.exec_module(m)
    return m


A = _mod("assembleias_api_votos", RAIZ / "coleta" / "assembleias_api.py")
fxj = lambda n: json.loads((FX / n).read_text(encoding="utf-8"))   # noqa: E731
REUNIAO = {"id": 98100, "numero": 84, "dataInicio": "2088-09-14T10:30:00.000Z", "situacao": "R",
           "tipoReuniao": {"id": 1, "nome": "Sessão Plenária Ordinária"}}


def _sessao(det):
    return [{"id": str(x["id"]), "estado": A.rn_estado(x.get("evento"))} for x in det["presenca"]["dados"]]


def _cand(pid, emenda=None):
    vs, _ = A.rn_pauta_votadas(fxj("rn_pauta_sessao.json"), 1)
    return next(c for c in vs if c["id"] == pid and ((c["emenda"] or {}).get("id") == emenda))


# --- pauta ---------------------------------------------------------------------------------------------------------


# --- extrato e conferência -----------------------------------------------------------------------------------------


def test_voto_so_dos_valores_do_portal():
    assert [A.rn_voto(x) for x in (1, 0, 2, "votou")] == ["Sim", "Não", "Abstenção", "Votou"]
    assert A.rn_voto(True) == "desconhecido:True" and A.rn_voto(3) == "desconhecido:3" and A.rn_voto(None) == "desconhecido:None"


def test_completude_acusa_votacao_que_a_pauta_nao_trouxe():
    nossas = [{"id": 1, "reuniao": 10, "emenda": None}, {"id": 2, "reuniao": 10, "emenda": {"id": 5}}]
    ult = [{"processo": 1, "reuniao": 10, "resultado": "A"}, {"processo": 3, "reuniao": 10, "resultado": "R"},
           {"processo": 4, "reuniao": 99, "resultado": "A"}, {"processo": 5, "reuniao": 10, "resultado": "N"}]
    c = A.completude(nossas, ult, {10})
    assert c["n_na_lista_e_fora_da_pauta"] == 1 and c["na_lista_e_fora_da_pauta"] == [(3, 10)]
    assert A.completude(nossas, ult[:1], {10})["n_na_lista_e_fora_da_pauta"] == 0   # controle


# --- ponta a ponta com cliente falso -------------------------------------------------------------------------------


class _Resp:
    def __init__(self, corpo, st=200, tipo="application/json"):
        self._c, self.status, self.headers = corpo, st, {"Content-Type": tipo}

    def read(self):
        return self._c

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

