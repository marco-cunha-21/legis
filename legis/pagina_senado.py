"""Gera as páginas do Senado Federal, só com fato conferido.

Votação aberta conferida: voto de cada senador. Votação secreta conferida: só o
total: o voto de cada senador não é público e não é guardado
(`senado.registro_votacao`). Pronunciamentos: o resumo oficial do Senado e o
link para o texto integral no site do Senado. Todo texto é escapado.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

from legis.causa_pessoal import codigo_voto_publico
from legis.pagina_congresso import _data_br, _e, _mes
from legis.sapl_ingestao import Acervo
from legis.senado import VOTO, conferir

_ROT = {"sim": "Sim", "nao": "Não", "abstencao": "Abstenção"}
RESULTADO = {"A": "Aprovada", "R": "Rejeitada"}


def _voto(v):
    return VOTO.get((v or "").strip().lower(), "outro")


def _titulo(v: dict) -> str:
    r = RESULTADO.get((v.get("resultado") or "").upper())
    base = v.get("descricao") or v.get("identificacao") or "Votação"
    m = re.match(r"Votação nominal d[aoe]s?\s+(.*)", base, re.S)
    if m:
        base = m.group(1)[:1].upper() + m.group(1)[1:]
    return f"{base}{' — ' + r if r else ''}"


def pagina_votacao(v: dict, fato: dict) -> str:
    p = fato.get("placar") or {}
    c = [f"<p class='apagado'>Senado Federal · plenário · {_e(_data_br(v.get('data')))}</p>",
         f"<h1>{_e(v.get('identificacao'))}: {_e(_titulo(v))}</h1>"]
    if v.get("ementa"):
        c.append(f"<p class='ementa'>{_e(v['ementa'])}</p>")
    if v.get("secreta"):
        c.append("<span class='selo'>conferida</span> <span class='apagado'>— o total oficial fecha com "
                 "o número de senadores que votaram.</span>")
    else:
        c.append("<span class='selo'>conferida</span> <span class='apagado'>— os votos contados um a um "
                 "reproduzem o placar oficial do resultado do plenário.</span>")
    c.append("<div class='nums'>" + "".join(
        f"<div class='num'><b>{p[k]}</b><span>{_ROT[k]}</span></div>"
        for k in ("sim", "nao", "abstencao") if p.get(k) is not None) + "</div>")
    if v.get("secreta"):
        c.append("<p><b>Votação secreta.</b> O voto de cada senador não é público; mostramos só o total.</p>")
    else:
        vs = v.get("votos") or []
        por_p: dict[str, Counter] = defaultdict(Counter)
        for x in vs:
            por_p[x.get("partido") or "?"][_voto(x.get("voto"))] += 1
        linhas = "".join(f"<tr><td>{_e(s)}</td><td class='n'>{k['sim']}</td><td class='n'>{k['nao']}</td>"
                         f"<td class='n'>{sum(k.values()) - k['sim'] - k['nao']}</td></tr>"
                         for s, k in sorted(por_p.items(), key=lambda t: -sum(t[1].values())))
        c.append("<h2>Por partido</h2><div class='tab'><table><tr><th>Partido</th><th class='n'>Sim</th>"
                 "<th class='n'>Não</th><th class='n'>Outros</th></tr>" + linhas + "</table></div>")
        linhas = "".join(
            f"<tr><td><a href='../senadores.html#s{_e(x.get('parlamentar'))}'>{_e(x.get('nome'))}</a></td>"
            f"<td>{_e(x.get('partido'))}</td><td>{_e(x.get('uf'))}</td><td>{_e(codigo_voto_publico(x.get('voto')))}</td></tr>"
            for x in sorted(vs, key=lambda x: (x.get("nome") or "").lower()))
        c.append(f"<h2>Voto de cada senador · {len(vs)}</h2><p class='apagado'>Siglas do Senado: AP = "
                 "atividade parlamentar, LIC = licença (o tipo não é publicado por senador), P-NRV = presente, não registrou voto, "
                 "MIS = em missão, NCom = não compareceu.</p><div class='tab'><table><tr><th>Senador</th>"
                 "<th>Partido</th><th>UF</th><th>Voto</th></tr>" + linhas + "</table></div>")
    c.append(f"<p class='fonte'>Fonte: dados abertos do Senado Federal — "
             f"<a href='https://legis.senado.leg.br/dadosabertos/votacao?dataInicio={_e(v.get('data'))}"
             f"&amp;dataFim={_e(v.get('data'))}'>votação</a> · "
             f"<a href='https://legis.senado.leg.br/dadosabertos/plenario/resultado/"
             f"{_e((v.get('data') or '').replace('-', ''))}.json'>resultado do plenário</a>.</p>")
    return "".join(c)


def montar(acervo: Acervo, max_paginas_votacao: int | None = None) -> dict[str, Any]:
    V = {d["registro"]["id"]: d["registro"] for d in acervo.registros("sf_votacoes").values()}
    F = {f["votacao"]: f for f in conferir(acervo)["fatos"]}
    D: dict[Any, list] = defaultdict(list)
    for d in acervo.registros("sf_discursos").values():
        D[d["registro"]["parlamentar"]].append(d["registro"])
    conferidas = sorted((k for k, f in F.items() if f["estado"] == "conferido"),
                        key=lambda k: (V[k].get("data") or "", str(k)), reverse=True)
    todas = conferidas
    conferidas = conferidas[:max_paginas_votacao] if max_paginas_votacao else conferidas
    out: dict[str, Any] = {f"votacao/{k}.html": pagina_votacao(V[k], F[k]) for k in conferidas}
    est = Counter(f["estado"] for f in F.values())
    secretas = sum(1 for k in todas if V[k].get("secreta"))
    n_disc = sum(len(x) for x in D.values())
    c = ["<h1>Senado Federal — votações nominais conferidas</h1>",
         "<p>Votação aberta aparece com o voto de cada senador quando os votos contados um a um "
         "reproduzem o placar oficial. Votação secreta aparece só com o total.</p>",
         "<div class='nums'>"
         f"<div class='num'><b>{len(todas) - secretas}</b><span>abertas conferidas</span></div>"
         f"<div class='num'><b>{secretas}</b><span>secretas conferidas (só total)</span></div>"
         f"<div class='num'><b>{n_disc}</b><span>pronunciamentos com resumo oficial</span></div></div>",
         "<p><a href='senadores.html'>Os senadores</a> — votos e pronunciamentos.</p>"]
    if len(conferidas) < len(todas):
        c.append(f"<p class='apagado'>Nesta prévia, as {len(conferidas)} votações conferidas mais recentes "
                 f"têm página; o acervo tem {len(todas)}.</p>")
    mes = None
    for k in conferidas:
        v = V[k]
        m = _mes(v.get("data") or "0000-01")
        if m != mes:
            if mes is not None:
                c.append("</table></div>")
            c.append(f"<h2>{_e(m)}</h2><div class='tab'><table><tr><th>Data</th><th>Votação</th>"
                     "<th class='n'>Sim</th><th class='n'>Não</th></tr>")
            mes = m
        p = F[k].get("placar") or {}
        c.append(f"<tr><td>{_e(_data_br(v.get('data')))}</td><td><a href='votacao/{_e(k)}.html'>"
                 f"{_e(v.get('identificacao'))}: {_e(_titulo(v))}</a>{' · secreta' if v.get('secreta') else ''}</td>"
                 f"<td class='n'>{p.get('sim', '')}</td><td class='n'>{p.get('nao', '')}</td></tr>")
    if mes is not None:
        c.append("</table></div>")
    if est["inconsistente"] or est["nao_conferivel"]:
        c.append(f"<aside class='barrados'><p><b>Fora da lista, de propósito.</b> {est['inconsistente']} "
                 f"votação(ões) cujos votos não fecham com o placar oficial e {est['nao_conferivel']} sem "
                 "placar oficial publicado para conferir.</p></aside>")
    out["index.html"] = "".join(c)

    fichas: dict[Any, dict] = {}
    for k in conferidas:
        v = V[k]
        for x in v.get("votos") or []:
            f = fichas.setdefault(x.get("parlamentar"), {"nome": x.get("nome"), "partido": x.get("partido"),
                                                          "uf": x.get("uf"), "votos": []})
            f["votos"].append((k, codigo_voto_publico(x.get("voto"))))
    for cod, ds in D.items():
        if cod not in fichas and ds:
            fichas[cod] = {"nome": ds[0].get("nome"), "partido": ds[0].get("partido"),
                           "uf": ds[0].get("uf"), "votos": []}
    blocos = []
    for cod, f in sorted(fichas.items(), key=lambda t: (t[1].get("nome") or "").lower()):
        partes = [f"<details id='s{_e(cod)}'><summary><b>{_e(f['nome'])}</b> "
                  f"<span class='apagado'>· {_e(f['partido'])}-{_e(f['uf'])}</span></summary><div class='corpo'>"]
        if f["votos"]:
            linhas = "".join(f"<tr><td><a href='votacao/{_e(k)}.html'>{_e(V[k].get('identificacao'))} · "
                             f"{_e(_data_br(V[k].get('data')))}</a></td><td>{_e(vt)}</td></tr>"
                             for k, vt in f["votos"][:20])
            partes.append(f"<h3>Votos em votações abertas conferidas · {len(f['votos'])}</h3>"
                          "<div class='tab'><table><tr><th>Votação</th><th>Voto</th></tr>"
                          + linhas + "</table></div>")
        ds = sorted(D.get(cod, []), key=lambda r: r.get("data") or "", reverse=True)[:10]
        if ds:
            partes.append(f"<h3>Pronunciamentos recentes · {len(D[cod])}</h3>")
            for r in ds:
                link = (f" <a href='{_e(r['url_texto'])}'>texto integral</a>"
                        if (r.get("url_texto") or "").startswith("https://") else "")
                partes.append(f"<div class='disc'><p class='apagado'>{_e(_data_br(r.get('data')))} · "
                              f"{_e(r.get('tipo'))}</p><p>{_e(r.get('resumo'))}{link}</p></div>")
        partes.append("</div></details>")
        blocos.append("".join(partes))
    out["senadores.html"] = ("<h1>Senadores</h1><p>Votos nas votações abertas conferidas e pronunciamentos, "
                             "com o resumo oficial do Senado. Abra um nome para ver.</p>"
                             "<div id='lista'>" + "".join(blocos) + "</div>")
    out["_resumo"] = {"votacoes": len(V), "conferidas": len(todas), "com_pagina": len(conferidas), "secretas": secretas,
                      "inconsistentes": est["inconsistente"], "nao_conferiveis": est["nao_conferivel"],
                      "discursos": n_disc, "senadores": len(fichas)}
    return out
