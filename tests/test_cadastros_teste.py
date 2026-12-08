"""Os cadastros fictícios de tests/cadastros/ são os que scripts/gerar_cadastros_teste.py produz, com a semente fixa."""
import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _gerador():
    spec = importlib.util.spec_from_file_location("gerar_cadastros_teste", RAIZ / "scripts" / "gerar_cadastros_teste.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    return g


def test_cadastros_de_teste_sao_os_do_gerador(tmp_path):
    for p in _gerador().gerar(tmp_path):
        assert p.read_bytes() == (RAIZ / "tests" / "cadastros" / p.name).read_bytes(), f"{p.name} difere do gerador"


def test_gerador_nao_le_arquivo_nenhum():
    """A única entrada é a semente e as listas escritas no próprio script: ele não abre arquivo para ler."""
    texto = (RAIZ / "scripts" / "gerar_cadastros_teste.py").read_text(encoding="utf-8")
    assert "read_text" not in texto and "safe_load" not in texto and "open(" not in texto


def test_codigos_do_senado_sao_a_sequencia_fixa():
    import yaml
    g = _gerador()
    d = g.gerar_casa("senado-exemplo")
    cods = [int(v["fontes"]["nome_parlamentar"][0]["detalhe"].split()[-1]) for v in d["vereadores"]]
    assert cods == list(range(g.CODIGO_INICIAL, g.CODIGO_INICIAL + len(cods)))
    assert yaml.safe_dump(d)                                     # serializável
