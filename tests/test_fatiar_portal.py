"""fatiar.py: as fatias reconstituem os arquivos inteiros, e a conferência recusa quando não reconstituem."""
import importlib.util, json, re, shutil, subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fatiar", RAIZ / "portal/gerador/fatiar.py")
F = importlib.util.module_from_spec(spec); spec.loader.exec_module(F)


def _dados(D: Path):
    D.mkdir(parents=True)
    ceap = {"meta": {"fontes": {}}, "ranking": {"2024": [[10, 5.0], [43, 2.0]]}, "categorias": {}, "liderancas": {},
            "por_deputado": {"10": {"nome": "A", "anos": {"2024": {"total": 5.0, "n": 2, "partido": "X", "uf": "GO", "meses": [1],
                                                                 "categorias": {"c": 5.0}, "fornecedores_top5": []}}},
                             "43": {"nome": "B", "anos": {"2024": {"total": 2.0, "n": 1, "partido": "Y", "uf": "SP", "meses": [2],
                                                                 "categorias": {}, "fornecedores_top5": []}}}}}
    (D / "ceap.json").write_text(json.dumps(ceap), encoding="utf-8")
    docs = {"ano": 2024, "fonte": "f", "formato": "x", "nu_deputado": {"10": 7}, "categorias": ["c0", "c1"],
            "fornecedores": [["F0", None], ["F1", "1"], ["F2", "2"]],
            "docs": [["10", "2024-01-02", 0, 2, 3.0, 99, 1], ["43", "2024-01-03", 1, 0, 2.0, 98, 2],
                     ["10", "2024-01-04", 1, None, 2.0, 97, 0], ["LIDERANÇA DO X", "2024-02-01", 0, 1, 1.0, 96, 1]]}
    (D / "ceap-docs-2024.json").write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
    props = {"meta": {"m": 1}, "temas_nomes": ["t"], "situacoes": ["s"], "deputados": {"10": "A", "43": "B"},
             "proposicoes": [[1, "PL", 1, 2025, "2025-01-01", "e1", [0], [10, 43], 0, "u1"],
                             [2, "PL", 2, 2025, "2025-01-02", "e2", [], [43, "Senado"], None, "u2"],
                             [3, "PL", 3, 2025, "2025-01-03", "e3", [], [10, 10], 0, "u3"]]}
    (D / "proposicoes-2025-2026.json").write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    (D / "discursos").mkdir()
    (D / "discursos/camara-0.json").write_text(json.dumps({"desde": "2025-02-01", "por_id": {
        "48": [{"d": "2025-03-01", "sum": "s", "tx": "texto um", "u": None}, {"d": "2025-03-02", "sum": "s2", "tx": ""}]}}), encoding="utf-8")


def _ler(p):
    return json.loads(p.read_text(encoding="utf-8"))


def test_fatias_reconstituem(tmp_path):
    D = tmp_path / "dados"; _dados(D)
    F.main([str(D), "--baldes", "4", "--baldes-docs", "4"])
    # cota: registro completo idêntico no balde; índice só com o que o ranking usa
    assert _ler(D / "ceap/2.json")["10"] == _ler(D / "ceap.json")["por_deputado"]["10"]
    assert _ler(D / "ceap/3.json")["43"]["anos"]["2024"]["meses"] == [2]
    assert set(_ler(D / "ceap-indice.json")["por_deputado"]["10"]["anos"]["2024"]) == {"total", "n", "partido", "uf"}
    # comprovantes: mesmas linhas, fornecedor certo pela tabela reduzida, liderança pela regra da soma de bytes
    inteiro = _ler(D / "ceap-docs-2024.json")
    b = _ler(D / "ceap-docs/2024/2.json")
    for r in b["docs"]["10"]:
        orig = next(o for o in inteiro["docs"] if o[5] == r[5])
        assert r[:3] + r[4:] == orig[:3] + orig[4:]
        assert (r[3] is None and orig[3] is None) or b["fornecedores"][r[3]] == inteiro["fornecedores"][orig[3]]
    lid = sum("LIDERANÇA DO X".encode()) % 4
    assert "LIDERANÇA DO X" in _ler(D / f"ceap-docs/2024/{lid}.json")["docs"]
    assert b["nu_deputado"] == {"10": 7}
    # proposições: autor repetido conta uma vez; autor não numérico não ganha fatia
    p10 = _ler(D / "proposicoes-dep/2.json"); p43 = _ler(D / "proposicoes-dep/3.json")
    assert [p10["proposicoes"][i][0] for i in p10["por_dep"]["10"]] == [1, 3]
    assert [p43["proposicoes"][i][0] for i in p43["por_dep"]["43"]] == [1, 2]
    assert p10["situacoes"] == ["s"] and p10["deputados"]["43"] == "B"
    # discursos: lista sem texto, com t só onde havia texto; o texto à parte, na mesma ordem
    lista = _ler(D / "discursos/camara-0.json")["por_id"]["48"]
    assert "tx" not in lista[0] and lista[0]["t"] == 1 and "t" not in lista[1]
    assert _ler(D / "discursos-texto/camara-0.json")["48"] == ["texto um", ""]


