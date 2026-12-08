"""Ingestão SAPL e conferência bruta, com um SAPL falso em memória."""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse

import pytest

from legis.conferencia_sapl import conferir, normalizar_voto
from legis.sapl import ClienteSapl
from legis.sapl_ingestao import (ENDPOINTS, Acervo, ErroIngestao, sanitizar,
                               sincronizar_camara, sincronizar_endpoint)

BASE = "https://sapl.teste.go.leg.br"


class Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SaplFalso:
    """Serve `tabelas[caminho] = [registros]` com a paginação do SAPL."""

    def __init__(self, tabelas, por_pagina=50, desordenar=False, total_mente=None,
                 ausentes=()):
        self.tabelas = tabelas
        self.por_pagina = por_pagina
        self.desordenar = desordenar
        self.total_mente = total_mente or {}
        self.ausentes = set(ausentes)
        self.pedidos = []

    def __call__(self, req, timeout):
        url = req.full_url
        self.pedidos.append(url)
        u = urllib.parse.urlparse(url)
        if u.path == "/robots.txt":
            raise urllib.error.HTTPError(url, 404, "x", {}, None)
        caminho = u.path.lstrip("/")
        if caminho in self.ausentes or caminho not in self.tabelas:
            raise urllib.error.HTTPError(url, 404, "x", {}, None)
        q = dict(urllib.parse.parse_qsl(u.query))
        regs = sorted(self.tabelas[caminho], key=lambda r: r["id"])
        if self.desordenar:
            regs = list(reversed(regs))
        tam = min(int(q.get("page_size", 10)), self.por_pagina)
        pag = int(q.get("page", 1))
        fatia = regs[(pag - 1) * tam: pag * tam]
        total = self.total_mente.get(caminho, len(regs))
        prox = pag + 1 if pag * tam < len(regs) else None
        corpo = {"pagination": {"next_page": prox, "total_entries": total, "page": pag},
                 "results": fatia}
        return Resp(json.dumps(corpo).encode())


def cliente(falso):
    t = {"t": 0.0}
    return ClienteSapl(BASE, abrir=falso, relogio=lambda: t["t"],
                       dormir=lambda s: t.__setitem__("t", t["t"] + s))


def votos(n, **extra):
    return [{"id": i, "parlamentar": i, "voto": "Sim", "ip": "10.0.0.1",
             "user": 13, "votacao": 1, **extra} for i in range(1, n + 1)]


CAM_VOTOS = ENDPOINTS["votos"][0]


# ---------------------------------------------------------------------------
# ingestão
# ---------------------------------------------------------------------------

def test_ip_e_usuario_do_operador_nunca_sao_gravados(tmp_path):
    ac = Acervo(tmp_path)
    sincronizar_endpoint(cliente(SaplFalso({CAM_VOTOS: votos(3)})), ac, "votos", 10)
    texto = (tmp_path / "votos.jsonl").read_text()
    assert '"ip"' not in texto and '"user"' not in texto
    assert sanitizar({"id": 1, "ip": "x", "user": 2, "voto": "Sim"}) == {"id": 1, "voto": "Sim"}


def test_ordem_ignorada_pelo_servidor_levanta_sem_gravar(tmp_path):
    ac = Acervo(tmp_path)
    with pytest.raises(ErroIngestao, match="ordenação"):
        sincronizar_endpoint(cliente(SaplFalso({CAM_VOTOS: votos(5)}, desordenar=True)),
                             ac, "votos", 10)
    assert ac.registros("votos") == {}


def test_retoma_de_onde_parou_e_completa(tmp_path):
    ac = Acervo(tmp_path)
    falso = SaplFalso({CAM_VOTOS: votos(120)})        # 3 páginas de 50
    r1 = sincronizar_endpoint(cliente(falso), ac, "votos", 1)
    assert not r1["chegou_ao_fim"] and len(ac.registros("votos")) == 50
    r2 = sincronizar_endpoint(cliente(falso), ac, "votos", 10)
    assert r2["chegou_ao_fim"] and len(ac.registros("votos")) == 120
    assert ac.estado()["votos"]["completo"] is True


