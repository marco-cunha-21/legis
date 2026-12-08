from legis import benchmark_senado as bs

QUARTO = ("O SR. PELVOX TESTE (Bloco Parlamentar Exemplo/PX - ZZ) – Deixo esse ponto para a próxima reunião.\n"
          "O Sr. Dulcineu Modelo (Bloco Parlamentar Modelo/PY - ZZ) – Senador Pelvox, um aparte.\n"
          "O SR. PELVOX TESTE (Bloco Parlamentar Exemplo/PX - ZZ) – Concedo. O Sr. Presidente acompanha.")


def test_aparte_em_caixa_mista_e_cabecalho():
    ts = bs.turnos(QUARTO)
    assert [t["orador"] for t in ts] == ["PELVOX TESTE", "DULCINEU MODELO", "PELVOX TESTE"]
    assert "Bloco" not in bs.falado(QUARTO)


def test_sr_presidente_dito_em_plenario_nao_vira_cabecalho():
    # sem parêntese e no meio da linha: é fala
    assert "O Sr. Presidente acompanha" in bs.falado(QUARTO)
