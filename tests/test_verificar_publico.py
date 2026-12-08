"""scripts/verificar_publico.py: o repositório passa sem achados, e cada regra
dispara num caso inventado (controle positivo) e não dispara no exemplo
permitido (controle negativo)."""
from __future__ import annotations

import gzip
import importlib.util
import sys
from pathlib import Path

import pytest

from tests._deps import exige

RAIZ = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("verificar_publico", RAIZ / "scripts" / "verificar_publico.py")
V = importlib.util.module_from_spec(_spec)
sys.modules["verificar_publico"] = V
_spec.loader.exec_module(V)


def test_repositorio_sem_achados():
    achados = V.verificar(RAIZ)
    assert achados == [], "\n".join(achados[:30])


# Cada caso é texto inventado montado em pedaços, para o próprio teste não
# carregar o padrão inteiro numa linha.
DISPARA = {
    "caminho absoluto de usuário": "P = '/Users/" + "fulano/projeto/x.py'",
    "caminho em /home": "P = '/home/" + "fulano/projeto'",
    "caminho do Windows": "P = r'C:" + "\\Users\\fulano\\x'",
    "e-mail": "contato: fulano" + "@empresa.com.br",
    "CPF com dígito válido": "CPF 111." + "444.777-35",
    "token": "T = 'ghp_" + "A" * 30 + "'",
    "identificador de revisão": "achado " + "ABC-" + "07 da revisão",
    "licença do art. 43, I": "REQ 1/2025 Senadora X Art. " + "43, I, do RISF",
    "licença pelo inciso I do art. 43": "pelo inciso I " + "do art. 43 (texto de teste)",
    "ausência do art. 97": "CONFORME ART " + "97 §3º, INCISO IV",
    "art. 43, inc. I": "nos termos do art. " + "43, inc. I, do RISF",
    "art. 43 - I": "com base no art. " + "43 - I do Regimento",
    "licença para tratamento de saúde do Senador": "concede licença para tratamento de " + "saúde do Senador Fulano",
}
NAO_DISPARA = {
    "e-mail de exemplo": "gabinete@exemplo.invalid e fulano@exemplo.com.br",
    "CPF de exemplo": "CPF 529.982.247-25",
    "CPF com dígito inválido": "CPF 111.444.777-00",
    "data em modelo de URL": "dataInicio=AAAA-MM-01",
    "RG com UF": "RG: MG-12.345.678",
    "codificação": "texto em UTF-16",
    "caminho genérico": "/home/runner/work e /tmp/x e /srv/legis",
}


@pytest.mark.parametrize("nome", sorted(DISPARA))
def test_controle_positivo(nome):
    assert V.achados_no_texto("x.py", DISPARA[nome], V.REGRAS), nome


@pytest.mark.parametrize("nome", sorted(NAO_DISPARA))
def test_controle_negativo(nome):
    assert V.achados_no_texto("x.py", NAO_DISPARA[nome], V.REGRAS) == [], nome


def test_regras_de_arquivo(tmp_path):
    (tmp_path / "dados").mkdir()
    (tmp_path / "dados" / "amostra").mkdir()
    (tmp_path / "execucao.log").write_text("x")
    (tmp_path / "trava.pid").write_text("1")
    (tmp_path / "dados" / "grande.json").write_text("{}")
    (tmp_path / "dados" / "amostra" / "ok.json").write_text("{}")
    (tmp_path / "pesado.bin").write_bytes(b"\0" * (V.LIMITE_BYTES + 1))
    (tmp_path / "f.json.gz").write_bytes(gzip.compress(("{\"cpf\": \"111." + "444.777-35\"}").encode()))
    achados = "\n".join(V.verificar(tmp_path))
    for esperado in ("execucao.log", "trava.pid", "dados/grande.json", "pesado.bin", "f.json.gz: CPF"):
        assert esperado in achados, esperado
    assert "ok.json" not in achados


def test_arquivo_grande_numa_linha_so_sai_pelo_tamanho_sem_travar(tmp_path):
    """2 MB numa linha só: o achado de tamanho sai antes de o texto ser lido, e a varredura termina. Um e-mail plantado
    no fim do arquivo não aparece, porque o conteúdo acima do limite não é varrido."""
    import time
    (tmp_path / "linha.json").write_text("a" * 2_000_000 + " fulano" + "@empresa.com.br", encoding="utf-8")
    t0 = time.monotonic()
    achados = V.verificar(tmp_path)
    assert time.monotonic() - t0 < 10
    assert achados == [f"linha.json: acima de {V.LIMITE_BYTES} bytes, conteúdo não varrido"]


