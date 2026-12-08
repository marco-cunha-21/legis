"""Alagoas e Tocantins: coletadas pelo conector SAPL, fora do portal até a página saber mostrar casa sem votação atual."""
import importlib.util, json, sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from legis.assembleias import ASSEMBLEIAS, SO_COLETA  # noqa: E402
from legis.portal import construir as C  # noqa: E402

spec = importlib.util.spec_from_file_location("assembleias_script", RAIZ / "coleta" / "assembleias.py")
A = importlib.util.module_from_spec(spec); spec.loader.exec_module(A)


def test_so_coleta_nao_se_mistura_com_as_do_portal():
    assert set(SO_COLETA) == {"AL", "TO"} and not set(SO_COLETA) & set(ASSEMBLEIAS)


def test_ufs_escolhe_quem_sincroniza_e_nao_apaga_o_resumo_das_outras(tmp_path, monkeypatch):
    chamadas = []
    monkeypatch.setattr(A, "DIR", tmp_path); monkeypatch.setattr(A, "RESUMO", tmp_path / "resumo.json")
    (tmp_path / "resumo.json").write_text(json.dumps({"sincronizar": {"por_uf": {"AM": {}}}}))
    monkeypatch.setattr(A, "sincronizar_camara", lambda cli, ac, lote: chamadas.append(cli.base) or {"requisicoes": 0})
    A.main(["sincronizar", "--minutos", "0.05", "--ufs", "al,TO"])
    assert sorted(chamadas) == sorted(v[0] for v in SO_COLETA.values())       # só as duas pedidas
    r = json.loads((tmp_path / "resumo.json").read_text())
    assert r["sincronizar"] == {"por_uf": {"AM": {}}} and set(r["sincronizar:AL,TO"]["por_uf"]) == {"AL", "TO"}
    chamadas.clear()
    A.main(["sincronizar", "--minutos", "0.05"])                                # padrão: as do portal, sem AL/TO
    assert sorted(chamadas) == sorted(v[0] for v in ASSEMBLEIAS.values())


def test_uf_desconhecida_e_recusada():
    with pytest.raises(SystemExit):
        A.main(["sincronizar", "--ufs", "XX"])


def test_portal_pula_a_pasta_de_casa_so_coletada(tmp_path, monkeypatch):
    vistas = []
    def municipal(acervo, uf, *a, **k):
        vistas.append(uf); return [], {}, None
    monkeypatch.setattr(C.modelo, "municipal", municipal)
    for uf in ("AM", "AL", "TO"):
        (tmp_path / uf).mkdir(); (tmp_path / uf / "estado.json").write_text("{}")
    try:
        C.construir(tmp_path / "saida", assembleias_dir=tmp_path, feeds_municipais=False)
    except Exception:
        pass   # o resto da construção sem dados não interessa aqui; o laço das assembleias já rodou
    assert vistas == ["AM"]                                                     # controle positivo: AM entra