def test_recente_primeiro_a_cabeca_chega_antes_do_historico(tmp_path):
    """Com 4 páginas e orçamento curto, o que entra é o fim (ids altos)."""
    ac = Acervo(tmp_path)
    falso = SaplFalso({CAM_VOTOS: votos(200)})        # 4 páginas
    sincronizar_endpoint(cliente(falso), ac, "votos", 2)   # p1 (aprende total) + cabeça
    ids = set(ac.registros("votos"))
    assert 200 in ids, "a página mais recente tem de vir na primeira volta"
    sincronizar_endpoint(cliente(falso), ac, "votos", 2)   # cabeça de novo + desce
    pedidas = [u for u in falso.pedidos if "votoparlamentar" in u]
    paginas = [int(dict(__import__("urllib.parse").parse.parse_qsl(u.split("?")[1]))["page"])
               for u in pedidas]
    assert paginas == [1, 4, 3, 4], f"ordem de leitura: {paginas}"


def test_pagina_deslizada_por_registro_apagado_e_detectada(tmp_path):
    ac = Acervo(tmp_path)
    tab = {CAM_VOTOS: votos(150)}
    falso = SaplFalso(tab)
    sincronizar_endpoint(cliente(falso), ac, "votos", 2)   # p1 + p3
    del tab[CAM_VOTOS][10]                                 # a câmara apagou um registro antigo
    r = sincronizar_endpoint(cliente(falso), ac, "votos", 10)
    assert r["contagem_diverge"] is True


def test_registro_novo_no_fim_e_pego_na_volta_seguinte(tmp_path):
    ac = Acervo(tmp_path)
    tab = {CAM_VOTOS: votos(60)}
    falso = SaplFalso(tab)
    sincronizar_endpoint(cliente(falso), ac, "votos", 10)
    tab[CAM_VOTOS].append({"id": 61, "parlamentar": 61, "voto": "Não", "votacao": 1})
    sincronizar_endpoint(cliente(falso), ac, "votos", 10)
    assert 61 in ac.registros("votos")
    assert ac.estado()["votos"]["completo"] is True


def test_contagem_que_nao_bate_marca_e_reinicia(tmp_path):
    ac = Acervo(tmp_path)
    falso = SaplFalso({CAM_VOTOS: votos(4)}, total_mente={CAM_VOTOS: 5})
    r = sincronizar_endpoint(cliente(falso), ac, "votos", 10)
    assert r["contagem_diverge"] is True
    assert ac.estado()["votos"]["completo"] is False
    falso.total_mente = {}
    sincronizar_endpoint(cliente(falso), ac, "votos", 10)
    est = ac.estado()["votos"]
    assert est["motivo_reinicio"] == "contagem_diverge" and est["completo"] is True


def test_endpoint_ausente_nao_e_zero(tmp_path):
    ac = Acervo(tmp_path)
    r = sincronizar_endpoint(cliente(SaplFalso({}, ausentes=[CAM_VOTOS])), ac, "votos", 5)
    assert r["endpoint_ausente"] is True
    assert ac.estado()["votos"]["endpoint_ausente"] is True


def test_camara_reparte_orcamento_e_erro_nao_derruba_os_outros(tmp_path):
    ac = Acervo(tmp_path)
    tabelas = {ENDPOINTS[n][0]: [{"id": 1}] for n in ENDPOINTS}
    falso = SaplFalso(tabelas, desordenar=False)
    tabelas[ENDPOINTS["sessoes"][0]] = [{"id": 2}, {"id": 1}]  # ok: o falso ordena
    rel = sincronizar_camara(cliente(falso), ac, 100)
    assert not rel["erros"]
    assert {e["endpoint"] for e in rel["endpoints"]} == set(ENDPOINTS)


# ---------------------------------------------------------------------------
# conferência bruta
# ---------------------------------------------------------------------------

def _acervo(tmp_path, **tab):
    ac = Acervo(tmp_path)
    for nome, regs in tab.items():
        ac.anexar(nome, ({"registro": r, "fonte": f"{BASE}/{nome}", "sha256_pagina": "x",
                          "coletado_em": "t"} for r in regs))
    return ac


