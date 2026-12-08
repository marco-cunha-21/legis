"""Testes da atribuição por voz da Fase 4: a voz segmenta e o rito nomeia.

A diarização entra por interface, então tudo aqui roda sem baixar modelo. Medir
com diarizador real fica fora daqui, porque depende dos modelos do pyannote,
que exigem credencial.

Um teste é diferente dos outros: `test_teto_*` alimenta a atribuição com
diarização perfeita, derivada da própria referência humana. Ele dá o limite
superior do desenho, e não mede o sistema. Separa duas perguntas que ficariam
confundidas num número só: a atribuição por voz resolve o problema, e o
diarizador é bom o bastante. Se o teto já não resolver, o diarizador não importa.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests import cadastro_gerado as G
from legis.avaliacao import carregar_referencia
from legis.avaliacao_atribuicao import janelas_da_referencia, pontuar, recorte
from legis.cadastro import Cadastro
from legis.diarizacao import (
    TurnoDeVoz,
    atribuir_por_voz,
    impressoes_gravaveis,
    nomear_clusters,
    varrer_tolerancia,
)

RAIZ = Path(__file__).resolve().parents[1]
DATA = "2026-05-28"
R2 = RAIZ / "dados" / "itaperuna" / "referencia" / "TM1KSh7XQ9Y_627.txt"
_PORTO = G.carregar("porto-exemplo")
_U = G.unicos(_PORTO)
NOME, ID = _U[0].nome_parlamentar, _U[0].id
NOME2, ID2 = _U[1].nome_parlamentar, _U[1].id
PRESIDENCIA = G.com_cargo(_PORTO, "Presidente")[0].id


@pytest.fixture(scope="module")
def cad() -> Cadastro:
    return Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")


def segs(*pares, passo: float = 5.0):
    """(texto, ...) -> segmentos de ASR com tempo regular."""
    return [{"inicio": i * passo, "fim": (i + 1) * passo, "texto": t}
            for i, t in enumerate(pares)]


# ---------------------------------------------------------------------------
# As três regras da atribuição por voz
# ---------------------------------------------------------------------------

def test_a_voz_segmenta_e_o_ritual_nomeia(cad):
    s = segs(f"Com a palavra o vereador {NOME}.",
             "Bom dia a todos.", "Mais um ponto, e termino.")
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 15, "S1")]
    a = atribuir_por_voz(cad, vozes, s, DATA)
    assert a[0].procedencia == "desconhecido"       # quem anuncia não é nomeado
    assert a[1].procedencia == "voz" and a[1].falante == ID
    assert a[2].procedencia == "voz" and a[2].falante == ID


def test_regra_1_ritual_citado_sem_troca_de_voz_e_nao_evento(cad):
    """Rito citado não é rito executado, e a voz separa os dois sem regex.

    Na leitura da ata o leitor recita "concedeu a palavra ao vereador X" e
    continua falando. Nenhuma voz troca; o anúncio não nomeia ninguém. A mesma
    frase que, executada, nomearia.
    """
    s = segs(f"Concedeu a palavra ao vereador {NOME}.",
             "E em seguida passou-se à ordem do dia.")
    uma_voz_so = [TurnoDeVoz(0, 10, "S0")]   # o leitor não para de falar
    nom, nao_ev = nomear_clusters(cad, uma_voz_so, s, DATA)
    assert nom == {}, "ritual citado não pode nomear"
    assert len(nao_ev) == 1
    assert nao_ev[0]["anunciou"] == ID
    a = atribuir_por_voz(cad, uma_voz_so, s, DATA)
    assert all(x.procedencia == "desconhecido" for x in a)


def test_controle_o_mesmo_texto_com_troca_de_voz_nomeia(cad):
    """Controle do teste acima: se o não-evento nunca virar evento, a regra
    está apenas recusando tudo, e um detector que recusa tudo não discrimina nada."""
    s = segs(f"Concedeu a palavra ao vereador {NOME}.",
             "Obrigado, senhor presidente.")
    duas_vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1")]
    nom, nao_ev = nomear_clusters(cad, duas_vozes, s, DATA)
    assert nao_ev == []
    assert nom["S1"].vereador_id == ID


def test_regra_2_conflito_entre_voz_e_ritual_nao_se_resolve_em_silencio(cad):
    s = segs(f"Com a palavra o vereador {NOME}.",
             "Falo eu.",
             f"Com a palavra a vereadora {NOME2}.",
             "Falo eu de novo.")
    # a mesma voz é anunciada como duas pessoas diferentes
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1"),
             TurnoDeVoz(10, 15, "S0"), TurnoDeVoz(15, 20, "S1")]
    nom, _ = nomear_clusters(cad, vozes, s, DATA)
    assert nom["S1"].conflito is True
    assert ID2 in nom["S1"].disputado_por
    a = atribuir_por_voz(cad, vozes, s, DATA)
    conflitados = [x for x in a if x.conflito]
    assert conflitados, "o conflito precisa viajar com o dado"
    assert all(x.falante is None for x in conflitados), \
        "agrupamento em conflito não pode sair com nome"


def test_regra_3_impressao_vocal_so_quando_concordam(cad):
    s = segs(f"Com a palavra o vereador {NOME}.", "Falo eu.",
             f"Com a palavra a vereadora {NOME2}.", "Falo eu.")
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1"),
             TurnoDeVoz(10, 15, "S0"), TurnoDeVoz(15, 20, "S1")]
    nom, _ = nomear_clusters(cad, vozes, s, DATA)
    assert impressoes_gravaveis(nom) == {}, \
        "voz em conflito não vira referência para as próximas sessões"


# ---------------------------------------------------------------------------
# O ganho central sobre a Fase 1
# ---------------------------------------------------------------------------

def test_o_nome_vale_no_retorno_da_mesma_voz(cad):
    """Na Fase 1 o nome valia até o próximo anúncio, e a volta do mesmo orador
    saía com o nome de outro. Com a voz agrupando, ela volta nomeada."""
    s = segs(f"Com a palavra o vereador {NOME}.",  # 0
             "Começo a falar.",                                # 5  S1
             "Interrompe a presidência.",                      # 10 S0
             "Retomo a palavra.")                              # 15 S1 de novo
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1"),
             TurnoDeVoz(10, 15, "S0"), TurnoDeVoz(15, 20, "S1")]
    a = atribuir_por_voz(cad, vozes, s, DATA)
    assert a[3].falante == ID
    assert a[3].procedencia == "voz"


def test_a_presidencia_para_de_herdar_nome_alheio(cad):
    """A atribuição por voz não nomeia quem preside, porque ninguém o anuncia, e
    quem anuncia nem sempre é quem preside: "o anunciante é o presidente" não
    vale como regra. O que ela faz é impedir que a fala dele saia com o nome de
    outra pessoa: tipo 1 vira tipo 3.
    """
    s = segs(f"Com a palavra o vereador {NOME}.",
             "Falo eu, o orador.",
             "Obrigado. Está em discussão a matéria?")   # presidência
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1"),
             TurnoDeVoz(10, 15, "S0")]
    a = atribuir_por_voz(cad, vozes, s, DATA)
    assert a[2].falante is None
    assert a[2].procedencia == "desconhecido"
    assert a[2].suposicao is None, "nada a propagar quando a voz diz que é outro"


# ---------------------------------------------------------------------------
# O teto do desenho, que não é medição do sistema
# ---------------------------------------------------------------------------

def test_teto_com_diarizacao_perfeita_a_presidencia_zera_o_tipo_1(cad):
    """Limite superior do desenho, não medição do sistema.

    Alimenta a atribuição com diarização perfeita, derivada da própria referência
    humana. Isso é circular como medida: o gabarito não pode ser entrada do
    que ele avalia, e não circular como teste de desenho: ele responde "se a
    voz fosse perfeita, a inversão resolveria?", que é pergunta diferente de
    "quanto o pyannote acerta".

    Se o teto não zerasse o tipo 1 da presidência, o diarizador não importaria.
    """
    if not R2.exists():
        pytest.skip("R2 ausente neste ambiente")
    import json
    arq = (RAIZ / "dados" / "itaperuna" / "transcricoes"
           / "TM1KSh7XQ9Y_large-v3_627-1466_hotwords.json")
    if not arq.exists():
        pytest.skip("transcrição ausente neste ambiente")
    segmentos = json.loads(arq.read_text(encoding="utf-8"))["segmentos"]

    # diarização perfeita: um cluster por falante da referência
    linhas = carregar_referencia(R2)
    vozes, atual = [], None
    for i, l in enumerate(linhas):
        fim = linhas[i + 1].inicio_s if i + 1 < len(linhas) else 2099.0
        if atual and atual.cluster == f"S:{l.falante}":
            vozes[-1] = TurnoDeVoz(vozes[-1].inicio, fim, vozes[-1].cluster)
        else:
            vozes.append(TurnoDeVoz(l.inicio_s, fim, f"S:{l.falante}"))
        atual = vozes[-1]

    a = atribuir_por_voz(cad, vozes, segmentos, DATA)
    jan = janelas_da_referencia(cad, R2, DATA)
    r = pontuar(a, jan)
    pres = recorte(r, [PRESIDENCIA])

    assert pres.palavras_referencia == 733
    assert pres.tipo_1 == 0, (
        f"com voz perfeita a presidência ainda erra {pres.tipo_1} palavras — "
        "a atribuição por voz não alcançaria quem preside"
    )
    assert pres.desconhecido == 733, "vira tipo 3, que é o negócio declarado"
    # E o total de tipo 1 da sessão, que era 673 na Fase 1:
    assert r.tipo_1 < 673, f"tipo 1 total não caiu: {r.tipo_1}"


def test_varredura_de_tolerancia_nao_e_calibracao(cad):
    """A conclusão não pode depender de um número escolhido a dedo."""
    s = segs(f"Com a palavra o vereador {NOME}.", "Bom dia.")
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1")]
    v = varrer_tolerancia(cad, vozes, s, DATA, faixa=(1, 3, 5, 10))
    assert [x["tolerancia_s"] for x in v] == [1, 3, 5, 10]
    assert all(x["clusters_nomeados"] == 1 for x in v), \
        "resultado instável na faixa é o achado, não detalhe"


# --- ausência de contradição não é confirmação ----------------------------
#
# Controle positivo do eixo que `conflito` não mede. O detector de conflito
# compara anúncios entre si; um anúncio errado sozinho não tem com quem ser
# comparado, e saía como impressão vocal, que vale para todas as sessões
# seguintes da cidade.

def test_anuncio_unico_nao_vira_impressao_vocal(cad):
    """Um anúncio só é afirmação, não corroboração.

    Antes: `conflito is False` bastava, e o agrupamento virava impressão.
    Um anúncio errado (já apareceram dois em texto humano real) gravava
    identidade permanente sob o id errado, sem nada denunciar.
    """
    s = segs(f"Com a palavra o vereador {NOME}.", "Falo eu.")
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1")]
    nom, _ = nomear_clusters(cad, vozes, s, DATA)

    assert nom["S1"].vereador_id == ID
    assert nom["S1"].conflito is False
    assert nom["S1"].apoios == 1
    assert impressoes_gravaveis(nom) == {}, \
        "anúncio único não grava identidade que atravessa sessões"

    # a política antiga continua alcançável, para comparação medível
    assert impressoes_gravaveis(nom, minimo_apoios=1) == {
        "S1": ID}


def test_orador_que_volta_a_palavra_corrobora_a_propria_impressao(cad):
    """O rendimento volta sozinho, e é o ganho central da inversão.

    O mesmo agrupamento de voz recebe um segundo anúncio quando o orador
    retorna. Aí há corroboração de verdade, e a impressão pode ser gravada.
    """
    s = segs(f"Com a palavra o vereador {NOME}.", "Falo eu.",
             f"Com a palavra o vereador {NOME}.", "Falo de novo.")
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1"),
             TurnoDeVoz(10, 15, "S0"), TurnoDeVoz(15, 20, "S1")]
    nom, _ = nomear_clusters(cad, vozes, s, DATA)

    assert nom["S1"].apoios == 2
    assert nom["S1"].conflito is False
    assert impressoes_gravaveis(nom) == {"S1": ID}


def test_corroboracao_nao_reabilita_agrupamento_em_conflito(cad):
    """Os dois eixos são independentes, e o conflito continua vetando.

    Dois anúncios para uma pessoa e um para outra no mesmo agrupamento: há
    corroboração (`apoios >= 2`) e há conflito. Conflito ganha: maioria
    não desempata ambiguidade (invariante 3).
    """
    s = segs(f"Com a palavra o vereador {NOME}.", "Falo eu.",
             f"Com a palavra o vereador {NOME}.", "Falo eu.",
             f"Com a palavra a vereadora {NOME2}.", "Falo eu.")
    vozes = [TurnoDeVoz(0, 5, "S0"), TurnoDeVoz(5, 10, "S1"),
             TurnoDeVoz(10, 15, "S0"), TurnoDeVoz(15, 20, "S1"),
             TurnoDeVoz(20, 25, "S0"), TurnoDeVoz(25, 30, "S1")]
    nom, _ = nomear_clusters(cad, vozes, s, DATA)

    assert nom["S1"].apoios == 2
    assert nom["S1"].conflito is True
    assert impressoes_gravaveis(nom) == {}
