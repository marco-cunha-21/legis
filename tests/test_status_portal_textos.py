"""A página #/status acompanha também os arquivos de presença e índices
(dados/indices/*.json), de perfil (dados/perfil/*.json) e as listas das 27 assembleias (dados/estadual.json), com a
data de cada um e o que falhou ou ficou de fora. Cada fonte diz qual é a rotina dela, para o texto do portal
sair da cadência real e não de "todo dia" escrito à mão."""
import datetime as dt, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portal" / "gerador"))
import status as S  # noqa: E402

HOJE = dt.date(2026, 11, 12)


def _f(fontes, fid):
    return next(f for f in fontes if f["id"] == fid)


def _ind(tmp_path, casa, extra):
    (tmp_path / "indices").mkdir(exist_ok=True)
    j = {"casa": casa, "nome_casa": {"senado": "Senado Federal", "al-pr": "Assembleia Legislativa do Paraná"}.get(casa, casa),
         "gerado_em": "2026-11-12T09:34:30Z", "pessoas": {}}
    j.update(extra)
    (tmp_path / "indices" / f"{casa}.json").write_text(json.dumps(j), encoding="utf-8")


def test_indices_entram_com_data_e_sem_falha(tmp_path):
    _ind(tmp_path, "senado", {})
    f = _f(S.avaliar(tmp_path, HOJE), "indices_senado")
    assert f["arquivo"] == "dados/indices/senado.json" and f["data"] == "2026-11-12T09:34:30Z" and f["tipo_data"] == "geracao"
    assert f["estado"] == "atual" and "Senado Federal" in f["nome"] and f["rotina"] == "manual"


def test_indices_meses_sem_leitura_e_falha_parcial(tmp_path):
    """Controle positivo: uma pessoa com meses de planilha não lidos faz a fonte sair como falha parcial,
    com a contagem; sem meses não lidos, não."""
    cob = lambda m: {"cobertura": {"meses_publicados_na_casa": 20, "meses_lidos": 15, "meses_sem_leitura": m}}
    pess = {"a": {"autoria": cob(["2025-08"]), "relatoria": cob([])}, "b": {"autoria": cob(["2025-09", "2026-03"]), "relatoria": cob(["2026-04"])}}
    _ind(tmp_path, "al-pr", {"pessoas": pess, "nao_coletado": ["presenca", "votos"],
                             "bloqueios": [{"o_que": "presença em plenário", "quando": "11 e 12/11/2026", "prova": "formulário com reCAPTCHA; caminho proibido pelo robots.txt (Disallow: /api/)"},
                                           {"o_que": "votos nominais", "quando": "11 e 12/11/2026", "prova": "reCAPTCHA no formulário"}]})
    f = _f(S.avaliar(tmp_path, HOJE), "indices_al-pr")
    assert f["estado"] == "falha_parcial"
    txt = " ".join(x["texto"] for x in f["falhas_parciais"])
    assert "2 pessoas" in txt and "autoria" in txt and "1 pessoa" in txt and "relatoria" in txt
    lac = " ".join(f["lacunas"])
    assert "presença em plenário" in lac and "votos nominais" in lac and "reCAPTCHA" in lac and "robots.txt" in lac
    for k in ("meses_sem_leitura", "nao_coletado", "sem_registro", "cobertura"):
        assert k not in txt + lac      # nada de nome de campo no texto para leigo
    for p in pess.values():
        for k in ("autoria", "relatoria"):
            p[k]["cobertura"]["meses_sem_leitura"] = []
    _ind(tmp_path, "al-pr", {"pessoas": pess})
    assert _f(S.avaliar(tmp_path, HOJE), "indices_al-pr")["estado"] == "atual"


def test_indices_senado_sessoes_sem_registro_viram_lacuna(tmp_path):
    reg = {"sessoes_deliberativas_agenda": 40, "com_registro_lido": 37, "sem_registro": 3,
           "sem_registro_lista": ["2061-03-02 sessão A: Diário publicado, sem o registro legível (texto inventado)",
                                  "2061-03-09 sessão B: nenhum Diário com essa data (texto inventado)"]}
    _ind(tmp_path, "senado", {"medicoes": {"registro": reg}})
    f = _f(S.avaliar(tmp_path, HOJE), "indices_senado")
    lac = " ".join(f["lacunas"])
    assert "3 das 40 sessões" in lac and "ainda sem o Diário publicado" in lac and "sem_registro" not in lac


