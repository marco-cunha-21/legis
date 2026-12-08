"""Gera o HTML de cada página do site a partir de `modelo`.

Funções puras: recebem decisões/pessoas e devolvem fragmentos de HTML. Quem
escreve arquivo é `construir`. Todo texto de fora passa por `e()`; o
JavaScript só usa textContent.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Any, Iterable, Optional

from legis.portal import hemiciclo
from legis.portal.estilo import SELO, e
from legis.portal.modelo import CASAS, ROTULO, Barrados, Decisao, Pessoa

MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro")
MES_CURTO = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
UFS = {"AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas", "BA": "Bahia", "CE": "Ceará",
       "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão",
       "MT": "Mato Grosso", "MS": "Mato Grosso do Sul", "MG": "Minas Gerais", "PA": "Pará",
       "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco", "PI": "Piauí", "RJ": "Rio de Janeiro",
       "RN": "Rio Grande do Norte", "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima",
       "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe", "TO": "Tocantins"}
ORDEM_VOTO = {"sim": 0, "nao": 1, "abstencao": 2, "obstrucao": 3, "art17": 4, "outro": 5, "nao_votou": 6}
N_FRAGMENTOS = 32
SAPL = ("municipal", "assembleia")


# ---------------------------------------------------------------------------
# texto e datas
# ---------------------------------------------------------------------------

def n(x: Any) -> str:
    try:
        return f"{int(x):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "—"


def data_extenso(iso: Optional[str]) -> str:
    if not iso or not re.match(r"\d{4}-\d{2}-\d{2}", iso):
        return ""
    a, m, d = iso[:10].split("-")
    return f"{int(d)} de {MESES[int(m) - 1]} de {a}"


def dia_curto(iso: Optional[str]) -> str:
    if not iso or not re.match(r"\d{4}-\d{2}-\d{2}", iso):
        return ""
    a, m, d = iso[:10].split("-")
    return f"{int(d)} {MES_CURTO[int(m) - 1]} {a}"


def mes_ano(iso: Optional[str]) -> str:
    if not iso or not re.match(r"\d{4}-\d{2}", iso):
        return ""
    return f"{MES_CURTO[int(iso[5:7]) - 1]} {iso[:4]}"


def _corta(t: Optional[str], k: int) -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= k else t[:k].rsplit(" ", 1)[0] + "…"


def _frase_ementa(t: Optional[str]) -> str:
    """Ementa em caixa alta (comum no SAPL) vira caixa normal para ler."""
    t = re.sub(r"\s+", " ", t or "").strip()
    letras = [c for c in t if c.isalpha()]
    if letras and sum(c.isupper() for c in letras) / len(letras) > 0.8:
        t = t.lower()
        t = t[:1].upper() + t[1:]
    return t


SIGLAS = {"PL", "PLC", "PLO", "PLE", "PLP", "PLL", "PEC", "PELOM", "MPV", "PDL", "PR", "PRC", "REQ", "IPTU", "ISS",
          "SUS", "CF", "RICD", "LDO", "LOA", "PPA", "CMEI", "UBS", "ONG", "OSC", "CNPJ", "CPF", "MEI"}


def caso_titulo(t: Optional[str]) -> str:
    """'PROJETO DE LEI nº 525 de 2026' -> 'Projeto de Lei nº 525 de 2026'."""
    t = re.sub(r"\s+", " ", t or "").strip()
    letras = [c for c in t if c.isalpha()]
    if not letras or sum(c.isupper() for c in letras) / len(letras) < 0.6:
        return t
    menores = {"de", "da", "do", "das", "dos", "e", "a", "o", "em", "ao", "à", "nº", "n°"}
    ps = []
    for i, w in enumerate(t.split(" ")):
        lw = w.lower()
        if w.strip(".,;:()").upper() in SIGLAS or any(ch.isdigit() for ch in w):
            ps.append(w)
        else:
            ps.append(lw if (i and lw in menores) else (w[:1].upper() + w[1:].lower() if w.isupper() else w))
    return " ".join(ps)


def fragmento(pid: str) -> str:
    """Mesmo cálculo no JavaScript da página de pessoa."""
    return f"{sum(ord(c) for c in pid) % N_FRAGMENTOS:02d}"


def url_decisao(d: Decisao, raiz: str = "") -> str:
    if d.casa == "municipal":
        return f"{raiz}m/{d.lugar}.html#{d.id}"
    if d.casa == "assembleia":
        return f"{raiz}a/{d.lugar}.html#{d.id}"
    return f"{raiz}{d.casa}/d/{d.id}.html"


def url_pessoa(pid: str, raiz: str = "") -> str:
    return f"{raiz}pessoa.html?id={pid}"


def forma(d: Decisao) -> str:
    return "cupula" if d.casa == "senado" else "tigela"


def manchete(d: Decisao) -> str:
    """A decisão em uma linha, na voz do site: resultado e placar."""
    res = {"aprovado": "Aprovado", "rejeitado": "Rejeitado"}.get(d.resultado or "")
    p = d.placar
    if d.tipo in ("nominal", "secreta") and p.get("sim") is not None and p.get("nao") is not None:
        base = f"{res} por {p['sim']} a {p['nao']}" if res else f"{p['sim']} a {p['nao']}"
        return base + (" em votação secreta" if d.tipo == "secreta" else "")
    if d.tipo == "simbolica":
        return f"{res} em votação simbólica" if res else (d.resultado_texto or "Votação simbólica")
    return res or (d.resultado_texto or "Votação")


_PROJETO = re.compile(r"^\s*(projeto|proposta de emenda|emenda|veto|substitutivo|pl[a-z]{0,3}\b|"
                      r"p\.?l\.?|pr\b|pdl|pelom|lei|resolu)", re.I)


def e_projeto(d: Decisao) -> bool:
    """Nas Casas do SAPL: projeto, emenda, veto. Requerimento, moção e indicação não."""
    return bool(_PROJETO.match(d.o_que or ""))


def relevante(d: Decisao) -> bool:
    """Entra na capa: votação nominal ou secreta do Congresso; nas Casas do SAPL,
    projeto que não seja rotina (denominação de rua, título, orçamento anual)."""
    from legis.lei_viral import ROTINA, normalizar
    if d.casa in ("camara", "senado"):
        return d.tipo in ("nominal", "secreta")
    if not e_projeto(d):
        return False
    return not ROTINA.search(" ".join(normalizar(f"{d.o_que} {d.ementa or ''}")))


def titulo_curto(d: Decisao) -> str:
    """O que foi votado, curto: a matéria quando há; senão o texto oficial."""
    return d.materia or caso_titulo(d.o_que)


def _contagem(d: Decisao) -> tuple[int, int, int]:
    p = d.placar
    s, no = p.get("sim") or 0, p.get("nao") or 0
    if d.votos:
        c = Counter(v.voto for v in d.votos)
        return c["sim"], c["nao"], sum(c.values()) - c["sim"] - c["nao"]
    return s, no, p.get("abstencao") or 0


# ---------------------------------------------------------------------------
# peças
# ---------------------------------------------------------------------------

def _outros(d: Decisao, k: int) -> str:
    if d.tipo == "secreta":
        return "abstenção" if k == 1 else "abstenções"
    return "outro" if k == 1 else "outros"


def plenario(d: Decisao, titulo: str = "") -> str:
    """O hemiciclo da votação: nome por cadeira (nominal) ou só o total (secreta)."""
    if d.votos:
        vs = [(v.voto, f"{v.nome}{' (' + v.partido + ('-' + v.uf if v.uf else '') + ')' if v.partido else ''}: "
                       f"{v.rotulo or ROTULO.get(v.voto, '')}") for v in d.votos]
    else:
        s, no, o = _contagem(d)
        vs = [("sim", "Sim")] * s + [("nao", "Não")] * no + [("abstencao", "Abstenção")] * o
    if not vs:
        return ""
    c = Counter(k for k, _ in vs)
    outros = len(vs) - c["sim"] - c["nao"]
    leg = (f"<figcaption><span><i class='s'></i>{c['sim']} sim</span><span><i class='n'></i>{c['nao']} não</span>"
           + (f"<span><i></i>{outros} {_outros(d, outros)}</span>" if outros else "")
           + "</figcaption>")
    return hemiciclo.svg(vs, forma(d), titulo or manchete(d)) + leg


def placar(d: Decisao) -> str:
    s, no, o = _contagem(d)
    if not (s or no):
        return ""
    return ("<div class='placar'>"
            f"<div class='s'><b>{s}</b><span>Sim</span></div>"
            f"<div class='n'><b>{no}</b><span>Não</span></div>"
            + (f"<div class='o'><b>{o}</b><span>{_outros(d, o)}</span></div>"
               if o else "") + "</div>")


def selo(d: Decisao) -> str:
    return (f"<details class='conf'><summary><span class='selo'>{SELO}Conferida</span></summary>"
            f"<p>{e(d.conferencia)}</p></details>")


def medidor(d: Decisao) -> str:
    s, no, o = _contagem(d)
    if d.tipo == "simbolica" or not (s or no):
        return hemiciclo.medidor(0, 0, 0, forma(d)).replace("class='medidor'", "class='medidor vazio'")
    return hemiciclo.medidor(s, no, o, forma(d))


def _res(d: Decisao) -> str:
    rot = {"aprovado": "Aprovado", "rejeitado": "Rejeitado"}.get(d.resultado or "", d.resultado_texto or "")
    s, no, o = _contagem(d)
    pl = f"{s} a {no}" if d.tipo != "simbolica" and (s or no) else "simbólica"
    return f"<div class='res'><b class='{e(d.resultado or '')}'>{e(_corta(rot, 18))}</b><small>{e(pl)}</small></div>"


def item(d: Decisao, raiz: str, com_casa: bool = False, link: bool = True, sub_o_que: bool = False) -> str:
    tit = e(titulo_curto(d))
    tit = (f"<a class='tit' href='{e(url_decisao(d, raiz))}'>{tit}</a>" if link else f"<span class='tit'>{tit}</span>")
    if sub_o_que and d.materia and d.o_que:
        sub = d.o_que
    else:
        sub = _frase_ementa(d.ementa) or (d.o_que if d.materia else "")
    onde = d.nome_casa + (f" ({d.uf})" if d.casa == "municipal" and d.uf else "")
    meta = (f"<b>{e(onde)}</b>, {e(dia_curto(d.data))}" if com_casa else e(dia_curto(d.data)))
    return (f"<li class='c-{d.casa}'>{medidor(d)}<span class='meta'>{meta}</span>{_res(d)}{tit}"
            + (f"<span class='sub'>{e(_corta(sub, 260))}</span>" if sub else "") + "</li>")


def partidos(d: Decisao) -> str:
    grupos: dict[str, Counter] = defaultdict(Counter)
    for v in d.votos:
        grupos[v.partido or "sem partido"][v.voto] += 1
    if len(grupos) < 2:
        return ""
    linhas = []
    for sig, c in sorted(grupos.items(), key=lambda t: (-sum(t[1].values()), t[0])):
        a = c["abstencao"] + c["obstrucao"]
        resto = sum(c.values()) - c["sim"] - c["nao"] - a
        pts = ("<i class='s'></i>" * c["sim"] + "<i class='n'></i>" * c["nao"] + "<i class='a'></i>" * a
               + "<i></i>" * resto)
        q = f"{c['sim']} a {c['nao']}" + (f", +{a + resto}" if a + resto else "")
        linhas.append(f"<div class='partido'><span class='sig'>{e(sig)}</span>"
                      f"<span class='pts' role='img' aria-label='{e(sig)}: {c['sim']} sim, {c['nao']} não'>{pts}</span>"
                      f"<span class='q'>{e(q)}</span></div>")
    return ("<div class='legenda'><span><i class='s'></i>Sim</span><span><i class='n'></i>Não</span>"
            "<span><i class='a'></i>Abstenção ou obstrução</span><span><i></i>Outro</span></div>"
            f"<div class='partidos'>{''.join(linhas)}</div>")


def nominal(d: Decisao, raiz: str) -> str:
    vs = sorted(d.votos, key=lambda v: v.nome.lower())
    itens = []
    for v in vs:
        nome = (f"<a href='{e(url_pessoa(v.pessoa, raiz))}'>{e(v.nome)}"
                + (f"<small>{e(v.partido)}{'-' + e(v.uf) if v.uf else ''}</small>" if v.partido else "")
                + "</a>") if v.pessoa else e(v.nome)
        itens.append(f"<li class='v-{e(v.voto)}{' div' if v.divergiu else ''}' data-v='{e(v.voto)}'>"
                     f"{nome}<span>{e(v.rotulo or ROTULO.get(v.voto, ''))}</span></li>")
    c = Counter(v.voto for v in vs)
    botoes = (f"<button type='button' data-f='' aria-pressed='true'>Todos {len(vs)}</button>"
              f"<button type='button' data-f='sim' aria-pressed='false'>Sim {c['sim']}</button>"
              f"<button type='button' data-f='nao' aria-pressed='false'>Não {c['nao']}</button>")
    outros = len(vs) - c["sim"] - c["nao"]
    if outros:
        botoes += f"<button type='button' data-f='outro' aria-pressed='false'>Outros {outros}</button>"
    return (f"<div class='filtro' role='group' aria-label='Filtrar votos'>{botoes}"
            "<input type='search' placeholder='Procurar nome' aria-label='Procurar nome'></div>"
            f"<ul class='nominal'>{''.join(itens)}</ul>")


FILTRO_JS = r"""
document.querySelectorAll('.filtro').forEach(f=>{
  const lista=f.nextElementSibling, bs=f.querySelectorAll('button'), campo=f.querySelector('input');
  let modo='';
  const norm=s=>(s||'').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'');
  let aplica=function(){
    const q=norm(campo.value);
    lista.querySelectorAll('li').forEach(li=>{
      const v=li.dataset.v, ok=(!modo||(modo==='outro'?(v!=='sim'&&v!=='nao'):v===modo))&&(!q||norm(li.textContent).includes(q));
      li.hidden=!ok;
    });
  };
  bs.forEach(b=>b.addEventListener('click',()=>{modo=b.dataset.f;bs.forEach(x=>x.setAttribute('aria-pressed',x===b));tudo=true;aplica();}));
  campo.addEventListener('input',()=>{tudo=true;aplica();});
  // lista longa: começa curta, abre inteira com um toque
  const lis=[...lista.querySelectorAll('li')], corte=innerWidth<860?20:60;
  let tudo=lis.length<=corte;
  const botao=document.createElement('button'); botao.type='button'; botao.className='mais-nomes';
  botao.textContent='Mostrar os '+lis.length+' nomes';
  botao.addEventListener('click',()=>{tudo=true;aplica();});
  lista.after(botao);
  const base=aplica;
  aplica=function(){ base(); if(!tudo){ lis.forEach((li,i)=>{ if(i>=corte) li.hidden=true; }); } botao.hidden=tudo; };
  aplica();
});
"""


def chips_temas(temas: list, raiz: str) -> str:
    if not temas:
        return ""
    return ("<div class='temas'>" + "".join(f"<a href='{raiz}temas/{slug(t)}.html'>{e(t)}</a>" for t in temas)
            + "</div>")


def bloco_barrados(bs: Iterable[Barrados]) -> str:
    bs = list(bs)
    inc = sum(b.inconsistentes for b in bs)
    nc = sum(b.nao_conferiveis for b in bs)
    if not inc and not nc:
        return ""
    ex = [x for b in bs for x in b.exemplos][:6]
    itens = "".join(f"<li>{e(data_extenso(dt))}: {e(_corta(txt, 120)) + '. ' if txt else ''}"
                    f"<span class='apagado'>{e(_corta(mot, 180))}</span></li>" for dt, txt, mot in ex)
    return ("<section class='secao'><header><h2>Fora da lista, de propósito</h2></header>"
            f"<p class='fora'><b>{n(inc)}</b> votação(ões) não aparecem porque os votos individuais não batem com "
            f"o total oficial. Outras <b>{n(nc)}</b> ainda não têm como ser conferidas: faltam dados ou a coleta "
            "não terminou.</p>" + (f"<ul class='fora'>{itens}</ul>" if itens else "") + "</section>")


# ---------------------------------------------------------------------------
# decisão
# ---------------------------------------------------------------------------

def pagina_decisao(d: Decisao, raiz: str) -> str:
    resumo = [f"<p class='quando'><span class='casa-nome'>{e(d.nome_casa)}</span><br>{e(data_extenso(d.data))}</p>",
              f"<h1>{e(manchete(d))}</h1>"]
    if d.o_que and d.o_que != d.materia:
        resumo.append(f"<p class='o-que'>{e(d.o_que)}</p>")
    resumo.append(placar(d))
    resumo.append(selo(d))
    pl = plenario(d)
    if pl:
        resumo.append(f"<figure>{pl}</figure>")
    if d.materia and not all(x in (d.o_que or "") for x in re.findall(r"\d+", d.materia)):
        resumo.append(f"<p class='materia'>{e(d.materia)}</p>")
    elif d.ementa:
        resumo.append("<p class='materia'>Do que trata</p>")
    if d.ementa:
        resumo.append(f"<p class='oficial'>{e(_frase_ementa(d.ementa))}</p>")
    resumo.append(chips_temas(d.temas, raiz))

    corpo = []
    if d.tipo == "nominal" and d.votos:
        part = partidos(d)
        if part:
            corpo.append(f"<section><h2>Como cada partido votou</h2><p class='apagado'>Cada ponto é um "
                         f"parlamentar.</p>{part}</section>")
        div = [v for v in d.votos if v.divergiu]
        if div:
            corpo.append("<section><h2>Contra o próprio partido</h2><p class='apagado'>Votaram diferente da "
                         "orientação da liderança do próprio partido. Orientação de bloco, Governo, Maioria ou "
                         "Oposição não entra nesta conta.</p><ul class='nominal'>"
                         + "".join(f"<li class='v-{e(v.voto)}'><a href='{e(url_pessoa(v.pessoa, raiz))}'>{e(v.nome)}"
                                   f"<small>{e(v.partido)}-{e(v.uf)}</small></a><span>{e(v.rotulo)}</span></li>"
                                   for v in div) + "</ul></section>")
        corpo.append(f"<section><h2>Voto a voto</h2><p class='apagado'>Os {len(d.votos)} votos registrados, "
                     f"nome a nome.</p>{nominal(d, raiz)}</section>")
        if d.orientacoes:
            corpo.append("<section><h2>Orientação das lideranças</h2><ul class='nominal'>"
                         + "".join(f"<li><span style='font-weight:600;color:var(--tinta)'>{e(o.get('bancada'))}</span>"
                                   f"<span>{e(o.get('orientacao'))}</span></li>" for o in d.orientacoes)
                         + "</ul></section>")
    elif d.tipo == "secreta":
        corpo.append("<section><h2>Votação secreta</h2><p class='oficial'>O voto de cada parlamentar não é "
                     "público nesta votação. Mostramos só o total, que conferimos contra o número de quem votou."
                     "</p></section>")
    corpo.append("<section><h2>Fonte</h2><p class='fonte'>"
                 + "<br>".join(f"<a href='{e(u)}'>{e(r[:1].upper() + r[1:])}</a>" for r, u in d.fontes)
                 + "</p></section>")
    return (f"<div class='miolo decisao'><div class='resumo'>{''.join(resumo)}</div>"
            f"<div class='corpo'>{''.join(corpo)}</div></div>")


# ---------------------------------------------------------------------------
# listas
# ---------------------------------------------------------------------------

def _cabeca(titulo: str, lede: str, numeros: list, sobre: str = "") -> str:
    nums = "".join(f"<div><b>{e(v)}</b><span>{e(r)}</span></div>" for v, r in numeros)
    return (f"<section class='cabeca'><div class='miolo'><div class='faixa'></div>"
            + (f"<p class='quando'>{sobre}</p>" if sobre else "")
            + f"<h1>{e(titulo)}</h1><p class='lede'>{lede}</p>"
            + (f"<div class='numeros'>{nums}</div>" if nums else "") + "</div></section>")


def _por_mes(decs: list, raiz: str, com_pagina: set, sub_o_que: bool = True, limite: int = 400) -> str:
    c, mes = [], None
    for d in decs[:limite]:
        m = d.data[:7]
        if m != mes:
            if mes is not None:
                c.append("</ul></section>")
            a, mm = m.split("-")
            c.append(f"<section class='mes'><h2>{MESES[int(mm) - 1].capitalize()} de {a}</h2><ul class='lista'>")
            mes = m
        c.append(item(d, raiz, link=d.id in com_pagina, sub_o_que=sub_o_que))
    if mes is not None:
        c.append("</ul></section>")
    return "".join(c)


def pagina_casa(casa: str, decs: list[Decisao], com_pagina: set, bar: Barrados, raiz: str,
                n_pessoas: int, limite_lista: int = 400) -> str:
    nom = sorted((d for d in decs if d.tipo in ("nominal", "secreta")), key=lambda d: (d.data, d.hora), reverse=True)
    simb = [d for d in decs if d.tipo == "simbolica"]
    # a data de abertura é a da votação nominal mais antiga: as simbólicas antigas
    # (desde 1935 na Câmara) não têm voto de ninguém e não sustentam a frase
    datas = sorted(d.data for d in nom if d.data)
    quem = "deputado" if casa == "camara" else "senador"
    lede = (f"Votações nominais conferidas desde {e(data_extenso(datas[0]))}. "
            f"<a href='{raiz}busca.html?casa={casa}'>Procurar um {quem}</a>." if datas else "")
    c = [_cabeca(CASAS[casa], lede, [(n(len(nom)), "votações nominais conferidas"),
                                     (n(len(simb)), "simbólicas") if simb else (n(n_pessoas), f"{quem}es"),
                                     (n(bar.inconsistentes), "não batem com o placar")]),
         f"<div class='miolo'>{_por_mes(nom, raiz, com_pagina, limite=limite_lista)}"]
    if len(nom) > limite_lista:
        c.append(f"<p class='apagado' style='margin-top:16px'>Mostrando as {limite_lista} mais recentes.</p>")
    c.append(navegacao_anos(nom, raiz, casa))
    c.append(bloco_barrados([bar]) + "</div>")
    return "".join(c)


def navegacao_anos(nom: list[Decisao], raiz: str, casa: str) -> str:
    """Todas as votações nominais, um ano por página: o arquivo inteiro navegável."""
    anos = Counter(d.data[:4] for d in nom if d.data)
    if len(anos) < 2:
        return ""
    itens = "".join(f"<li><a href='{raiz}{casa}/ano/{a}.html'>{a}</a> <span class='apagado'>{n(k)}</span></li>"
                    for a, k in sorted(anos.items(), reverse=True))
    return (f"<h2 style='margin-top:32px'>Todas as votações nominais, por ano</h2>"
            f"<ul class='anos'>{itens}</ul>")


def pagina_ano(casa: str, ano: str, nom: list[Decisao], com_pagina: set, raiz: str) -> str:
    ds = sorted((d for d in nom if d.data.startswith(ano)), key=lambda d: (d.data, d.hora), reverse=True)
    lede = (f"{n(len(ds))} votações nominais conferidas em {ano}. "
            f"<a href='{raiz}{casa}/index.html'>Voltar para {e(CASAS[casa])}</a>.")
    return _cabeca(f"{CASAS[casa]}, {ano}", lede, []) + \
        f"<div class='miolo'>{_por_mes(ds, raiz, com_pagina, limite=100000)}</div>"


def _decisao_sapl(d: Decisao, raiz: str) -> str:
    lado = ""
    nomes = ""
    if d.tipo in ("nominal", "secreta") and (d.votos or d.placar):
        lado = f"<div class='lado'>{plenario(d)}</div>"
    if d.tipo == "nominal" and d.votos:
        grupos: dict = defaultdict(list)
        for v in d.votos:
            grupos[v.voto].append(v)
        partes = []
        for k in sorted(grupos, key=lambda k: ORDEM_VOTO.get(k, 9)):
            nomes_k = ", ".join(f"<a href='{e(url_pessoa(v.pessoa, raiz))}'>{e(v.nome)}</a>" if v.pessoa else e(v.nome)
                                for v in sorted(grupos[k], key=lambda v: v.nome.lower()))
            partes.append(f"<b>{e(ROTULO.get(k, k))} ({len(grupos[k])}):</b> {nomes_k}")
        nomes = "<p class='nomes'>" + "<br>".join(partes) + "</p>"
    fontes = " ".join(f"<a href='{e(u)}'>Registro oficial</a>" for _, u in d.fontes[:1])
    return (f"<article class='dm{' com-lado' if lado else ''}' id='{e(d.id)}'><div><h3>{e(caso_titulo(d.o_que))}</h3>"
            f"<p><b class='{e(d.resultado or '')}'>{e(manchete(d))}</b></p>"
            + (f"<p class='oficial'>{e(_frase_ementa(d.ementa))}</p>" if d.ementa else "")
            + f"</div>{lado}{nomes}<div class='rodape'>{selo(d)}{fontes}</div></article>")


def _compacta(ds: list) -> str:
    return ("<ul class='compacta'>" + "".join(
        f"<li id='{e(d.id)}'><b>{e(caso_titulo(d.o_que))}</b><span class='{e(d.resultado or '')}'>"
        f"{e(manchete(d))}</span></li>" for d in ds) + "</ul>")


def pagina_municipio(ibge: str, info: dict, decs: list[Decisao], bar: Barrados, raiz: str,
                     limite: int = 60, nome: Optional[str] = None, feed: Optional[str] = None) -> str:
    nome = nome or f"Câmara Municipal de {info.get('municipio', ibge)}"
    uf = info.get("uf", "")
    feed = feed or f"feeds/m-{ibge}.xml"
    quem = "vereador" if not nome.startswith("Assembleia") else "deputado estadual"
    decs = sorted(decs, key=lambda d: (d.data, d.hora), reverse=True)
    nom = sum(1 for d in decs if d.tipo == "nominal")
    proj = sum(1 for d in decs if e_projeto(d))
    sobre = e(UFS.get(uf, uf)) + (f", {n(info.get('populacao'))} habitantes" if info.get("populacao") else "")
    lede = ((f"A decisão conferida mais recente é de {e(data_extenso(decs[0].data))}. " if decs and decs[0].data else "")
            + f"<a href='{raiz}{e(feed)}'>Acompanhar num leitor de feed</a>.")
    c = [_cabeca(nome, lede, [(n(len(decs)), "decisões conferidas"), (n(proj), "projetos"),
                              (n(nom), f"com o voto de cada {quem}")], sobre), "<div class='miolo'>"]
    por_sessao: dict = defaultdict(list)
    ordem = []
    for d in decs[:limite]:
        k = (d.data, d.sessao)
        if k not in por_sessao:
            ordem.append(k)
        por_sessao[k].append(d)
    for k in ordem:
        ds = por_sessao[k]
        video = next((d.video for d in ds if d.video), None)
        c.append(f"<section class='sessao'><h2><span>Sessão de {e(data_extenso(k[0]))}</span>"
                 + (f"<a href='{e(video)}'>Vídeo da sessão</a>" if video else "") + "</h2>")
        projetos = sorted((d for d in ds if e_projeto(d)), key=lambda d: d.hora)
        ricos = [d for d in projetos if d.ementa or d.tipo != "simbolica"]
        secos = [d for d in projetos if d not in ricos]
        for d in ricos:
            c.append(_decisao_sapl(d, raiz))
        if secos:
            c.append(_compacta(secos))
        outros = [d for d in ds if not e_projeto(d)]
        if outros:
            itens = "".join(
                f"<li id='{e(d.id)}'><b>{e(caso_titulo(d.o_que))}</b>: <span class='{e(d.resultado or '')}'>"
                f"{e(manchete(d).lower())}</span>"
                + (f"<span class='oficial'>{e(_corta(_frase_ementa(d.ementa), 240))}</span>" if d.ementa else "")
                + "</li>" for d in sorted(outros, key=lambda d: d.hora))
            c.append(f"<details class='outros'><summary>{len(outros)} requerimento(s), moção(ões) e indicação(ões)"
                     f"</summary><ul>{itens}</ul></details>")
        c.append("</section>")
    if len(decs) > limite:
        c.append(f"<p class='apagado' style='margin-top:20px'>Mostrando as {limite} decisões mais recentes de "
                 f"{n(len(decs))}.</p>")
    c.append(bloco_barrados([bar]) + "</div>")
    return "".join(c)


def pagina_municipios(cidades: list[dict], raiz: str) -> str:
    por_uf: dict = defaultdict(list)
    for x in cidades:
        por_uf[x["uf"]].append(x)
    com = sum(1 for x in cidades if x.get("pagina"))
    lede = ("Câmaras que votaram nos últimos 90 dias num sistema aberto que conseguimos ler. Cada uma aceita uma "
            "consulta por minuto, e nós respeitamos isso: as páginas aparecem conforme a coleta avança. "
            f"<a href='{raiz}mesmo-projeto.html'>O mesmo projeto em várias câmaras</a>.")
    c = [_cabeca("Câmaras municipais", lede, [(n(len(cidades)), "câmaras ativas"), (n(com), "com página")]),
         "<div class='miolo'>"]
    for uf in sorted(por_uf, key=lambda u: UFS.get(u, u)):
        xs = sorted(por_uf[uf], key=lambda x: (not x.get("pagina"), -(x.get("populacao") or 0)))
        lis = []
        for x in xs:
            nome = e(x["municipio"])
            if x.get("pagina"):
                nome = f"<a href='{raiz}m/{e(x['ibge'])}.html'>{nome}</a>"
            k = (f"{n(x['conferidas'])} decisões" + (f", até {mes_ano(x['ultima'])}" if x.get("ultima") else "")
                 if x.get("pagina") else "em coleta")
            lis.append(f"<li>{nome}<span>{k}</span></li>")
        c.append(f"<h2 class='uf-h' id='{e(uf)}'>{e(UFS.get(uf, uf))}</h2><ul class='cols'>{''.join(lis)}</ul>")
    c.append("</div>")
    return "".join(c)


def pagina_assembleias(lista: list, raiz: str) -> str:
    lede = ("Assembleias que publicam votações no mesmo sistema aberto das câmaras municipais, com a mesma "
            "conferência. As demais não publicam o voto de cada deputado em dados abertos, ou publicam de um jeito "
            "que ainda não conseguimos ler respeitando as regras de cada site.")
    lis = "".join(f"<li><a href='{raiz}a/{e(uf)}.html'>{e(nome)}</a><span>{n(k)} decisões</span></li>"
                  for uf, nome, k in lista)
    vazio = "" if lista else "<p class='apagado' style='margin-top:24px'>A coleta começou em 27 de outubro de 2026.</p>"
    return (_cabeca("Assembleias legislativas", lede, [(n(len(lista)), "com decisões conferidas")])
            + f"<div class='miolo'><ul class='cols'>{lis}</ul>{vazio}</div>")


# ---------------------------------------------------------------------------
# capa
# ---------------------------------------------------------------------------

def _hora(iso: str) -> str:
    h = (iso or "")[11:16]
    if not h:
        return ""
    hh, mm = h.split(":")
    return f"{int(hh)}h" + (mm if mm != "00" else "")


def bloco_pauta(itens: list, raiz: str, limite: int = 12) -> str:
    if not itens:
        return ""
    c, sessao = [], None
    for x in itens[:limite]:
        if x.get("evento") != sessao:
            if sessao is not None:
                c.append("</ol>")
            vivo = "andamento" in (x.get("situacao_sessao") or "").lower()
            c.append(f"<p class='quando' style='margin:4px 0 12px'>"
                     + ("<span class='ao-vivo'>Agora</span> " if vivo else "")
                     + f"{e(data_extenso(x.get('inicio')))}, {e(_hora(x.get('inicio')))}</p><ol class='pauta'>")
            sessao = x.get("evento")
        c.append(f"<li><b>{e(x.get('titulo'))}</b>"
                 + (f"<p>{e(_corta(x.get('ementa'), 220))}</p>" if x.get("ementa") else "")
                 + chips_temas((x.get("temas") or [])[:2], raiz) + "</li>")
    c.append("</ol>")
    if len(itens) > limite:
        c.append(f"<p class='apagado' style='font-size:14px'>E mais {len(itens) - limite} na pauta.</p>")
    return "".join(c)


CIDADE_JS = r"""
(function(){
const campo=document.getElementById('cidade'), lista=document.getElementById('sug');
if(!campo) return;
const norm=s=>(s||'').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'');
let I=null;
async function carrega(){ if(!I){ I=(await (await fetch('busca.json')).json()).filter(x=>x.t==='lugar').map(x=>({...x,_:norm(x.n)})); } return I; }
campo.addEventListener('input', async ()=>{
  const q=norm(campo.value.trim()); lista.replaceChildren(); if(q.length<2) return;
  const todos=await carrega();
  const r=todos.filter(x=>x._.startsWith(q)).concat(todos.filter(x=>!x._.startsWith(q)&&x._.includes(q))).slice(0,6);
  for(const x of r){ const li=document.createElement('li'), a=document.createElement('a'); a.href=x.u;
    const b=document.createElement('span'); b.textContent=x.n; const s=document.createElement('small'); s.textContent=x.s;
    a.append(b,s); li.append(a); lista.append(li); }
});
})();
"""


def pagina_inicial(destaque: Optional[Decisao], recentes: list[Decisao], resumo: list[tuple],
                   ufs: list[tuple], raiz: str, com_pagina: set, pauta: Optional[list] = None) -> str:
    c = []
    if destaque:
        d = destaque
        onde = d.nome_casa + (f" ({d.uf})" if d.casa == "municipal" and d.uf else "")
        sobre = (e(d.materia) if d.materia else e(d.o_que))
        c.append(f"<section class='abre c-{d.casa}'><div class='miolo'><div>"
                 f"<p class='quando'><span class='casa-nome'>{e(onde)}</span>, {e(data_extenso(d.data))}</p>"
                 f"<h1>{e(manchete(d))}</h1>"
                 f"<p class='materia'>{sobre}</p>"
                 + (f"<p class='oficial'>{e(_frase_ementa(d.ementa))}</p>" if d.ementa else "")
                 + f"<div class='acoes'><a class='botao' href='{e(url_decisao(d, raiz))}'>Ver voto a voto</a>"
                 + f"<span class='selo'>{SELO}Conferida</span></div></div>"
                 f"<figure>{plenario(d)}</figure></div></section>")
    lista = ("<section class='secao'><header><h2>Decisões conferidas</h2></header><ul class='lista'>"
             + "".join(item(d, raiz, com_casa=True, link=d.id in com_pagina or d.casa in SAPL) for d in recentes)
             + "</ul></section>")
    lateral = ["<aside class='lateral'>"]
    lateral.append("<section class='secao cidade-busca'><header><h2>Sua cidade</h2></header>"
                   "<label class='vh' for='cidade'>Nome da cidade</label>"
                   "<input class='campo' id='cidade' type='search' placeholder='Digite o nome da cidade' "
                   "autocomplete='off'><ul class='sugestoes' id='sug' aria-live='polite'></ul></section>")
    if pauta:
        lateral.append(f"<section class='secao c-camara'><header><h2>Na pauta da Câmara</h2>"
                       f"<a href='{raiz}temas.html'>Temas</a></header>{bloco_pauta(pauta, raiz, limite=6)}</section>")
    lateral.append("</aside>")
    c.append(f"<div class='miolo grade'><div>{lista}</div>{''.join(lateral)}</div>")
    if resumo:
        links = {"municipal": "municipios.html", "assembleia": "assembleias.html",
                 "camara": "camara/index.html", "senado": "senado/index.html"}
        tiles = "".join(
            f"<a class='c-{k}' href='{raiz}{links[k]}'><h3>{e(nome)}</h3><p class='grande'>{n(ok)}</p>"
            f"<p>decisões conferidas" + (f"; {n(inc)} não batem com o total" if inc else "") + "</p></a>"
            for k, nome, ok, inc, nc in resumo)
        c.append(f"<div class='miolo'><section class='secao'><header><h2>Por Casa</h2>"
                 f"<a href='{raiz}como-conferimos.html'>Como conferimos</a></header>"
                 f"<div class='casas4'>{tiles}</div></section></div>")
    return "".join(c)


def pagina_como(raiz: str) -> str:
    return """<div class='miolo'><article class='texto'>
