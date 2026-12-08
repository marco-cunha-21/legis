"""coleta/vereadores_api/montar.py: o corte de "janela antiga" é o fim da coleta menos 90 dias, não uma data fixa
(em 12/11/2026 a data "2026-08-12" estava escrita à mão e ficaria errada na coleta seguinte)."""
import importlib.util, sys, types
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _build(hoje):
    falso = types.ModuleType("coletar"); falso.HOJE = hoje; falso.BASE = "/nao/usado"; falso.K = 5; falso.DESDE = "2025-02-01"
    sys.modules["coletar"] = falso
    try:
        spec = importlib.util.spec_from_file_location("vereadores_build", RAIZ / "coleta/vereadores_api/montar.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m
    finally:
        sys.modules.pop("coletar", None)


def test_corte_e_a_coleta_menos_90_dias():
    assert _build("2026-11-10").CORTE_ANTIGA == "2026-08-12"     # o valor que estava fixo, para a coleta de 10/11
    assert _build("2027-02-01").CORTE_ANTIGA == "2026-11-03"     # na coleta seguinte, o corte anda junto


def test_corte_aceita_data_com_hora():
    assert _build("2026-11-10").corte_antiga("2026-12-31T23:00:00+00:00") == "2026-10-02"
