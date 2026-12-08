"""coleta/estadual: a lista lida da página sem arquivo bruto sai marcada no próprio dado, na pessoa e na casa.

As oito assembleias de deputados.PAGINAS_LIDAS foram lidas da página em 10/11/2026 sem cópia do
arquivo, com o conteúdo resumido; o registro tem de dizer isso, para ninguém tratar essas linhas como as que têm sha256. Nomes
fictícios."""
import importlib
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "coleta" / "estadual"))
deputados = importlib.import_module("deputados")
casas = importlib.import_module("casas")


def _paginas(raw):
    d = raw / "paginas-lidas"
    d.mkdir(parents=True)
    for uf, (arq, _fonte) in deputados.PAGINAS_LIDAS.items():
        if uf == "SP":
            linhas = ["# Id|Nome|Partido|Situacao", "1|Pessoa Exemplo Um|PX|EXE", "2|Pessoa Exemplo Dois|PY|LIC"]
        else:
            linhas = ["# nome|partido|perfil|foto", f"Pessoa {uf} Um|PX|https://exemplo.leg.br/{uf}/1|",
                      f"#SUPLENTE Pessoa {uf} Dois|PY||", f"#FORA Pessoa {uf} Tres|PZ||"]
        (d / arq).write_text("\n".join(linhas) + "\n", encoding="utf-8")


def test_linhas_das_paginas_lidas_saem_marcadas(tmp_path):
    _paginas(tmp_path)
    lista = deputados.Lista()
    deputados.das_paginas_lidas(str(tmp_path), lista)
    assert lista.deps and {d["procedencia"] for d in lista.deps} == {"pagina_sem_arquivo_bruto"}
    sp = [d["nome"] for d in lista.deps if d["uf"] == "SP"]
    assert sp == ["Pessoa Exemplo Um"]                                    # só Situacao=EXE
    ba = [d["nome"] for d in lista.deps if d["uf"] == "BA"]
    assert ba == ["Pessoa BA Um", "Pessoa BA Dois"]                       # suplente entra, #FORA não


def test_registro_com_arquivo_bruto_tem_a_outra_marca():
    lista = deputados.Lista()
    lista.add("TO", "Pessoa TO Um", "PX", None, None, "https://exemplo.leg.br/perfil")
    assert lista.deps[0]["procedencia"] == "arquivo_bruto"


def test_casa_leva_a_procedencia_da_lista():
    deps = [{"uf": "BA", "nome": "Pessoa BA Um", "procedencia": "pagina_sem_arquivo_bruto"},
            {"uf": "AC", "nome": "Pessoa AC Um", "procedencia": "arquivo_bruto"}]
    por_uf = {c["uf"]: c for c in casas.montar_casas(deps)}
    assert por_uf["BA"]["procedencia"] == "pagina_sem_arquivo_bruto"
    assert por_uf["AC"]["procedencia"] == "arquivo_bruto"
    assert por_uf["GO"]["procedencia"] is None and por_uf["GO"]["status"] == casas.NA     # nada coletado
    for uf in deputados.PAGINAS_LIDAS:                                   # o texto da casa diz o mesmo que o campo
        obs = por_uf[uf]["observacao"]
        assert "10/11/2026" in obs and "sem arquivo bruto guardado" in obs, uf
