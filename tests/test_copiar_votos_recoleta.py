"""portal/gerador/copiar_votos_municipais.py: recoleta que falhou ao baixar não conta como diferença.

A checagem 2 de coleta/votos_municipais/conferir.py devolve, por votação da amostra, `igual` (a recoleta por outra URL
aconteceu) ou `erro` (o servidor não respondeu, bloqueou ou devolveu lista incompleta). Contados juntos, dez erros
davam "0 de 10 iguais", lido como divergência. Dados inventados.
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
         "votos": [[1, "Sim"], [2, "Sim"]], "materia": {}, "resultado": "Aprovado", "u": "https://exemplo.invalid/1"}
    json.dump({"votacoes": [v], "parlamentares_fora_da_lista": []}, open(src / "votos-municipais-GO.json", "w"))
    json.dump({"meta": {"contagens": {}}, "camaras": []}, open(src / "votos-municipais-indice.json", "w"))
    json.dump({"check2": check2}, open(src / "verificacao.json", "w"))
    json.dump({"vereadores": [{"c": "1", "id": 1, "n": "X"}, {"c": "1", "id": 2, "n": "Y"}]},
              open(dst / "vereadores.json", "w"))
    subprocess.run([sys.executable, str(SCRIPT), str(src), str(dst)], check=True, capture_output=True)
    return json.load(open(dst / "votos" / "resumo.json"))["verificacao"]


def test_dez_falhas_de_download_nao_viram_diferenca(tmp_path):
    r = _rodar(tmp_path, [{"c": "1", "id": i, "erro": "http_503"} for i in range(10)])
    assert (r["recoleta_igual"], r["recoleta_diferente"], r["recoleta_erro"], r["recoleta_amostra"]) == (0, 0, 10, 0)


def test_controle_diferenca_real_continua_contada(tmp_path):
    r = _rodar(tmp_path, [{"igual": True}] * 7 + [{"igual": False}] * 2 + [{"erro": "rede:Timeout"}])
    assert (r["recoleta_igual"], r["recoleta_diferente"], r["recoleta_erro"], r["recoleta_amostra"]) == (7, 2, 1, 9)