def test_discursos_idempotente_e_texto_perdido_recusado(tmp_path):
    D = tmp_path / "dados"; _dados(D)
    F.main([str(D), "--baldes", "4", "--baldes-docs", "4"])
    antes = (D / "discursos/camara-0.json").read_bytes()
    F.main([str(D), "--baldes", "4", "--baldes-docs", "4"])                       # segunda volta não mexe no que já foi dividido
    assert (D / "discursos/camara-0.json").read_bytes() == antes
    assert _ler(D / "fatias.json")["discursos"]["ja_divididos"] == 1
    (D / "discursos-texto/camara-0.json").unlink()            # controle positivo: texto sumiu depois de dividido
    with pytest.raises(SystemExit, match="texto sumiu"):
        F.main([str(D), "--baldes", "4", "--baldes-docs", "4"])


def test_conferencia_recusa_quando_nao_fecha(tmp_path, monkeypatch):
    """Controle positivo: se uma linha de comprovante se perder no caminho, o fatiamento é recusado."""
    D = tmp_path / "dados"; _dados(D)
    original = F._por_balde
    def perde_uma(d, n):
        out = original(d, n)
        for g in out.values():
            for k, v in g.items():
                if isinstance(v, list) and v and isinstance(v[0], list) and len(v[0]) == 7:
                    g[k] = v[:-1] if len(v) > 1 else v
        return out
    monkeypatch.setattr(F, "_por_balde", perde_uma)
    with pytest.raises(SystemExit, match="linhas fatiadas"):
        F.main([str(D), "--baldes", "4", "--baldes-docs", "4"])


def _dados_vereadores(D: Path):
    """Duas câmaras, uma delas em dois trechos (a ordem do arquivo volta igual), partido ausente, acervo com sessões,
    link fora do padrão e foto nula; votações de duas UFs, com parlamentar fora da lista e câmara sem votação."""
    D.mkdir(parents=True, exist_ok=True)
    vs = [{"c": "5208707", "id": 1, "n": "Ana", "f": "http://h/f1.jpg", "u": "https://h/parlamentar/1", "ult": "2026-11-03", "r": "api", "p": "PT"},
          {"c": "5208707", "id": 2, "n": "Bia", "f": None, "u": "https://h/parlamentar/2", "ult": "2026-10-01", "r": "api"},
          {"c": "1100015", "id": 7, "n": "Cune", "f": "http://k/f.png", "u": "https://k/parlamentar/7", "ult": "2026-02-05", "r": "acervo", "sess": 21},
          {"c": "5208707", "id": 9, "n": "Fulano Nove", "f": "http://h/f9.jpg", "u": "https://outro/vereador/nove", "ult": "2026-11-03", "r": "api", "p": "PL"}]
    (D / "vereadores.json").write_text(json.dumps({"gerado_em": "g", "vereadores": vs}, ensure_ascii=False), encoding="utf-8")
    (D / "votos").mkdir(exist_ok=True)
    meta = lambda uf: {"uf": uf, "regra": "r", "janela": {"desde": "2025-02-01"}, "cap": 150, "temas": {"aceitos": ["saude"]}}
    go = {"meta": meta("GO"), "camaras": [{"ibge": "5208707", "uf": "GO", "status": "ok"}, {"ibge": "5200050", "uf": "GO", "status": "so_simbolicas"}],
          "votacoes": [{"id": 1, "c": "5208707", "data": "2026-01-02", "votos": [[1, "Sim"], [2, "Não"]]},
                       {"id": 2, "c": "5208707", "data": "2026-01-03", "votos": [[1, "Sim"], [7, "Sim"]], "tw": {"saude": ["saud"]}}],
          "parlamentares_fora_da_lista": [{"c": "5208707", "id": 7, "n": "Ex", "em_lista": False}]}
    ro = {"meta": meta("RO"), "camaras": [{"ibge": "1100015", "uf": "RO", "status": "ok"}],
          "votacoes": [{"id": 5, "c": "1100015", "data": "2026-03-01", "votos": [[7, "Sim"]]}], "parlamentares_fora_da_lista": []}
    (D / "votos/votos-municipais-GO.json").write_text(json.dumps(go, ensure_ascii=False), encoding="utf-8")
    (D / "votos/votos-municipais-RO.json").write_text(json.dumps(ro, ensure_ascii=False), encoding="utf-8")
    return vs, go, ro