def _base(votos_regs, tipo=2, presentes=(1, 2, 3), sim=2, nao=1, abst=0,
          mandatos_de=(1, 2, 3)):
    return dict(
        sessoes=[{"id": 10, "data_inicio": "2026-05-28"}],
        presenca=[{"id": i, "sessao_plenaria": 10, "parlamentar": p}
                  for i, p in enumerate(presentes, 1)],
        mandatos=[{"id": p, "parlamentar": p, "data_inicio_mandato": "2025-01-01",
                   "data_fim_mandato": "2028-12-31"} for p in mandatos_de],
        ordem_dia=[{"id": 100, "sessao_plenaria": 10, "materia": 7, "tipo_votacao": tipo,
                    "resultado": "Aprovado"}],
        registros_votacao=[{"id": 1, "ordem": 100, "numero_votos_sim": sim,
                            "numero_votos_nao": nao, "numero_abstencoes": abst}],
        votos=votos_regs)


V_OK = [{"id": 1, "votacao": 1, "parlamentar": 1, "voto": "Sim"},
        {"id": 2, "votacao": 1, "parlamentar": 2, "voto": "Sim"},
        {"id": 3, "votacao": 1, "parlamentar": 3, "voto": "Não"}]


def _votacao(tmp_path, **kw):
    r = conferir(_acervo(tmp_path, **_base(**kw)))
    return [f for f in r["fatos"] if f.tipo == "votacao"][0]


def test_nominal_coerente_e_conferido(tmp_path):
    f = _votacao(tmp_path, votos_regs=V_OK)
    assert f.estado == "conferido", f.motivos
    assert {v["parlamentar"]: v["voto"] for v in f.detalhe["votos"]} == {1: "sim", 2: "sim", 3: "nao"}


def test_soma_que_diverge_e_inconsistente(tmp_path):
    f = _votacao(tmp_path, votos_regs=V_OK, sim=3)
    assert f.estado == "inconsistente" and any("soma diverge" in m for m in f.motivos)


def test_voto_de_quem_nao_estava_presente_e_inconsistente(tmp_path):
    f = _votacao(tmp_path, votos_regs=V_OK, presentes=(1, 2))
    assert f.estado == "inconsistente" and any("sem constar presente" in m for m in f.motivos)


def test_voto_sem_mandato_e_inconsistente(tmp_path):
    f = _votacao(tmp_path, votos_regs=V_OK, mandatos_de=(1, 2))
    assert f.estado == "inconsistente" and any("sem mandato" in m for m in f.motivos)


def test_voto_duplicado_e_inconsistente(tmp_path):
    dup = V_OK + [{"id": 4, "votacao": 1, "parlamentar": 1, "voto": "Sim"}]
    f = _votacao(tmp_path, votos_regs=dup, sim=3)
    assert f.estado == "inconsistente" and any("2 votos" in m for m in f.motivos)


def test_voto_ilegivel_nao_vira_palpite(tmp_path):
    v = V_OK[:2] + [{"id": 3, "votacao": 1, "parlamentar": 3, "voto": "Talvez"}]
    f = _votacao(tmp_path, votos_regs=v, nao=0)
    assert f.estado == "nao_conferivel"


def test_sem_lista_de_presenca_nao_e_conferivel(tmp_path):
    f = _votacao(tmp_path, votos_regs=V_OK, presentes=())
    assert f.estado == "nao_conferivel" and "sem lista de presença" in f.motivos[0]


def test_votacao_secreta_nunca_expoe_voto_individual(tmp_path):
    f = _votacao(tmp_path, votos_regs=V_OK, tipo=3)
    assert f.detalhe["nivel"] == "apenas_total"
    assert "votos" not in f.detalhe, "voto secreto não pode sair, nem conferido"
    assert "SUPRIMIDOS" in f.detalhe["aviso"]


def test_simbolica_sai_so_com_resultado(tmp_path):
    f = _votacao(tmp_path, votos_regs=[], tipo=1, sim=0, nao=0)
    assert f.estado == "conferido" and f.detalhe["nivel"] == "apenas_resultado"


