"""Testes da régua de atribuição da Fase 4, escrita antes do diarizador de propósito.

Uma régua feita depois de ver o resultado é uma régua ajustada ao resultado.
Estes testes fixam o comportamento dela enquanto ainda não há nada da Fase 4
para medir: inclusive as duas recusas, que são o que a torna honesta:

  - tipo 2 sem lista de presença devolve `None`, nunca zero;
  - intervalo de confiança conta turno, nunca palavra.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from legis.avaliacao_atribuicao import (
    ErroAvaliacao,
    Janela,
    comparar,
    janelas_da_referencia,
    pontuar,
    recorte,
)
from legis.cadastro import Cadastro
from legis.procedencia import Atribuicao, atribuir
from tests._deps import exige_dado

pytestmark = exige_dado("dados/itaperuna/referencia/TM1KSh7XQ9Y_627.txt")

RAIZ = Path(__file__).resolve().parents[1]
DATA = "2026-05-28"
R2 = RAIZ / "dados" / "itaperuna" / "referencia" / "TM1KSh7XQ9Y_627.txt"
PRESIDENCIA = "geox-seez-de-reix"


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")


@pytest.fixture(scope="module")
def janelas(cad):
    return janelas_da_referencia(cad, R2, DATA)


def transcricao(vies: str):
    p = (RAIZ / "dados" / "itaperuna" / "transcricoes"
         / f"TM1KSh7XQ9Y_large-v3_627-1466_{vies}.json")
    if not p.exists():
        pytest.skip("transcrição ausente neste ambiente")
    return json.loads(p.read_text(encoding="utf-8"))["segmentos"]


# ---------------------------------------------------------------------------
# As duas recusas
# ---------------------------------------------------------------------------

def test_tipo_2_sem_lista_de_presenca_e_none_e_nunca_zero(cad, janelas):
    """Zero que o dado não sustenta é pior que ausência de número.

    A referência lista quem falou, não quem estava. Vereador presente e calado
    não aparece nela, e atribuir fala a ele é tipo 1, não tipo 2. Derivar
    "tipo 2 = 0" daqui seria um zero sem controle positivo.
    """
    r = pontuar(atribuir(cad, transcricao("hotwords"), DATA), janelas)
    assert r.tipo_2 is None
    assert r.para_json()["tipo_2_palavras"] is None


def test_controle_positivo_tipo_2_dispara_com_lista_de_presenca(cad, janelas):
    """Com lista de presença, o detector precisa acusar: senão é inerte.

    Lista artificialmente reduzida: se o sistema atribui a alguém fora dela,
    são palavras de tipo 2. Sem este teste, `tipo_2 = None` seria
    indistinguível de "o cálculo de tipo 2 nunca roda".
    """
    at = atribuir(cad, transcricao("semprompt"), DATA)
    r = pontuar(at, janelas, presentes=["vereador-que-nao-existe"])
    assert r.tipo_2 is not None and r.tipo_2 > 0, (
        "com presença restrita a uma pessoa, tudo atribuído a outros é tipo 2"
    )
    # E o caminho oposto: presença ampla não inventa tipo 2.
    amplo = pontuar(at, janelas, presentes=cad.ids)
    assert amplo.tipo_2 == 0


def test_intervalo_conta_turno_e_nao_palavra(cad, janelas):
    """3.602 palavras da R2 são 13 turnos. Wilson sobre palavra mente.

    O turno acerta ou erra inteiro: o falante vigente é o mesmo do começo ao
    fim. A primeira versão desta régua devolvia [0,734, 0,766]; o intervalo
    honesto é largo, e largo é a verdade sobre 13 turnos.
    """
    r = pontuar(atribuir(cad, transcricao("semprompt"), DATA), janelas)
    lo, hi = r.ic_precisao
    assert r.janelas_atribuidas <= len(janelas)
    assert hi - lo > 0.3, (
        f"intervalo suspeito de apertado demais: [{lo}, {hi}] — "
        "confira se não voltou a contar palavra"
    )


# ---------------------------------------------------------------------------
# A régua reproduz o que já foi publicado
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vies,cob,prec,t1", [
    ("semprompt", 0.783, 0.750, 705),
    # Mudou em 2026-09-22, e o valor antigo fica escrito: era
    # (0,558 / 0,665 / 673). O conserto de diluição em `anuncio_em` fez o
    # anúncio feito pelo prenome seguido do nome parlamentar com patente passar a
    # resolver. Ele resolve na referência humana e não resolvia no código, o que
    # é defeito do código e não artefato do ASR; a distinção importa porque o
    # ASR também fabrica rito, e os dois erros pedem consertos diferentes.
    # Com ele, `hotwords` passou a bater com `semprompt`.
    ("hotwords", 0.783, 0.750, 705),
])
def test_reproduz_numeros_publicados(cad, janelas, vies, cob, prec, t1):
    """Os números de Itaperuna em `pesquisa/experimentos/vies-no-decodificador/README.md`.

    Régua nova que não reproduz o número antigo mede outra coisa
    com o mesmo nome, e a comparação pareada da Fase 4 seria contra
    uma linha de base que nunca existiu.
    """
    r = pontuar(atribuir(cad, transcricao(vies), DATA), janelas)
    assert round(r.cobertura, 3) == cob
    assert round(r.precisao, 3) == prec
    assert r.tipo_1 == t1


def test_presidencia_sai_a_parte_e_acerta_zero(cad, janelas):
    """A média esconde as palavras da presidência, por isso o número sai à parte."""
    r = pontuar(atribuir(cad, transcricao("hotwords"), DATA), janelas)
    pr = recorte(r, [PRESIDENCIA])
    assert pr.palavras_referencia == 733
    assert pr.certas == 0
    # 426 até 2026-09-22. Subiu para 458 com o conserto de diluição, e a
    # subida é o achado: as 32 palavras a mais são todas da presidência, porque
    # o nome que passou a resolver propaga para dentro da fala dela. Cobertura
    # de nome e erro de turno são dois problemas: melhorar a resolução de nome
    # sem consertar o turno piora o erro onde ele já é pior.
    assert pr.tipo_1 == 458


# ---------------------------------------------------------------------------
# Comparação pareada
# ---------------------------------------------------------------------------

def test_comparacao_exige_mesmas_janelas(cad, janelas):
    r = pontuar(atribuir(cad, transcricao("hotwords"), DATA), janelas)
    curto = pontuar(atribuir(cad, transcricao("hotwords"), DATA), janelas[:5])
    with pytest.raises(ErroAvaliacao, match="não pareada"):
        comparar(r, curto)


def test_comparacao_declara_quando_nao_e_conclusiva(cad, janelas):
    """Com 13 turnos o McNemar não distingue, e o resultado precisa dizer isso.

    É o mesmo motivo de `legis/suite.py`: 22/27 contra 18/27 não distingue nada.
    Um `p` citado sem esta marca viraria conclusão.
    """
    a = pontuar(atribuir(cad, transcricao("semprompt"), DATA), janelas)
    b = pontuar(atribuir(cad, transcricao("hotwords"), DATA), janelas)
    c = comparar(a, b, "semprompt", "hotwords")
    assert c["discordancias"] < 6
    assert c["conclusivo"] is False


def test_referencia_com_rotulo_que_nao_resolve_falha_alto(cad, tmp_path):
    """Alvo indefinido produz número sem significado. Melhor explodir."""
    ruim = tmp_path / "r.txt"
    ruim.write_text("[10:27] Fulano de Tal: bom dia\n", encoding="utf-8")
    with pytest.raises(ErroAvaliacao, match="não resolvem"):
        janelas_da_referencia(cad, ruim, DATA)


def test_regua_por_segmento_enxerga_o_que_a_janela_esconde():
    """Duas atribuições que a régua por janela não distingue (o primeiro
    segmento da janela é igual) e a por segmento distingue."""
    from legis.avaliacao_atribuicao import Janela, pontuar, pontuar_por_segmento
    from legis.procedencia import Atribuicao
    jan = [Janela(0.0, 100.0, "fulano", "Fulano", 6)]
    certo = [Atribuicao(0, 10, "um dois tres", "voz", falante="fulano"),
             Atribuicao(10, 20, "quatro cinco seis", "voz", falante="fulano")]
    errado = [Atribuicao(0, 10, "um dois tres", "voz", falante="fulano"),
              Atribuicao(10, 20, "quatro cinco seis", "voz", falante="beltrano")]
    assert pontuar(certo, jan).tipo_1 == pontuar(errado, jan).tipo_1 == 0
    assert pontuar_por_segmento(errado, jan)["tipo_1"] == 3
    assert pontuar_por_segmento(certo, jan) == {
        "certas": 6, "tipo_1": 0, "desconhecido": 0, "fora_de_janela": 0}
