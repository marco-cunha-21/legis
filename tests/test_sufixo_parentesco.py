"""Marca de parentesco: "Fulano Filho" só casa se alguém tiver declarado a forma.

O defeito que estes testes fecham: `tokens_uteis` descartava `{filho, jr, junior, neto, sobrinho}` antes de casar,
e com isso

    resolver_falante('Fulano Exemplo')       -> ('fulano-exemplo', 1.0)
    resolver_falante('Fulano Exemplo Filho') -> ('fulano-exemplo', 1.0)

O veto de ambiguidade não pegava, porque não havia disputa: só uma pessoa
casava. Entre vereadores, a medição deu zero colisões em 61. O risco está no
vereador contra o parente que não é vereador, e ali o sistema creditava o pai:
erro tipo 1, fala atribuída à pessoa errada.

A regra de hoje tem duas metades, e as duas precisam de teste:

  recusa  marca de parentesco que nenhuma forma declarada traz -> `None`
  aceite  marca declarada em `nome_parlamentar`, `nome_civil` ou `variacoes`
          -> resolve normalmente, e a forma sem a marca continua resolvendo

O custo: no caso legítimo, em que a ata escreve "João da Silva Filho" e a
plaquinha escreve "João da Silva" para a mesma pessoa, alguém precisa declarar
a variação. É trabalho humano, e aqui a precisão vale mais que a cobertura,
porque creditar a fala à pessoa errada é o erro que o projeto não publica.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests import cadastro_gerado as G
from legis.cadastro import Cadastro, SUFIXOS, sufixos_de, tokens_uteis

RAIZ = Path(__file__).resolve().parents[1]


_PORTO = G.carregar("porto-exemplo")
_V = G.unico(_PORTO)
NOME, ID = _V.nome_parlamentar, _V.id
NOME_MIN = G.sem_acento(NOME).lower()


@pytest.fixture(scope="module")
def goiania() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "vila-exemplo.yaml")


@pytest.fixture(scope="module")
def itaperuna() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")


@pytest.fixture(scope="module")
def ipameri() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "campo-exemplo.yaml")


# ---------------------------------------------------------------------------
# Recusa: o caso que motivou a regra, refeito no cadastro fictício
# ---------------------------------------------------------------------------

def test_sufixo_nao_declarado_nao_casa(itaperuna):
    """Controle positivo da recusa, no cadastro fictício de Itaperuna."""
    assert itaperuna.resolver_falante(f"{NOME}") == (
        ID, 1.0)
    assert itaperuna.resolver_falante(f"{NOME} Filho") is None
    assert itaperuna.resolver_falante(f"{NOME} Neto") is None
    assert itaperuna.resolver_falante(f"{NOME} Júnior") is None


def test_a_recusa_vale_no_escopo_de_mencao(itaperuna):
    """Menção errada é menos grave que atribuição errada, e mesmo assim é
    afirmação falsa publicada. O parente citado em sessão é menção legítima:
    de outra pessoa."""
    assert itaperuna.resolver_mencao(f"{NOME}")[0] == ID
    assert itaperuna.resolver_mencao(f"{NOME} Filho") is None


def test_a_recusa_vale_no_escopo_de_toponimo(tmp_path):
    """Lugar leva nome de pessoa, e "Escola João Silva Filho" não é a "Escola
    João Silva". Os três escopos usam a mesma regra de decisão."""
    yaml = tmp_path / "t.yaml"
    yaml.write_text(textwrap.dedent("""
        cidade: Testelândia
        uf: GO
        canal_youtube: ""
        vereadores:
          - id: alguem
            nome_parlamentar: Alguém de Tal
        toponimos:
          - {id: esc-joao-silva, nome: Escola João Silva, tipo: equipamento,
             fonte: prefeitura}
    """), encoding="utf-8")
    cad = Cadastro.carregar(yaml)
    assert cad.resolver_toponimo("Escola João Silva")[0] == "esc-joao-silva"
    assert cad.resolver_toponimo("Escola João Silva Filho") is None


# ---------------------------------------------------------------------------
# Aceite: a forma declarada com a marca casa, e continua abreviando
# ---------------------------------------------------------------------------

def test_o_parente_cadastrado_como_entidade_leva_a_propria_mencao(tmp_path):
    """Onde a distinção tem para onde ir: o escopo de menção.

    Declarado o parente, "João da Silva Filho" deixa de ser `None` e passa a
    resolver para ele, e nunca para o vereador, que continua sendo quem
    "João da Silva" resolve. É este teste que mostra que a regra não é só
    recusa: ela é a condição para o parente existir no sistema.
    """
    yaml = tmp_path / "t.yaml"
    yaml.write_text(textwrap.dedent("""
        cidade: Testelândia
        uf: GO
        canal_youtube: ""
        vereadores:
          - id: joao-da-silva
            nome_parlamentar: João da Silva
        entidades:
          - id: joao-da-silva-filho
            nome: João da Silva Filho
            tipo: outro
            cargo: presidente da associação de moradores
    """), encoding="utf-8")
    cad = Cadastro.carregar(yaml)
    assert cad.resolver_falante("João da Silva")[0] == "joao-da-silva"
    assert cad.resolver_falante("João da Silva Filho") is None
    assert cad.resolver_mencao("João da Silva Filho")[0] == "joao-da-silva-filho"
    assert cad.resolver_mencao("João da Silva")[0] == "joao-da-silva"


