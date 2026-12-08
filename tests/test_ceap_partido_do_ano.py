"""Cota parlamentar: o partido de cada deputado-ano é o dos votos de plenário daquele ano, não o partido de hoje que o
arquivo da cota grava em todas as linhas (coleta/ceap/montar.py, aplicar_partido_do_voto).
Caso inventado, no formato do que motivou a regra: o Deputado Exemplo A aparece com um partido no arquivo da cota e votou
por outro."""
import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ceap_build", RAIZ / "coleta" / "ceap" / "montar.py")
B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)


def _ceap():
    return {"por_deputado": {
        "1": {"nome": "Deputado Exemplo A", "anos": {"2023": {"total": 10, "partido": "PY", "uf": "ZZ"}, "2026": {"total": 5, "partido": "PY", "uf": "ZZ"}}},
        "2": {"nome": "Troca no ano", "anos": {"2026": {"total": 3, "partido": "PX", "uf": "YY"}}},
        "3": {"nome": "Sem voto", "anos": {"2024": {"total": 1, "partido": "PW", "uf": "XX"}}}}}


FED = {"deputados": [
    {"id": "1", "anos": {"2023": ["PX", 300, 0, 0, 0, 0], "2026": ["PY", 90, 0, 0, 0, 0]}},
    {"id": "2", "anos": {"2026": ["PZ", 100, 0, 0, 0, 0]},
     "pp": {"2026": [["PZ", 57, 0, 0, 0, 0, "2026-02-02", "2026-05-19"], ["PX", 43, 0, 0, 0, 0, "2026-05-20", "2026-10-14"]]}},
    {"id": "3", "anos": {"2023": ["PW", 10, 0, 0, 0, 0]}}]}


def test_partido_do_ano_vem_dos_votos():
    c = _ceap()
    n = B.aplicar_partido_do_voto(c, FED)
    d = c["por_deputado"]
    assert d["1"]["anos"]["2023"]["partido"] == "PX"           # o arquivo da cota dizia PY (partido de hoje)
    assert d["1"]["anos"]["2026"]["partido"] == "PY"              # controle: o ano em que ele já era do PY
    assert d["2"]["anos"]["2026"]["partido"] == "PX" and d["2"]["anos"]["2026"]["partidos"] == ["PZ", "PX"]
    assert d["3"]["anos"]["2024"]["partido"] is None and "sem voto" in d["3"]["anos"]["2024"]["partido_nota"]
    assert n == 2   # 1/2023 (PY -> PX) e 3/2024 (PW -> vazio); 2/2026 continua PX


def test_regra_escrita_diz_o_que_o_codigo_faz():
    r = (RAIZ / "coleta" / "ceap" / "regras.txt").read_text(encoding="utf-8")
    assert "Partido: o do último voto do deputado em plenário naquele ano" in r
    assert "Nome, partido e UF são os do lançamento mais recente do ano" not in r
