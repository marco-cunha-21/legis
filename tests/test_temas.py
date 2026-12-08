import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "coleta" / "temas"))
import temas as T  # noqa: E402


def test_controle_positivo_cada_tema():
    casos = {"saude": "Institui o programa de atendimento no hospital municipal",
             "educacao": "Dispõe sobre a merenda escolar nas escolas da rede municipal",
             "seguranca": "Cria a guarda municipal e dá outras providências",
             "transporte": "Altera o itinerário das linhas de ônibus e o transporte coletivo",
             "ambiente": "Institui a coleta seletiva e a reciclagem de resíduos sólidos",
             "assistencia": "Cria o conselho municipal dos direitos da pessoa idosa",
             "economia": "Abre crédito adicional suplementar ao orçamento de 2026",
             "cidade": "Altera o plano diretor e o zoneamento urbano",
             "cultura": "Institui o festival de música e cultura popular",
             "homenagens": "Concede título de cidadão honorário a Fulano de Tal",
             "administracao": "Dispõe sobre o plano de carreira dos servidores municipais"}
    for t, e in casos.items():
        assert t in T.temas(e), (t, e, T.temas(e))


def test_controle_negativo_rito_e_radiodifusao():
    assert T.temas("Requer regime de urgência para tramitação do Projeto de Lei n. 12/2025") == []
    assert T.temas("Aprova o ato que autoriza a Associação Cultural X a executar serviço de radiodifusão comunitária") == []
    assert "transporte" not in T.temas("após o trânsito em julgado da sentença")
    assert "transporte" not in T.temas("pessoa com mobilidade reduzida")


def test_mapa_oficial_so_para_temas_do_portal():
    assert set(T.MAPA_OFICIAL.values()) <= set(T.NOMES)