def test_orador_ausente_e_inconsistente(tmp_path):
    t = _base(votos_regs=V_OK, presentes=(1, 2))
    t["oradores"] = [{"id": 1, "sessao_plenaria": 10, "parlamentar": 3, "numero_ordem": 1}]
    r = conferir(_acervo(tmp_path, **t))
    o = [f for f in r["fatos"] if f.tipo == "orador"][0]
    assert o.estado == "inconsistente"


@pytest.mark.parametrize("bruto,esperado", [
    ("Sim", "sim"), ("NÃO", "nao"), ("Abstenção", "abstencao"),
    ("Não Votou", "nao_votou"), ("talvez", None), ("", None)])
def test_vocabulario_de_voto(bruto, esperado):
    assert normalizar_voto(bruto) == esperado


def test_sapl_antigo_com_paginacao_padrao_do_drf(tmp_path):
    """count/next/previous em vez de pagination: mesma câmara, outro envelope."""
    class Antigo(SaplFalso):
        def __call__(self, req, timeout):
            r = super().__call__(req, timeout)
            d = json.loads(r.getvalue())
            prox = d["pagination"]["next_page"]
            return Resp(json.dumps({"count": d["pagination"]["total_entries"],
                                    "next": f"x?page={prox}" if prox else None,
                                    "previous": None,
                                    "results": d["results"]}).encode())
    ac = Acervo(tmp_path)
    r = sincronizar_endpoint(cliente(Antigo({CAM_VOTOS: votos(120)})), ac, "votos", 10)
    assert r["chegou_ao_fim"] and len(ac.registros("votos")) == 120


def test_cabeca_de_todos_antes_do_historico_de_qualquer_um(tmp_path):
    """Regressão da 1ª rodada nacional (22/10/2026): 40 requisições por câmara
    gastas no histórico de presença, nenhuma em votação."""
    ac = Acervo(tmp_path)
    tabelas = {ENDPOINTS[n][0]: [{"id": i} for i in range(1, 2001)] for n in ENDPOINTS}
    falso = SaplFalso(tabelas)
    rel = sincronizar_camara(cliente(falso), ac, 40)
    tocados = {e["endpoint"] for e in rel["endpoints"]}
    assert tocados == set(ENDPOINTS), "toda tabela precisa ter a cabeça lida"
    votos_guardados = ac.registros("votos")
    assert max(votos_guardados) == 2000, "o voto mais recente tem de estar no acervo"
    assert rel["requisicoes"] <= 40


def test_historico_nao_rele_a_cabeca_na_mesma_volta(tmp_path):
    ac = Acervo(tmp_path)
    tabelas = {ENDPOINTS[n][0]: [{"id": i} for i in range(1, 501)] for n in ENDPOINTS}
    falso = SaplFalso(tabelas)
    sincronizar_camara(cliente(falso), ac, 200)
    paginas = [dict(urllib.parse.parse_qsl(urllib.parse.urlparse(u).query)).get("page")
               for u in falso.pedidos if CAM_VOTOS in u]
    assert len(paginas) == len(set(paginas)), f"página relida na mesma volta: {paginas}"


# --- acervo parcial não é câmara divergente (1ª rodada nacional, 22/10/2026) --

def _marcar(ac, **completo):
    ac.gravar_estado({n: {"completo": c} for n, c in completo.items()})


def test_votos_ainda_nao_baixados_nao_viram_inconsistencia(tmp_path):
    ac = _acervo(tmp_path, **_base([]))
    _marcar(ac, votos=False)
    f = [x for x in conferir(ac)["fatos"] if x.tipo == "votacao"][0]
    assert f.estado == "nao_conferivel"
    assert all(m.startswith("acervo incompleto") for m in f.motivos)


def test_votos_completos_e_nenhum_voto_continua_inconsistente(tmp_path):
    ac = _acervo(tmp_path, **_base([]))
    _marcar(ac, votos=True)
    f = [x for x in conferir(ac)["fatos"] if x.tipo == "votacao"][0]
    assert f.estado == "inconsistente"


