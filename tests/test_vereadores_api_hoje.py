"""coleta/vereadores_api/coletar.py: a data de corte da coleta (HOJE) sai do dia da execução, no horário de Brasília, e não
de uma data escrita à mão (até 12/11/2026 HOJE estava fixo em "2026-11-10", e a coleta seguinte continuaria
escolhendo as sessões e a legislatura daquele dia). VEREADORES_HOJE (ou HOJE, o mesmo nome que mandatos_sapl.py
usa) força a data, para teste e para refazer uma coleta."""
import datetime as dt, importlib.util, os, sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
PASTA = RAIZ / "coleta/vereadores_api"


def _run(tmp_path, monkeypatch, **env):
    for k in ("HOJE", "VEREADORES_HOJE"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("VEREADORES_DIR", str(tmp_path))          # sapl_vereadores.py cria a pasta e o log ali, não em dados/
    monkeypatch.syspath_prepend(str(PASTA))
    sys.modules.pop("sapl_vereadores", None)
    spec = importlib.util.spec_from_file_location("vereadores_run", PASTA / "coletar.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def test_sem_variavel_e_o_dia_da_execucao_em_brasilia(tmp_path, monkeypatch):
    m = _run(tmp_path, monkeypatch)
    assert m.HOJE != "2026-11-10" or dt.date.today().isoformat() == "2026-11-10"
    # 02:30 UTC de 13/11 ainda é 12/11 em Brasília (UTC-3)
    assert m.data_de_hoje({}, agora=dt.datetime(2026, 11, 13, 2, 30, tzinfo=dt.timezone.utc)) == "2026-11-12"
    assert m.data_de_hoje({}, agora=dt.datetime(2026, 11, 13, 3, 30, tzinfo=dt.timezone.utc)) == "2026-11-13"


def test_data_forcada(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, VEREADORES_HOJE="2027-02-01").HOJE == "2027-02-01"
    assert _run(tmp_path, monkeypatch, HOJE="2026-11-10").HOJE == "2026-11-10"


def test_data_forcada_invalida_para_a_coleta(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        _run(tmp_path, monkeypatch, VEREADORES_HOJE="10/11/2026")


def test_sessoes_depois_de_hoje_ficam_de_fora(tmp_path, monkeypatch):
    m = _run(tmp_path, monkeypatch, VEREADORES_HOJE="2026-11-10")
    ss = [{"id": i, "data_inicio": d} for i, d in enumerate(["2026-11-03", "2026-11-10", "2026-11-11"])]
    assert [s["data_inicio"] for s in m.pick_sessions(ss)] == ["2026-11-10", "2026-11-03"]