# ---------------------------------------------------------------------------
# O que a regra custa, prendido como comportamento e não deixado envelhecer
# ---------------------------------------------------------------------------

def test_a_palavra_comum_filho_tambem_veta(itaperuna):
    """O custo conhecido, escrito para não virar surpresa.

    Depois de tirar título e partícula, f"{NOME} e o filho dele" e
    f"{NOME} Filho" ficam com os mesmos tokens: a distinção não
    existe nesse espaço. O projeto resolve empate vetando, não desempatando
    (invariante 3), e trocar tipo 1 por tipo 3 é o negócio que o `docs/invariantes.md`
    chama de sempre bom.

    Exposição medida no corpus que existe: 4 ocorrências de palavra-sufixo em
    2 sessões de Goiânia e 1 em Itaperuna, nenhuma colada a nome de vereador.
    """
    assert itaperuna.resolver_falante(f"{NOME} e o filho dele") is None


def test_explicar_nome_diz_que_foi_o_sufixo(itaperuna):
    """Sem esta linha, "não achou ninguém" e "o sufixo derrubou todo mundo"
    ficam com a mesma aparência, que é a pergunta que `explicar_nome` existe
    para responder."""
    linhas = itaperuna.explicar_nome(f"{NOME} Filho")
    assert any("declaradas com filho" in l[0] for l in linhas)
    assert all("declaradas com" not in l[0]
               for l in itaperuna.explicar_nome(f"{NOME}"))


# ---------------------------------------------------------------------------
# Quem varre sequência passa por fora do veto, se ninguém olhar a palavra
# seguinte. Controle verde num eixo não cobre o eixo ao lado, e este é o eixo
# que o controle acima não olha.
# ---------------------------------------------------------------------------

def _transcricao(frase: str) -> dict:
    palavras = [{"palavra": p, "inicio": float(i), "fim": float(i) + 0.9,
                 "prob": 0.99}
                for i, p in enumerate(frase.split())]
    return {"segmentos": [{"texto": frase, "inicio": 0.0,
                           "fim": float(len(palavras)), "palavras": palavras}]}


def test_varredura_de_ngrama_nao_credita_o_pai_pelo_recorte(itaperuna):
    """Controle positivo da falha do recorte.

    `resolver_falante(f"{NOME} Filho")` é `None`, e isso não basta:
    um varredor de n-gramas tenta f"{NOME}" sozinho, casa a 1,0 e
    credita o pai: o veto fica intacto e inútil. O varredor tem de olhar a
    palavra seguinte.
    """
    from legis.gabarito import nomes_no_audio

    so_nome = nomes_no_audio(itaperuna, _transcricao(
        f"agradeço ao vereador {NOME} pela emenda"), ate_s=1e6)
    assert [m.entidade_id for m in so_nome] == [ID]

    com_marca = nomes_no_audio(itaperuna, _transcricao(
        f"agradeço ao {NOME} Filho pela emenda"), ate_s=1e6)
    assert [m.entidade_id for m in com_marca] == []


def test_recall_de_nome_tambem_olha_a_palavra_seguinte(itaperuna):
    """A mesma correção na régua de `recall_nomes`, que é outra varredura."""
    from legis.avaliacao import _resolucoes_da_janela

    assert ID in _resolucoes_da_janela(
        itaperuna, f"obrigado ao vereador {NOME_MIN} pelo apoio")
    assert ID not in _resolucoes_da_janela(
        itaperuna, f"obrigado ao {NOME_MIN} filho pelo apoio")


# ---------------------------------------------------------------------------
# Mutação: os testes acima medem o veto, e não outra coisa
# ---------------------------------------------------------------------------

def test_mutacao_desligar_o_veto_ressuscita_o_defeito(itaperuna, monkeypatch):
    """Controle do controle: um teste de recusa visto só passando pode passar por acaso.

    Esvaziar `SUFIXOS` desliga o filtro sem tocar em mais nada: as chaves do
    índice continuam de pé e "filho" volta a ser só um token a mais, absorvido
    pela folga de cobertura. Se o defeito não voltasse aqui, os testes de
    recusa estariam passando por outro motivo: um limiar, um piso de
    cobertura, e não pela regra que dizem medir.
    """
    import legis.cadastro as mod

    assert itaperuna.resolver_falante(f"{NOME} Filho") is None
    monkeypatch.setattr(mod, "SUFIXOS", frozenset())
    r = itaperuna.resolver_falante(f"{NOME} Filho")
    assert r is not None and r[0] == ID, (
        "com o veto desligado o crédito ao pai tinha de voltar; "
        "não voltou, então o teste de recusa mede outra coisa"
    )


def test_sufixos_de_enxerga_o_que_tokens_uteis_produz():
    assert sufixos_de(tokens_uteis("Fulano Exemplo Jr")) == {"junior"}
    assert sufixos_de(tokens_uteis("Pedro Exemplo")) == frozenset()
    assert sufixos_de(tokens_uteis("Fulano Neto Sobrinho")) == {"neto", "sobrinho"}
    # a canonização não inventa marca nova
    assert sufixos_de(tokens_uteis("Fulano Exemplo Jr")) <= SUFIXOS
