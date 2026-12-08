"""portal/api usa as mesmas regras de dado pessoal de portal/gerador/limpar_pessoais.py (até 12/11/2026
o serviço tinha os padrões antigos). Três conferências:
  1. os casos de tests/fixtures/pessoais/casos.json são os de tests/test_limpar_pessoais.py e o Python os cumpre;
  2. o teste em node (tests/legis_api_pessoais.test.mjs) passa com esses casos;
  3. paridade: Python e JS dão o mesmo texto em milhares de combinações geradas (prefixo de contato, número em várias
     grafias, vizinhança com letra acentuada), com controle positivo de que as combinações têm o que mascarar."""
import collections, importlib.util, itertools, json, shutil, subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
CASOS = json.loads((RAIZ / "tests/fixtures/pessoais/casos.json").read_text(encoding="utf-8"))
spec = importlib.util.spec_from_file_location("limpar_pessoais", RAIZ / "portal/gerador/limpar_pessoais.py")
L = importlib.util.module_from_spec(spec); spec.loader.exec_module(L)
spec2 = importlib.util.spec_from_file_location("t_limpar", RAIZ / "tests/test_limpar_pessoais.py")
TL = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(TL)


def _node():
    if not shutil.which("node"):
        pytest.skip("sem node")
    return "node"


def py(t):
    return L.limpar_texto(t, collections.Counter())


def test_casos_sao_os_do_teste_python():
    p = lambda f: [list(x) if isinstance(x, tuple) else x for x in f.pytestmark[0].args[1]]
    assert CASOS["mascara"] == p(TL.test_grafias_de_telefone_e_cpf) + p(TL.test_rg_e_nascimento)
    assert CASOS["fica"] == p(TL.test_nao_mascara_numero_que_nao_e_dado_pessoal)
    for t, e in CASOS["mascara"] + CASOS["compostos"]:
        assert py(t) == e
    for t in CASOS["fica"]:
        assert py(t) == t


def test_node_com_os_mesmos_casos():
    r = subprocess.run([_node(), "--test", str(RAIZ / "tests/legis_api_pessoais.test.mjs")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


def _gerados():
    pre = ["", "fone ", "Fone: ", "tel. ", "zap ", "WhatsApp ", "contato: ", "CPF ", "RG ", "R.G. nº ", "RGPM ",
           "nascido em ", "nascida no dia ", "Lei ", "processo ", "Ézio Exemplo ", "ÉRG ", "nºRG ",
           # sujeito instituição ou não, antes de "nasceu"
           "o Samu nasceu em ", "a Escola Estadual Dom Pedro nasceu em ", "o presidente do clube nasceu em ",
           "a Quelvara, que, lá no interior, nasceu em ", "Ozomir de Tal nasceu em ", "Ésamu nasceu em "]
    num = ["(62) 9 9999-1234", "(62)99999-1234", "62 99999-1234", "62 9 9999-1234", "99999-1234", "9 9999-1234",
           "3999-0000", "62999991234", "6239995250", "529.982.247-25", "529 982 247 25", "529982247-25", "52998224725",
           "529.982.247-24", "31.415.926-5", "1234567", "70.123", "812346", "12/03/1990", "3 de março de 2008",
           "1º de maio", "2024-2025", "14.133/2021", "0809999-00.2061.8.99.0001", "CEP 79999-900", "a@b.com.br",
           # ano antes de 1900, 2 dígitos de ano, RG com dígito verificador
           "23 de junho de 1872", "29/08/1831", "1º de maio de 1899", "04/03/96", "812345-6", "1.234.567-8"]
    pos = ["", ".", ", em Goiânia", "-9", "/2025", "ão"]
    return [a + b + c for a, b, c in itertools.product(pre, num, pos)]


def test_paridade_python_e_js(tmp_path):
    ts = _gerados()
    mod = json.dumps((RAIZ / "portal/api/src/pessoais.js").as_uri())
    src = f"import {{ limparTexto }} from {mod};\nconst ts = {json.dumps(ts, ensure_ascii=False)};\nprocess.stdout.write(JSON.stringify(ts.map(t => limparTexto(t))));\n"
    (tmp_path / "paridade.mjs").write_text(src, encoding="utf-8")    # arquivo, não -e: a lista passou do limite de argumento
    r = subprocess.run([_node(), str(tmp_path / "paridade.mjs")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    js = json.loads(r.stdout)
    difere = [(t, py(t), j) for t, j in zip(ts, js) if py(t) != j]
    assert not difere, difere[:10]
    assert sum(1 for t in ts if py(t) != t) > 1000          # controle positivo: as combinações têm o que mascarar
    assert sum(1 for t in ts if py(t) == t) > 300           # e o que deixar