def test_linha_longa_abaixo_do_limite_e_varrida_sem_travar(tmp_path):
    """900 mil caracteres sem espaço, abaixo do limite: o arquivo é varrido inteiro, em segundos, e o e-mail do fim
    aparece. O mesmo texto dentro de um .gz pequeno também."""
    import time
    texto = "a" * 900_000 + " fulano" + "@empresa.com.br"
    (tmp_path / "linha.txt").write_text(texto, encoding="utf-8")
    (tmp_path / "linha.txt.gz").write_bytes(gzip.compress(texto.encode()))
    t0 = time.monotonic()
    achados = V.verificar(tmp_path)
    assert time.monotonic() - t0 < 10
    assert sorted(achados) == ["linha.txt.gz: e-mail", "linha.txt: e-mail"]


@pytest.mark.parametrize("texto,esperado", [
    ("a.b-c+d@empresa.com.br", ["a.b-c+d@empresa.com.br"]),
    ("<fulano@empresa.com.br>, x@y.org;z@w.net", ["fulano@empresa.com.br", "x@y.org", "z@w.net"]),
    ("a@b@empresa.com.br", ["b@empresa.com.br"]),
    ("sem arroba nenhuma.aqui", []),
])
def test_email_acha_o_mesmo_com_o_inicio_ancorado(texto, esperado):
    assert [m.group(0) for m in V.EMAIL.finditer(texto)] == esperado


def test_padroes_extras(tmp_path):
    f = tmp_path / "padroes.txt"
    f.write_text("# comentário\nfoo\\d+\tum foo42 aqui\n", encoding="utf-8")
    regras = V.ler_padroes(f)
    assert V.achados_no_texto("x", "tem foo7", regras)
    f.write_text("foo\\d+\tsem número\n", encoding="utf-8")
    with pytest.raises(ValueError):
        V.ler_padroes(f)


def test_cpf_valido():
    assert V.cpf_valido("52998224725")
    assert not V.cpf_valido("52998224724")
    assert not V.cpf_valido("11111111111")
    # Resto 10 na conta do dígito: o dígito é 0. Números de exemplo com zeros à esquerda; o primeiro dígito vem de resto
    # 10 no primeiro, o segundo no segundo, e os dois no terceiro.
    for exemplo in ("00000000604", "00000001830", "00000028100"):
        assert V.cpf_valido(exemplo), exemplo
    assert not V.cpf_valido("00000000614") and not V.cpf_valido("00000001831")


def test_controle_positivo_licenca_pessoal_de_parlamentar_real(tmp_path):
    """Um LG com código fora da faixa inventada (como seria um código real) dispara; o mesmo voto com código inventado, não."""
    import json
    voto = {"codigoParlamentar": 989898, "siglaVotoParlamentar": "L" + "G"}
    (tmp_path / "votos.json").write_text(json.dumps({"votacoes": [{"votos": [voto]}]}), encoding="utf-8")
    achados = V.verificar(tmp_path)
    assert len(achados) == 1 and "licença pessoal ligada a parlamentar real" in achados[0], achados
    voto["codigoParlamentar"] = 990585
    (tmp_path / "votos.json").write_text(json.dumps({"votacoes": [{"votos": [voto]}]}), encoding="utf-8")
    assert V.verificar(tmp_path) == []


@pytest.mark.parametrize("codigo", ["LS", "LTS", "LP", "LAP"])
def test_controle_positivo_cada_codigo_de_licenca(codigo):
    assert V.licencas_de_parlamentar_real({"codigo_parlamentar": "9003", "voto": codigo})


def test_controle_negativo_licenca_sem_parlamentar_e_tabela_de_tipos():
    assert V.licencas_de_parlamentar_real({"Sigla": "LG", "Descricao": "tipo de comparecimento"}) == []
    assert V.licencas_de_parlamentar_real({"codigoParlamentar": 989898, "siglaVotoParlamentar": "Sim"}) == []


