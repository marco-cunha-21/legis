"""O resumo da verificação dos votos municipais separa recoleta que não
aconteceu de recoleta que deu diferente.

`coleta/votos_municipais/conferir.py` (checagem 2) devolve, para cada votação
da amostra, ou `igual` (a recoleta por outra URL aconteceu) ou `erro` (o
servidor não respondeu, bloqueou ou devolveu lista incompleta). O resumo do
portal contava só `igual`, então dez erros viravam "0 de 10 iguais", que se
lê como divergência. Agora os erros são contados à parte (`recoleta_erro`) e
saem da amostra. Em 11/11/2026 a mesma checagem deu 10 de 10 iguais.
"""
import json
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
SCRIPT = RAIZ / "portal" / "gerador" / "copiar_votos_municipais.py"


def _rodar(tmp_path, check2):
    src, dst = tmp_path / "coleta", tmp_path / "portal"
    src.mkdir()
    dst.mkdir()
    v = {"id": 1, "c": "1", "data": "2026-05-01", "totais": {"sim": 2, "nao": 0, "abstencoes": 0},
         "votos": [[1, "Sim"], [2, "Sim"]], "materia": {}, "resultado": "Aprovado", "u": "https://h/sessao/1/resumo"}
    json.dump({"votacoes": [v], "parlamentares_fora_da_lista": []}, open(src / "votos-municipais-GO.json", "w"))
    json.dump({"meta": {"contagens": {}}, "camaras": []}, open(src / "votos-municipais-indice.json", "w"))
    json.dump({"check2": check2}, open(src / "verificacao.json", "w"))
    json.dump({"vereadores": [{"c": "1", "id": 1, "n": "X"}, {"c": "1", "id": 2, "n": "Y"}]},
              open(dst / "vereadores.json", "w"))
    subprocess.run([sys.executable, str(SCRIPT), str(src), str(dst)], check=True, capture_output=True)
    return json.load(open(dst / "votos" / "resumo.json"))["verificacao"]


def test_recoleta_bem_sucedida_conta_como_igual(tmp_path):
    r = _rodar(tmp_path, [{"igual": True}] * 3 + [{"igual": False}])
    assert r["recoleta_amostra"] == 4
    assert r["recoleta_igual"] == 3


def test_erro_de_recoleta_nao_conta_como_diferenca(tmp_path):
    r = _rodar(tmp_path, [{"erro": "http_503"}] * 9 + [{"igual": True}])
    assert r["recoleta_erro"] == 9
    assert r["recoleta_amostra"] == 1
    assert r["recoleta_igual"] == 1
