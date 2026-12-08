"""Gera as páginas da Câmara dos Deputados, só com fato conferido.

O que entra como fato:
  - votação nominal cuja soma dos votos individuais fecha com o placar oficial
    (`congresso.conferir` → "conferido");
  - votação simbólica, dita como tal: decisão sem voto individual, que portanto
    não tem nome a mostrar;
  - discurso com a transcrição oficial da Câmara (notas taquigráficas), com o
    nome que a própria Câmara registrou como orador.

O que fica de fora, dito e com o motivo: votação cujos votos não fecham
("inconsistente") e votação ainda não conferível.

"Votou diferente da orientação do partido" só é dito quando a orientação foi
dada pela liderança do próprio partido do deputado (sigla idêntica), ela foi
Sim ou Não, e o voto foi Sim ou Não. Bloco, Governo, Maioria e Oposição não
contam: atribuir a orientação de um bloco a cada partido dele seria inferência.

Todo texto vindo da API é escapado. Nada é publicado daqui.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter, defaultdict
from typing import Any

from legis.congresso import VOTO, conferir, placar
from legis.sapl_ingestao import Acervo

PRINCIPAIS = ("PEC", "PLP", "PL", "MPV", "PLV", "PDL", "PRC", "PDC", "PLN")
FICHA = "https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao={}"
API = "https://dadosabertos.camara.leg.br/api/v2/votacoes/{}"
N_FRAGMENTOS = 16
MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro")


def _e(x: Any) -> str:
    return html.escape(str(x if x is not None else ""), quote=True)


def _n(x: int) -> str:
    return f"{x:,}".replace(",", ".")


def _data_br(iso: str | None) -> str:
    if not iso or len(iso) < 10:
        return ""
    a, m, d = iso[:10].split("-")
    return f"{int(d)}/{int(m)}/{a}"


def _mes(iso: str) -> str:
    a, m = iso[:7].split("-")
    return f"{MESES[int(m) - 1]} de {a}"


def _voto(v: str | None) -> str:
    return VOTO.get((v or "").strip().lower(), "outro")


def proposicao(det: dict | None, descricao: str | None) -> dict[str, Any] | None:
    """A proposição que estava em votação: a afetada, senão o objeto principal,
    senão a citada na descrição oficial ("Projeto de Lei nº 1.123, de 2025")."""
    det = det or {}
    for grupo in (det.get("afetadas") or [], det.get("objetos") or []):
        for o in grupo:
            if o.get("siglaTipo") in PRINCIPAIS and (o.get("ano") or 0) > 0:
                return {"rotulo": f"{o['siglaTipo']} {o.get('numero')}/{o.get('ano')}",
                        "ementa": o.get("ementa"), "id": o.get("id")}
    m = re.search(r"(Proposta de Emenda à Constituição|Projeto de Lei Complementar|"
                  r"Projeto de Lei de Conversão|Projeto de Decreto Legislativo|"
                  r"Projeto de Resolução|Medida Provisória|Projeto de Lei)\s+nº\s+([\d.]+),?\s+de\s+(\d{4})",
                  descricao or "")
    if m:
        sig = {"Proposta de Emenda à Constituição": "PEC", "Projeto de Lei Complementar": "PLP",
               "Projeto de Lei de Conversão": "PLV", "Projeto de Decreto Legislativo": "PDL",
               "Projeto de Resolução": "PRC", "Medida Provisória": "MPV",
               "Projeto de Lei": "PL"}[m.group(1)]
        ementa = None
        for o in det.get("objetos") or []:
            if o.get("ementa") and not (o.get("ementa") or "").startswith("Leitura"):
                ementa = o["ementa"]
                break
        return {"rotulo": f"{sig} {m.group(2).replace('.', '')}/{m.group(3)}",
                "ementa": ementa, "id": None}
    return None


def _primeira_frase(t: str | None) -> str:
    t = re.sub(r"\s*Sim:\s*\d+.*$", "", (t or "").strip())
    return t.split(". ")[0].rstrip(".") + "." if t else ""


def carregar(acervo: Acervo) -> dict[str, Any]:
    votacoes = {k: d["registro"] for k, d in acervo.registros("cd_votacoes").items()}
    detalhes = {k: d["registro"] for k, d in acervo.registros("cd_votacao_detalhe").items()}
    votos: dict[str, list[dict]] = defaultdict(list)
    for d in acervo.registros("cd_votos").values():
        votos[d["registro"]["votacao"]].append(d["registro"])
    fatos = {f["votacao"]: f for f in conferir(acervo)["fatos"]}
    discursos: dict[int, list[dict]] = defaultdict(list)
    for d in acervo.registros("cd_discursos").values():
        r = d["registro"]
        discursos[r["deputado"]].append(r)
    return {"votacoes": votacoes, "detalhes": detalhes, "votos": votos,
            "fatos": fatos, "discursos": discursos}


def divergencias(vs: list[dict], orientacoes: list[dict]) -> list[dict]:
    """Votos Sim/Não contrários à orientação Sim/Não da liderança do próprio partido."""
    por_sigla = {}
    for o in orientacoes or []:
        s = (o.get("bancada") or "").strip().upper()
        ori = _voto(o.get("orientacao"))
        if s and ori in ("sim", "nao"):
            por_sigla[s] = ori
    out = []
    for x in vs:
        p = (x.get("partido") or "").strip().upper()
        v = _voto(x.get("voto"))
        if p in por_sigla and v in ("sim", "nao") and v != por_sigla[p]:
            out.append({**x, "orientacao": por_sigla[p]})
    return out


_ROT = {"sim": "Sim", "nao": "Não", "abstencao": "Abstenção", "obstrucao": "Obstrução",
        "art17": "Art. 17", "outro": "Outro"}


def _fontes(vid: str, prop: dict | None) -> str:
    fontes = [f"<a href='{_e(API.format(vid))}'>registro oficial da votação</a>"]
    if prop and prop.get("id"):
        fontes.append(f"<a href='{_e(FICHA.format(prop['id']))}'>tramitação da proposição</a>")
    return f"<p class='fonte'>Fonte: {' · '.join(fontes)} (dados abertos da Câmara dos Deputados).</p>"


def pagina_secreta(vid: str, v: dict, det: dict | None, prop: dict | None, rot: str, p: dict) -> str:
    """Voto secreto: só o total. Nenhum nome, nem de quem votou."""
    partes = [f"<p class='apagado'>Câmara dos Deputados · plenário · {_e(_data_br(v.get('data')))}</p>",
              f"<h1>{_e(rot)}: {_e(_primeira_frase(v.get('descricao')))}</h1>"]
    if prop and prop.get("ementa"):
        partes.append(f"<p class='ementa'>{_e(prop['ementa'])}</p>")
    partes.append("<span class='selo'>conferida</span> <span class='apagado'>— o número de votantes "
                  "fecha com o total oficial.</span>")
    partes.append("<div class='nums'>" + "".join(
        f"<div class='num'><b>{p[k]}</b><span>{r}</span></div>"
        for k, r in (("sim", "Sim"), ("nao", "Não"), ("total", "Total")) if p.get(k) is not None) + "</div>")
    partes.append("<p><b>Votação secreta.</b> O voto de cada deputado não é público; mostramos só o total.</p>")
    partes.append(_fontes(vid, prop))
    return "".join(partes)


def pagina_votacao(vid: str, v: dict, det: dict | None, vs: list[dict], fato: dict) -> str:
    prop = proposicao(det, v.get("descricao"))
    rot = prop["rotulo"] if prop else "Votação no plenário"
    p = fato.get("placar") or placar(v.get("descricao")) or {}
    if fato.get("secreta"):
        return pagina_secreta(vid, v, det, prop, rot, p)
    c = Counter(_voto(x.get("voto")) for x in vs)
    partes = [f"<p class='apagado'>Câmara dos Deputados · plenário · {_e(_data_br(v.get('data')))}</p>",
              f"<h1>{_e(rot)}: {_e(_primeira_frase(v.get('descricao')))}</h1>"]
    if prop and prop.get("ementa"):
        partes.append(f"<p class='ementa'>{_e(prop['ementa'])}</p>")
    if det and det.get("abertura"):
        partes.append(f"<p class='apagado'>Em votação: {_e(det['abertura'])}</p>")
    partes.append("<span class='selo'>conferida</span> <span class='apagado'>— a soma dos votos "
                  "individuais fecha com o placar oficial.</span>")
    partes.append("<div class='nums'>"
                  f"<div class='num'><b>{p.get('sim', c['sim'])}</b><span>Sim</span></div>"
                  f"<div class='num'><b>{p.get('nao', c['nao'])}</b><span>Não</span></div>"
                  + "".join(f"<div class='num'><b>{c[k]}</b><span>{_ROT[k]}</span></div>"
                            for k in ("abstencao", "obstrucao", "art17", "outro") if c[k])
                  + "</div>")
    oris = (det or {}).get("orientacoes") or []
    if oris:
        linhas = "".join(f"<tr><td>{_e(o.get('bancada'))}</td><td>{_e(o.get('orientacao'))}</td></tr>"
                         for o in oris)
        partes.append("<h2>Orientação das lideranças</h2><div class='tab'><table>"
                      "<tr><th>Liderança</th><th>Orientou</th></tr>" + linhas + "</table></div>")
    div = divergencias(vs, oris)
    if div:
        linhas = "".join(
            f"<tr><td><a href='../deputados.html#d{_e(x['deputado'])}'>{_e(x.get('nome'))}</a></td>"
            f"<td>{_e(x.get('partido'))}-{_e(x.get('uf'))}</td><td>{_e(x.get('voto'))}</td>"
            f"<td>{_ROT[x['orientacao']]}</td></tr>"
            for x in sorted(div, key=lambda x: (x.get("partido") or "", x.get("nome") or "")))
        partes.append(f"<h2>Votaram diferente da orientação do próprio partido · {len(div)}</h2>"
                      "<p class='apagado'>Só conta orientação dada pela liderança do partido do deputado. "
                      "Orientação de bloco, Governo, Maioria ou Oposição não entra.</p>"
                      "<div class='tab'><table><tr><th>Deputado</th><th>Partido</th><th>Votou</th>"
                      "<th>Partido orientou</th></tr>" + linhas + "</table></div>")
    por_p: dict[str, Counter] = defaultdict(Counter)
    for x in vs:
        por_p[x.get("partido") or "?"][_voto(x.get("voto"))] += 1
    linhas = "".join(
        f"<tr><td>{_e(sig)}</td><td class='n'>{k['sim']}</td><td class='n'>{k['nao']}</td>"
        f"<td class='n'>{sum(k.values()) - k['sim'] - k['nao']}</td></tr>"
        for sig, k in sorted(por_p.items(), key=lambda t: -sum(t[1].values())))
    partes.append("<h2>Por partido</h2><div class='tab'><table><tr><th>Partido</th>"
                  "<th class='n'>Sim</th><th class='n'>Não</th><th class='n'>Outros</th></tr>"
                  + linhas + "</table></div>")
    linhas = "".join(
        f"<tr><td><a href='../deputados.html#d{_e(x['deputado'])}'>{_e(x.get('nome'))}</a></td>"
        f"<td>{_e(x.get('partido'))}</td><td>{_e(x.get('uf'))}</td><td>{_e(x.get('voto'))}</td></tr>"
        for x in sorted(vs, key=lambda x: (x.get("nome") or "").lower()))
    partes.append(f"<h2>Voto de cada deputado · {len(vs)}</h2><div class='tab'><table>"
                  "<tr><th>Deputado</th><th>Partido</th><th>UF</th><th>Voto</th></tr>"
                  + linhas + "</table></div>")
    partes.append(_fontes(vid, prop))
    return "".join(partes)


def _deputados_json(dados: dict, conferidas: list[str]) -> list[dict]:
    """Ficha compacta de cada deputado, para a página de busca."""
    fichas: dict[int, dict] = {}
    ordem = {vid: i for i, vid in enumerate(conferidas)}          # mais nova primeiro
    for vid in conferidas:
        if dados["fatos"][vid].get("secreta"):
            continue          # voto secreto não entra na ficha de ninguém
        vs = dados["votos"][vid]
        det = dados["detalhes"].get(vid) or {}
        div = {x["deputado"] for x in divergencias(vs, det.get("orientacoes") or [])}
        for x in vs:
            f = fichas.setdefault(x["deputado"], {
                "id": x["deputado"], "nome": x.get("nome"), "partido": x.get("partido"),
                "uf": x.get("uf"), "votos": [], "contra": 0, "discursos": 0})
            f["votos"].append([vid, x.get("voto")] + ([1] if x["deputado"] in div else []))
            if x["deputado"] in div:
                f["contra"] += 1
    for dep, ds in dados["discursos"].items():
        if dep in fichas:
            fichas[dep]["discursos"] = len(ds)
        elif ds:
            r = ds[0]
            fichas[dep] = {"id": dep, "nome": r.get("nome"), "partido": r.get("partido"),
                           "uf": r.get("uf"), "votos": [], "contra": 0, "discursos": len(ds)}
    for f in fichas.values():
        f["votos"].sort(key=lambda t: ordem.get(t[0], 10 ** 9))
        f["n_votos"] = len(f["votos"])
        f["votos"] = f["votos"][:25]
    return sorted(fichas.values(), key=lambda f: (f.get("nome") or "").lower())


def fragmentos_discursos(dados: dict, por_deputado: int = 12) -> dict[str, list]:
    """Os discursos mais recentes de cada deputado, em N arquivos (id mod N)."""
    out: dict[str, dict] = defaultdict(dict)
    for dep, ds in dados["discursos"].items():
        recentes = sorted(ds, key=lambda r: r.get("inicio") or "", reverse=True)[:por_deputado]
        out[f"{int(dep) % N_FRAGMENTOS:02d}"][str(dep)] = [
            {k: r.get(k) for k in ("inicio", "fase", "tipo", "sumario", "transcricao", "url_video")}
            for r in recentes]
    return out


DEP_JS = r"""
const FICHAS = JSON.parse(document.getElementById('fichas').textContent);
const VOTS = JSON.parse(document.getElementById('vots').textContent);
const TOTAL = Object.keys(VOTS).length;
const N = %d;
const UFN = %s;
const lista = document.getElementById('lista'), busca = document.getElementById('busca');
const el = (t, cls, txt) => { const e = document.createElement(t); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
const br = s => s ? s.slice(8,10).replace(/^0/,'') + '/' + s.slice(5,7).replace(/^0/,'') + '/' + s.slice(0,4) : '';
const cache = {};
async function discursos(id) {
  const k = String(id %% N).padStart(2, '0');
  if (!cache[k]) cache[k] = fetch('disc/' + k + '.json').then(r => r.json()).catch(() => ({}));
  return (await cache[k])[String(id)] || [];
}
function ficha(f) {
  const d = el('details'); d.id = 'd' + f.id;
  const s = el('summary'); s.append(el('b', null, f.nome), el('span', 'apagado', ' · ' + (f.partido || '') + '-' + (f.uf || '')));
  d.append(s);
  d.addEventListener('toggle', async () => {
    if (!d.open || d.dataset.ok) return; d.dataset.ok = 1;
    const c = el('div', 'corpo');
    c.append(el('p', null, 'Participou de ' + f.n_votos + ' das ' + TOTAL + ' votações nominais conferidas listadas aqui' +
      (f.contra ? '; votou diferente da orientação do próprio partido em ' + f.contra + '.' : '.')));
    if (f.votos.length) {
      const t = el('table'); const h = el('tr'); h.append(el('th', null, 'Votação'), el('th', null, 'Voto')); t.append(h);
      for (const [vid, voto, contra] of f.votos) {
        const v = VOTS[vid] || {}; const tr = el('tr'); const a = el('a', null, (v.r || 'Votação') + ' · ' + br(v.d));
        a.href = 'votacao/' + vid + '.html'; const td = el('td'); td.append(a);
        tr.append(td, el('td', null, voto + (contra ? ' (contra o partido)' : ''))); t.append(tr);
      }
      const w = el('div', 'tab'); w.append(t); c.append(el('h3', null, 'Votos mais recentes'), w);
    }
    const ds = await discursos(f.id);
    if (ds.length) {
      c.append(el('h3', null, 'Discursos mais recentes (transcrição oficial da Câmara)'));
      for (const x of ds) {
        const b = el('div', 'disc');
        b.append(el('p', 'apagado', br(x.inicio) + ' · ' + (x.fase || '') + (x.tipo ? ' · ' + x.tipo : '')));
        if (x.sumario) b.append(el('p', null, x.sumario));
        if (x.transcricao) { const t = el('details'); t.append(el('summary', null, 'Ler a transcrição'), el('p', 'transc', x.transcricao)); b.append(t); }
        if (x.url_video) { const a = el('a', null, 'Vídeo do discurso'); a.href = x.url_video; b.append(a); }
        c.append(b);
      }
    } else if (f.discursos === 0) c.append(el('p', 'apagado', 'Nenhum discurso no período coletado.'));
    d.append(c);
  });
  return d;
}
function mostrar() {
  const q = busca.value.trim().toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
  lista.replaceChildren();
  let n = 0;
  for (const f of FICHAS) {
    const chave = (f.nome + ' ' + f.partido + ' ' + f.uf + ' ' + (UFN[f.uf] || '')).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
    if (q && !chave.includes(q)) continue;
    lista.append(ficha(f)); n++;
  }
  document.getElementById('cont').textContent = n + ' deputado(s)';
}
busca.addEventListener('input', mostrar);
mostrar();
if (location.hash) { const d = document.getElementById(location.hash.slice(1)); if (d) { d.open = true; d.scrollIntoView(); } }
""" % (N_FRAGMENTOS, json.dumps({"AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas",
    "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás",
    "MA": "Maranhão", "MT": "Mato Grosso", "MS": "Mato Grosso do Sul", "MG": "Minas Gerais",
    "PA": "Pará", "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco", "PI": "Piauí",
    "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RS": "Rio Grande do Sul", "RO": "Rondônia",
    "RR": "Roraima", "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe", "TO": "Tocantins"},
    ensure_ascii=False))


def montar(acervo: Acervo, max_paginas_votacao: int | None = None) -> dict[str, Any]:
    """{caminho relativo: fragmento html | objeto json}. Caminhos sob congresso/."""
    dados = carregar(acervo)
    V, F = dados["votacoes"], dados["fatos"]
    chave = lambda vid: V[vid].get("dataHoraRegistro") or V[vid].get("data") or ""
    conferidas = sorted((vid for vid, f in F.items() if f["estado"] == "conferido"),
                        key=chave, reverse=True)
    com_pagina = conferidas[:max_paginas_votacao] if max_paginas_votacao else conferidas
    out: dict[str, Any] = {}
    for vid in com_pagina:
        out[f"votacao/{vid}.html"] = pagina_votacao(vid, V[vid], dados["detalhes"].get(vid),
                                                    dados["votos"][vid], F[vid])
    est = Counter(f["estado"] for f in F.values())
    n_disc = sum(len(d) for d in dados["discursos"].values())
    datas = sorted(v.get("data") or "" for v in V.values() if v.get("data"))
    c = ["<h1>Câmara dos Deputados — o que foi votado, conferido</h1>",
         "<p>Cada votação nominal do plenário, com o voto de cada deputado, só aparece aqui se a "
         "soma dos votos individuais fecha com o placar oficial. Os discursos vêm com a transcrição "
         "oficial da Câmara.</p>"]
    if datas:
        c.append(f"<p class='apagado'>Período coletado: {_e(_data_br(datas[0]))} a {_e(_data_br(datas[-1]))}.</p>")
    c.append("<div class='nums'>"
             f"<div class='num'><b>{_n(len(V))}</b><span>decisões do plenário no período</span></div>"
             f"<div class='num'><b>{_n(est['conferido'])}</b><span>votações nominais conferidas</span></div>"
             f"<div class='num'><b>{_n(est['simbolica'])}</b><span>votações simbólicas (sem voto individual)</span></div>"
             f"<div class='num'><b>{_n(n_disc)}</b><span>discursos com transcrição oficial</span></div>"
             "</div>")
    c.append("<p><a href='deputados.html'>Procurar um deputado</a> — votos e discursos de cada um.</p>")
    if max_paginas_votacao and len(conferidas) > len(com_pagina):
        c.append(f"<p class='apagado'>Nesta prévia, as {len(com_pagina)} votações conferidas mais recentes "
                 f"têm página; o acervo tem {len(conferidas)}.</p>")
    mes_atual = None
    blocos = []
    for vid in com_pagina:
        v = V[vid]
        m = _mes(v.get("data") or "0000-01")
        if m != mes_atual:
            if mes_atual is not None:
                blocos.append("</table></div>")
            blocos.append(f"<h2>{_e(m)}</h2><div class='tab'><table>"
                          "<tr><th>Data</th><th>Votação</th><th class='n'>Sim</th><th class='n'>Não</th></tr>")
            mes_atual = m
        prop = proposicao(dados["detalhes"].get(vid), v.get("descricao"))
        p = F[vid].get("placar") or {}
        rot = f"{prop['rotulo']}: " if prop else ""
        blocos.append(f"<tr><td>{_e(_data_br(v.get('data')))}</td><td><a href='votacao/{_e(vid)}.html'>"
                      f"{_e(rot + _primeira_frase(v.get('descricao')))}</a></td>"
                      f"<td class='n'>{p.get('sim', '')}</td><td class='n'>{p.get('nao', '')}</td></tr>")
    if mes_atual is not None:
        blocos.append("</table></div>")
    c.extend(blocos)
    barradas = [(vid, f) for vid, f in F.items() if f["estado"] == "inconsistente"]
    nao_conf = est["nao_conferivel"]
    if barradas or nao_conf:
        itens = "".join(f"<li>{_e(_data_br(V[vid].get('data')))} — {_e(_primeira_frase(V[vid].get('descricao')))} "
                        f"<span class='apagado'>({_e('; '.join(f['motivos']))})</span></li>"
                        for vid, f in sorted(barradas, key=lambda t: chave(t[0]), reverse=True)[:30])
        c.append("<aside class='barrados'><p><b>Fora da lista, de propósito.</b> "
                 f"{len(barradas)} votação(ões) nominal(is) cujos votos individuais não fecham com o placar "
                 f"oficial, e {nao_conf} ainda não conferível(is) (coleta em andamento ou sem placar na "
                 "descrição oficial).</p>" + (f"<ul>{itens}</ul>" if itens else "") + "</aside>")
    out["index.html"] = "".join(c)
    vots = {vid: {"r": (proposicao(dados["detalhes"].get(vid), V[vid].get("descricao")) or {}).get("rotulo")
                  or "Votação", "d": V[vid].get("data")} for vid in com_pagina}
    fichas = _deputados_json(dados, com_pagina)
    seguro = lambda o: json.dumps(o, ensure_ascii=False).replace("</", "<\\/")
    out["deputados.html"] = (
        "<h1>Deputados federais</h1>"
        "<p>Votos nas votações nominais conferidas e discursos com a transcrição oficial. "
        "Abra um nome para ver.</p>"
        "<label for='busca'>Procurar por nome, partido ou estado</label>"
        "<input id='busca' type='search' autocomplete='off' placeholder='ex.: Goiás, PT, Maria'>"
        "<p id='cont' class='apagado'></p><div id='lista'></div>"
        f"<script type='application/json' id='fichas'>{seguro(fichas)}</script>"
        f"<script type='application/json' id='vots'>{seguro(vots)}</script>"
        f"<script>{DEP_JS}</script>")
    for k, v in fragmentos_discursos(dados).items():
        out[f"disc/{k}.json"] = v
    out["_resumo"] = {"votacoes": len(V), "conferidas": len(conferidas), "com_pagina": len(com_pagina),
                      "inconsistentes": len(barradas), "simbolicas": est["simbolica"],
                      "nao_conferiveis": nao_conf, "discursos": n_disc, "deputados": len(fichas)}
    return out
