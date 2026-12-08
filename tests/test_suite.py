"""Testes da suíte pareada.

A tentação aqui é comparar porcentagens. Com as mesmas ocorrências passando
por todas as configurações, isso desperdiça a informação que mais importa:
onde elas discordaram, e produz "melhorou" onde não dá para afirmar nada.
"""

from __future__ import annotations

import pytest

from legis.gabarito import Caso, Colheita
from legis.suite import (
    Ocorrencia,
    cruzar,
    mcnemar_exato,
    nomes_a_promover,
    wilson,
)


# ---------------------------------------------------------------------------
# McNemar
# ---------------------------------------------------------------------------

def test_mcnemar_sem_discordancia_nao_afirma_nada():
    assert mcnemar_exato(0, 0) == 1.0


def test_mcnemar_e_simetrico():
    assert mcnemar_exato(3, 9) == mcnemar_exato(9, 3)


def test_mcnemar_ignora_as_concordancias():
    """É o que o torna pareado: 10 contra 0 é forte mesmo que as duas
    configurações concordem em milhares de outros casos."""
    assert mcnemar_exato(10, 0) < 0.01


def test_mcnemar_nao_distingue_amostra_pequena():
    """Com 14 discordâncias, 4 contra 10 não separa 88% de 69%."""
    assert mcnemar_exato(4, 10) > 0.05


def test_mcnemar_separa_quando_ha_escala():
    """As mesmas proporções, dez vezes mais dados."""
    assert mcnemar_exato(40, 100) < 0.001


def test_mcnemar_nunca_passa_de_um():
    assert mcnemar_exato(1, 1) == 1.0
    assert all(0.0 <= mcnemar_exato(b, c) <= 1.0
               for b in range(6) for c in range(6))


# ---------------------------------------------------------------------------
# Wilson
# ---------------------------------------------------------------------------

def test_wilson_encolhe_com_a_amostra():
    a = wilson(37, 42)
    b = wilson(370, 420)
    assert (a[1] - a[0]) > (b[1] - b[0])


def test_wilson_dentro_dos_limites():
    for acertos, total in [(0, 10), (10, 10), (5, 10), (0, 0)]:
        lo, hi = wilson(acertos, total)
        assert 0.0 <= lo <= hi <= 1.0


# ---------------------------------------------------------------------------
# Denominador comum
# ---------------------------------------------------------------------------

def _oc(**estados) -> Ocorrencia:
    return Ocorrencia(sessao="v", indice=0, entidade_id="x", forma="X",
                      estados=estados)


def test_achado_por_alguem_entra_no_denominador():
    """Se uma configuração achou o nome, ele foi falado, e o `nao_lido` das
    outras passa a ser erro delas, não compressão do leitor."""
    o = _oc(semprompt="nao_lido", hotwords="acertou")
    assert o.decidivel
    assert o.acertou("hotwords") and not o.acertou("semprompt")


def test_todos_erraram_entra_no_denominador():
    assert _oc(semprompt="errou", hotwords="errou").decidivel


def test_ninguem_achou_e_ha_discordancia_fica_de_fora():
    """Indecidível sem ouvir. Empurrar para um dos lados seria escolher o
    resultado: contar como erro infla, descartar remove justamente os erros."""
    o = _oc(semprompt="nao_lido", hotwords="errou")
    assert not o.decidivel


def test_todos_nao_lido_fica_de_fora():
    assert not _oc(semprompt="nao_lido", hotwords="nao_lido").decidivel


def test_cruzar_casa_por_sessao_e_indice():
    def col(vies, estados):
        return Colheita(
            video_id="vid", numero_ata=1, data_ata="2026-01-01", vies=vies,
            localizada=True, ancoras=1, nomes_na_ata=len(estados),
            casos=[Caso(f"e{i}", f"E{i}", "vereador", e)
                   for i, e in enumerate(estados)])

    ocs = cruzar({
        "semprompt": [col("semprompt", ["acertou", "nao_lido"])],
        "hotwords": [col("hotwords", ["acertou", "acertou"])],
    })
    assert len(ocs) == 2
    assert ocs[0].estados == {"semprompt": "acertou", "hotwords": "acertou"}
    assert ocs[1].estados == {"semprompt": "nao_lido", "hotwords": "acertou"}
    assert all(o.decidivel for o in ocs)


def test_cruzar_ignora_sessao_nao_localizada():
    perdida = Colheita(video_id="v", numero_ata=1, data_ata="2026-01-01",
                       vies="hotwords", localizada=False, ancoras=0,
                       nomes_na_ata=10, casos=[])
    assert cruzar({"hotwords": [perdida]}) == []


# ---------------------------------------------------------------------------
# Promoção a grafia_dificil
# ---------------------------------------------------------------------------

RESULTADO = {"por_nome": {
    "bom": {"forma": "Bom Nome", "ocorrencias": 10, "hotwords": 10, "recall_hotwords": 1.0},
    "ruim": {"forma": "Nome Difícil", "ocorrencias": 8, "hotwords": 4, "recall_hotwords": 0.5},
    "raro": {"forma": "Raro", "ocorrencias": 2, "hotwords": 0, "recall_hotwords": 0.0},
}}


def test_promove_so_quem_esta_abaixo_do_limiar():
    alvos = nomes_a_promover(RESULTADO, "hotwords", limiar=0.8, min_ocorrencias=3)
    assert [a["id"] for a in alvos] == ["ruim"]


def test_nao_promove_com_amostra_minuscula():
    """Recall 0% com 2 ocorrências é ruído, não medição: foi exatamente por
    supor sem medir que a Fase 3 classificou nome errado na hierarquia."""
    alvos = nomes_a_promover(RESULTADO, "hotwords", limiar=0.8, min_ocorrencias=3)
    assert "raro" not in [a["id"] for a in alvos]
    assert "raro" in [a["id"] for a in
                      nomes_a_promover(RESULTADO, "hotwords", 0.8, min_ocorrencias=1)]


def test_promocao_carrega_o_numero_que_motivou():
    a = nomes_a_promover(RESULTADO, "hotwords", 0.8, 3)[0]
    assert a["acertos"] == 4 and a["ocorrencias"] == 8 and a["recall"] == 0.5
