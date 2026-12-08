"""fatiar_pecs.py: índice leve, detalhe por balde idêntico ao de trilha.py, balde do autor; recusa se não fechar."""
import importlib.util, json
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fatiar_pecs", RAIZ / "coleta/pec/fatiar_pecs.py")
F = importlib.util.module_from_spec(spec); spec.loader.exec_module(F)


def _pecs(tmp_path):
    j = {"ordem": ["apresentada"], "rotulos": {"apresentada": "Apresentada"}, "conferencia": [], "pecs": {
        "10": {"s": "PEC 1/2000", "em": "e", "apr": "2000-01-01", "kw": "Tributo", "autor": {"n": "A", "dep": "70"},
               "situacao": {"txt": "Arquivada", "org": "MESA", "d": "2003-01-01", "ult": "texto longo"},
               "marcos": [{"e": "apresentada", "d": "2000-01-01", "org": "PLEN", "t": "Apresentação da PEC"}], "ate": "apresentada",
               "principal_id": 43},
        "43": {"s": "PEC 2/2001", "em": "f", "apr": "2001-01-01", "autor": {"n": "Senado"}, "situacao": {},
               "marcos": [], "ate": "apresentada"}}}
    p = tmp_path / "pecs-trilha.json"; p.write_text(json.dumps(j), encoding="utf-8")
    return p, j


def test_fatias(tmp_path):
    p, j = _pecs(tmp_path); D = tmp_path / "dados"
    F.main([str(p), str(D), "--baldes", "4"])
    idx = json.loads((D / "pecs.json").read_text())["pecs"]
    assert idx["10"]["marcos"] == [{"e": "apresentada", "d": "2000-01-01"}] and "kw" not in idx["10"]
    assert idx["10"]["situacao"] == {"txt": "Arquivada", "org": "MESA", "d": "2003-01-01"}
    assert json.loads((D / "pecs/2.json").read_text())["10"] == j["pecs"]["10"]     # 10 % 4
    assert json.loads((D / "pecs-kw.json").read_text()) == {"10": "Tributo"}
    dep = json.loads((D / "pecs-dep/2.json").read_text())                             # 70 % 4
    assert set(dep["pecs"]) == {"10", "43"} and dep["ordem"] == ["apresentada"]      # a principal vai junto


def test_recusa_quando_nao_fecha(tmp_path, monkeypatch):
    """Controle positivo: se o detalhe perder um campo no caminho, o fatiamento é recusado."""
    p, _ = _pecs(tmp_path)
    original = F._grava
    def perde(caminho, obj):
        if caminho.parent.name == "pecs":
            obj = {i: {k: v for k, v in r.items() if k != "kw"} for i, r in obj.items()}
        original(caminho, obj)
    monkeypatch.setattr(F, "_grava", perde)
    with pytest.raises(SystemExit, match="não reconstituem"):
        F.main([str(p), str(tmp_path / "dados"), "--baldes", "4"])
