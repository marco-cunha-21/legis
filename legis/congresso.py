"""Sincroniza e confere votações nominais e discursos da Câmara dos Deputados.

Na Câmara não é preciso transcrever: ela publica a transcrição oficial de cada
discurso (campo `transcricao` da API de dados abertos) e o voto de cada
deputado em cada votação nominal. Dá o que foi decidido e o que foi dito, com
nome, sem depender de arquivo de cada câmara.

Conferência, a mesma régua das câmaras: a descrição oficial da votação traz o
placar ("Sim: 11; Não: 387; Total: 398"); a soma dos votos individuais tem de
bater com ele. Se não bate, não vira fato.

Educação de rede: 1 pedido por segundo no máximo (ClienteSapl com espera
mínima de 1 s, robots.txt obedecido), User-Agent do projeto.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter
from typing import Any, Iterable

from legis.sapl import ClienteSapl, ErroSapl, ProibidoPorRobots
from legis.sapl_ingestao import Acervo

BASE_CAMARA = "https://dadosabertos.camara.leg.br"
PLENARIO = 180
LEGISLATURA = 57          # 2023–2027
MAX_PAGINAS_DISCURSO = 30
ESPERA_S = 1.0
_PLACAR = re.compile(r"Sim:\s*(\d+)\s*;\s*N[ãa]o:\s*(\d+)"
                     r"(?:\s*;\s*Absten[çc][ãa]o:\s*(\d+))?(?:\s*;\s*Total:\s*(\d+))?", re.I)


def cliente_camara(**kw) -> ClienteSapl:
    return ClienteSapl(BASE_CAMARA, espera_minima_s=ESPERA_S, **kw)


def placar(descricao: str | None) -> dict[str, int] | None:
    m = _PLACAR.search(descricao or "")
    if not m:
        return None
    out = {"sim": int(m.group(1)), "nao": int(m.group(2))}
    if m.group(3):
        out["abstencao"] = int(m.group(3))
    if m.group(4):
        out["total"] = int(m.group(4))
    return out


TENTATIVAS_S = (5.0, 30.0)   # espera antes da 2ª e da 3ª tentativa
JANELA_DIAS = 89             # a API recusa intervalo de votações maior que 3 meses
MAX_ERROS_AMOSTRA = 10


def _transitorio(e: ErroSapl) -> bool:
    m = str(e)
    return m.startswith("sem resposta") or bool(re.match(r"HTTP (429|5\d\d)", m))


def _get(cli: ClienteSapl, caminho: str, rel: Counter | None = None, **params) -> dict:
    """Conexão derrubada no meio é rotina na API da Câmara: tenta de novo, com
    pausa, só para erro de rede e 429/5xx. 4xx de regra (403, 400) não se repete."""
    for i in range(len(TENTATIVAS_S) + 1):
        try:
            return cli.get(caminho, **params)
        except ProibidoPorRobots:
            raise
        except ErroSapl as e:
            if not _transitorio(e) or i == len(TENTATIVAS_S):
                raise
            if rel is not None:
                rel["retentativas"] += 1
            cli.dormir(TENTATIVAS_S[i])
    raise AssertionError("inalcançável")


def _paginas(cli: ClienteSapl, caminho: str, params: dict[str, Any],
             maximo: int, rel: Counter | None = None) -> Iterable[dict[str, Any]]:
    """A API devolve {"dados": [...], "links": [{"rel": "next", ...}]}."""
    pagina = 1
    while pagina <= maximo:
        d = _get(cli, caminho, rel, **{**params, "pagina": pagina})
        for item in d.get("dados") or []:
            yield item
        if not any(l.get("rel") == "next" for l in d.get("links") or []):
            return
        pagina += 1


def janelas(inicio: dt.date, fim: dt.date, dias: int = JANELA_DIAS):
    """Do mais recente para o mais antigo, intervalos de no máximo `dias`."""
    b = fim
    while b >= inicio:
        a = max(inicio, b - dt.timedelta(days=dias))
        yield a, b
        b = a - dt.timedelta(days=1)


def chave_discurso(dep: Any, inicio: str | None, tipo: str | None, sumario: str | None,
                   transcricao: str | None) -> str:
    """Deputado + minuto não basta: dois "pela ordem" no mesmo minuto são dois
    discursos (visto em 13/10/2026). O conteúdo entra na chave."""
    h = hashlib.sha1("\x1f".join(x or "" for x in (tipo, sumario, transcricao)).encode()).hexdigest()
    return f"{dep}:{inicio}:{h[:10]}"


def _envelope(registro: dict, fonte: str) -> dict:
    return {"registro": registro, "fonte": fonte, "sha256_pagina": "",
            "coletado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def _erro(rel: dict, onde: str, e: Exception) -> None:
    rel["com_erro"] = rel.get("com_erro", 0) + 1
    amostra = rel.setdefault("erros_amostra", [])
    if len(amostra) < MAX_ERROS_AMOSTRA:
        amostra.append({"onde": onde, "erro": str(e)[:240]})


def _detalhe(cli: ClienteSapl, v: dict, rel: Counter) -> tuple[dict, list[dict]]:
    """Detalhe (o que foi votado), votos individuais e orientação das bancadas."""
    vid = v["id"]
    try:
        d = _get(cli, f"api/v2/votacoes/{vid}", rel).get("dados") or {}
        sem_detalhe = False
    except ErroSapl as e:
        if not str(e).startswith("HTTP 404"):
            raise
        # a lista traz a votação mas o detalhe some (visto em 14 de 2.000):
        # segue com os votos, que são o que se confere
        d, sem_detalhe = {}, True
    objetos = [{k: o.get(k) for k in ("id", "siglaTipo", "numero", "ano", "ementa")}
               for o in d.get("objetosPossiveis") or []]
    afetadas = [{k: o.get(k) for k in ("id", "siglaTipo", "numero", "ano", "ementa")}
                for o in d.get("proposicoesAfetadas") or []]
    vs = _get(cli, f"api/v2/votacoes/{vid}/votos", rel).get("dados") or []
    linhas = []
    for x in vs:
        dep = x.get("deputado_") or {}
        linhas.append(_envelope({
            "id": f"{vid}:{dep.get('id')}", "votacao": vid,
            "deputado": dep.get("id"), "nome": dep.get("nome"),
            "partido": dep.get("siglaPartido"), "uf": dep.get("siglaUf"),
            "voto": x.get("tipoVoto"), "registrado_em": x.get("dataRegistroVoto")},
            f"{BASE_CAMARA}/api/v2/votacoes/{vid}/votos"))
    orient = []
    if vs:
        for o in _get(cli, f"api/v2/votacoes/{vid}/orientacoes", rel).get("dados") or []:
            orient.append({"bancada": o.get("siglaPartidoBloco"),
                           "tipo": o.get("codTipoLideranca"),
                           "orientacao": o.get("orientacaoVoto")})
    det = {"id": vid, "n_votos": len(vs), "objetos": objetos, "afetadas": afetadas,
           "abertura": d.get("descUltimaAberturaVotacao"),
           "proposicao_citada": (d.get("ultimaApresentacaoProposicao") or {}).get("uriProposicaoCitada"),
           "evento": d.get("idEvento"), "orientacoes": orient, "sem_detalhe": sem_detalhe}
    return _envelope(det, f"{BASE_CAMARA}/api/v2/votacoes/{vid}"), linhas


def sincronizar(cli: ClienteSapl, acervo: Acervo, inicio: dt.date, fim: dt.date,
                com_discursos: bool = True, max_paginas: int = 20,
                inicio_discursos: dt.date | None = None,
                prazo: float | None = None,
                relogio=None, detalhe_sem_placar: bool = True,
                legislaturas=None) -> dict[str, Any]:
    """Votações do plenário no intervalo (em janelas de 3 meses, do mais novo ao
    mais velho); para cada uma, o detalhe, os votos e a orientação das bancadas;
    depois os discursos dos deputados da legislatura.

    Falha num item não derruba a volta: vai para `erros_amostra` e o item é
    tentado de novo na próxima. `prazo` (relógio monotônico) encerra limpo."""
    import time as _t
    agora = relogio or _t.monotonic
    rel: dict[str, Any] = Counter()

    def estourou() -> bool:
        if prazo is not None and agora() >= prazo:
            rel["parou_por_prazo"] = 1
            return True
        return False

    ja = acervo.registros("cd_votacoes")
    for a, b in janelas(inicio, fim):
        if estourou():
            break
        novas = []
        try:
            for v in _paginas(cli, "api/v2/votacoes", {
                    "dataInicio": a.isoformat(), "dataFim": b.isoformat(),
                    "idOrgao": PLENARIO, "itens": 100, "ordem": "DESC",
                    "ordenarPor": "dataHoraRegistro"}, max_paginas, rel):
                rel["votacoes"] += 1
                if v["id"] not in ja:
                    novas.append(_envelope(v, f"{BASE_CAMARA}/api/v2/votacoes/{v['id']}"))
                    ja[v["id"]] = novas[-1]
        except ErroSapl as e:
            _erro(rel, f"votacoes {a}..{b}", e)
        acervo.anexar("cd_votacoes", novas)

    feitos = set(acervo.registros("cd_votacao_detalhe"))
    votos_ja = {str(k).split(":")[0] for k in acervo.registros("cd_votos")}
    # nominais (com placar) primeiro: são as que viram fato com nome; depois o resto,
    # sempre do mais novo para o mais velho
    pend = sorted((e["registro"] for e in ja.values() if e["registro"]["id"] not in feitos),
                  key=lambda r: (placar(r.get("descricao")) is not None,
                                 r.get("dataHoraRegistro") or r.get("data") or ""), reverse=True)
    if not detalhe_sem_placar:
        pend = [r for r in pend if placar(r.get("descricao")) is not None]
    for v in pend:
        if estourou():
            break
        try:
            det, linhas = _detalhe(cli, v, rel)
        except ErroSapl as e:
            _erro(rel, f"votacao {v['id']}", e)
            continue
        if v["id"] not in votos_ja:
            acervo.anexar("cd_votos", linhas)
        acervo.anexar("cd_votacao_detalhe", [det])
        rel["detalhes"] += 1
        if linhas:
            rel["votacoes_com_votos"] += 1

    if com_discursos and legislaturas and not estourou():
        _discursos_historicos(cli, acervo, legislaturas, inicio_discursos or inicio, fim,
                              rel, estourou)
    elif com_discursos and not estourou():
        di = inicio_discursos or inicio
        disc_ja = acervo.registros("cd_discursos")
        try:
            deps = list(_paginas(cli, "api/v2/deputados",
                                 {"idLegislatura": LEGISLATURA, "itens": 100}, 20, rel))
        except ErroSapl as e:
            _erro(rel, "deputados", e)
            deps = []
        est = acervo.estado()
        cobertura = est.setdefault("discursos_desde", {})   # deputado -> data coberta
        vistos = set()
        for dep in deps:
            if dep["id"] in vistos:
                continue
            vistos.add(dep["id"])
            if estourou():
                break
            novos = []
            cob = cobertura.get(str(dep["id"]))
            incremental = cob is not None and cob <= di.isoformat()
            completo = False
            try:
                for x in _paginas(cli, f"api/v2/deputados/{dep['id']}/discursos", {
                        "dataInicio": di.isoformat(), "dataFim": fim.isoformat(),
                        "itens": 100, "ordenarPor": "dataHoraInicio", "ordem": "DESC"},
                        MAX_PAGINAS_DISCURSO, rel):
                    chave = chave_discurso(dep["id"], x.get("dataHoraInicio"), x.get("tipoDiscurso"),
                                           x.get("sumario"), x.get("transcricao"))
                    if chave in disc_ja:
                        if incremental:
                            # mais novo primeiro e o passado já coberto: acabou
                            break
                        continue
                    disc_ja[chave] = True
                    novos.append(_envelope({
                        "id": chave, "deputado": dep["id"], "nome": dep.get("nome"),
                        "partido": dep.get("siglaPartido"), "uf": dep.get("siglaUf"),
                        "inicio": x.get("dataHoraInicio"),
                        "fase": (x.get("faseEvento") or {}).get("titulo"),
                        "tipo": x.get("tipoDiscurso"), "sumario": x.get("sumario"),
                        "transcricao": x.get("transcricao"), "url_video": x.get("urlVideo"),
                        "url_audio": x.get("urlAudio")},
                        f"{BASE_CAMARA}/api/v2/deputados/{dep['id']}/discursos"))
                completo = True
            except ErroSapl as e:
                _erro(rel, f"discursos {dep['id']}", e)
            acervo.anexar("cd_discursos", novos)
            if completo and (cob is None or di.isoformat() < cob):
                cobertura[str(dep["id"])] = di.isoformat()
                acervo.gravar_estado(est)
            rel["discursos"] += len(novos)
            rel["deputados_lidos"] += 1
    return dict(rel)


def ano_legislatura(n: int) -> int:
    """Ano de início da legislatura n da Câmara (a 57ª começou em 2023)."""
    return 1795 + 4 * n


def _discursos_historicos(cli, acervo, legislaturas, di, fim, rel, estourou) -> None:
    """Discursos de todos os deputados de cada legislatura, só dentro dela.

    Estado por par deputado:legislatura; par lido por inteiro não é relido.
    Medido em 04/11/2026: a API devolve discurso com transcrição pelo menos
    desde a 52ª legislatura (2003); pedido anterior que volte vazio é
    registrado como lido e vazio, não como erro.
    """
    disc_ja = acervo.registros("cd_discursos")
    est = acervo.estado()
    feitos = est.setdefault("discursos_legislatura", {})
    for leg in legislaturas:
        ini = max(di, dt.date(ano_legislatura(leg), 2, 1))
        fim_leg = min(fim, dt.date(ano_legislatura(leg) + 4, 1, 31))
        if ini > fim_leg or estourou():
            continue
        try:
            deps = list(_paginas(cli, "api/v2/deputados", {"idLegislatura": leg, "itens": 100}, 20, rel))
        except ErroSapl as e:
            _erro(rel, f"deputados {leg}", e)
            continue
        for dep in {d["id"]: d for d in deps}.values():
            chave_estado = f"{dep['id']}:{leg}"
            if chave_estado in feitos:
                continue
            if estourou():
                return
            novos = []
            try:
                for x in _paginas(cli, f"api/v2/deputados/{dep['id']}/discursos", {
                        "dataInicio": ini.isoformat(), "dataFim": fim_leg.isoformat(),
                        "itens": 100, "ordenarPor": "dataHoraInicio", "ordem": "DESC"},
                        MAX_PAGINAS_DISCURSO, rel):
                    chave = chave_discurso(dep["id"], x.get("dataHoraInicio"), x.get("tipoDiscurso"),
                                           x.get("sumario"), x.get("transcricao"))
                    if chave in disc_ja:
                        continue
                    disc_ja[chave] = True
                    novos.append(_envelope({
                        "id": chave, "deputado": dep["id"], "nome": dep.get("nome"),
                        "partido": dep.get("siglaPartido"), "uf": dep.get("siglaUf"),
                        "legislatura": leg, "inicio": x.get("dataHoraInicio"),
                        "fase": (x.get("faseEvento") or {}).get("titulo"),
                        "tipo": x.get("tipoDiscurso"), "sumario": x.get("sumario"),
                        "transcricao": x.get("transcricao"), "url_video": x.get("urlVideo"),
                        "url_audio": x.get("urlAudio")},
                        f"{BASE_CAMARA}/api/v2/deputados/{dep['id']}/discursos"))
            except ErroSapl as e:
                _erro(rel, f"discursos {dep['id']} leg {leg}", e)
                acervo.anexar("cd_discursos", novos)
                continue
            acervo.anexar("cd_discursos", novos)
            feitos[chave_estado] = {"lido_em": dt.date.today().isoformat(), "discursos": len(novos)}
            acervo.gravar_estado(est)
            rel["discursos"] += len(novos)
            rel["deputados_lidos"] += 1


VOTO = {"sim": "sim", "não": "nao", "nao": "nao", "abstenção": "abstencao",
        "abstencao": "abstencao", "obstrução": "obstrucao", "obstrucao": "obstrucao",
        "artigo 17": "art17"}


def conferir(acervo: Acervo) -> dict[str, Any]:
    """Votação nominal: soma de Sim e de Não dos votos individuais = placar oficial."""
    votos: dict[str, list[dict]] = {}
    for d in acervo.registros("cd_votos").values():
        r = d["registro"]
        votos.setdefault(r["votacao"], []).append(r)
    detalhes = acervo.registros("cd_votacao_detalhe")
    fatos = []
    for vid, d in acervo.registros("cd_votacoes").items():
        v = d["registro"]
        p = placar(v.get("descricao"))
        if p is None and v.get("placar_estruturado"):
            # votação antiga cuja descrição oficial não traz placar ("Aprovado."):
            # o placar do próprio arquivo anual da Câmara (legis/congresso_historico.py)
            pe = v["placar_estruturado"]
            p = {"sim": pe["sim"], "nao": pe["nao"], "abstencao": None, "total": pe.get("total"),
                 "origem": "arquivo anual"}
        vs = votos.get(vid)
        det = detalhes.get(vid)
        if p is None:
            if vs or (det and det["registro"].get("n_votos")):
                fatos.append({"votacao": vid, "estado": "nao_conferivel", "motivos": [
                    "sem base para conferir: votação nominal sem placar na descrição oficial"]})
            elif det is not None:
                fatos.append({"votacao": vid, "estado": "simbolica", "motivos": []})
            else:
                fatos.append({"votacao": vid, "estado": "nao_conferivel", "motivos": [
                    "acervo incompleto: ainda não verificado se houve voto nominal"]})
            continue
        if not vs:
            motivo = ("sem base para conferir: placar oficial sem votos individuais publicados"
                      if det is not None else
                      "acervo incompleto: votos individuais ainda não baixados")
            fatos.append({"votacao": vid, "estado": "nao_conferivel", "motivos": [motivo]})
            continue
        if all(x.get("voto") is None for x in vs):
            # votação secreta (indicação de autoridade): a API lista quem votou,
            # sem o voto. Confere-se só o total; voto individual não existe aqui.
            tot = p.get("total")
            ok = tot is not None and tot == len(vs)
            fatos.append({"votacao": vid, "estado": "conferido" if ok else "nao_conferivel",
                          "secreta": True, "placar": p,
                          "motivos": [] if ok else [
                              f"sem base para conferir: votação secreta, total oficial {tot}, votantes {len(vs)}"]})
            continue
        c = Counter(VOTO.get((x.get("voto") or "").strip().lower(), "outro") for x in vs)
        motivos = [f"soma diverge em {k}: placar {p[k]}, votos {c[k]}"
                   for k in ("sim", "nao") if p[k] != c[k]]
        dup = [k for k, n in Counter(x["deputado"] for x in vs).items() if n > 1]
        if dup:
            motivos.append(f"deputado(s) com voto duplicado: {dup[:5]}")
        fatos.append({"votacao": vid, "estado": "inconsistente" if motivos else "conferido",
                      "motivos": motivos, "placar": p})
    return {"fatos": fatos,
            "resumo": dict(Counter(f["estado"] for f in fatos))}


# ---------------------------------------------------------------------------
# Pauta (o que vai a voto) e temas (para alerta por assunto)
# ---------------------------------------------------------------------------

def sincronizar_pauta(cli: ClienteSapl, acervo: Acervo, hoje: dt.date, dias: int = 14,
                      antes: int = 2) -> dict[str, Any]:
    """Sessões deliberativas do plenário de `hoje - antes` a `hoje + dias` e o
    que está na pauta de cada uma. A pauta muda até a hora da sessão, então
    cada volta grava a versão nova (a última linha vence)."""
    rel: dict[str, Any] = Counter()
    try:
        evs = list(_paginas(cli, "api/v2/eventos", {
            "idOrgao": PLENARIO, "dataInicio": (hoje - dt.timedelta(days=antes)).isoformat(),
            "dataFim": (hoje + dt.timedelta(days=dias)).isoformat(), "itens": 100,
            "ordem": "ASC", "ordenarPor": "dataHoraInicio"}, 5, rel))
    except ErroSapl as e:
        _erro(rel, "eventos", e)
        return dict(rel)
    for ev in evs:
        if "Deliberativa" not in (ev.get("descricaoTipo") or "") or "Não Deliberativa" in (ev.get("descricaoTipo") or ""):
            continue
        rel["sessoes"] += 1
        try:
            itens = _get(cli, f"api/v2/eventos/{ev['id']}/pauta", rel).get("dados") or []
        except ErroSapl as e:
            _erro(rel, f"pauta {ev['id']}", e)
            continue
        linhas = []
        for x in itens:
            p = x.get("proposicao_") or {}
            r = x.get("relator") or {}
            linhas.append(_envelope({
                "id": f"{ev['id']}:{x.get('ordem')}", "evento": ev["id"], "inicio": ev.get("dataHoraInicio"),
                "situacao_sessao": ev.get("situacao"), "sessao": ev.get("descricao"),
                "ordem": x.get("ordem"), "topico": x.get("topico"), "regime": x.get("regime"),
                "titulo": x.get("titulo"), "proposicao": p.get("id"), "sigla": p.get("siglaTipo"),
                "ementa": p.get("ementa"), "relator": r.get("nome"),
                "relator_partido": r.get("siglaPartido"), "relator_uf": r.get("siglaUf"),
                "situacao_item": x.get("situacaoItem")},
                f"{BASE_CAMARA}/api/v2/eventos/{ev['id']}/pauta"))
        acervo.anexar("cd_pauta", linhas)
        rel["itens"] += len(linhas)
    return dict(rel)


def proposicoes_de_interesse(acervo: Acervo) -> set:
    """Proposições das votações conferidas e da pauta: as que precisam de tema."""
    from legis.pagina_congresso import proposicao
    out = set()
    fatos = {f["votacao"]: f["estado"] for f in conferir(acervo)["fatos"]}
    V = acervo.registros("cd_votacoes")
    for vid, d in acervo.registros("cd_votacao_detalhe").items():
        if fatos.get(vid) not in ("conferido", "simbolica"):
            continue
        p = proposicao(d["registro"], (V.get(vid) or {}).get("registro", {}).get("descricao"))
        if p and p.get("id"):
            out.add(int(p["id"]))
    for d in acervo.registros("cd_pauta").values():
        if d["registro"].get("proposicao"):
            out.add(int(d["registro"]["proposicao"]))
    return out


def sincronizar_temas(cli: ClienteSapl, acervo: Acervo, prazo: float | None = None,
                      relogio=None) -> dict[str, Any]:
    """Temas oficiais da Câmara (codTema/tema) de cada proposição de interesse."""
    import time as _t
    agora = relogio or _t.monotonic
    rel: dict[str, Any] = Counter()
    ja = set(acervo.registros("cd_temas"))
    for pid in sorted(proposicoes_de_interesse(acervo) - ja, reverse=True):
        if prazo is not None and agora() >= prazo:
            rel["parou_por_prazo"] = 1
            break
        try:
            ts = _get(cli, f"api/v2/proposicoes/{pid}/temas", rel).get("dados") or []
        except ErroSapl as e:
            _erro(rel, f"temas {pid}", e)
            continue
        acervo.anexar("cd_temas", [_envelope({"id": pid, "temas": [
            {"cod": t.get("codTema"), "tema": t.get("tema")} for t in ts]},
            f"{BASE_CAMARA}/api/v2/proposicoes/{pid}/temas")])
        rel["proposicoes"] += 1
    return dict(rel)
