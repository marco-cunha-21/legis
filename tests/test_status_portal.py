"""Página de status: o estado de cada fonte sai do que os arquivos registram (portal/gerador/status.py)."""
import datetime as dt, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal" / "gerador"))
import status as S  # noqa: E402

HOJE = dt.date(2026, 11, 11)


def _pasta(tmp_path, cad_mudancas, coletado="2026-11-11T11:15:10+00:00", senado_em="2026-11-10T21:55:37-03:00"):
    (tmp_path / "cadeiras.json").write_text(json.dumps({"gerado_em": coletado, "mudancas": cad_mudancas,
        "assembleias": {"al-mg": {"casa": "ALMG", "coletado_em": coletado}, "al-ac": {"casa": "ALAC", "coletado_em": coletado}}}))
    (tmp_path / "senado-votos.json").write_text(json.dumps({"meta": {"gerado_em": senado_em}}))
    (tmp_path / "federal.json").write_text(json.dumps({"deputados": []}))
    return tmp_path


def _f(fontes, fid):
    return next(f for f in fontes if f["id"] == fid)


def test_falha_antes_da_coleta_boa_nao_conta(tmp_path):
    p = _pasta(tmp_path, [{"em": "2026-11-11T10:25:30+00:00", "casa": "al-mg", "tipo": "falha_fonte", "detalhe": "reset"}])
    f = _f(S.avaliar(p, HOJE), "cadastro_assembleias")
    assert f["estado"] == "atual" and f["exibindo"] == "atual"


def test_falha_depois_da_coleta_boa_mostra_preservado(tmp_path):
    # controle positivo: a mesma falha, agora depois da última coleta boa
    p = _pasta(tmp_path, [{"em": "2026-11-11T12:00:00+00:00", "casa": "al-mg", "tipo": "falha_fonte", "detalhe": "reset"}])
    f = _f(S.avaliar(p, HOJE), "cadastro_assembleias")
    assert f["estado"] == "falhou" and f["exibindo"] == "preservado"
    assert [c["id"] for c in f["casas"] if c["exibindo"] == "preservado"] == ["al-mg"]


def test_desatualizado_e_sem_data(tmp_path):
    p = _pasta(tmp_path, [], senado_em="2026-10-01T00:00:00-03:00")
    F = S.avaliar(p, HOJE)
    assert _f(F, "votacoes_senado")["estado"] == "desatualizado" and _f(F, "votacoes_senado")["idade_dias"] == 41
    assert _f(F, "votacoes_camara")["estado"] == "sem_data"
    assert _f(F, "pecs")["estado"] == "ausente"


def test_comparacao_com_a_publicacao(tmp_path):
    p = _pasta(tmp_path, [])
    tam = (p / "federal.json").stat().st_size
    F = S.avaliar(p, HOJE, {"dados/federal.json": tam, "dados/cadeiras.json": 1})
    assert _f(F, "votacoes_camara")["na_publicacao"] == "igual"
    assert _f(F, "cadastro_camara")["na_publicacao"] == "diferente"
    assert _f(F, "votacoes_senado")["na_publicacao"] == "ausente"


def test_eleitos_sem_eleicao_municipal_nao_vira_erro(tmp_path):
    (tmp_path / "eleitos").mkdir()
    (tmp_path / "eleitos" / "resumo.json").write_text(json.dumps({"municipios_sem_eleitos_no_arquivo": [["DF", "Brasília"], ["GO", "Iporá"], ["PE", "Fernando de Noronha"]]}))
    ids = [e["id"] for e in S.detectores(tmp_path)]
    assert ids == ["eleitos_GO_Iporá"]


def test_falha_parcial(tmp_path):
    (tmp_path / "votos").mkdir()
    (tmp_path / "votos" / "votos-estaduais.json").write_text(json.dumps({"gerado_em": "2026-11-11", "casas": {"AM": {"status": "ok"}, "RR": {"status": "inacessivel"}}}))
    f = _f(S.avaliar(tmp_path, HOJE), "votos_estaduais")
    assert f["estado"] == "falha_parcial" and f["falhas_parciais"] == [{"id": "RR", "status": "inacessivel"}]


def test_senado_sem_texto_conta_o_que_falta(tmp_path):
    """Com texto integral em parte dos pronunciamentos, a lacuna mostra quantos faltam; com todos, some."""
    (tmp_path / "discursos").mkdir()
    def com(n):
        (tmp_path / "discursos/resumo.json").write_text(json.dumps({"pronunciamentos": {"senado": 10}, "senado_com_texto_integral": n}))
        return [e for e in S.detectores(tmp_path) if e["id"] == "senado_sem_texto"]
    assert com(0)[0]["n"] == 10
    assert com(3)[0]["n"] == 7 and "7 de 10" in com(3)[0]["o_que"]
    assert com(10) == []