def test_soma_que_bate_e_prova_mesmo_com_acervo_parcial(tmp_path):
    ac = _acervo(tmp_path, **_base(V_OK))
    _marcar(ac, votos=False, presenca=False)
    f = [x for x in conferir(ac)["fatos"] if x.tipo == "votacao"][0]
    assert f.estado == "conferido", f.motivos


def test_ausencia_na_presenca_parcial_nao_acusa_a_camara(tmp_path):
    ac = _acervo(tmp_path, **_base(V_OK, presentes=(1, 2)))
    _marcar(ac, presenca=False)
    f = [x for x in conferir(ac)["fatos"] if x.tipo == "votacao"][0]
    assert f.estado == "nao_conferivel", f.motivos


def test_endpoint_nunca_lido_e_incompleto(tmp_path):
    """Regressão: estado com outros endpoints, `votos` ausente do estado."""
    ac = _acervo(tmp_path, **_base([]))
    ac.gravar_estado({"sessoes": {"completo": True}})
    f = [x for x in conferir(ac)["fatos"] if x.tipo == "votacao"][0]
    assert f.estado == "nao_conferivel", f.motivos


# --- mandato: lacuna de cadastro não é voto irregular (24/10/2026) ----------

def test_mandatos_parciais_nao_acusam(tmp_path):
    ac = _acervo(tmp_path, **_base(V_OK, mandatos_de=(1, 2)))
    ac.gravar_estado({"mandatos": {"completo": False}, "votos": {"completo": True},
                      "presenca": {"completo": True}})
    f = [x for x in conferir(ac)["fatos"] if x.tipo == "votacao"][0]
    assert f.estado == "nao_conferivel", f.motivos


def test_epoca_sem_nenhum_mandato_cadastrado_nao_acusa(tmp_path):
    base = _base(V_OK)
    base["mandatos"] = [{"id": p, "parlamentar": p, "data_inicio_mandato": "2025-01-01",
                         "data_fim_mandato": "2028-12-31"} for p in (1, 2, 3)]
    base["sessoes"] = [{"id": 10, "data_inicio": "2011-10-27"}]
    f = [x for x in conferir(_acervo(tmp_path, **base))["fatos"] if x.tipo == "votacao"][0]
    assert f.estado == "nao_conferivel" and "sem base" in f.motivos[0], f.motivos


def test_um_sem_mandato_entre_colegas_com_mandato_continua_inconsistente(tmp_path):
    """Caruaru, 2017: 23 mandatos vigentes na data, votante sem nenhum."""
    f = [x for x in conferir(_acervo(tmp_path, **_base(V_OK, mandatos_de=(1, 2))))["fatos"]
         if x.tipo == "votacao"][0]
    assert f.estado == "inconsistente"


class SaplListaInteira(SaplFalso):
    """Campinas (24/10/2026): endpoint devolve a tabela inteira numa lista,
    sem paginação, fora de ordem, ignorando `o` e `page`."""

    def __call__(self, req, timeout):
        url = req.full_url
        self.pedidos.append(url)
        u = urllib.parse.urlparse(url)
        if u.path == "/robots.txt":
            raise urllib.error.HTTPError(url, 404, "x", {}, None)
        caminho = u.path.lstrip("/")
        regs = list(reversed(sorted(self.tabelas[caminho], key=lambda r: r["id"])))
        return Resp(json.dumps(regs).encode())


def test_endpoint_que_devolve_lista_inteira_e_lido_numa_requisicao(tmp_path):
    ac = Acervo(tmp_path)
    cam = ENDPOINTS["sessoes"][0]
    falso = SaplListaInteira({cam: [{"id": i} for i in range(1, 171)]})
    r = sincronizar_endpoint(cliente(falso), ac, "sessoes", 40)
    assert r["requisicoes"] == 1 and r["chegou_ao_fim"] and not r["contagem_diverge"]
    assert len(ac.registros("sessoes")) == 170
    r2 = sincronizar_endpoint(cliente(falso), ac, "sessoes", 40)
    assert r2["requisicoes"] == 1 and not r2["contagem_diverge"]


def test_ausente_na_votacao_e_nao_votou_e_menos_um_segue_ilegivel():
    assert normalizar_voto("Ausente na Votação") == "nao_votou"
    assert normalizar_voto("-1") is None
