"""portal/gerador/sexo_parlamentar.py: sexo oficial para a concordância de gênero do portal.

Fixtures: recortes das respostas oficiais de 12/11/2026 (arquivo deputados.csv da Câmara e senador/lista/atual do
Senado). No CSV, as colunas pessoais (nome civil, CPF, nascimento) foram esvaziadas; o derivador não as lê.
"""
import json, pathlib, subprocess, sys

RAIZ = pathlib.Path(__file__).resolve().parents[1]
FIX = RAIZ / "tests" / "fixtures" / "sexo_parlamentar"
sys.path.insert(0, str(RAIZ / "portal" / "gerador"))
import sexo_parlamentar as sp  # noqa: E402

