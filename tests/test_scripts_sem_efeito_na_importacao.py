"""Importar um script de coleta/, portal/gerador/ ou pesquisa/scripts/ não lê nem grava arquivo, nem lê a linha de
comando: o trabalho fica em main(), chamada só quando o script roda. Assim a suíte e quem importa uma função do script
não criam pasta nem log, e o import não sai com o erro do argparse.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_scripts_fumaca import PASTAS, RAIZ

# Chamadas que tocam o disco, a rede, o ambiente ou a linha de comando.
EFEITO = {"open", "makedirs", "mkdir", "write_text", "write_bytes", "touch", "dump", "copyfile", "copytree", "rmtree",
          "urlopen", "remove", "unlink", "rename", "read_text", "read_bytes", "load", "getenv", "parse_args"}



def efeitos_no_modulo(fonte: str) -> list[str]:
    """Chamadas com efeito em instruções de nível de módulo, fora de função, classe e do bloco __main__."""
    achados = []
    for st in ast.parse(fonte).body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)):
            continue
        if isinstance(st, ast.If) and "__main__" in ast.unparse(st.test):
            continue
        for x in ast.walk(st):
            if isinstance(x, ast.Call):
                f = x.func
                nome = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                if nome in EFEITO:
                    achados.append(f"{nome}:{x.lineno}")
    return achados


def _scripts():
    for pasta in PASTAS:
        for p in sorted((RAIZ / pasta).rglob("*.py")):
            rel = p.relative_to(RAIZ).as_posix()
            if "__pycache__" not in p.parts:
                yield rel


@pytest.mark.parametrize("rel", list(_scripts()))
def test_script_nao_toca_o_disco_ao_ser_importado(rel):
    assert efeitos_no_modulo((RAIZ / rel).read_text(encoding="utf-8")) == []


def test_controle_positivo_o_detector_acha_o_efeito_no_modulo():
    fonte = 'import os\nLOG = open("run.log", "a")\nos.makedirs("x", exist_ok=True)\n' \
            'def f():\n    open("y")\nif __name__ == "__main__":\n    open("z")\n'
    assert efeitos_no_modulo(fonte) == ["open:2", "makedirs:3"]
    # as duas formas que os scripts tinham antes
    fonte = 'import argparse, pathlib\nargparse.ArgumentParser().parse_args()\ns = pathlib.Path("b").read_text()\n'
    assert efeitos_no_modulo(fonte) == ["parse_args:2", "read_text:3"]


@pytest.mark.parametrize("rel", ["pesquisa/scripts/ata_vs_asr.py"])
def test_importar_os_scripts_que_agiam_no_modulo_nao_faz_nada(tmp_path, rel):
    """Importado com uma opção que o argparse recusaria: nada sai, nada é criado, e main() existe para quem roda o
    script."""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    codigo = ("import importlib.util, sys; sys.argv = ['x', '--opcao-que-nao-existe']; "
              f"e = importlib.util.spec_from_file_location('m', {str(RAIZ / rel)!r}); m = importlib.util.module_from_spec(e); "
              "e.loader.exec_module(m); assert callable(m.main)")
    r = subprocess.run([sys.executable, "-c", codigo], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    assert sorted(p.name for p in tmp_path.iterdir()) == []


@pytest.mark.parametrize("pasta,modulos,variavel", [
    ("coleta/vereadores_api", ["sapl_vereadores", "coletar", "montar"], "VEREADORES_DIR"),
    ("coleta/votos_municipais", ["sapl_votos", "coletar", "montar"], "VOTOS_MUNICIPAIS_DIR"),
])
def test_importar_os_coletores_nao_cria_a_pasta_de_trabalho(tmp_path, pasta, modulos, variavel):
    """Antes, importar coletar.py criava a pasta de trabalho, a de resultados e o run.log."""
    trabalho = tmp_path / "trabalho"
    env = {**os.environ, variavel: str(trabalho), "HOJE": "2026-11-11", "PYTHONDONTWRITEBYTECODE": "1"}
    codigo = f"import sys; sys.path.insert(0, {str(RAIZ / pasta)!r}); " + "; ".join(f"import {m}" for m in modulos)
    r = subprocess.run([sys.executable, "-c", codigo], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not trabalho.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == []
