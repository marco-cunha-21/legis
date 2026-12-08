"""Testes do formato de rotulagem de falante.

O formato existe porque a R2 tem 13 turnos e sobre 13 turnos o intervalo da
precisão é [0,12, 0,65]. Estes testes fixam as recusas, que são o que separa
gabarito de palpite organizado.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from legis.avaliacao import carregar_referencia
from legis.cadastro import Cadastro
from legis.rotulagem import ErroRotulagem, carregar, janelas

RAIZ = Path(__file__).resolve().parents[1]

CABECALHO = """\
# sessao: VIDEOEXEMPLO1
# cidade: vila-exemplo
# conjunto: teste
# rotulado_por: Rotulador Exemplo
# rotulado_em: 2026-09-25
# consultou_asr: nao
"""


def escrever(tmp_path: Path, corpo: str, cab: str = CABECALHO) -> Path:
    p = tmp_path / "r.txt"
    p.write_text(cab + textwrap.dedent(corpo), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# O que ele aceita
# ---------------------------------------------------------------------------

def test_le_as_cinco_construcoes(tmp_path):
    r = carregar(escrever(tmp_path, """
        [02:14] Gicoox Duaz de Viix
        [05:41] ?
        [09:07] Suluix da Zéuz +
        [17:30] -
        [22:48] Tapiez Tauz de Miix
        [FIM 26:05]
    """))
    assert [t.rotulo for t in r.turnos] == [
        "Gicoox Duaz de Viix", None, "Suluix da Zéuz", None,
        "Tapiez Tauz de Miix"]
    assert r.turnos[1].rotulo is None and not r.turnos[1].silencio  # `?`
    assert r.turnos[3].silencio                                      # `-`
    assert r.turnos[2].sobreposto                                    # `+`
    assert r.fim_s == 26 * 60 + 5


def test_silencio_sai_das_janelas_de_medicao(tmp_path):
    """Não há falante a acertar nem a errar onde ninguém fala.

    Incluir silêncio creditaria ou puniria o sistema por tempo morto.
    """
    r = carregar(escrever(tmp_path, """
        [00:10] Fulano
        [01:00] -
        [02:00] Beltrano
        [FIM 03:00]
    """))
    js = janelas(r)
    assert len(js) == 2
    assert js[0] == (10.0, 60.0, "Fulano")
    assert js[1] == (120.0, 180.0, "Beltrano")


def test_resumo_conta_separado(tmp_path):
    r = carregar(escrever(tmp_path, """
        [00:10] Fulano
        [00:20] ?
        [00:30] Fulano +
        [00:40] -
        [FIM 01:00]
    """))
    s = r.resumo()
    assert s["turnos"] == 4
    assert s["identificados"] == 2
    assert s["nao_identificados"] == 1
    assert s["silencios"] == 1
    assert s["sobreposicoes"] == 1
    assert s["rotulos_distintos"] == 1


# ---------------------------------------------------------------------------
# O que ele recusa: é aqui que o formato vira gabarito
# ---------------------------------------------------------------------------

def test_controle_positivo_recusa_rotulagem_contaminada_pelo_asr(tmp_path):
    """`consultou_asr: sim` é recusa, não aviso.

    O ASR já foi medido escrevendo "senhor presidente" onde o orador disse só
    "senhor", com prob 0,95. Rotular olhando a saída dele é avaliar o sistema
    contra um gabarito que ele ajudou a escrever.
    """
    cab = CABECALHO.replace("consultou_asr: nao", "consultou_asr: sim")
    with pytest.raises(ErroRotulagem, match="consultou_asr"):
        carregar(escrever(tmp_path, "[00:10] Fulano\n", cab))


def test_recusa_tempo_fora_de_ordem(tmp_path):
    """Dígito trocado produziria janela de duração negativa lá na medição."""
    with pytest.raises(ErroRotulagem, match="ANTERIOR"):
        carregar(escrever(tmp_path, """
            [10:00] Fulano
            [09:00] Beltrano
        """))


def test_recusa_rotulo_em_branco(tmp_path):
    """Em branco não é 'não sei', para isso existe `?`."""
    with pytest.raises(ErroRotulagem, match="rótulo vazio"):
        carregar(escrever(tmp_path, "[00:10]\n"))


def test_recusa_cabecalho_incompleto(tmp_path):
    cab = "# sessao: X\n# cidade: itaperuna\n"
    with pytest.raises(ErroRotulagem, match="cabeçalho incompleto"):
        carregar(escrever(tmp_path, "[00:10] Fulano\n", cab))


def test_recusa_conjunto_invalido(tmp_path):
    """`conjunto` é declarado ao rotular, não escolhido depois de ver o número."""
    cab = CABECALHO.replace("conjunto: teste", "conjunto: talvez")
    with pytest.raises(ErroRotulagem, match="conjunto"):
        carregar(escrever(tmp_path, "[00:10] Fulano\n", cab))


def test_recusa_linha_malformada(tmp_path):
    with pytest.raises(ErroRotulagem, match="esperado"):
        carregar(escrever(tmp_path, "às 10:00 falou o Fulano\n"))


def test_recusa_silencio_sobreposto(tmp_path):
    with pytest.raises(ErroRotulagem, match="silêncio"):
        carregar(escrever(tmp_path, "[00:10] - +\n"))


# ---------------------------------------------------------------------------
# O formato dá conta do que a referência existente já tem?
# ---------------------------------------------------------------------------

def test_expressa_a_estrutura_de_turnos_da_R2(tmp_path):
    """Se o formato não expressa a R2, ele não serve para substituí-la.

    Converte a R2 existente, rótulo + timestamp, jogando o texto fora, e
    exige que o resultado carregue e reproduza os mesmos turnos.
    """
    ref = RAIZ / "dados" / "itaperuna" / "referencia" / "TM1KSh7XQ9Y_627.txt"
    if not ref.exists():
        pytest.skip("R2 ausente neste ambiente")
    linhas = carregar_referencia(ref)

    turnos, corpo = [], []
    for l in linhas:
        if turnos and turnos[-1] == l.falante:
            continue
        turnos.append(l.falante)
        t = int(l.inicio_s)
        corpo.append(f"[{t // 60:02d}:{t % 60:02d}] {l.falante}")
    corpo.append("[FIM 34:53]")

    r = carregar(escrever(tmp_path, "\n".join(corpo) + "\n"))
    assert [t.rotulo for t in r.turnos] == turnos
    assert len(r.turnos) == 12       # os 12 turnos da R2
    assert r.resumo()["rotulos_distintos"] == 7


def test_rotulos_da_R2_resolvem_no_cadastro(tmp_path):
    """O aviso de rótulo que não resolve precisa ficar em zero na R2.

    Se ele disparar aqui, é lacuna de cadastro, e o rotulador não tem culpa.
    """
    ref = RAIZ / "dados" / "itaperuna" / "referencia" / "TM1KSh7XQ9Y_627.txt"
    if not ref.exists():
        pytest.skip("R2 ausente neste ambiente")
    cad = Cadastro.carregar(RAIZ / "tests" / "cadastros" / "porto-exemplo.yaml")
    linhas = carregar_referencia(ref)
    corpo, visto = [], None
    for l in linhas:
        if l.falante == visto:
            continue
        visto = l.falante
        t = int(l.inicio_s)
        corpo.append(f"[{t // 60:02d}:{t % 60:02d}] {l.falante}")
    r = carregar(escrever(tmp_path, "\n".join(corpo) + "\n"))
    assert r.resumo(cad, "2026-05-28")["rotulos_que_nao_resolvem"] == []
