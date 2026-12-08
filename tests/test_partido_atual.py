"""portal/gerador/partido_atual.py: partido de hoje também para quem está fora da lista em exercício.
Os 5 casos são inventados (partidos, datas e situações escritos aqui), no formato de situacao-camara.json (último
status oficial da Câmara)."""
import importlib.util, json, subprocess, sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
SCRIPT = RAIZ / "portal/gerador/partido_atual.py"
spec = importlib.util.spec_from_file_location("pa", SCRIPT); PA = importlib.util.module_from_spec(spec); spec.loader.exec_module(PA)

CASOS = {"990880": ("PX", "PY", "2061-03-14"), "990881": ("PX", "PZ", "2060-08-02"),
         "990882": ("PW", "S.PART.", "2059-10-19"), "990883": ("PY", "PX", "2061-05-23"),
         "990884": ("PV1", "PV2", "2061-03-14")}


def _dados():
    F = {"deputados": [{"id": i, "p": a, "anos": {}} for i, (a, _, _) in CASOS.items()] +
                      [{"id": "1", "p": "PA1", "anos": {}}, {"id": "2", "p": "PA2", "anos": {}}]}
    C = {"coletado_em": "2026-11-11T11:15:10+00:00", "membros": [{"id": 1, "partido": "PA3"}]}
    S = {"deputados": {i: {"s": "Suplência", "p": b, "p_desde": d} for i, (_, b, d) in CASOS.items()}}
    return F, C, S


def test_fora_da_lista_ganha_o_partido_do_ultimo_status():
    F, C, S = _dados()
    assert PA.aplicar(F, C, S) == (1, 5)
    d = {x["id"]: x for x in F["deputados"]}
    for i, (_, b, de) in CASOS.items():
        assert d[i]["p"] == b and d[i]["p_desde"] == de and d[i]["p_fonte"] == "situacao"
        assert "p_em" not in d[i]                     # não vira "em exercício hoje"
    assert d["1"]["p"] == "PA3" and d["1"]["p_em"] == "2026-11-11"
    assert d["2"]["p"] == "PA2" and "p_em" not in d["2"]   # sem lista nem situação: fica como estava


def test_sem_situacao_comportamento_antigo(tmp_path):
    """Controle: sem o terceiro argumento, os 5 ficam com o partido antigo (é o defeito do censo)."""
    F, C, _ = _dados()
    (tmp_path / "f.json").write_text(json.dumps(F)); (tmp_path / "c.json").write_text(json.dumps(C))
    subprocess.run([sys.executable, str(SCRIPT), str(tmp_path / "f.json"), str(tmp_path / "c.json")], check=True,
                   capture_output=True)
    d = {x["id"]: x for x in json.loads((tmp_path / "f.json").read_text())["deputados"]}
    assert d["990880"]["p"] == "PX"
    (tmp_path / "s.json").write_text(json.dumps(_dados()[2]))
    subprocess.run([sys.executable, str(SCRIPT), str(tmp_path / "f.json"), str(tmp_path / "c.json"), str(tmp_path / "s.json")],
                   check=True, capture_output=True)
    d = {x["id"]: x for x in json.loads((tmp_path / "f.json").read_text())["deputados"]}
    assert d["990880"]["p"] == "PY"

