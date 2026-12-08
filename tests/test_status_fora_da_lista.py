"""status.py, erro conhecido "fora_da_lista": conta todos os nomes que votaram e aparecem sem ficha, inclusive os das
câmaras que não publicam lista de presença (em 12/11/2026, copiar_votos_municipais.py separou
juncao.fora_da_lista_camara_sem_lista, 252 na coleta de 12/11, e a linha da página de situação passou a mostrar só 304
dos 556)."""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal" / "gerador"))
import status as S  # noqa: E402


def _fora(tmp_path, juncao):
    (tmp_path / "votos").mkdir(exist_ok=True)
    (tmp_path / "votos" / "resumo.json").write_text(json.dumps({"juncao": juncao}), encoding="utf-8")
    return [e for e in S.detectores(tmp_path) if e["id"] == "fora_da_lista"]


def test_soma_as_camaras_sem_lista(tmp_path):
    (e,) = _fora(tmp_path, {"fora_da_lista": 304, "fora_da_lista_camara_sem_lista": 252,
                            "camaras_sem_lista": [str(i) for i in range(25)]})
    assert e["n"] == 556
    assert "304" in e["o_que"] and "252" in e["o_que"] and "25 câmaras" in e["o_que"]
    assert e["campo"] == "juncao.fora_da_lista + juncao.fora_da_lista_camara_sem_lista"
    assert e["detalhe"] == {"camara_com_lista": 304, "camara_sem_lista": 252}


def test_arquivo_antigo_sem_o_campo_novo(tmp_path):
    (e,) = _fora(tmp_path, {"fora_da_lista": 556})
    assert e["n"] == 556 and "252" not in e["o_que"]


def test_so_camaras_sem_lista_ainda_aparece(tmp_path):
    # controle: com 0 na parte "com lista", a linha não pode sumir
    (e,) = _fora(tmp_path, {"fora_da_lista": 0, "fora_da_lista_camara_sem_lista": 3, "camaras_sem_lista": ["1"]})
    assert e["n"] == 3 and "1 câmara que não publica" in e["o_que"]


def test_zero_nos_dois_nao_gera_linha(tmp_path):
    assert _fora(tmp_path, {"fora_da_lista": 0, "fora_da_lista_camara_sem_lista": 0}) == []
