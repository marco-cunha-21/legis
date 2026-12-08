"""copiar_votos_municipais.py: placar divergente contado uma vez e "fora da lista" separado por câmara.

O resumo dizia 133 placares divergentes e, no mesmo arquivo, verificacao.placar_diverge 134 (lido de uma
verificacao.json anterior à regra do "Abster" de Barra Mansa). A conferência do placar agora é recalculada dos
arquivos copiados, com a mesma regra da página (Sim, Não, Abstenção + Abster), e os dois números são um só.
Quem votou numa câmara que não tem lista de vereadores no Legis não é "fora da lista atual"; a contagem separa.
"""
import json, subprocess, sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
SCRIPT = RAIZ / "portal" / "gerador" / "copiar_votos_municipais.py"


def _vot(i, c, votos, tot):
    return {"id": i, "c": c, "data": "2026-05-01", "totais": dict(zip(("sim", "nao", "abstencoes"), tot)), "votos": votos,
            "materia": {}, "resultado": "Aprovado", "u": "https://h/sessao/1/resumo"}


def _montar(tmp):
    src, dst = tmp / "legis", tmp / "dst"
    src.mkdir(); dst.mkdir()
    vs = [
        _vot(1, "1", [[1, "Sim"], [2, "Sim"], [3, "Abster"]], (2, 0, 1)),        # "Abster" conta como abstenção: bate
        _vot(2, "1", [[1, "Sim"], [2, "Não"]], (2, 0, 0)),                       # diverge
        _vot(3, "2", [[7, "Sim"], [8, "Sim"]], (2, 0, 0)),                       # câmara 2: sem lista de vereadores
    ]
    json.dump({"votacoes": vs, "parlamentares_fora_da_lista": [{"c": "1", "id": 3, "n": "Fulano"}, {"c": "2", "id": 7, "n": "A"}, {"c": "2", "id": 8, "n": "B"}]},
              open(src / "votos-municipais-GO.json", "w"))
    json.dump({"meta": {"contagens": {"parlamentares_fora_da_lista": 9}}, "camaras": []}, open(src / "votos-municipais-indice.json", "w"))
    # verificação antiga, com outro número de divergentes: não pode mais ser a fonte do número
    json.dump({"check1": {"com_totais": 3, "batem": 1, "divergem": 2}, "check2": [{"igual": True}]}, open(src / "verificacao.json", "w"))
    json.dump({"vereadores": [{"c": "1", "id": 1, "n": "X"}, {"c": "1", "id": 2, "n": "Y"}]}, open(dst / "vereadores.json", "w"))
    return src, dst


def test_placar_diverge_um_numero_so_e_com_abster(tmp_path):
    src, dst = _montar(tmp_path)
    subprocess.run([sys.executable, str(SCRIPT), str(src), str(dst)], check=True, capture_output=True)
    r = json.load(open(dst / "votos" / "resumo.json"))
    assert r["placar_diverge"] == 1
    assert r["verificacao"]["placar_diverge"] == 1 and r["verificacao"]["placar_bate"] == 2 and r["verificacao"]["placar_conferido"] == 3
    assert r["verificacao"]["recoleta_amostra"] == 1 and r["verificacao"]["recoleta_igual"] == 1


def test_fora_da_lista_separa_camara_sem_lista(tmp_path):
    src, dst = _montar(tmp_path)
    subprocess.run([sys.executable, str(SCRIPT), str(src), str(dst)], check=True, capture_output=True)
    j = json.load(open(dst / "votos" / "resumo.json"))["juncao"]
    assert j["fora_da_lista"] == 1                      # Fulano, câmara 1, que tem lista
    assert j["fora_da_lista_camara_sem_lista"] == 2     # câmara 2: não publica lista de presença
    assert j["camaras_sem_lista"] == ["2"]
    idx = json.load(open(dst / "votos-municipais-indice.json"))["meta"]["contagens"]
    assert idx["parlamentares_fora_da_lista"] == 1 and idx["parlamentares_em_camara_sem_lista"] == 2


def test_fora_da_lista_do_arquivo_bate_com_a_juncao(tmp_path):
    """A entrada 'fora da lista' de quem tem ficha no portal sai do arquivo copiado."""
    src, dst = _montar(tmp_path)
    p = src / "votos-municipais-GO.json"
    d = json.load(open(p)); d["parlamentares_fora_da_lista"].append({"c": "1", "id": 2, "n": "Y", "em_lista": False}); json.dump(d, open(p, "w"))
    subprocess.run([sys.executable, str(SCRIPT), str(src), str(dst)], check=True, capture_output=True)
    fora = json.load(open(dst / "votos" / "votos-municipais-GO.json"))["parlamentares_fora_da_lista"]
    assert [(x["c"], x["id"]) for x in fora] == [("1", 3), ("2", 7), ("2", 8)]
    j = json.load(open(dst / "votos" / "resumo.json"))["juncao"]
    assert len(fora) == j["fora_da_lista"] + j["fora_da_lista_camara_sem_lista"]