def test_vereadores_e_votos_municipais_reconstituem(tmp_path):
    D = tmp_path / "dados"; _dados(D); vs, go, ro = _dados_vereadores(D)
    F.main([str(D), "--baldes", "4", "--baldes-votos", "4"])
    ind = _ler(D / "vereadores-indice.json")
    # índice: sem foto, mesma ordem do arquivo; a câmara que volta depois de outra vira um segundo trecho
    assert F._vereadores_do_indice(ind) == [{k: x for k, x in v.items() if k != "f"} for v in vs]
    assert [g[0] for g in ind["grupos"]] == ["5208707", "1100015", "5208707"]
    assert not any(v["f"] and v["f"] in json.dumps(ind) for v in vs)                # nenhuma foto no índice
    assert ind["grupos"][2][2][0][-1] == "https://outro/vereador/nove"     # link fora do padrão vai explícito
    assert ind["grupos"][0][2][0] == [1, "Ana", "PT", "2026-11-03"]          # o resto sai do prefixo da câmara
    # baldes: registro completo e idêntico, todos os da câmara no balde dela, e os vazios também gravados
    for b in range(4):
        assert _ler(D / f"vereadores/{b}.json")["vereadores"] == [v for v in vs if F.balde(v["c"], 4) == b]
    b_go = F.balde("5208707", 4)
    assert [v["id"] for v in _ler(D / f"vereadores/{b_go}.json")["vereadores"] if v["c"] == "5208707"] == [1, 2, 9]
    assert sorted(p.name for p in (D / "vereadores").glob("*.json")) == [f"{i}.json" for i in range(4)]
    # votações: a câmara com as mesmas votações, os mesmos fora da lista e o meta da UF
    vg = _ler(D / f"votos-camaras/{b_go}.json")
    assert vg["camaras"]["5208707"]["votacoes"] == go["votacoes"] and vg["camaras"]["5208707"]["fora"] == go["parlamentares_fora_da_lista"]
    assert vg["metas"]["GO"] == go["meta"] and vg["camaras"]["5208707"]["camara"]["status"] == "ok"
    sem = _ler(D / f"votos-camaras/{F.balde('5200050', 4)}.json")["camaras"]["5200050"]
    assert sem["votacoes"] == [] and sem["camara"]["status"] == "so_simbolicas"
    assert _ler(D / f"votos-camaras/{F.balde('1100015', 4)}.json")["camaras"]["1100015"]["votacoes"] == ro["votacoes"]
    r = _ler(D / "fatias.json")
    assert r["vereadores"]["vereadores"] == 4 and r["votos_municipais"]["camaras"] == 3 and r["votos_municipais"]["ufs"]["GO"]["votacoes"] == 2


def test_vereadores_campo_novo_recusado(tmp_path):
    """Campo que o índice da busca não conhece não passa calado: alguém decide se ele vai ao índice."""
    D = tmp_path / "dados"; _dados(D); vs, _, _ = _dados_vereadores(D)
    vs[0]["email"] = "x@y"
    (D / "vereadores.json").write_text(json.dumps({"vereadores": vs}), encoding="utf-8")
    with pytest.raises(SystemExit, match="campo novo"):
        F.main([str(D), "--baldes", "4", "--baldes-docs", "4"])


@pytest.mark.parametrize("alvo,msg", [("vereadores-indice.json", "índice não reconstitui"),
                                      ("votos-camaras", "votações nas fatias")])
def test_vereadores_e_votos_recusam_quando_nao_fecham(tmp_path, monkeypatch, alvo, msg):
    """Controle positivo: se uma linha do índice ou uma votação se perde ao gravar, o fatiamento é recusado."""
    D = tmp_path / "dados"; _dados(D); _dados_vereadores(D)
    original = F._grava
    def perde(p, obj):
        if alvo == "vereadores-indice.json" and p.name == alvo:
            obj = {**obj, "grupos": [[g[0], g[1], g[2][:-1]] for g in obj["grupos"]]}
        if alvo == "votos-camaras" and p.parent.name == alvo:
            obj = {**obj, "camaras": {k: {**v, "votacoes": v["votacoes"][:-1]} for k, v in obj["camaras"].items()}}
        return original(p, obj)
    monkeypatch.setattr(F, "_grava", perde)
    with pytest.raises(SystemExit, match=msg):
        F.main([str(D), "--baldes", "4", "--baldes-votos", "4"])

