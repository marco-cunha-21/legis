from legis import alocacao as al
from tests._deps import exige


def _p(texto, t0=0.0, lp=-0.1):
    return [al.Palavra(w, t0 + i, t0 + i + 1, lp) for i, w in enumerate(texto.split())]


def test_corte_so_onde_todas_as_configuracoes_concordam():
    ref = "a b c d e f g h i j k l".split()
    hips = {"x": "a b c d e f g h i j k l".split(), "y": "a b c z z f g h i j k l".split()}
    cs = al.cortes_comuns(ref, hips, corte_min=3, regiao_min=1)
    assert [c["ref"] for c in cs][:1] == [0]
    assert all(c["ref"] not in (1, 2, 3) for c in cs)   # "b c d" não casa em y


@exige("jiwer")
def test_oraculo_nunca_pior_que_uniforme_e_empate_fica_na_primeira():
    ref = " ".join(f"w{i}" for i in range(60)).split()
    certo = " ".join(ref)
    errado = certo.replace("w20 w21", "zz")
    hips = {"p": _p(certo), "s": _p(errado)}
    regs, _ = al.regioes(ref, hips, "p", corte_min=3, regiao_min=10)
    o = al.combinar(regs, al.oraculo(["p", "s"], "p"), "p")
    u = al.combinar(regs, al.uniforme("p"), "p")
    assert o["wer"] <= u["wer"]
    assert o["fracao_redecodificada"] == 0.0       # empate: não gasta segunda passada


@exige("jiwer")
def test_segunda_passada_custa_so_onde_e_escolhida():
    ref = " ".join(f"w{i}" for i in range(80)).split()
    hips = {"p": _p(" ".join(ref)), "s": _p(" ".join(ref))}
    regs, _ = al.regioes(ref, hips, "p", corte_min=3, regiao_min=20)
    regs[0].sinais["gatilhos"] = 5
    m = al.combinar(regs, al.por_gatilho("s", "p", 1), "p")
    assert 0 < m["fracao_redecodificada"] < 1
    assert m["usos"]["s"] == 1


def test_politica_nao_ve_referencia():
    # a política recebe Regiao, mas só `sinais` vem da primeira passada; isto
    # documenta que as políticas implementadas só leem `sinais`.
    import inspect
    for f in (al.por_gatilho, al.por_confianca):
        assert "medidas" not in inspect.getsource(f)
