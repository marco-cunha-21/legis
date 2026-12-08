"""Testes dos escopos de nome: falante e menção são listas diferentes.

O erro que estes testes existem para impedir tem duas faces opostas:

- resolver menção com a lista de falantes → o ex-vereador citado devolve None, a
  transcrição sai certa e o vínculo com o projeto se perde;
- resolver falante com a lista ampliada → um ex-vereador vira orador possível
  e o veto de ambiguidade da Fase 1 abre um buraco.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from legis.cadastro import Cadastro, ErroCadastro
from tests import cadastro_gerado as G

RAIZ = Path(__file__).resolve().parents[1]
SESSAO = "2026-08-13"


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "vila-exemplo.yaml")


def escrever(tmp_path: Path, corpo: str) -> Path:
    p = tmp_path / "cidade.yaml"
    p.write_text(textwrap.dedent(corpo), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Aceite
# ---------------------------------------------------------------------------

def test_ex_vereador_e_mencao_mas_nunca_falante(cad):
    """A Casa lê "de autoria do vereador X", e X é de legislatura anterior (entidade do cadastro gerado)."""
    e = G.anterior(cad)
    assert cad.resolver_falante(e.nome, SESSAO) is None
    pid, tipo, score = cad.resolver_mencao(e.nome, SESSAO)
    assert (pid, tipo) == (e.id, "vereador_anterior") and score > 0.9


def test_prefeito_e_mencao_e_nao_falante(cad):
    e = next(x for x in cad.config.entidades if x.tipo == "executivo")
    assert cad.resolver_falante(e.nome, SESSAO) is None
    pid, tipo, _ = cad.resolver_mencao(e.nome, SESSAO)
    assert (pid, tipo) == (e.id, "executivo")


def test_vereador_vigente_resolve_nos_dois_escopos(cad):
    v = G.comum(cad)
    assert cad.resolver_falante(v.nome_parlamentar, SESSAO)[0] == v.id
    pid, tipo, _ = cad.resolver_mencao(v.nome_parlamentar, SESSAO)
    assert (pid, tipo) == (v.id, "vereador")


def _ambiguos():
    from tests import cadastro_gerado as G_
    _a, _b, p = G_.par_mesmo_prenome(G_.carregar("vila-exemplo"))
    return [p, f"vereador {p}"]


@pytest.mark.parametrize("texto", _ambiguos())
def test_ambiguo_devolve_none_nos_dois_escopos(cad, texto):
    """Menção errada é menos grave que atribuição errada, mas continua sendo
    afirmação falsa publicada. O veto vale nos dois."""
    assert cad.resolver_falante(texto, SESSAO) is None
    assert cad.resolver_mencao(texto, SESSAO) is None


@pytest.mark.parametrize("texto", ["Fulano de Tal", "João da Silva"])
def test_quem_nao_esta_em_lugar_nenhum_devolve_none(cad, texto):
    assert cad.resolver_falante(texto, SESSAO) is None
    assert cad.resolver_mencao(texto, SESSAO) is None


# ---------------------------------------------------------------------------
# O escopo ampliado não pode contaminar o estrito
# ---------------------------------------------------------------------------

def test_saida_e_sempre_id_do_cadastro(cad):
    """A garantia central, agora nos dois escopos."""
    entradas = [e.nome for e in cad.config.entidades] + [G.comum(cad).nome_parlamentar] + _ambiguos() + [
        "aparte", "questão de ordem", "Fulano"]
    for texto in entradas:
        f = cad.resolver_falante(texto, SESSAO)
        if f:
            assert f[0] in cad
        m = cad.resolver_mencao(texto, SESSAO)
        if m:
            cad.nome_de(m[0])          # levanta se o id não existir
            assert m[1] in ("vereador", "vereador_anterior", "executivo",
                            "servidor", "outro")


# ---------------------------------------------------------------------------
# Mandato datado
# ---------------------------------------------------------------------------

BASE = """
    cidade: Testelândia
    uf: GO
    canal_youtube: "https://youtube.com/@teste"
    legislatura:
      numero: 20
      inicio: 2025-01-01
      fim: 2028-12-31
    vereadores:
      - id: fulana-exemplo
        nome_parlamentar: "Fulana Exemplo"
      - id: beltrano-exemplo
        nome_parlamentar: "Beltrano Exemplo"
        # suplente que assumiu no meio da legislatura
        mandato:
          inicio: 2026-03-01
    entidades:
      - id: fulana-antiga
        nome: "Fulana Antiga"
        tipo: vereador_anterior
        legislaturas: [19]
      - id: sicrana-prefeita
        nome: "Sicrana Prefeita"
        tipo: executivo
        cargo: "Prefeita"
        periodo:
          inicio: 2025-01-01
