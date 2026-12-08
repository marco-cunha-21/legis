import csv, json, subprocess, sys
from pathlib import Path

R = Path(__file__).resolve().parents[1]


def test_empacota_minimo(tmp_path):
    d, c, o = tmp_path / "d", tmp_path / "c", tmp_path / "o"
    (d / "votos").mkdir(parents=True); c.mkdir()
    json.dump({"municipios": [{"ibge": "1", "m": "Teste", "uf": "TT"}]}, open(d / "municipal.json", "w"))
    json.dump({"vereadores": [{"c": "1", "id": 7, "n": "Ana", "p": "X"}]}, open(d / "vereadores.json", "w"))
    json.dump({"votacoes": [{"c": "1", "id": 3, "data": "2025-03-01", "votos": [[7, "Sim"]], "totais": {"sim": 1, "nao": 0, "abstencoes": 0}}]},
              open(d / "votos" / "votos-municipais-TT.json", "w"))
    json.dump({"deputados": [{"id": 1, "n": "B", "uf": "TT", "anos": {"2025": [ "P", 10, 9, 8, 7, 6]}}]}, open(d / "federal.json", "w"))
    for casa in ("camara", "senado"):
        json.dump({"coletado_em": "2026-11-11T00:00", "membros": [{"id": 1, "nome": "B", "partido": "P", "uf": "TT"}]}, open(c / f"{casa}.json", "w"))
    subprocess.run([sys.executable, str(R / "coleta/dados_abertos/empacotar.py"), str(d), str(c), str(o), "--versao", "0.0.1"], check=True)
    v = list(csv.DictReader(open(o / "votacoes-municipais.csv")))
    assert v[0]["placar_bate"] == "1" and v[0]["municipio"] == "Teste"
    assert list(csv.DictReader(open(o / "votos-municipais.csv")))[0]["nome"] == "Ana"
    man = json.load(open(o / "manifesto.json"))
    assert man["arquivos"]["votos-municipais.csv"]["linhas"] == 1 and len(man["zip"]["sha256"]) == 64
    assert not (o / "mudancas-federais.csv").exists()