<h1>Como conferimos</h1>
<p class='lede'>Legis não escreve o que foi decidido: lê o registro oficial de cada Casa
legislativa e confere se ele fecha antes de mostrar. O que não fecha não aparece como fato, e a gente
diz quantas decisões ficaram de fora e por quê.</p>
<h2>De onde vêm os dados</h2>
<p>Das próprias Casas. As câmaras municipais e quatro assembleias publicam sessões e votações no SAPL,
o sistema legislativo aberto do Interlegis. A Câmara dos Deputados e o Senado têm portais de dados
abertos. Lemos devagar, uma consulta por vez, no ritmo que cada servidor pede.</p>
<h2>Votação nominal</h2>
<p>Somamos os votos individuais publicados, um a um. A soma tem de dar o mesmo placar que a Casa
registrou como resultado. Nas câmaras municipais também conferimos que quem votou tinha mandato
naquela data e constava como presente na sessão.</p>
<h2>Votação secreta</h2>
<p>O voto de cada parlamentar não é público e não aparece aqui em hipótese nenhuma. Conferimos só
que o total oficial fecha com o número de quem votou.</p>
<h2>Votação simbólica</h2>
<p>O plenário decide sem registrar voto individual. Mostramos o resultado e dizemos que foi
simbólica: não há nome a mostrar.</p>
<h2>O que fica de fora</h2>
<p>Quando a soma não bate, a votação não vira fato no site. Entra numa contagem visível, com o motivo.
Às vezes o erro é de digitação no registro da própria Casa; às vezes falta parte dos dados. Nos dois
casos, publicar seria afirmar algo que o registro não sustenta.</p>
<h2>Quem disse o quê</h2>
<p>Os discursos da Câmara dos Deputados vêm com a transcrição oficial das notas taquigráficas e o link
para o registro de dados abertos de onde ela veio; os do Senado, com o resumo oficial e o link para o texto integral. O nome de quem falou é o que a própria
Casa registrou. Nenhum programa reescreve, resume ou "corrige" a fala de ninguém.</p>
<h2>Contra o próprio partido</h2>
<p>Só dizemos isso quando a liderança do partido do deputado orientou Sim ou Não e ele votou o
contrário. Orientação de bloco, do Governo, da Maioria ou da Oposição não conta: atribuí-la a cada
partido do bloco seria inferência nossa, não fato do registro.</p>
<h2>O desenho do plenário</h2>
<p>Cada ponto é uma cadeira, colorida pelo voto. A Câmara dos Deputados, as assembleias e as câmaras
municipais aparecem em tigela; o Senado, em cúpula, como as duas formas do Congresso em Brasília.</p>
<h2>Erros</h2>
<p>O link da fonte está em cada decisão. Erro nosso é corrigido, e a correção fica registrada na
<a href='""" + raiz + """correcoes.html'>página de correções</a>.</p>
</article></div>"""


# ---------------------------------------------------------------------------
# pessoa e busca (renderizadas no navegador a partir de JSON)
# ---------------------------------------------------------------------------

PESSOA_JS = r"""
(function(){
const N=%d, q=new URLSearchParams(location.search), id=q.get('id')||'';
let h=0; for(const ch of id) h+=ch.charCodeAt(0);
const arq='p/'+String(h%%N).padStart(2,'0')+'.json';
const alvo=document.getElementById('pessoa');
const el=(t,c,x)=>{const e=document.createElement(t); if(c) e.className=c; if(x!=null) e.textContent=x; return e;};
const MES=['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'];
const dia=s=>s&&/^\d{4}-\d{2}-\d{2}/.test(s)?(+s.slice(8,10))+' '+MES[+s.slice(5,7)-1]+' '+s.slice(0,4):'';
const cls=v=>({'Sim':'aprovado','Não':'rejeitado'})[v]||'';
fetch(arq).then(r=>r.json()).then(D=>{
  const p=D[id]; alvo.replaceChildren();
  if(!p){const m=el('div','miolo'); m.append(el('h1',null,'Pessoa não encontrada'),el('p',null,'Confira o endereço ou use a busca.')); alvo.append(m); return;}
  document.title=p.n+' — Legis';
  document.querySelector('main').className='c-'+p.k;
  const cab=el('section','cabeca'), m=el('div','miolo');
  m.append(el('div','faixa'), el('p','quando',p.c), el('h1',null,p.n));
  if(p.p||p.uf) m.append(el('p','lede',[p.p,p.uf].filter(Boolean).join('-')));
  const nums=el('div','numeros');
  const add=(v,r)=>{const d=el('div'); d.append(el('b',null,Number(v).toLocaleString('pt-BR')),el('span',null,r)); nums.append(d);};
  if(p.nv) add(p.nv,'votações nominais conferidas');
  if(p.k==='camara') add(p.dv,'contra o próprio partido');
  if(p.nd) add(p.nd,p.k==='camara'?'discursos':'pronunciamentos');
  m.append(nums); cab.append(m); alvo.append(cab);
  const corpo=el('div','miolo');
  if(p.v&&p.v.length){
    const s=el('section','mes'); s.append(el('h2',null,'Como votou'));
    const ul=el('ul','lista sem-medidor');
    for(const [u,t,d,voto,dv,sub,res] of p.v){
      const li=el('li','c-'+p.k);
      li.append(el('span','meta',dia(d)));
      const r=el('div','res'); r.append(el('b',cls(voto),voto), el('small',null,dv?'contra o partido':res)); li.append(r);
      if(u){const a=el('a','tit',t); a.href=u; li.append(a);} else li.append(el('span','tit',t));
      if(sub) li.append(el('span','sub',sub));
      ul.append(li);
    }
    s.append(ul); corpo.append(s);
  }
  if(p.d&&p.d.length){
    const s=el('section','mes'); s.append(el('h2',null,p.k==='camara'?'O que disse, na transcrição oficial':'Pronunciamentos, no resumo oficial'));
    for(const x of p.d){
      const b=el('div','discurso'); b.append(el('p','quando',[dia(x.data),x.fase,x.tipo].filter(Boolean).join(', ')));
      if(x.resumo) b.append(el('p','oficial',x.resumo));
      if(x.texto){const det=el('details'); det.append(el('summary',null,'Ler a transcrição'),el('p','transc',x.texto)); b.append(det);}
      if(x.link && /^https:\/\//.test(x.link)){const a=el('a',null,x.rotulo_link||'Fonte'); a.href=x.link; const pp=el('p','fonte'); pp.append(a); b.append(pp);}
      s.append(b);
    }
    corpo.append(s);
  }
  alvo.append(corpo);
}).catch(()=>{alvo.replaceChildren(el('p','miolo','Não foi possível carregar os dados desta pessoa agora.'));});
})();
""" % N_FRAGMENTOS


BUSCA_JS = r"""
(function(){
const q=new URLSearchParams(location.search), campo=document.getElementById('bq'), lista=document.getElementById('res'), info=document.getElementById('info');
const casa=q.get('casa')||'';
campo.value=q.get('q')||'';
const norm=s=>(s||'').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'');
const TIPO={lugar:'Cidade',pessoa:'Pessoa',decisao:'Decisão',pagina:'Página'};
let I=[];
function mostrar(){
  const ts=norm(campo.value).split(/\s+/).filter(Boolean); lista.replaceChildren();
  const r=I.filter(x=>(!casa||x.k===casa)&&ts.every(t=>x._.includes(t)));
  const ordem={lugar:0,pessoa:1,decisao:2,pagina:3};
  r.sort((a,b)=>ordem[a.t]-ordem[b.t]||(a.n.length-b.n.length));
  info.textContent=ts.length||casa?(r.length?r.length+' resultado(s)'+(r.length>80?', mostrando 80':''):'Nada encontrado. Tente só o nome da cidade ou o sobrenome.'):'Digite o nome de uma cidade, de um parlamentar ou um assunto.';
  for(const x of r.slice(0,80)){
    const li=document.createElement('li'); const a=document.createElement('a'); a.href=x.u;
    const b=document.createElement('b'); b.textContent=x.n;
    const s=document.createElement('small'); s.textContent=TIPO[x.t]+(x.s?', '+x.s:'');
    a.append(b,s); li.append(a); lista.append(li);
  }
}
fetch('busca.json').then(r=>r.json()).then(d=>{I=d.map(x=>({...x,_:norm(x.n+' '+(x.s||'')+' '+(x.x||''))})); mostrar();});
campo.addEventListener('input',()=>{mostrar(); const u=new URL(location); u.searchParams.set('q',campo.value); history.replaceState(null,'',u);});
})();
"""


def pagina_busca() -> str:
    return ("<div class='miolo texto'><h1>Buscar</h1><label class='vh' for='bq'>Buscar</label>"
            "<input class='campo' id='bq' type='search' autocomplete='off' placeholder='Cidade, pessoa ou assunto' "
            "style='width:100%;font-size:18px;padding:14px 18px 14px 42px'>"
            "<p id='info' class='apagado' aria-live='polite' style='margin-top:12px;font-size:15px'></p>"
            "<ul id='res' class='resultados'></ul></div>")


def dados_pessoa(p: Pessoa, decs: dict, com_pagina: set, raiz: str) -> dict:
    vs = []
    for did, voto, div in p.votos:
        d = decs.get(did)
        if not d:
            continue
        u = url_decisao(d, raiz) if (did in com_pagina or d.casa in SAPL) else ""
        sub = d.o_que if d.materia and d.o_que != d.materia else _frase_ementa(d.ementa)
        vs.append((d.data, d.hora, [u, titulo_curto(d), d.data, voto, 1 if div else 0,
                                    _corta(sub, 180), manchete(d)]))
    vs.sort(key=lambda t: (t[0], t[1]), reverse=True)
    ds = sorted(p.discursos, key=lambda x: x.get("data") or "", reverse=True)
    return {"n": p.nome, "k": p.casa, "c": p.nome_casa + (f", {p.uf}" if p.casa == "municipal" and p.uf else ""),
            "p": p.partido, "uf": p.uf if p.casa not in SAPL else None,
            "nv": len(p.votos), "dv": sum(1 for x in p.votos if x[2]), "nd": len(ds),
            "v": [x[2] for x in vs[:40]], "d": ds[:12]}


# ---------------------------------------------------------------------------
# temas, mesmo projeto e feeds
# ---------------------------------------------------------------------------

def slug(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-") or "tema"


def pagina_tema(tema: str, decs: list, itens: list, raiz: str, com_pagina: set) -> str:
    nom = sorted((d for d in decs if d.tipo in ("nominal", "secreta")), key=lambda d: (d.data, d.hora), reverse=True)
    lede = (f"Classificação oficial da Câmara dos Deputados. "
            f"<a href='{raiz}feeds/tema-{slug(tema)}.xml'>Acompanhar num leitor de feed</a>.")
    c = [_cabeca(tema, lede, [(n(len(itens)), "na pauta agora"), (n(len(nom)), "votações conferidas")], "Tema"),
         "<div class='miolo'>"]
    if itens:
        c.append(f"<section class='mes c-camara'><h2>Na pauta</h2><div style='margin-top:16px'>"
                 f"{bloco_pauta(itens, raiz, limite=40)}</div></section>")
    c.append(_por_mes(nom, raiz, com_pagina, limite=150))
    c.append("</div>")
    return "".join(c)


def pagina_temas(contagem: list, raiz: str) -> str:
    lede = ("Cada proposição da Câmara dos Deputados tem um ou mais temas oficiais. Escolha um para ver o que vai "
            "a voto e o que já foi decidido, e acompanhar pelo leitor de feed.")
    lis = "".join(f"<li><a href='{raiz}temas/{slug(t)}.html'>{e(t)}</a><span>{n(k)}</span></li>" for t, k in contagem)
    return _cabeca("Temas", lede, []) + f"<div class='miolo'><ul class='cols'>{lis}</ul></div>"


def atom(titulo: str, caminho: str, entradas: list, base_url: str = "") -> str:
    """Atom 1.0. `entradas`: (id, título, data ISO, url relativa, resumo)."""
    from xml.sax.saxutils import escape as x
    atual = max((d for _, _, d, _, _ in entradas if d), default="2026-01-01")
    corpo = []
    for i, t, d, u, r in entradas:
        corpo.append(f"<entry><id>tag:legis,2026:{x(i)}</id><title>{x(t)}</title>"
                     f"<updated>{x((d or atual)[:10])}T00:00:00Z</updated><link href=\"{x(base_url + u)}\"/>"
                     f"<summary>{x(r or '')}</summary></entry>")
    base = f" xml:base=\"{x(base_url)}\"" if base_url else ""
    return ("<?xml version=\"1.0\" encoding=\"utf-8\"?>"
            f"<feed xmlns=\"http://www.w3.org/2005/Atom\"{base}>"
            f"<title>{x(titulo)}</title><id>tag:legis,2026:{x(caminho)}</id>"
            f"<updated>{x(atual[:10])}T00:00:00Z</updated><link rel=\"self\" href=\"{x(base_url + caminho)}\"/>"
            + "".join(corpo) + "</feed>")


def pagina_viral(grupos: list, com_pagina_m: set, raiz: str, limite: int = 60,
                 n_projetos: int = 0, n_camaras: int = 0) -> str:
    lede = ("Projetos de lei municipais com ementa praticamente igual, protocolados em câmaras diferentes: um modelo "
            "que circula entre cidades, ou uma pauta nacional chegando ao município. Comparamos a ementa, sem o nome "
            "da cidade, e não o texto integral. Leis de rotina, como o orçamento anual, ficam de fora.")
    c = [_cabeca("O mesmo projeto em várias câmaras", lede,
                 [(n(n_projetos), "projetos comparados"), (n(n_camaras), "câmaras"), (n(len(grupos)), "grupos")]),
         "<div class='miolo'>"]
    if not grupos:
        c.append("<p class='oficial' style='margin-top:32px;max-width:60ch'>Nenhuma ementa aparece em três câmaras "
                 "ou mais, por enquanto. A coleta começa pelos projetos mais recentes de cada câmara, então a base "
                 "ainda é pequena: este quadro cresce com ela.</p>")
    for g in grupos[:limite]:
        lis = []
        for i in sorted(g["itens"], key=lambda i: i.get("data") or "9999"):
            nome = e(i.get("municipio"))
            if i["ibge"] in com_pagina_m:
                nome = f"<a href='{raiz}m/{e(i['ibge'])}.html'>{nome}</a>"
            lis.append(f"<li>{nome} ({e(i.get('uf'))})<span>{e(dia_curto(i.get('data')) or 'sem data')}</span></li>")
        c.append(f"<section class='sessao'><h2><span>{n(g['camaras'])} câmaras</span></h2>"
                 f"<p class='oficial' style='margin-top:14px'>{e(_corta(_frase_ementa(g['ementa']), 400))}</p>"
                 f"<ul class='cols'>{''.join(lis)}</ul></section>")
    c.append("</div>")
    return "".join(c)


# ---------------------------------------------------------------------------
# como medimos (benchmark de transcrição) e correções

def _pct(x: Optional[float], casas: int = 1) -> str:
    return "—" if x is None else f"{x * 100:.{casas}f}%".replace(".", ",")


def _int(x: Any) -> str:
    return "—" if x is None else f"{int(x):,}".replace(",", ".")


def pagina_como_medimos(r: Optional[dict], raiz: str) -> str:
    """Página do benchmark de transcrição, de `medida.resumo`. Sem medida, diz isso."""
    topo = ("<div class='miolo'><article class='texto largo'><h1>Como medimos a transcrição</h1>"
            "<p class='lede'>Antes de mostrar transcrição feita por máquina, medimos quanto ela erra. A medida "
            "compara o que o programa ouviu com o que os taquígrafos do Senado escreveram nos mesmos trechos.</p>"
            "<p>Hoje o site não mostra nenhuma transcrição feita por máquina: os discursos vêm do registro oficial "
            "de cada Casa. Esta página existe para que o número venha antes do texto.</p>")
    if not r or not r.get("base"):
        return topo + "<p class='apagado'>Nenhuma medida carregada nesta montagem do site.</p></article></div>"
    b = r["base"]
    quando = (r.get("medido_em") or "")[:10]
    partes = [topo,
              "<h2>O que foi medido</h2>",
              f"<p>{_int(r['n_trechos'])} trechos de sessões do Senado, sorteados com semente fixa e escolhidos antes "
              f"de qualquer transcrição. {_int(r['n_medidos'])} já foram transcritos e medidos; "
              f"{_int(r['n_sem_transcricao'])} esperam a transcrição"
              + (f" e {_int(r['n_sem_taquigrafia'])} tem áudio que os taquígrafos não cobriram, por isso fica fora da conta"
                 if r.get("n_sem_taquigrafia") else "")
              + f". Modelo de escuta: Whisper {e(r.get('modelo') or '')}. Medido em {e(quando)}.</p>",
              "<p>A referência são as notas taquigráficas: texto editado, não fala literal. Parte do que aparece "
              "como erro é convenção de escrita (“V. Exa.” por “Vossa Excelência”), não erro de escuta.</p>",
              "<h2>Whisper puro, nos trechos medidos</h2>",
              "<div class='medida'><table><tbody>",
              f"<tr><th scope='row'>Palavras na referência</th><td>{_int(b['palavras_referencia'])}</td></tr>",
              f"<tr><th scope='row'>Trocadas</th><td>{_int(b['substituicoes'])}</td></tr>",
              f"<tr><th scope='row'>Perdidas</th><td>{_int(b['remocoes'])}</td></tr>",
              f"<tr><th scope='row'>A mais</th><td>{_int(b['insercoes'])}</td></tr>",
              f"<tr><th scope='row'>Erro por palavra</th><td>{_pct(b['wer'])}</td></tr>",
              f"<tr><th scope='row'>Nome de senador com a grafia certa</th><td>{_int(b['nomes_acertados'])} de "
              f"{_int(b['nomes_na_referencia'])}</td></tr>",
              "</tbody></table></div>",
              "<p>Trocadas, perdidas e a mais ficam separadas: o mesmo erro total pode vir de um programa que erra "
              "palavras ou de um que deixa de escrever trechos inteiros, e são defeitos diferentes.</p>"]
    if r.get("pares"):
        partes += ["<h2>Com e sem lista de nomes, nos mesmos trechos</h2>",
                   "<p>Cada linha compara o Whisper puro com uma variante só nos trechos que têm as duas versões. "
                   "Os totais de cada linha são de trechos diferentes e não se comparam entre linhas.</p>",
                   "<div class='medida'><table><thead><tr><th scope='col'>Variante</th><th scope='col'>Trechos</th>"
                   "<th scope='col'>Erro por palavra</th><th scope='col'>Trocadas</th><th scope='col'>Perdidas</th>"
                   "<th scope='col'>A mais</th><th scope='col'>Nomes certos</th></tr></thead><tbody>"]
        for p in r["pares"]:
            x, y = p["base"], p["outra"]
            def par(k):
                return f"{_int(x[k])} → {_int(y[k])}"
            partes.append(f"<tr><th scope='row'>{e(p['nome'])}</th><td>{_int(p['n'])}</td>"
                          f"<td>{_pct(x['wer'])} → {_pct(y['wer'])}</td><td>{par('substituicoes')}</td>"
                          f"<td>{par('remocoes')}</td><td>{par('insercoes')}</td>"
                          f"<td>{_int(x['nomes_acertados'])}/{_int(x['nomes_na_referencia'])} → "
                          f"{_int(y['nomes_acertados'])}/{_int(y['nomes_na_referencia'])}</td></tr>")
        partes += ["</tbody></table></div>", "<p>À esquerda da seta, o Whisper puro; à direita, a variante."]
        # a leitura sai do número: só é escrita quando vale para todas as variantes medidas
        def taxa(m):
            return m["nomes_acertados"] / m["nomes_na_referencia"] if m["nomes_na_referencia"] else 0
        troca = all(taxa(p["outra"]) > taxa(p["base"]) and p["outra"]["remocoes"] > p["base"]["remocoes"]
                    and (p["outra"]["wer"] or 0) > (p["base"]["wer"] or 0) for p in r["pares"])
        if troca:
            partes.append(" Em todas elas a variante acerta mais nomes, perde mais palavras e erra mais no total. "
                          "Por isso nenhuma substituiu o Whisper puro.")
        partes.append("</p>")
    cols = [c for c in r.get("configs") or []]
    partes += ["<h2>Trecho por trecho</h2>",
               "<div class='medida trechos'><table><thead><tr><th scope='col'>Trecho</th><th scope='col'>Sessão</th>"
               "<th scope='col'>Palavras</th>"
               + "".join(f"<th scope='col'>{e(c['nome'])}</th>" for c in cols) + "</tr></thead><tbody>"]
    for t in r["trechos"]:
        cel = []
        for c in cols:
            m = t["config"].get(c["id"])
            if not m:
                cel.append("<td class='apagado'>sem transcrição</td>")
            elif t["sem_taquigrafia"]:
                cel.append("<td class='apagado'>sem taquigrafia</td>")
            else:
                cel.append(f"<td>{_pct(m.get('wer'))}<small>{_int(m.get('substituicoes'))} / "
                           f"{_int(m.get('remocoes'))} / {_int(m.get('insercoes'))}</small></td>")
        partes.append(f"<tr><th scope='row'>{e(t['quarto'])}</th><td>{e(t['sessao'])}</td>"
                      f"<td>{_int(t['palavras_referencia'])}</td>{''.join(cel)}</tr>")
    partes += ["</tbody></table></div>",
               "<p class='apagado'>Em cada célula: erro por palavra e, embaixo, trocadas / perdidas / a mais.</p>",
               "<h2>O que ainda não está medido</h2>",
               "<p>Quem falou: a conta de quantas palavras o sistema atribui ao senador certo ainda está no começo, "
               "e nenhuma fala é atribuída a ninguém neste site por máquina. Câmaras municipais: a medida acima é do "
               "Senado, onde existe referência escrita; ela não diz quanto o sistema erra numa câmara municipal.</p>",
               f"<p><a href='{raiz}correcoes.html'>Correções</a> · <a href='{raiz}como-conferimos.html'>Como conferimos as "
               "votações</a></p></article></div>"]
    return "".join(partes)


def pagina_correcoes(correcoes: list, raiz: str) -> str:
    """Registro de correções (dados/portal/correcoes.json), da mais nova para a mais antiga."""
    xs = sorted(correcoes or [], key=lambda c: c.get("data") or "", reverse=True)
    partes = ["<div class='miolo'><article class='texto'><h1>Correções</h1>",
              "<p class='lede'>Quando algo que mostramos estava errado, a correção fica registrada aqui: "
              "o que estava errado, o que mudou e como descobrimos.</p>"]
    if not xs:
        partes.append("<p class='apagado'>Nenhuma correção registrada.</p>")
    for c in xs:
        quando = c.get("data") or ""
        quando_br = "/".join(reversed(quando.split("-"))) if quando else "sem data"
        partes.append(f"<section class='correcao'><h2>{e(quando_br)}: {e(c.get('onde'))}</h2>"
                      f"<p><b>O que estava errado.</b> {e(c.get('errado'))}</p>"
                      f"<p><b>O que mudou.</b> {e(c.get('mudou'))}</p>"
                      + (f"<p><b>Como descobrimos.</b> {e(c.get('como'))}</p>" if c.get("como") else "")
                      + (f"<p class='apagado'>{e(c.get('nota'))}</p>" if c.get("nota") else "")
                      + "</section>")
    partes.append(f"<p><a href='{raiz}como-conferimos.html'>Como conferimos</a> · "
                  f"<a href='{raiz}como-medimos.html'>Como medimos a transcrição</a></p></article></div>")
    return "".join(partes)