"""


def test_suplente_so_e_falante_depois_de_assumir(tmp_path):
    cad = Cadastro.carregar(escrever(tmp_path, BASE))
    assert cad.resolver_falante("Beltrano Exemplo", "2026-06-01")[0] == "beltrano-exemplo"
    assert cad.resolver_falante("Beltrano Exemplo", "2025-06-01") is None
    # e continua citável antes de assumir
    assert cad.resolver_mencao("Beltrano Exemplo", "2025-06-01")[0] == "beltrano-exemplo"


def test_fora_da_legislatura_ninguem_fala(tmp_path):
    cad = Cadastro.carregar(escrever(tmp_path, BASE))
    assert cad.resolver_falante("Fulana Exemplo", "2026-06-01")[0] == "fulana-exemplo"
    assert cad.resolver_falante("Fulana Exemplo", "2024-06-01") is None
    assert cad.mandato_vigente("fulana-exemplo", "2024-06-01") is False


def test_tipo_muda_com_a_data(tmp_path):
    """A mesma pessoa é `vereador` na sessão em que estava em exercício e
    `vereador_anterior` numa sessão posterior ao mandato."""
    cad = Cadastro.carregar(escrever(tmp_path, BASE))
    assert cad.tipo_de("fulana-exemplo", "2026-06-01") == "vereador"
    assert cad.tipo_de("fulana-exemplo", "2030-06-01") == "vereador_anterior"
    assert cad.tipo_de("sicrana-prefeita") == "executivo"


def test_sem_data_o_comportamento_e_o_da_fase_1(tmp_path):
    """Compatibilidade: sem data, nenhum filtro. Os testes da Fase 1 chamam
    assim e não podem mudar de resposta."""
    cad = Cadastro.carregar(escrever(tmp_path, BASE))
    assert cad.resolver_falante("Beltrano Exemplo")[0] == "beltrano-exemplo"
    assert cad.resolver_nome("Fulana Exemplo")[0] == "fulana-exemplo"


def test_mencao_nao_e_filtrada_por_data(tmp_path):
    """Citação fala do passado por natureza: um projeto de 2021 é citado em
    2026 com o nome de quem já não tem mandato."""
    cad = Cadastro.carregar(escrever(tmp_path, BASE))
    for data in ("2025-01-01", "2026-08-13", "2028-12-31"):
        assert cad.resolver_mencao("Fulana Antiga", data)[0] == "fulana-antiga"


# ---------------------------------------------------------------------------
# Validação
# ---------------------------------------------------------------------------

def test_id_nao_pode_estar_nos_dois_escopos(tmp_path):
    corpo = BASE.replace("id: fulana-antiga", "id: fulana-exemplo")
    with pytest.raises(ErroCadastro, match="escopo"):
        Cadastro.carregar(escrever(tmp_path, corpo))


def test_tipo_de_entidade_desconhecido_falha(tmp_path):
    corpo = BASE.replace("tipo: vereador_anterior", "tipo: alienigena")
    with pytest.raises(ErroCadastro, match="alienigena"):
        Cadastro.carregar(escrever(tmp_path, corpo))


def test_entidade_com_id_invalido_falha(tmp_path):
    corpo = BASE.replace("id: fulana-antiga", "id: Fulana_Antiga")
    with pytest.raises(ErroCadastro, match="kebab"):
        Cadastro.carregar(escrever(tmp_path, corpo))


def test_nome_de_id_inexistente(cad):
    with pytest.raises(ErroCadastro):
        cad.nome_de("nao-existe")


# ---------------------------------------------------------------------------
# explicar_nome: a explicação tem de bater com o veredito
# ---------------------------------------------------------------------------

def test_explicar_nome_respeita_a_data(cad):
    """A explicação usa o mesmo índice filtrado que o veredito.

    Sem isto, `resolver_falante(nome, 2020)` devolvia None e a linha seguinte do diagnóstico mostrava o id a 1.000:
    o ranking contradizendo o veredito, sem nada dizendo que a causa era mandato. É exatamente a pergunta que a
    função existe para responder.
    """
    v = G.comum(cad)
    assert cad.resolver_falante(v.nome_parlamentar, SESSAO) is not None
    assert v.id in [linha[0] for linha in cad.explicar_nome(v.nome_parlamentar, data=SESSAO)]
    # 2020 é anterior à legislatura: fora do escopo de falante
    assert cad.resolver_falante(v.nome_parlamentar, "2020-01-01") is None
    assert v.id not in [linha[0] for linha in cad.explicar_nome(v.nome_parlamentar, data="2020-01-01")]


def test_explicar_nome_sem_ambiguidade_nao_inventa_veto(cad):
    _a, _b, p = G.par_mesmo_prenome(cad)
    v = next(x for x in G.comuns(cad) if not x.nome_parlamentar.startswith(p))
    linhas = cad.explicar_nome(v.nome_parlamentar, escopo="falante")
    assert all(l[0] != "(veto por ambiguidade)" for l in linhas)


# ---------------------------------------------------------------------------
# Escopo 3: topônimo é coisa, e não se mistura com pessoa
# ---------------------------------------------------------------------------

CIDADE_COM_TOPONIMOS = """
cidade: Testelândia
uf: GO
canal_youtube: "https://youtube.com/@t"
vereadores:
  - id: fulana-exemplo
    nome_parlamentar: Fulana Exemplo
  - id: zelvuria-exemplo
    nome_parlamentar: Zelvuria Exemplo
