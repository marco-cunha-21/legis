"""legis/causa_pessoal.py: tipo de afastamento ligado à saúde ou à família não sai por pessoa.

Casos escritos a partir das regras do módulo, sem partir de documento nenhum: cada frase é inventada e só exercita um
ramo da regra.
"""
import pytest

from legis import causa_pessoal as cp


@pytest.mark.parametrize("causa", ["licença inventada por motivo de saúde", "Afastamento médico", "tratamento de doença",
                                   "atestado de três dias", "internação no hospital", "licença-maternidade",
                                   "licença paternidade", "gestante", "adoção de criança"])
def test_saude_e_familia_sao_pessoais(causa):
    assert cp.eh_pessoal(causa)


@pytest.mark.parametrize("causa", ["Renúncia", "posse em cargo no Executivo", "missão oficial", "", None, 7])
def test_o_resto_nao_e_pessoal(causa):
    assert not cp.eh_pessoal(causa)


def test_causa_publica_troca_o_tipo_pelo_rotulo():
    assert cp.causa_publica("licença inventada por motivo de saúde") == "Licença"
    assert cp.causa_publica("afastamento por doença") == "Afastamento"     # sem a palavra licença
    assert cp.causa_publica("Licença particular") == "Licença"             # particular também some (dedução por exclusão)
    assert cp.causa_publica("LS") == "Licença" and cp.causa_publica(" lap ") == "Licença"
    # controle negativo: causa que não é de saúde nem de família volta igual
    for c in ("Renúncia", "missão oficial", None, ""):
        assert cp.causa_publica(c) == c


def test_licenca_publica_le_tambem_a_sigla():
    # a descrição não diz o tipo, a sigla diz: sai sem tipo e sem sigla
    assert cp.licenca_publica("Licença (prazo inventado)", "LICENCA_SAUDE_TESTE") == ("Licença", None)
    assert cp.licenca_publica("Licença", "LICENCA_PARTICULAR_TESTE") == ("Licença", None)
    assert cp.licenca_publica("afastamento por doença", None) == ("Afastamento", None)
    # controle negativo: missão fica como está, com a sigla
    assert cp.licenca_publica("Missão oficial", "MISSAO_TESTE") == ("Missão oficial", "MISSAO_TESTE")


def test_codigo_de_voto_de_licenca_vira_lic():
    for c in ("LS", "LP", "LG", "LAP"):
        assert cp.codigo_voto_publico(c) == "LIC"
    for c in ("Sim", "Não", "MIS", "P-NRV", None):
        assert cp.codigo_voto_publico(c) == c
