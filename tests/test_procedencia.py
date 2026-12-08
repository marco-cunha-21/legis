"""Testes do núcleo de procedência: o palpite nunca vira nome publicável.

O erro que estes testes existem para impedir: cada intervenção da presidência
saía com o nome de outra pessoa, porque o falante vigente continuava sendo o
último anunciado (erro tipo 1). Nenhuma regra textual conserta isso.

A resposta do projeto é recusar publicar o palpite.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest

from tests import cadastro_gerado as G
from legis.cadastro import Cadastro
from legis.procedencia import (
    Atribuicao,
    anuncio_em,
    ErroProcedencia,
    atribuir,
    fim_de_turno,
    resumo,
    turnos,
)

RAIZ = Path(__file__).resolve().parents[1]
DATA = "2026-05-28"
TRANSCRICAO = (RAIZ / "dados" / "itaperuna" / "transcricoes"
               / "TM1KSh7XQ9Y_large-v3_627-1466_hotwords.json")


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")


_PORTO = G.carregar("porto-exemplo")
_U = G.unicos(_PORTO)
NOME, ID = _U[0].nome_parlamentar, _U[0].id
CITADO, CITADO_ID = _U[1].nome_parlamentar, _U[1].id
ANUNCIADO, ANUNCIADO_ID = _U[2].nome_parlamentar, _U[2].id
OUTRO = G.com_particula(_PORTO).nome_parlamentar
PRENOME_REPETIDO = G.par_mesmo_prenome(_PORTO)[2]


def segs(*textos: str, passo: float = 5.0) -> list[dict]:
    return [{"inicio": i * passo, "fim": (i + 1) * passo, "texto": t}
            for i, t in enumerate(textos)]


# ---------------------------------------------------------------------------
# O tipo é a primeira trava
# ---------------------------------------------------------------------------

def test_procedencia_fraca_nao_pode_carregar_falante():
    """`propagado` com `falante` é o defeito que o projeto chama de pior."""
    with pytest.raises(ErroProcedencia, match="não pode carregar"):
        Atribuicao(0.0, 1.0, "oi", "propagado", falante=ID)


def test_desconhecido_nao_pode_carregar_falante():
    with pytest.raises(ErroProcedencia, match="não pode carregar"):
        Atribuicao(0.0, 1.0, "oi", "desconhecido", falante=ID)


def test_ritual_exige_falante():
    with pytest.raises(ErroProcedencia, match="exige"):
        Atribuicao(0.0, 1.0, "oi", "ritual")


def test_procedencia_fora_do_vocabulario_e_recusada():
    """Lista fechada também para procedência, não só para falante."""
    with pytest.raises(ErroProcedencia, match="fora do vocabulário"):
        Atribuicao(0.0, 1.0, "oi", "chute")


def test_falante_e_suposicao_sao_exclusivos():
    with pytest.raises(ErroProcedencia, match="exclusivos"):
        Atribuicao(0.0, 1.0, "oi", "voz", falante="a", suposicao="b")


def test_publicavel_so_para_ritual_e_voz():
    assert Atribuicao(0, 1, "x", "ritual", falante="a").publicavel
    assert Atribuicao(0, 1, "x", "voz", falante="a").publicavel
    assert not Atribuicao(0, 1, "x", "propagado", suposicao="a").publicavel
    assert not Atribuicao(0, 1, "x", "desconhecido").publicavel


# ---------------------------------------------------------------------------
# O ritual
# ---------------------------------------------------------------------------

def test_anuncio_so_vale_do_segmento_seguinte(cad):
    """O anúncio pertence a quem anuncia.

    Sem o atraso de um segmento, a fala da presidência concedendo a palavra
    sairia com o nome de quem vai falar: erro tipo 1 de um segmento, pequeno
    em palavras e grave em natureza.
    """
    a = atribuir(cad, segs(
        f"Com a palavra o vereador {NOME}.",
        "Saúdo a cena inventada do teste.",
        "Continuo o meu pronunciamento.",
    ), DATA)
    assert a[0].procedencia == "desconhecido"
    assert a[0].falante is None
    assert a[1].procedencia == "ritual"
    assert a[1].falante == ID
    assert a[2].procedencia == "propagado"
    assert a[2].falante is None
    assert a[2].suposicao == ID


def test_ancora_aponta_para_o_segundo_do_anuncio(cad):
    a = atribuir(cad, segs(
        f"Com a palavra o vereador {NOME}.",
        "Bom dia.", "Seguindo."), DATA)
    assert a[1].ancora_s == 0.0
    assert a[2].ancora_s == 0.0


def test_anuncio_que_nao_resolve_nao_desempata(cad):
    """Invariante 3: forma disputada devolve None, e o trecho fica sem falante.

    O prenome que duas pessoas do cadastro dividem é exatamente o caso: são pessoas diferentes na mesma sessão.
    """
    a = atribuir(cad, segs(
        f"Com a palavra, vereador {PRENOME_REPETIDO}.",
        "Obrigado presidente.",
    ), DATA)
    assert a[1].procedencia == "desconhecido"
    assert a[1].falante is None
    assert a[1].suposicao is None


def _quem_tem(cad, cargo):
    """(id, data) de quem tem o cargo no cadastro gerado, na data de início do cargo."""
    return next((v.id, c.inicio.isoformat()) for v in cad for c in v.cargos if c.cargo.startswith(cargo))


# ---------------------------------------------------------------------------
# Fechamento de turno, com controle positivo, porque zero sem ele é nada
# ---------------------------------------------------------------------------

def test_marcador_de_fim_dispara(cad):
    """Controle positivo. O detector existe e reconhece a formulação real.

    O texto é inventado.
    Sem este teste, "o fechamento de turno não mudou nada" seria
    indistinguível de "o fechamento de turno nunca rodou".
    """
    assert fim_de_turno(cad, "Fico por aqui na cena de teste. "
                             "Obrigada, senhor presidente, pela palavra de teste.")
    assert fim_de_turno(cad, "Na cena de teste, era o que eu tinha a dizer hoje.")
    assert fim_de_turno(cad, "Devolvo a palavra.")
    assert not fim_de_turno(cad, "Começo a cena de teste agora.")


def test_marcador_de_fim_solta_a_palavra(cad):
    """Fechar turno troca tipo 1 por tipo 3, que é sempre um bom negócio."""
    a = atribuir(cad, segs(
        f"Com a palavra o vereador {NOME}.",
        "Bom dia.",
        "Na cena de teste, era o que eu tinha a dizer hoje.",
        "Não havendo mais vereador inscrito, passo à ordem do dia.",
    ), DATA)
    assert a[1].procedencia == "ritual"
    assert a[2].procedencia == "propagado"
    # A fala da presidência depois da devolução não herda o nome de ninguém.
    assert a[3].procedencia == "desconhecido"
    assert a[3].suposicao is None


def test_na_sessao_real_o_fechamento_nao_muda_nada(acervo_itaperuna, cad):
    """O ganho medido é zero, e está escrito aqui para não virar folclore.

    O único marcador que dispara na sessão do acervo está num ponto em que
    já não havia falante vigente. O mecanismo está certo; o crédito, não
    existe. Se algum dia esta asserção quebrar, é porque passou a haver ganho:
    e aí ele precisa ser medido antes de ser anunciado.
    """
    segmentos = json.loads(TRANSCRICAO.read_text(encoding="utf-8"))["segmentos"]
    disparou = [s for s in segmentos if fim_de_turno(cad, s["texto"])]
    assert disparou, "o marcador precisa disparar em algum lugar da sessão real"

    a = atribuir(cad, segmentos, DATA)
    r = resumo(a)
    # Números congelados da sessão real. Mudança aqui é mudança de medição.
    # Congelados de novo em 2026-09-22 (eram 2/97/68). O conserto de diluição
    # em `anuncio_em` fez um terceiro anúncio resolver, e com ele mais turno
    # passou a ter falante vigente. A asserção continua servindo ao que foi
    # escrita: se ela quebrar, algo mudou a atribuição e precisa ser medido.
    assert r["segmentos"]["ritual"] == 3
    assert r["segmentos"]["propagado"] == 134
    assert r["segmentos"]["desconhecido"] == 30


# ---------------------------------------------------------------------------
# O ponto cego estrutural, como testemunha
# ---------------------------------------------------------------------------

def test_quem_preside_nunca_recebe_nome(cad):
    """O presidente anuncia os outros e não é anunciado por ninguém.

    Este teste não conserta o ponto cego: ele registra que o site não o
    esconde. A fala da presidência entre dois turnos sai `desconhecido` ou
    `propagado`, e em nenhum dos dois ela recebe nome.
    """
    a = atribuir(cad, segs(
        f"Com a palavra o vereador {NOME}.",
        "Bom dia, vou falar do bairro Cidade Nova.",
        "Obrigado vereador. Está em discussão a matéria?",   # presidência
    ), DATA)
    presidencia = a[2]
    assert presidencia.falante is None, "a presidência não pode sair com nome"
    assert not presidencia.publicavel


def test_sessao_real_nao_tem_nenhum_falante_em_bloco_fraco(acervo_itaperuna, cad):
    segmentos = json.loads(TRANSCRICAO.read_text(encoding="utf-8"))["segmentos"]
    for at in atribuir(cad, segmentos, DATA):
        if not at.publicavel:
            assert at.falante is None


# ---------------------------------------------------------------------------
# Agrupamento e resumo
# ---------------------------------------------------------------------------

def test_turnos_agrupam_por_procedencia_e_falante(cad):
    a = atribuir(cad, segs(
        f"Com a palavra o vereador {NOME}.",
        "Um.", "Dois.", "Três."), DATA)
    blocos = turnos(a)
    assert [b[0].procedencia for b in blocos] == [
        "desconhecido", "ritual", "propagado"]
    assert len(blocos[2]) == 2


def test_resumo_conta_palavras_e_segmentos_separados(cad):
    a = atribuir(cad, segs(
        f"Com a palavra o vereador {NOME}.",
        "uma duas tres"), DATA)
    r = resumo(a)
    assert r["segmentos"]["ritual"] == 1
    assert r["palavras"]["ritual"] == 3
    assert r["total_segmentos"] == 2


# --- o anunciado vem depois do rito, e nome citado não é falante -----------
#
# Controle positivo: cada um destes casos errava antes do conserto de âncora.
# Os textos são inventados, no formato da referência humana; nenhum é fala
# real. Um detector que só viu o caso negativo pode estar certo por acaso.

def test_nome_citado_depois_do_anunciado_nao_vira_falante(cad):
    """Anunciado corrompido pelo ASR + citado limpo devolvia o citado.

    Caso inventado: o anunciado não está no cadastro e o citado está. Devolvia o citado: tipo 1.
    """
    a = atribuir(cad, segs(
        "Com a palavra o vereador Fulano Inventado Silva Neto, "
        f"agradeço a {CITADO}.",
        "Bom dia a todos.",
    ), DATA)
    assert a[1].procedencia != "ritual"
    assert a[1].falante is None


def test_rito_sem_nome_na_propria_oracao_nao_pesca_na_seguinte(cad):
    """Vírgula logo depois do rito significa que a oração não entregou nome.

    Resolvia quem foi citado, acima do limiar, pelo caminho do texto inteiro:
    e ele tinha sido citado, não anunciado. Errava desde antes do conserto
    de diluição.
    """
    a = atribuir(cad, segs(
        f"Com a palavra o vereador, saudações a {ANUNCIADO}.",
        "Obrigado, senhor presidente.",
    ), DATA)
    assert a[1].procedencia != "ritual"
    assert a[1].falante is None

