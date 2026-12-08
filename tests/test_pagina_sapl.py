"""Página a partir do acervo SAPL: só fato conferido, nome só por FK."""
from __future__ import annotations

from legis.pagina_sapl import embed_youtube, montar
from legis.sapl_ingestao import Acervo


def _ac(tmp_path, tipo=2, sim=2, presentes=(1, 2, 3), nome_malicioso=False,
        url_video="https://www.youtube.com/watch?v=ABCDEFGHIJK"):
    ac = Acervo(tmp_path)
    tabs = {
        "parlamentares": [{"id": 1, "nome_parlamentar": "<script>x</script>" if nome_malicioso else "Ana"},
                          {"id": 2, "nome_parlamentar": "Bruno"}, {"id": 3, "nome_parlamentar": "Carla"}],
        "mandatos": [{"id": p, "parlamentar": p, "data_inicio_mandato": "2025-01-01",
                      "data_fim_mandato": "2028-12-31"} for p in (1, 2, 3)],
        "sessoes": [{"id": 10, "data_inicio": "2026-05-28", "url_video": url_video}],
        "presenca": [{"id": i, "sessao_plenaria": 10, "parlamentar": p}
                     for i, p in enumerate(presentes, 1)],
        "ordem_dia": [{"id": 100, "sessao_plenaria": 10, "materia": 7, "tipo_votacao": tipo,
                       "resultado": "Aprovado"}],
        "registros_votacao": [{"id": 1, "ordem": 100, "numero_votos_sim": sim, "numero_votos_nao": 1,
                               "numero_abstencoes": 0,
                               "__str__": "Projeto de Lei nº 12/2026 - Votação: Aprovado"}],
        "votos": [{"id": 1, "votacao": 1, "parlamentar": 1, "voto": "Sim"},
                  {"id": 2, "votacao": 1, "parlamentar": 2, "voto": "Sim"},
                  {"id": 3, "votacao": 1, "parlamentar": 3, "voto": "Não"}],
    }
    for n, regs in tabs.items():
        ac.anexar(n, ({"registro": r, "fonte": f"https://sapl.x.leg.br/api/{n}/{r['id']}/",
                       "sha256_pagina": "x", "coletado_em": "t"} for r in regs))
    return ac


def test_conferido_aparece_com_nomes_pela_chave(tmp_path):
    p = montar(_ac(tmp_path), "Câmara X")["sessao-10.html"]
    assert "Projeto de Lei nº 12/2026" in p
    assert "<strong>Sim</strong> (2): Ana, Bruno" in p and "<strong>Não</strong> (1): Carla" in p
    assert "youtube-nocookie.com/embed/ABCDEFGHIJK" in p
    assert "registro na API da câmara" in p


def test_inconsistente_nao_aparece_como_fato_mas_e_contado(tmp_path):
    p = montar(_ac(tmp_path, sim=3), "Câmara X")["sessao-10.html"]
    assert "Ana, Bruno" not in p
    assert "não passaram na conferência" in p and "soma diverge" in p


def test_secreta_nunca_mostra_quem_votou(tmp_path):
    p = montar(_ac(tmp_path, tipo=3), "Câmara X")["sessao-10.html"]
    assert "Votação secreta" in p
    for n in ("Ana", "Bruno", "Carla"):
        assert n not in p


def test_texto_da_camara_e_escapado(tmp_path):
    p = montar(_ac(tmp_path, nome_malicioso=True), "Câmara X")["sessao-10.html"]
    assert "<script>" not in p and "&lt;script&gt;" in p


def test_video_fora_do_youtube_vira_link_e_nao_embed(tmp_path):
    p = montar(_ac(tmp_path, url_video="https://sapl.x.leg.br/media/s.mp4"), "C")["sessao-10.html"]
    assert "<iframe" not in p and 'href="https://sapl.x.leg.br/media/s.mp4"' in p


def test_embed_so_para_youtube_com_id_valido():
    assert embed_youtube("https://youtu.be/ABCDEFGHIJK") == \
        "https://www.youtube-nocookie.com/embed/ABCDEFGHIJK"
    assert embed_youtube("https://www.youtube.com/live/ABCDEFGHIJK?si=x").endswith("ABCDEFGHIJK")
    assert embed_youtube("https://evil.com/?v=ABCDEFGHIJK") is None
    assert embed_youtube("https://www.youtube.com/@camara") is None
    assert embed_youtube(None) is None