toponimos:
  - {id: log-zelvuria-pedra-alta, nome: Zelvuria Pedra Alta, tipo: logradouro,
     fonte: referencia_humana}
  - {id: dist-serrinha, nome: Serrinha, tipo: distrito, fonte: ibge,
     variacoes: [Ser Rinha]}
  - {id: log-jose-da-pedra, nome: José da Pedra, tipo: logradouro,
     fonte: referencia_humana}
  - {id: log-jose-do-morro, nome: José do Morro, tipo: logradouro,
     fonte: referencia_humana}
"""


@pytest.fixture
def cad_top(tmp_path) -> Cadastro:
    return Cadastro.carregar(escrever(tmp_path, CIDADE_COM_TOPONIMOS))


def test_toponimo_resolve_e_nao_vira_falante(cad_top):
    """Lugar não fala. Resolver 'Ser Rinha' para um vereador seria o erro
    tipo 2 aplicado a lugar."""
    assert cad_top.resolver_toponimo("Zelvuria Pedra Alta")[0] == "log-zelvuria-pedra-alta"
    assert cad_top.resolver_falante("Zelvuria Pedra Alta") is None
    assert cad_top.resolver_toponimo("Ser Rinha")[0] == "dist-serrinha"
    assert cad_top.resolver_falante("Ser Rinha") is None


def test_pessoa_nao_vira_toponimo(cad_top):
    assert cad_top.resolver_toponimo("Fulana Exemplo") is None
    assert cad_top.resolver_falante("Fulana Exemplo")[0] == "fulana-exemplo"


def test_toponimo_com_prefixo_de_via_ainda_resolve(cad_top):
    r = cad_top.resolver_toponimo("rua Zelvuria Pedra Alta")
    assert r and r[0] == "log-zelvuria-pedra-alta"


def test_ambiguidade_de_toponimo_e_vetada_no_match(cad_top):
    """Dois "José" indexados: "rua José" não resolve para nenhum.

    Mesma disciplina dos outros escopos: ambiguidade é caso de revisão
    humana, não de escolher o primeiro.
    """
    assert cad_top.resolver_toponimo("José") is None


def test_toponimo_exige_fonte_conhecida(tmp_path):
    with pytest.raises(ErroCadastro):
        Cadastro.carregar(escrever(tmp_path, CIDADE_COM_TOPONIMOS.replace(
            "fonte: ibge", "fonte: chute")))


def test_toponimo_exige_tipo_conhecido(tmp_path):
    with pytest.raises(ErroCadastro):
        Cadastro.carregar(escrever(tmp_path, CIDADE_COM_TOPONIMOS.replace(
            "tipo: distrito", "tipo: planeta")))


def test_cidade_sem_toponimos_continua_valida(cad):
    """O bloco é opcional: Vila Exemplo não tem, e nada quebra."""
    assert cad.toponimos == []
    assert cad.resolver_toponimo("qualquer coisa") is None