def test_idade_em_brasilia():
    """Um horário UTC de madrugada é o dia anterior em Brasília; a idade conta em Brasília."""
    assert S._d_brasilia("2026-11-12T00:17:51+00:00") == "2026-11-11"
    assert S._d_brasilia("2026-11-12T03:30:00+00:00") == "2026-11-12"
    assert S._d_brasilia("2026-11-11") == "2026-11-11"
    assert S._d_brasilia("2026-11-11T00:10Z") == "2026-11-10"


def _campo(j, caminho):
    for k in caminho.split("."):
        j = j[k]
    return j


def test_cada_erro_detectado_aponta_o_arquivo_e_o_campo_do_numero(tmp_path):
    """O número de cada erro conhecido liga ao arquivo de onde sai. O arquivo citado
    existe na pasta de dados e, onde o campo é um caminho simples, ele contém exatamente o número mostrado."""
    (tmp_path / "votos").mkdir(); (tmp_path / "eleitos").mkdir(); (tmp_path / "discursos").mkdir()
    (tmp_path / "votos/resumo.json").write_text(json.dumps({"verificacao": {"placar_diverge": 87, "placar_conferido": 98412},
                                                            "juncao": {"fora_da_lista": 431}}))
    (tmp_path / "votos-municipais-indice.json").write_text(json.dumps({"meta": {"cap": 150, "contagens": {"camaras_cap_atingido": 4, "camaras_com_nominal": 11}}}))
    (tmp_path / "pecs.json").write_text(json.dumps({"conferencia": [{"id": 1, "pec": "PEC 1/2020", "situacao": "Transformado em Norma Jurídica"}]}))
    (tmp_path / "eleitos/resumo.json").write_text(json.dumps({"municipios_sem_eleitos_no_arquivo": [["ZZ", "Teste"]]}))
    (tmp_path / "discursos/resumo.json").write_text(json.dumps({"pronunciamentos": {"senado": 4870}, "senado_com_texto_integral": 1033}))
    E = S.detectores(tmp_path)
    assert {e["id"] for e in E} == {"placar_municipal", "fora_da_lista", "limite_150", "pec_1", "eleitos_ZZ_Teste", "senado_sem_texto"}
    for e in E:
        assert e["arquivo"].startswith("dados/") and (tmp_path / e["arquivo"][len("dados/"):]).is_file(), e["id"]
        assert e["campo"], e["id"]
    por = {e["id"]: e for e in E}
    for i in ("fora_da_lista", "limite_150"):
        j = json.loads((tmp_path / por[i]["arquivo"][6:]).read_text())
        assert _campo(j, por[i]["campo"]) == por[i]["n"]
    j = json.loads((tmp_path / "votos/resumo.json").read_text())
    assert _campo(j, por["placar_municipal"]["campo"].split(" ")[0]) == por["placar_municipal"]["n"] == 87
    s = por["senado_sem_texto"]
    assert (s["n"], s["de"]) == (3837, 4870) and "3837 de 4870" in s["o_que"]


def test_proposicoes_sem_complemento_da_api(tmp_path):
    """Sem a conferência contra a lista da API, a lacuna aparece; com ela, some."""
    def com(meta):
        (tmp_path / "proposicoes-2025-2026.json").write_text(json.dumps({"meta": meta, "proposicoes": []}))
        return [e for e in S.detectores(tmp_path) if e["id"] == "proposicoes_sem_complemento"]
    assert len(com({"gerado_em": "2026-11-11"})) == 1
    assert com({"gerado_em": "2026-11-11", "complemento_api": {"ids": [1]}}) == []


def test_votos_estaduais_nomeia_a_alrn_e_casa_sem_votacao_publicada_nao_e_falha(tmp_path):
    """A ALRN entra pela API própria (coleta/estadual/portal_api.py): a fonte diz isso; PE, que não publica voto por
    deputado, não é falha de coleta. Controle positivo: RR inacessível continua sendo falha parcial."""
    (tmp_path / "votos").mkdir()
    casas = {"RN": {"status": "ok"}, "PE": {"status": "sem_votacao_publicada"}}
    (tmp_path / "votos" / "votos-estaduais.json").write_text(json.dumps({"gerado_em": "2026-11-11", "casas": casas}))
    f = _f(S.avaliar(tmp_path, HOJE), "votos_estaduais")
    assert "SAPL" in f["fonte"] and "ALRN" in f["fonte"] and not f.get("falhas_parciais")
    casas["RR"] = {"status": "inacessivel"}
    (tmp_path / "votos" / "votos-estaduais.json").write_text(json.dumps({"gerado_em": "2026-11-11", "casas": casas}))
    assert _f(S.avaliar(tmp_path, HOJE), "votos_estaduais")["falhas_parciais"] == [{"id": "RR", "status": "inacessivel"}]