# --- momento da votação no vídeo ------------------------------------------
from legis.pagina_sapl import lancado_em_lote, momento_no_video  # noqa: E402

S = {"data_inicio": "2026-10-22", "hora_inicio": "10:05"}


def test_momento_ao_vivo_recua_a_margem():
    # João Pessoa, 22/10/2026: sessão 10:05, votação registrada 11:49:02.
    hs = ["2026-10-22T11:49:02-03:00", "2026-10-22T11:51:51-03:00", "2026-10-22T11:54:11-03:00"]
    assert momento_no_video(S, hs[0], hs) == (1 * 3600 + 44 * 60 + 2) - 120


def test_lancamento_em_lote_nao_vira_momento():
    # Conselheiro Lafaiete: sessão 19:00 de 20/10, votações lançadas 06:44:52 de 21/10.
    hs = ["2026-10-21T06:44:52.1-03:00"] * 5
    assert lancado_em_lote(hs)
    assert momento_no_video({"data_inicio": "2026-10-20", "hora_inicio": "19:00"}, hs[0], hs) is None


def test_voto_antes_da_sessao_ou_longe_demais_e_none():
    assert momento_no_video(S, "2026-10-22T09:00:00-03:00", []) is None
    assert momento_no_video(S, "2026-10-22T23:59:00-03:00", []) is None


def test_sem_fuso_ou_sem_hora_e_none():
    assert momento_no_video(S, "2026-10-22T11:49:02", []) is None
    assert momento_no_video({"data_inicio": "2026-10-22"}, "2026-10-22T11:49:02-03:00", []) is None


def test_momento_desligado_por_padrao(tmp_path):
    import legis.pagina_sapl as ps
    assert ps.MOSTRAR_MOMENTO is False


def test_pagina_mostra_link_do_momento_so_quando_confiavel(tmp_path, monkeypatch):
    import legis.pagina_sapl as ps
    monkeypatch.setattr(ps, "MOSTRAR_MOMENTO", True)
    ac = _ac(tmp_path)
    ac.anexar("sessoes", [{"registro": {"id": 10, "data_inicio": "2026-05-28", "hora_inicio": "09:00",
                                        "url_video": "https://www.youtube.com/watch?v=ABCDEFGHIJK"},
                           "fonte": "f", "sha256_pagina": "x", "coletado_em": "t"}])
    ac.anexar("registros_votacao", [{"registro": {
        "id": 1, "ordem": 100, "numero_votos_sim": 2, "numero_votos_nao": 1, "numero_abstencoes": 0,
        "data_hora": "2026-05-28T09:30:00-03:00", "__str__": "PL 12/2026"},
        "fonte": "f", "sha256_pagina": "x", "coletado_em": "t"}])
    p = montar(ac, "Câmara X")["sessao-10.html"]
    assert "embed/ABCDEFGHIJK?start=1680" in p and "aproximado" in p


def test_titulo_e_resultado_do_str_do_sapl():
    from legis.pagina_sapl import titulo_e_resultado
    t, r = titulo_e_resultado("Ordem: Ordem do Dia/Expediente: 1 - Projeto de Lei Ordinária nº 8641 "
                              "de 2061 em 7ª Ordinária da 1ª Sessão Legislativa da 99ª Legislatura "
                              "- Votação: Aprovado")
    assert t == "Projeto de Lei Ordinária nº 8641 de 2061" and r == "Aprovado"
    assert titulo_e_resultado("Veto nº 1 em 56ª SESSÃO - Votação: APROVAD0")[1] == "Aprovado"
    assert titulo_e_resultado("texto livre")== ("texto livre", None)


def test_ementa_aparece_quando_a_materia_esta_no_acervo(tmp_path):
    ac = _ac(tmp_path)
    ac.anexar("materias", [{"registro": {"id": 7, "ementa": "Dispõe sobre a <poda> de árvores"},
                            "fonte": "f", "sha256_pagina": "x", "coletado_em": "t"}])
    p = montar(ac, "Câmara X")["sessao-10.html"]
    assert "Dispõe sobre a &lt;poda&gt; de árvores" in p
