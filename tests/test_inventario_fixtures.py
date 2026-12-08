"""docs/fixtures.md lista cada arquivo de tests/fixtures/ uma vez, e só arquivos que existem."""
from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
FIX = RAIZ / "tests" / "fixtures"


def _listados() -> list[str]:
    texto = (RAIZ / "docs" / "fixtures.md").read_text(encoding="utf-8")
    return re.findall(r"^\| `([^`]+)` \| (?:A|B) \|", texto, re.M)


def test_toda_fixture_esta_no_inventario_uma_vez():
    existentes = sorted(p.relative_to(FIX).as_posix() for p in FIX.rglob("*")
                        if p.is_file() and "__pycache__" not in p.parts)
    listados = _listados()
    assert len(listados) == len(set(listados)), "arquivo repetido no inventário"
    assert sorted(listados) == existentes, (set(existentes) - set(listados), set(listados) - set(existentes))


def test_licenca_do_regimento_so_em_fixture_sintetica():
    """Arquivo que casa com a regra da licença ou ausência do regimento tem de estar no inventário como gerado (A)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("verificar_publico", RAIZ / "scripts" / "verificar_publico.py")
    V = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(V)
    regra = dict(V.REGRAS)["licença ou ausência do regimento"]
    tipos = dict(re.findall(r"^\| `([^`]+)` \| (A|B) \|",
                            (RAIZ / "docs" / "fixtures.md").read_text(encoding="utf-8"), re.M))
    for p in FIX.rglob("*"):
        if p.is_file() and p.suffix in (".txt", ".json", ".html", ".csv", ".xml"):
            if regra.search(p.read_text(encoding="utf-8", errors="replace")):
                assert tipos.get(p.relative_to(FIX).as_posix()) == "A", p
