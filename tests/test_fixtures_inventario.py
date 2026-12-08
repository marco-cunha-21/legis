"""O inventário das fixtures (docs/fixtures.md) é uma afirmação que este teste confere.

Toda fixture é de uma de duas classes:
- A: gerada do zero por scripts/gerar_fixtures.py, sem ponto de partida real (o teste roda o gerador e compara o
  sha256 de cada arquivo);
- B: real, mas sem nada no nível do indivíduo (tipos, totais, esquemas, metadados de casa), com justificativa curta.
O que não é A nem B não fica no repositório público. Texto real nunca é editado.

O código de teste também é conferido: nenhum parlamentar real perto de licença, ausência, presença ou código.
"""
from __future__ import annotations

import gzip
import json
import re
import unicodedata
import zipfile
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
FIX = RAIZ / "tests" / "fixtures"

TERMOS = re.compile(r"licen|afast|ausen|justific|atestad|saude|doen|gestant|matern|patern|interesse particular|"
                    r"falec|\bpesar\b")
# Siglas da tabela oficial de comparecimento do Senado que não são voto (licença, missão, ausência, presença sem voto).
CODIGOS = ["LS", "LG", "LP", "LAP", "LAF", "LSP", "LPA", "LA", "LC", "LIC", "L1", "L2", "L3", "L4", "MIS", "MERC",
           "NCom", "NA", "P-NRV", "P-OD", "AP", "REP", "FAL", "GR", "IL", "ME", "MER", "PR", "PS", "PE"]
RX_CODIGO_TEXTO = re.compile(r"(?<![\w-])(?:LS|LG|LP|LAP|LAF|LSP|LPA|LIC|NCom|P-NRV|P-OD|MIS|MERC)(?![\w-])")
CHAVE_VOTO = re.compile(r"(?i)^(sigla_?voto\w*|voto\w*|tipo_?voto|descricao_?voto\w*|siglavoto\w*|comparecimento)$")
VOTOS_PERMITIDOS = {"sim", "nao", "abstencao", "obstrucao", "presidente", "nao votou", "art. 17", "art 17",
                    "presidente (art. 51 risf)", "votou", "abster", "ausente"}


