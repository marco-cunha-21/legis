import importlib.util
from pathlib import Path

import pytest


@pytest.fixture()
def ms(tmp_path, monkeypatch):
    """O coletor de mandatos, com a pasta de trabalho numa pasta temporária do teste."""
    monkeypatch.setenv("MANDATOS_DIR", str(tmp_path))
    monkeypatch.setenv("VOTOS_MUNICIPAIS_DIR", str(tmp_path))
    monkeypatch.setenv("HOJE", "2026-11-11")
    spec = importlib.util.spec_from_file_location("ms", Path(__file__).resolve().parents[1] / "coleta/cadastros/mandatos_sapl.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_eventos_meio_da_legislatura(ms):
    ms.HOJE = "2026-11-11"
    r = {"legislatura": {"inicio": "2025-01-01", "fim": "2028-12-31"}, "mandatos": [
        {"p": 1, "n": "A", "titular": True, "inicio": "2025-01-01", "fim": "2028-12-31", "afastamento": None, "afastamento_tipo": None, "causa_fim": None, "u": "x"},
        {"p": 2, "n": "B", "titular": True, "inicio": "2026-09-11", "fim": "2028-12-31", "afastamento": None, "afastamento_tipo": None, "causa_fim": None, "u": "x"},
        {"p": 3, "n": "C", "titular": False, "inicio": "2025-01-01", "fim": "2026-09-11", "afastamento": "Extinção de Mandato", "afastamento_tipo": "F", "causa_fim": None, "u": "x"},
        {"p": 4, "n": "D", "titular": True, "inicio": "2025-01-01", "fim": "2028-12-31", "afastamento": "Licença Saúde", "afastamento_tipo": "A", "causa_fim": None, "u": "x"},
        {"p": 5, "n": "E", "titular": True, "inicio": "2025-01-01", "fim": "2027-01-01", "afastamento": None, "afastamento_tipo": None, "causa_fim": None, "u": "x"}]}
    ev = ms.eventos(r)
    tipos = {(e["tipo"], e["p"]) for e in ev}
    assert ("entrou", 2) in tipos and ("saiu", 3) in tipos and ("afastado", 4) in tipos
    assert not any(e["p"] == 1 for e in ev)
    assert not any(e["p"] == 5 and e["tipo"] == "saiu" for e in ev)   # fim no futuro não é saída
    assert [e for e in ev if e["p"] == 3][0]["causa"] == "Extinção de Mandato"
    assert [e for e in ev if e["p"] == 4][0]["d"] is None
