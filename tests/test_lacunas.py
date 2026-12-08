"""Testes da fila de lacunas: append-only, idempotente, e nunca adivinha nome.

A fila pede trabalho humano. Por isso o defeito grave aqui não é perder um
nome, é inventar um: entrada errada manda uma pessoa conferir algo que não
existe, e faz a fila perder a credibilidade que a torna útil.

### Por que em processo e não por subprocesso

A primeira versão chamava o script por `subprocess`, o que parece mais
realista. Custou 60 s na suíte: o cache de extração de PDF é por processo, e
cada teste reextraía as 50 atas. Com o ciclo rodando a suíte duas vezes por
noite, eram ~2 min de CPU por noite para testar política de arquivo.

Chamando `main()` aqui dentro, o cache é compartilhado e o primeiro teste paga
por todos, e o que se testa continua sendo o ponto de entrada real, códigos
de saída incluídos.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from tests._deps import exige_dado

pytestmark = exige_dado("dados/goiania/atas")

RAIZ = Path(__file__).resolve().parents[1]
SCRIPT = RAIZ / "coleta" / "registrar_lacunas.py"


def _carregar_modulo():
    """Importa o script pelo caminho, porque ele é entrada de linha de comando e não pacote."""
    spec = importlib.util.spec_from_file_location("registrar_lacunas", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def script():
    if not SCRIPT.exists():
        pytest.skip("script ausente")
    return _carregar_modulo()


def rodar(script, arquivo: Path, *extra: str) -> tuple[int, dict]:
    """Roda `main` e devolve `(código, último JSON impresso)`."""
    buf = io.StringIO()
    anterior = Path.cwd()
    import os
    os.chdir(RAIZ)
    try:
        with redirect_stdout(buf):
            codigo = script.main(["--arquivo", str(arquivo), *extra])
    finally:
        os.chdir(anterior)
    linhas = [l for l in buf.getvalue().splitlines() if l.strip().startswith("{")]
    return codigo, (json.loads(linhas[-1]) if linhas else {})


def test_primeira_volta_registra_e_segunda_nao_repete(script, tmp_path):
    """Idempotência: a fila não pode crescer a cada noite com os mesmos nomes."""
    arq = tmp_path / "lacunas.jsonl"

    codigo1, r1 = rodar(script, arq, "--cidade", "goiania")
    if not r1.get("mediu"):
        pytest.skip("acervo de atas não presente neste ambiente")
    assert codigo1 == 0, "havia lacuna nova, então o código é 0"
    assert r1["novas"], "Goiânia tem lacuna conhecida; zero aqui seria achado"
    n = len(arq.read_text(encoding="utf-8").splitlines())

    codigo2, r2 = rodar(script, arq, "--cidade", "goiania")
    assert codigo2 == 2, "nada novo é RESULTADO, não falha"
    assert r2["novas"] == []
    assert len(arq.read_text(encoding="utf-8").splitlines()) == n


def test_cada_linha_tem_data_cidade_nome_e_prioridade(script, tmp_path):
    """`materias` é a régua de prioridade: 13 matérias importam mais que 1."""
    arq = tmp_path / "lacunas.jsonl"
    _, r = rodar(script, arq, "--cidade", "goiania")
    if not r.get("mediu"):
        pytest.skip("acervo de atas não presente")

    linhas = [json.loads(l) for l in
              arq.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert linhas
    for d in linhas:
        assert set(d) >= {"primeira_vez", "cidade", "nome", "materias",
                          "resolvido"}
        assert d["cidade"] == "goiania"
        assert isinstance(d["materias"], int) and d["materias"] >= 1
        assert d["resolvido"] is False


def test_linha_corrompida_nao_apaga_o_arquivo_nem_duplica(script, tmp_path):
    """Arquivo append-only: linha ruim é ignorada na leitura e preservada.

    Reescrever o arquivo aqui poderia apagar registro de alguém, e o registro
    é o que faz alguém ser conferido.
    """
    arq = tmp_path / "lacunas.jsonl"
    _, r = rodar(script, arq, "--cidade", "goiania")
    if not r.get("mediu"):
        pytest.skip("acervo de atas não presente")

    original = arq.read_text(encoding="utf-8")
    with arq.open("a", encoding="utf-8") as fh:
        fh.write("{isto nao e json\n")

    codigo, _ = rodar(script, arq, "--cidade", "goiania")
    assert codigo == 2, "a linha ruim não pode virar 'lacuna nova'"
    texto = arq.read_text(encoding="utf-8")
    assert original in texto, "nenhuma linha antiga pode ter sido perdida"
    assert "{isto nao e json" in texto, "linha ruim é preservada, não limpa"


def test_cidade_sem_ata_nao_inventa_lacuna(script, tmp_path):
    """Itaperuna não tem ata no acervo: a saída correta é zero, não erro."""
    arq = tmp_path / "lacunas.jsonl"
    codigo, r = rodar(script, arq, "--cidade", "itaperuna")
    assert r.get("mediu") is True
    assert r["lacunas_por_cidade"]["itaperuna"] == 0
    assert codigo == 2
    assert not arq.exists() or arq.read_text(encoding="utf-8").strip() == ""