def normalizar(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()


def texto(p: Path) -> str:
    dados = p.read_bytes()
    if p.suffix == ".gz":
        dados = gzip.decompress(dados)
    elif p.suffix == ".xlsx":
        with zipfile.ZipFile(p) as z:
            dados = b"\n".join(z.read(n) for n in z.namelist() if n.endswith(".xml"))
    elif p.suffix == ".parquet":
        import pyarrow.parquet as pq
        return "\n".join(json.dumps(x, ensure_ascii=False, default=str) for x in pq.read_table(p).to_pylist())
    for cod in ("utf-8", "latin-1"):
        try:
            return dados.decode(cod)
        except UnicodeDecodeError:
            continue
    return ""


def votos_fora(t: str) -> list[str]:
    """Valores de campo de voto fora dos permitidos, em JSON (ou JSON Lines)."""
    try:
        docs = [json.loads(t)]
    except ValueError:
        try:
            docs = [json.loads(l) for l in t.splitlines() if l.strip()]
        except ValueError:
            return []
    out = []

    def andar(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if CHAVE_VOTO.match(str(k)) and isinstance(v, str) and v.strip() and \
                        normalizar(v.strip()) not in VOTOS_PERMITIDOS:
                    out.append(f"{k}={v}")
                andar(v)
        elif isinstance(x, list):
            for v in x:
                andar(v)
    for d in docs:
        andar(d)
    return out


def achados(t: str) -> list[str]:
    n = normalizar(t)
    out = [f"termo '{m.group(0)}'" for m in TERMOS.finditer(n)]
    out += [f"código '{m.group(0)}'" for m in RX_CODIGO_TEXTO.finditer(t)]
    out += [f"voto {v}" for v in votos_fora(t)]
    return out


def _linhas() -> list[tuple[str, str, str]]:
    return re.findall(r"^\| `([^`]+)` \| (A|B) \| (.*) \|$",
                      (RAIZ / "docs" / "fixtures.md").read_text(encoding="utf-8"), re.M)


INV = {r: c for r, c, _ in _linhas()}
NOTA = {r: n for r, _, n in _linhas()}
# Fixture real (B) não pode ter nada no nível do indivíduo; além das palavras acima, nem presença ou falta.
EXTRA_B = re.compile(r"presen|comparec|\bfalta|\bfaltou|\bvotou\b")


def _gerador():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gerar_fixtures", RAIZ / "scripts" / "gerar_fixtures.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    return g


def test_toda_fixture_e_a_ou_b():
    existentes = sorted(p.relative_to(FIX).as_posix() for p in FIX.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    assert sorted(INV) == existentes, (set(existentes) - set(INV), set(INV) - set(existentes))


def test_fixtures_a_sao_as_do_gerador(tmp_path):
    """Roda scripts/gerar_fixtures.py numa pasta vazia e compara o sha256 de cada arquivo."""
    import hashlib
    gerados = {p.relative_to(tmp_path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in _gerador().gerar(tmp_path)}
    a = {r for r, c in INV.items() if c == "A"}
    assert set(gerados) == a, (set(gerados) ^ a)
    for r, h in gerados.items():
        assert hashlib.sha256((FIX / r).read_bytes()).hexdigest() == h, f"{r} difere do que o gerador produz"


@pytest.mark.parametrize("rel", sorted(r for r, c in INV.items() if c == "A"))
def test_fixture_a_se_declara(rel):
    assert "gerada por scripts/gerar_fixtures.py" in texto(FIX / rel), rel


@pytest.mark.parametrize("rel", sorted(r for r, c in INV.items() if c == "B"))
def test_fixture_b_justificada_e_sem_individuo(rel):
    assert len(NOTA[rel].strip()) >= 20, f"{rel}: justificativa curta demais"
    t = texto(FIX / rel)
    assert not achados(t) and not EXTRA_B.search(normalizar(t)), rel


def test_controle_positivo_b_com_presenca_falha():
    assert EXTRA_B.search(normalizar("Presen" + "ça: 12; faltou 1"))


def test_controle_positivo_a_votacao_antiga_do_senado_falha():
    """Um voto inventado com código e descrição de licença, no formato da API, dispara as três regras."""
    antigo = json.dumps([{"codigoParlamentar": 990880, "descricaoVotoParlamentar": "Licen" + "ça saúde",
                          "nomeParlamentar": "Senador Exemplo 1", "siglaPartidoParlamentar": "PARTIDO A",
                          "siglaUFParlamentar": "ZZ", "siglaVotoParlamentar": "L" + "S"}], ensure_ascii=False)
    a = achados(antigo)
    assert any(x.startswith("termo") for x in a) and any(x.startswith("código") for x in a) \
        and any(x.startswith("voto") for x in a), a


@pytest.mark.parametrize("trecho", ["Afast" + "amento por 5 dias", "AUSÊN" + "CIA justificada", "voto de pe" + "sar",
                                    "licença-mater" + "nidade", "interesse partic" + "ular", "faleci" + "mento"])
def test_controle_positivo_cada_termo(trecho):
    assert achados(trecho), trecho


def test_controle_negativo_votos_permitidos_e_apesar():
    assert achados(json.dumps({"siglaVotoParlamentar": "Sim", "texto": "apesar de tudo"})) == []


# ------------------------------------------------------------------ código de teste (tests/*.py)
#
# O código de teste não pode ligar parlamentar real a licença, afastamento, ausência, justificativa, saúde, família ou
# morte. A regra é a mesma lista de palavras e de códigos acima, aplicada linha a linha: numa linha com uma delas, nem
# a própria linha nem as duas de cada lado podem trazer o nome de um parlamentar dos cadastros reais do repositório
# (dados/cidades/*.yaml). O nome de um parlamentar que contém uma dessas palavras (ex.: "da Saúde") não conta como palavra.
# A palavra sozinha é permitida: é o nome das categorias que o próprio código produz e testa ("ausente",
# "justificada"), e escondê-la do teste não protegeria ninguém.

TESTES = RAIZ / "tests"
JANELA = 2
EXTRA_TESTE = re.compile(r"presen|comparec|\bfalta|\bfaltou|\bfaltas\b")
# código de pessoa: número entre aspas, ou depois de id/código/carteira/matrícula
RX_COD_PESSOA = re.compile(r"[\"'](\d{3,7})[\"']|\b(?:id|codigo|cod|carteira|matricula)\w*\W{1,4}(\d{3,7})\b", re.I)


def _nomes_reais() -> list[str]:
    import yaml
    nomes = set()
    for f in sorted((RAIZ / "dados" / "cidades").glob("*.yaml")):
        for v in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("vereadores") or []:
            for k in ("nome_parlamentar", "nome_civil"):
                n = v.get(k)
                if n and len(n) >= 8 and " " in n.strip():
                    nomes.add(normalizar(n.strip()))
    return sorted(nomes, key=len, reverse=True)


NOMES_REAIS = _nomes_reais()
RX_NOME_REAL = re.compile(r"(?<![a-z])(" + "|".join(re.escape(n) for n in NOMES_REAIS) + r")(?![a-z])")


def nome_real_junto_de_termo(t: str) -> list[str]:
    """Linhas (1-based) em que um termo ou código de licença aparece a até JANELA linhas de um parlamentar real."""
    brutas = t.split("\n")
    linhas = [normalizar(l) for l in brutas]
    out = []
    for i, (l, b) in enumerate(zip(linhas, brutas)):
        sem_nome = RX_NOME_REAL.sub(" ", l)
        bruta = RX_NOME_REAL.sub(" ", b)
        if not (TERMOS.search(sem_nome) or EXTRA_TESTE.search(sem_nome) or RX_CODIGO_TEXTO.search(bruta)
                or RX_COD_PESSOA.search(bruta)):
            continue
        jan = "\n".join(linhas[max(0, i - JANELA): i + JANELA + 1])
        achado = RX_NOME_REAL.search(jan)
        if achado:
            out.append(f"linha {i + 1}: {achado.group(1)}")
    return out


@pytest.mark.parametrize("arq", sorted(p.name for p in TESTES.glob("*.py") if p.name != Path(__file__).name))
def test_codigo_de_teste_nao_liga_parlamentar_real_a_licenca_ou_ausencia(arq):
    a = nome_real_junto_de_termo((TESTES / arq).read_text(encoding="utf-8"))
    assert not a, f"{arq}: {a[:5]}"


def test_controle_positivo_nome_real_junto_de_termo():
    assert len(NOMES_REAIS) > 1000                            # os cadastros foram lidos
    real = NOMES_REAIS[len(NOMES_REAIS) // 2]
    assert nome_real_junto_de_termo(f'nome = "{real}"\n# afast' + 'ado por 30 dias')
    assert nome_real_junto_de_termo(f"x = 1\n\n{real}\n\nmotivo = 'L" + "S'")
    assert nome_real_junto_de_termo('alan = "9' + '90042"  # ' + real)                    # código ao lado do nome
    assert nome_real_junto_de_termo(f'{real} estava pre' + 'sente')
    assert not nome_real_junto_de_termo(f'nome = "{real}"\n\n\n\n# afast' + 'ado por 30 dias')     # fora da janela
    com_termo = next((n for n in NOMES_REAIS if TERMOS.search(n)), None)     # nome real que contém uma das palavras
    if com_termo:
        assert not nome_real_junto_de_termo(f'nome = "{com_termo}"')
