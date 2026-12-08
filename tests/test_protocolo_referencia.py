"""O protocolo da transcrição de referência (pesquisa/referencias.md) casa com o leitor da medição."""
from pathlib import Path

from tests._deps import exige_dado

from legis.avaliacao import carregar_referencia, contar_marcas, normalizar_wer


def test_marcas_somem_do_wer_e_sao_contadas(tmp_path: Path):
    f = tmp_path / "ref.txt"
    f.write_text(
        "# comentário\n"
        "[55:00] : \n"
        "[55:07] Fulano de Tal: a emenda ((impositiva)) foi ((?)) votada\n"
        "[55:15] ?: ((=)) questão de ordem, presidente\n"
        "[55:20] Presidente: concedo 12 minutos\n", encoding="utf-8")
    linhas = carregar_referencia(f)
    assert [l.falante for l in linhas if l.texto.strip(": ")] == ["Fulano de Tal", "?", "Presidente"]
    assert normalizar_wer(linhas[1].texto) == "a emenda impositiva foi votada"
    assert normalizar_wer(linhas[2].texto) == "questao de ordem presidente"
    assert contar_marcas(linhas) == {"linhas": 4, "trechos_inaudiveis": 1, "linhas_sobrepostas": 1,
                                     "palavras_em_duvida": 1, "falante_desconhecido": 1}


@exige_dado("dados/goiania/referencia/KlZ_1WKUGsg_3300.txt")
def test_esqueleto_real_carrega_sem_texto():
    linhas = carregar_referencia(Path("dados/goiania/referencia/KlZ_1WKUGsg_3300.txt"))
    assert all(normalizar_wer(l.texto) == "" for l in linhas)
    assert min(l.inicio_s for l in linhas) == 3300 and max(l.inicio_s for l in linhas) < 3900