def test_perfil_entra_com_a_parte_mais_velha(tmp_path):
    (tmp_path / "perfil").mkdir()
    (tmp_path / "perfil" / "camara.json").write_text(json.dumps({"casa": "camara", "nome_casa": "Câmara dos Deputados", "derivado_em": "2026-11-12T11:05:16Z",
        "gerado_em": {"comissoes": "2026-11-12T08:44:32Z", "viagens": "2026-11-10T08:44:35Z"},
        "nao_publicado": {"viagens_detalhe": "destino e valores ficam numa página que o robots.txt da Câmara proíbe ler"}}), encoding="utf-8")
    f = _f(S.avaliar(tmp_path, HOJE), "perfil_camara")
    assert f["arquivo"] == "dados/perfil/camara.json" and f["data"] == "2026-11-10T08:44:35Z" and f["tipo_data"] == "geracao"
    assert {p["id"]: p["coleta_ok"] for p in f["partes"]} == {"comissoes": "2026-11-12T08:44:32Z", "viagens": "2026-11-10T08:44:35Z"}
    assert any("robots.txt" in x for x in f["lacunas"])


def test_listas_das_assembleias_com_data_por_casa_e_falha(tmp_path):
    casas = [{"uf": "AC", "nome": "ALAC", "status": "coletado", "cadeiras_legais": 24, "coletados": 24},
             {"uf": "PE", "nome": "ALEPE", "status": "coletado", "cadeiras_legais": 49, "coletados": 49, "lista_coletada_em": "2026-11-12"},
             {"uf": "BA", "nome": "ALBA", "status": "coletado com divergência", "cadeiras_legais": 63, "coletados": 63},
             {"uf": "GO", "nome": "ALEGO", "status": "não alcançável daqui", "cadeiras_legais": 41, "coletados": 0}]
    (tmp_path / "estadual.json").write_text(json.dumps({"gerado_em": "2026-11-10", "casas": casas, "deputados": [{}] * 136}), encoding="utf-8")
    f = _f(S.avaliar(tmp_path, HOJE), "assembleias_listas")
    assert f["arquivo"] == "dados/estadual.json" and f["data"] == "2026-11-10"
    assert {c["id"]: c["coleta_ok"] for c in f["casas"]} == {"AC": "2026-11-10", "PE": "2026-11-12", "BA": "2026-11-10", "GO": None}
    assert f["estado"] == "falha_parcial" and [x["id"] for x in f["falhas_parciais"]] == ["GO"]
    assert "4 assembleias" in f["nome"] or "assembleias" in f["nome"]
    # sem casa fora de alcance, não há falha
    casas.pop()
    (tmp_path / "estadual.json").write_text(json.dumps({"gerado_em": "2026-11-10", "casas": casas, "deputados": []}), encoding="utf-8")
    assert _f(S.avaliar(tmp_path, HOJE), "assembleias_listas")["estado"] == "atual"


def test_cada_fonte_diz_a_rotina(tmp_path):
    """O cadastro de cadeiras é semanal no portal; nenhuma fonte diz 'diária'."""
    (tmp_path / "cadeiras.json").write_text(json.dumps({"gerado_em": "2026-11-11T11:15:10+00:00", "assembleias": {}}))
    F = S.avaliar(tmp_path, HOJE)
    assert all(f["rotina"] in ("semanal", "mensal", "fixa", "manual") for f in F)
    assert _f(F, "cadastro_camara")["rotina"] == "semanal" and _f(F, "cadastro_camara")["cadencia_dias"] == 8
    assert _f(F, "eleitos")["rotina"] == "fixa"


def test_nome_do_cadastro_das_assembleias_diz_quantas(tmp_path):
    """'Deputados estaduais (assembleias com dados abertos)' apontava para 8 casas sem dizer; agora diz."""
    (tmp_path / "cadeiras.json").write_text(json.dumps({"gerado_em": "2026-11-11T11:15:10+00:00",
        "assembleias": {k: {"casa": k, "coletado_em": "2026-11-11T11:15:10+00:00"} for k in ("al-ac", "al-mg", "al-pe")}}))
    f = _f(S.avaliar(tmp_path, HOJE), "cadastro_assembleias")
    assert "3 assembleias" in f["nome"]


def test_parte_pesada_dos_indices_nao_vira_fonte(tmp_path):
    _ind(tmp_path, "al-pe", {})
    (tmp_path / "indices" / "al-pe-listas.json").write_text(json.dumps({"casa": "al-pe", "pessoas": {}}), encoding="utf-8")
    ids = [f["id"] for f in S.avaliar(tmp_path, HOJE)]
    assert "indices_al-pe" in ids and not any("listas" in i and i.startswith("indices_") for i in ids)