@exige("pyarrow")
def test_controle_positivo_parquet_e_lido(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    pq.write_table(pa.table({"contato": ["fulano" + "@empresa.com.br"]}), tmp_path / "t.parquet")
    achados = V.verificar(tmp_path)
    assert achados == ["t.parquet: e-mail"], achados


def test_parquet_sem_pyarrow_vira_achado(tmp_path, monkeypatch):
    (tmp_path / "t.parquet").write_bytes(b"PAR1")
    def falta(_p):
        raise V.ParquetIlegivel("sem pyarrow")
    monkeypatch.setattr(V, "texto_de_parquet", falta)
    assert V.verificar(tmp_path) == ["t.parquet: Parquet não lido (instale pyarrow)"]


# A regra de licença em cada formato e em cada forma de chave, com o código 989898 (fora da faixa inventada, como seria um
# código real, mas que não é de ninguém; controle positivo) e o
# inventado 990585 (controle negativo).
def _gravar(tmp_path, nome, conteudo):
    (tmp_path / nome).write_text(conteudo, encoding="utf-8")


@pytest.mark.parametrize("nome,real,inventado", [
    ("v.jsonl", '{"codigoParlamentar": 989898, "voto": "LG"}\n', '{"codigoParlamentar": 990585, "voto": "LG"}\n'),
    ("v.csv", "senador_codigo;voto\n989898;LS\n", "senador_codigo;voto\n990585;LS\n"),
    ("v2.csv", "codigoParlamentar,sigla\n989898,LSP\n", "codigoParlamentar,sigla\n990585,LSP\n"),
    ("k.json", '{"senador": "989898", "sigla": "LAF"}', '{"senador": "990585", "sigla": "LAF"}'),
    ("s.json", '{"senadores": {"989898": {"votos": [[1, "LG"]]}}}', '{"senadores": {"990585": {"votos": [[1, "LG"]]}}}'),
])
def test_controle_positivo_licenca_em_cada_formato(tmp_path, nome, real, inventado):
    _gravar(tmp_path, nome, real)
    achados = V.verificar(tmp_path)
    assert len(achados) == 1 and "licença pessoal ligada a parlamentar real" in achados[0], achados
    _gravar(tmp_path, nome, inventado)
    assert V.verificar(tmp_path) == []


@pytest.mark.parametrize("codigo", ["LAF", "LSP", "LPA", "L2"])
def test_controle_positivo_siglas_da_tabela_oficial(codigo):
    assert V.licencas_de_parlamentar_real([{"codigoParlamentar": 989898, "siglaVotoParlamentar": codigo}])


@exige("pyarrow")
def test_controle_positivo_licenca_em_parquet(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    pq.write_table(pa.table({"senador_codigo": ["989898"], "voto": ["LG"]}), tmp_path / "v.parquet")
    achados = V.verificar(tmp_path)
    assert len(achados) == 1 and "licença pessoal ligada a parlamentar real" in achados[0], achados
    pq.write_table(pa.table({"senador_codigo": ["990585"], "voto": ["LG"]}), tmp_path / "v.parquet")
    assert V.verificar(tmp_path) == []


def test_licenca_do_regimento_em_fixture_sintetica_nao_dispara(tmp_path):
    fx = tmp_path / "tests" / "fixtures"
    fx.mkdir(parents=True)
    (fx / "a.txt").write_text("# Fixture sintética: exemplo\nREQ 9/2099 Art. " + "43, I, do RISF\n", encoding="utf-8")
    assert V.verificar(tmp_path) == []
    (fx / "a.txt").write_text("REQ 9/2099 Art. " + "43, I, do RISF\n", encoding="utf-8")
    assert len(V.verificar(tmp_path)) == 1


def test_marca_sintetica_fora_de_fixture_nao_isenta(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("Fixture sintética\nREQ 9/2099 Art. " + "43, I, do RISF\n", encoding="utf-8")
    assert len(V.verificar(tmp_path)) == 1


def test_controle_negativo_art_43_ii_nao_dispara():
    assert V.achados_no_texto("x.txt", "licença do art. 43, II, do RISF", V.REGRAS) == []


def test_telefone_e_nascimento_com_controle(tmp_path):
    """Controle positivo: telefone e data de nascimento inventados disparam; o mesmo texto num arquivo que testa a
    própria limpeza, ou com número de exemplo, não."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("vp", RAIZ / "scripts" / "verificar_publico.py")
    V = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(V)
    texto = "fone (31) 3456-7810 e nascido em 4 de junho de 1971"
    a = V.achados_no_texto("docs/x.md", texto, [])
    assert "docs/x.md: telefone" in a and "docs/x.md: data de nascimento" in a
    assert not [x for x in V.achados_no_texto("tests/test_limpar_pessoais.py", texto, []) if "telefone" in x or "nascimento" in x]
    assert not [x for x in V.achados_no_texto("docs/x.md", "ligue (62) 99999-1234", []) if "telefone" in x]


@pytest.mark.parametrize("conteudo", [
    "codigo;sigla\n989898;LS\n",                 # cabeçalho com outro nome de coluna
    "id,nome,voto\n989898,Pessoa Inventada,LS\n",
    "cod_senador\tvoto\n989898\tLG\n",           # tabulação
    "989898;LS\n",                               # sem cabeçalho
])
def test_controle_positivo_licenca_em_csv_com_qualquer_cabecalho(tmp_path, conteudo):
    _gravar(tmp_path, "v.csv", conteudo)
    achados = V.verificar(tmp_path)
    assert len(achados) == 1 and "licença pessoal ligada a parlamentar real" in achados[0], achados


@pytest.mark.parametrize("conteudo", ["codigo;sigla\n990585;LS\n", "sigla;quantidade\nLS;12\n", "990585;LS\n"])
def test_controle_negativo_licenca_em_csv(tmp_path, conteudo):
    _gravar(tmp_path, "v.csv", conteudo)
    assert V.verificar(tmp_path) == []
