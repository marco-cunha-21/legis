"""Gera do zero as fixtures da classe A (docs/fixtures.md): nenhum ponto de partida real.

Nomes, códigos, datas, horários, partidos, UF, números e textos abaixo são inventados aqui, e as datas são coerentes
entre si (os intervalos são os que este arquivo define). O formato é o das respostas oficiais que o código lê.
tests/test_fixtures_inventario.py roda este gerador numa pasta temporária e compara o sha256 de cada arquivo com o
que está em tests/fixtures/.

Uso: python scripts/gerar_fixtures.py [PASTA]   (padrão: tests/fixtures)
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MARCA = "Fixture sintética gerada por scripts/gerar_fixtures.py; nada aqui veio de documento real."

# ------------------------------------------------------------------ casos de dado pessoal
# A forma imita a de atas reais; o conteúdo é inventado ou de exemplo (ver o comentário em test_limpar_pessoais.py).

COMPOSTOS = [  # CPF e CNPJ de exemplo de manual com dígito válido, telefones de preenchimento, datas inventadas
    ["à empresa JOSE 52998224725 - CNPJ nº 11.222.333/0001-81", "à empresa JOSE [CPF omitido] - CNPJ nº 11.222.333/0001-81"],
    ["meu CPF 529.982.247-25, zap (61) 98765-1111, escreva para gabinete@exemplo.invalid",
     "meu CPF [CPF omitido], zap [telefone omitido], escreva para [e-mail omitido]"],
    ["Sr. X, RG 31.415.926-5, nascido em 03/03/2008, fone (62) 9 9999-1234, CPF 529 982 247 25",
     "Sr. X, [RG omitido], nascido em [data omitida], fone [telefone omitido], CPF [CPF omitido]"],
    ["zap 99999-1234; RG 31.415.926-5; nascida em 3 de março de 2008", "zap [telefone omitido]; [RG omitido]; nascida em [data omitida]"],
    ["https://sapl.x.leg.br/materia/1?cpf=52998224725", "https://sapl.x.leg.br/materia/1?cpf=52998224725"],
]


def casos_pessoais() -> dict:
    """Os casos de tests/test_limpar_pessoais.py (parametrize), mais os compostos acima."""
    spec = importlib.util.spec_from_file_location("t_limpar", RAIZ / "tests" / "test_limpar_pessoais.py")
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(RAIZ))
    spec.loader.exec_module(m)
    p = lambda f: [list(x) if isinstance(x, tuple) else x for x in f.pytestmark[0].args[1]]  # noqa: E731
    return {"_fixture": ("Fixture sintética gerada por scripts/gerar_fixtures.py, com os casos de tests/test_limpar_pessoais.py"
                         " e os compostos do gerador. A forma de cada caso imita a de atas reais; nomes, datas, lugares e"
                         " números são inventados ou de exemplo (CPF e CNPJ de manual, telefone de preenchimento)."),
            "mascara": p(m.test_grafias_de_telefone_e_cpf) + p(m.test_rg_e_nascimento),
            "fica": p(m.test_nao_mascara_numero_que_nao_e_dado_pessoal), "compostos": COMPOSTOS}


def arquivos() -> dict[str, str]:
    j = lambda d: json.dumps(d, ensure_ascii=False, indent=1) + "\n"  # noqa: E731
    return {
        "pessoais/casos.json": j(casos_pessoais()),
    }


def gerar(pasta: Path) -> list[Path]:
    out = []
    for rel, conteudo in arquivos().items():
        p = pasta / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(conteudo, encoding="utf-8")
        out.append(p)
    return out


if __name__ == "__main__":
    for p in gerar(Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "tests" / "fixtures"):
        print(p)
