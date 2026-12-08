"""Modelo comum de decisão (votação ou deliberação), venha da casa que vier.

Câmara dos Deputados, Senado e câmaras municipais têm registros diferentes; o
site tem um formato só. Os adaptadores daqui traduzem cada acervo para
`Decisao` e `Pessoa`, e só traduzem o que a conferência deixou passar:

  - nominal conferida  -> voto de cada um, com nome vindo do próprio registro;
  - secreta conferida  -> só o total (nenhum nome, nem de quem votou);
  - simbólica          -> só o resultado, dito como simbólica.

Nada aqui infere nome, partido ou resultado: o que não está no registro fica
vazio. O que foi barrado vira contagem com motivo (`Barrados`), nunca fato.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

CASAS = {
    "camara": "Câmara dos Deputados",
    "senado": "Senado Federal",
    "assembleia": "Assembleias legislativas",
    "municipal": "Câmaras municipais",
}

VOTO = {"sim": "sim", "não": "nao", "nao": "nao", "abstenção": "abstencao", "abstencao": "abstencao",
        "obstrução": "obstrucao", "obstrucao": "obstrucao", "artigo 17": "art17",
        "nao_votou": "nao_votou"}
ROTULO = {"sim": "Sim", "nao": "Não", "abstencao": "Abstenção", "obstrucao": "Obstrução",
          "art17": "Presidente (art. 17)", "nao_votou": "Não votou", "outro": "Outro"}


def voto_normal(v: Any) -> str:
    return VOTO.get(str(v or "").strip().lower(), "outro")


@dataclass
class Voto:
    nome: str
    voto: str                      # chave normalizada (sim, nao, ...)
    rotulo: str                    # como o registro escreveu
    partido: Optional[str] = None
    uf: Optional[str] = None
    pessoa: Optional[str] = None   # id da Pessoa no site
    divergiu: bool = False         # votou contra a orientação do próprio partido


@dataclass
class Decisao:
    casa: str
    id: str
    data: str
    nome_casa: str
    o_que: str                     # o que foi votado, texto oficial
    tipo: str                      # nominal | secreta | simbolica
    resultado: Optional[str] = None        # "aprovado" | "rejeitado" | None
    resultado_texto: Optional[str] = None  # como o registro escreveu
    materia: Optional[str] = None          # "PLP 186/2026"
    ementa: Optional[str] = None
    placar: dict = field(default_factory=dict)
    votos: list = field(default_factory=list)
    orientacoes: list = field(default_factory=list)
    fontes: list = field(default_factory=list)       # [(rótulo, url)]
    conferencia: str = ""                            # o que foi checado, em uma frase
    lugar: Optional[str] = None                      # ibge, para municipal
    uf: Optional[str] = None
    sessao: Optional[str] = None
    video: Optional[str] = None
    hora: str = ""                                   # para ordenar dentro do dia
    temas: list = field(default_factory=list)        # temas oficiais da Casa, quando há

    @property
    def casa_slug(self) -> str:
        return f"municipal-{self.lugar}" if self.lugar else self.casa


@dataclass
class Pessoa:
    id: str
    nome: str
    casa: str
    nome_casa: str
    partido: Optional[str] = None
    uf: Optional[str] = None
    lugar: Optional[str] = None
    votos: list = field(default_factory=list)        # [(decisao_id, voto, divergiu)]
    discursos: list = field(default_factory=list)    # dicts


@dataclass
class Barrados:
    casa: str
    inconsistentes: int = 0
    nao_conferiveis: int = 0
    exemplos: list = field(default_factory=list)     # [(data, texto, motivo)]


def _resultado(txt: Optional[str]) -> Optional[str]:
    t = (txt or "").strip().lower()
    if t == "a" or t.startswith("aprov"):
        return "aprovado"
    if t == "r" or t.startswith("rejeit"):
        return "rejeitado"
    return None


def _frase(t: Optional[str]) -> str:
    t = re.sub(r"\s*Sim:\s*\d+.*$", "", (t or "").strip(), flags=re.S)
    return t.rstrip(".") + "." if t else ""


# ---------------------------------------------------------------------------
# Câmara dos Deputados
# ---------------------------------------------------------------------------

def camara(acervo) -> tuple[list[Decisao], dict[str, Pessoa], Barrados]:
    from legis.congresso import conferir, placar
    from legis.pagina_congresso import divergencias, proposicao

    V = {k: d["registro"] for k, d in acervo.registros("cd_votacoes").items()}
    D = {k: d["registro"] for k, d in acervo.registros("cd_votacao_detalhe").items()}
    VS: dict = defaultdict(list)
    for d in acervo.registros("cd_votos").values():
        VS[d["registro"]["votacao"]].append(d["registro"])
    fatos = {f["votacao"]: f for f in conferir(acervo)["fatos"]}
    temas = {k: [t["tema"] for t in d["registro"].get("temas") or [] if t.get("tema")]
             for k, d in acervo.registros("cd_temas").items()}
    pessoas: dict[str, Pessoa] = {}
    decisoes: list[Decisao] = []
    bar = Barrados("camara")
    for vid, v in V.items():
        f = fatos.get(vid) or {}
        est = f.get("estado")
        if est in ("inconsistente", "nao_conferivel"):
            if est == "inconsistente":
                bar.inconsistentes += 1
                bar.exemplos.append((v.get("data"), _frase(v.get("descricao")), "; ".join(f.get("motivos") or [])))
            else:
                bar.nao_conferiveis += 1
            continue
        det = D.get(vid) or {}
        prop = proposicao(det, v.get("descricao"))
        p = f.get("placar") or placar(v.get("descricao")) or {}
        res = "aprovado" if v.get("aprovacao") == 1 else ("rejeitado" if v.get("aprovacao") == 0 else
                                                           _resultado(v.get("descricao")))
        dec = Decisao(
            casa="camara", id=f"camara-{vid}", data=v.get("data") or "", nome_casa=CASAS["camara"],
            o_que=_frase(v.get("descricao")), tipo="simbolica", resultado=res,
            materia=prop["rotulo"] if prop else None, ementa=(prop or {}).get("ementa"),
            placar={k: p.get(k) for k in ("sim", "nao", "abstencao", "total") if p.get(k) is not None},
            fontes=[("registro oficial da votação", f"https://dadosabertos.camara.leg.br/api/v2/votacoes/{vid}")],
            hora=v.get("dataHoraRegistro") or "")
        if prop and prop.get("id"):
            dec.temas = temas.get(int(prop["id"]), [])
            dec.fontes.append(("tramitação da proposição",
                               f"https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao={prop['id']}"))
        if est == "simbolica":
            dec.conferencia = ("Votação simbólica: o plenário decidiu sem registrar voto individual. "
                               "Conferimos que a Câmara não publicou votos nominais para ela.")
        elif f.get("secreta"):
            dec.tipo = "secreta"
            dec.conferencia = (f"Votação secreta: o número de deputados que votaram ({len(VS[vid])}) "
                               "fecha com o total oficial. O voto de cada um não é público.")
        else:
            dec.tipo = "nominal"
            div = {x["deputado"] for x in divergencias(VS[vid], det.get("orientacoes") or [])}
            for x in sorted(VS[vid], key=lambda x: (x.get("nome") or "").lower()):
                pid = f"camara-{x['deputado']}"
                dec.votos.append(Voto(nome=x.get("nome") or "", voto=voto_normal(x.get("voto")),
                                      rotulo=x.get("voto") or "", partido=x.get("partido"), uf=x.get("uf"),
                                      pessoa=pid, divergiu=x["deputado"] in div))
                pe = pessoas.setdefault(pid, Pessoa(pid, x.get("nome") or "", "camara", CASAS["camara"],
                                                    x.get("partido"), x.get("uf")))
                pe.votos.append((dec.id, x.get("voto"), x["deputado"] in div))
            dec.orientacoes = det.get("orientacoes") or []
            origem = (" (o registrado no arquivo anual da Câmara; a descrição desta votação antiga não traz placar)"
                      if p.get("origem") == "arquivo anual" else "")
            dec.conferencia = (f"Somamos os {len(VS[vid])} votos individuais publicados pela Câmara: "
                               f"dão {p.get('sim')} Sim e {p.get('nao')} Não, exatamente o placar oficial{origem}.")
        decisoes.append(dec)
    for d in acervo.registros("cd_discursos").values():
        r = d["registro"]
        pid = f"camara-{r['deputado']}"
        pe = pessoas.setdefault(pid, Pessoa(pid, r.get("nome") or "", "camara", CASAS["camara"],
                                            r.get("partido"), r.get("uf")))
        link, rotulo = link_discurso_camara(r)
        pe.discursos.append({"data": r.get("inicio"), "fase": r.get("fase"), "tipo": r.get("tipo"),
                             "resumo": r.get("sumario"), "texto": r.get("transcricao"),
                             "link": link, "rotulo_link": rotulo})
    return decisoes, pessoas, bar


def link_discurso_camara(r: dict) -> tuple[Optional[str], Optional[str]]:
    """Fonte oficial de um discurso da Câmara.

    A API quase nunca traz `urlVideo` (0 de 53.184 discursos da 57ª legislatura
    no acervo de 15/11/2026). Sem vídeo, a fonte é o próprio registro da
    Câmara: a consulta de dados abertos daquele deputado naquele dia, de onde a
    transcrição veio. É o mesmo tipo de fonte das votações. Sem `itens` na
    consulta: em 15/11/2026 a API devolvia 504 com ele e 200 sem ele. Sem deputado ou sem
    data no registro, não há link: não se adivinha.
    """
    v = (r.get("url_video") or "").strip()
    if v.startswith("https://"):
        return v, "vídeo do discurso"
    dia = str(r.get("inicio") or "")[:10]
    dep = r.get("deputado")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dia) or not str(dep or "").isdigit():
        return None, None
    return (f"https://dadosabertos.camara.leg.br/api/v2/deputados/{int(dep)}/discursos"
            f"?dataInicio={dia}&dataFim={dia}",
            "registro oficial do discurso (dados abertos da Câmara)")


# ---------------------------------------------------------------------------
# Senado
# ---------------------------------------------------------------------------

def senado(acervo) -> tuple[list[Decisao], dict[str, Pessoa], Barrados]:
    from legis.senado import conferir

    V = {d["registro"]["id"]: d["registro"] for d in acervo.registros("sf_votacoes").values()}
    fatos = {f["votacao"]: f for f in conferir(acervo)["fatos"]}
    pessoas: dict[str, Pessoa] = {}
    decisoes: list[Decisao] = []
    bar = Barrados("senado")
    for vid, v in V.items():
        f = fatos.get(vid) or {}
        if f.get("estado") != "conferido":
            if f.get("estado") == "inconsistente":
                bar.inconsistentes += 1
                bar.exemplos.append((v.get("data"), v.get("descricao"), "; ".join(f.get("motivos") or [])))
            else:
                bar.nao_conferiveis += 1
            continue
        p = f.get("placar") or {}
        o_que = v.get("descricao") or ""
        m = re.match(r"Votação nominal d[aoe]s?\s+(.*)", o_que, re.S)
        if m:
            o_que = m.group(1)[:1].upper() + m.group(1)[1:]
        dia = (v.get("data") or "").replace("-", "")
        dec = Decisao(
            casa="senado", id=f"senado-{vid}", data=v.get("data") or "", nome_casa=CASAS["senado"],
            o_que=_frase(o_que), tipo="secreta" if v.get("secreta") else "nominal",
            resultado={"A": "aprovado", "R": "rejeitado"}.get((v.get("resultado") or "").upper()),
            materia=v.get("identificacao"), ementa=v.get("ementa"),
            placar={k: p.get(k) for k in ("sim", "nao", "abstencao") if p.get(k) is not None},
            fontes=[("votação nos dados abertos do Senado",
                     f"https://legis.senado.leg.br/dadosabertos/votacao?dataInicio={v.get('data')}&dataFim={v.get('data')}"),
                    ("resultado oficial do plenário",
                     f"https://legis.senado.leg.br/dadosabertos/plenario/resultado/{dia}.json")],
            hora=str(vid).zfill(8))
        if v.get("secreta"):
            dec.conferencia = (f"Votação secreta: Sim, Não e Abstenção do total oficial somam "
                               f"{v.get('n_votou')}, o número de senadores que votaram. "
                               "O voto de cada um não é público.")
        else:
            for x in sorted(v.get("votos") or [], key=lambda x: (x.get("nome") or "").lower()):
                pid = f"senado-{x.get('parlamentar')}"
                dec.votos.append(Voto(nome=x.get("nome") or "", voto=voto_normal(x.get("voto")),
                                      rotulo=x.get("voto") or "", partido=x.get("partido"), uf=x.get("uf"),
                                      pessoa=pid))
                pe = pessoas.setdefault(pid, Pessoa(pid, x.get("nome") or "", "senado", CASAS["senado"],
                                                    x.get("partido"), x.get("uf")))
                pe.votos.append((dec.id, x.get("voto"), False))
            dec.conferencia = (f"Contamos os votos de cada senador, um a um: {p.get('sim')} Sim e "
                               f"{p.get('nao')} Não, o mesmo placar do resultado oficial do plenário.")
        decisoes.append(dec)
    for d in acervo.registros("sf_discursos").values():
        r = d["registro"]
        pid = f"senado-{r.get('parlamentar')}"
        pe = pessoas.setdefault(pid, Pessoa(pid, r.get("nome") or "", "senado", CASAS["senado"],
                                            r.get("partido"), r.get("uf")))
        pe.discursos.append({"data": r.get("data"), "fase": None, "tipo": r.get("tipo"),
                             "resumo": r.get("resumo"), "texto": None,
                             "link": r.get("url_texto"), "rotulo_link": "texto integral no site do Senado"})
    return decisoes, pessoas, bar


# ---------------------------------------------------------------------------
# Câmaras municipais (SAPL)
# ---------------------------------------------------------------------------

def municipal(acervo, ibge: str, municipio: str, uf: str, casa: str = "municipal",
              nome_casa: Optional[str] = None) -> tuple[list[Decisao], dict[str, Pessoa], Barrados]:
    """Qualquer Casa no SAPL: câmara municipal (lugar = IBGE) ou assembleia
    legislativa (casa="assembleia", lugar = UF)."""
    from legis.conferencia_sapl import conferir
    from legis.pagina_sapl import _descricao, titulo_e_resultado

    nome_casa = nome_casa or f"Câmara Municipal de {municipio}"
    pre = "m" if casa == "municipal" else "a"
    r = conferir(acervo)
    parl = {i: d["registro"] for i, d in acervo.registros("parlamentares").items()}
    sessoes = {i: d["registro"] for i, d in acervo.registros("sessoes").items()}
    regs = acervo.registros("registros_votacao")
    ordens = {i: d["registro"] for i, d in acervo.registros("ordem_dia").items()}
    ementas = {i: (d["registro"].get("ementa") or "").strip() for i, d in acervo.registros("materias").items()}
    pessoas: dict[str, Pessoa] = {}
    decisoes: list[Decisao] = []
    bar = Barrados(f"{casa}-{ibge}")
    vistos: set = set()
    for f in r["fatos"]:
        if f.tipo != "votacao":
            continue
        if f.estado != "conferido":
            if f.estado == "inconsistente":
                bar.inconsistentes += 1
                bar.exemplos.append((f.data, "", "; ".join(f.motivos or [])))
            else:
                bar.nao_conferiveis += 1
            continue
        reg = regs.get(f.detalhe.get("registro_votacao")) or {}
        ordem = ordens.get(f.detalhe.get("ordem_dia")) or {}
        titulo, res_txt = titulo_e_resultado(_descricao(reg.get("registro", {}), ordem))
        nivel = f.detalhe.get("nivel")
        votos_ind = f.detalhe.get("votos") or []
        chave = (f.sessao, titulo, res_txt, nivel,
                 tuple(sorted((f.detalhe.get("totais") or {}).items(), key=str)),
                 tuple(sorted((str(v["parlamentar"]), v["voto"]) for v in votos_ind)))
        if chave in vistos:       # a mesma votação gravada duas vezes
            continue
        vistos.add(chave)
        sess = sessoes.get(f.sessao) or {}
        t = f.detalhe.get("totais") or {}
        dec = Decisao(
            casa=casa, id=f"{pre}{ibge}-{f.detalhe.get('registro_votacao')}", data=f.data or "",
            nome_casa=nome_casa, o_que=titulo, tipo={"voto_individual": "nominal", "apenas_total": "secreta"}
            .get(nivel, "simbolica"), resultado=_resultado(res_txt or f.detalhe.get("resultado_texto")),
            resultado_texto=res_txt or f.detalhe.get("resultado_texto") or None,
            materia=None, ementa=ementas.get(f.detalhe.get("materia")) or None,
            fontes=[("registro no sistema da câmara", u) for u in f.fontes[:1] if u],
            lugar=ibge, uf=uf, sessao=str(f.sessao) if f.sessao is not None else None,
            video=sess.get("url_video") or None,
            hora=str(f.detalhe.get("registro_votacao") or "").zfill(10))
        if dec.tipo == "nominal":
            c = Counter(v["voto"] for v in votos_ind)
            dec.placar = {k: c[k] for k in ("sim", "nao", "abstencao") if c[k] or k != "abstencao"}
            for v in sorted(votos_ind, key=lambda v: ((parl.get(v["parlamentar"]) or {}).get("nome_parlamentar") or "").lower()):
                p = parl.get(v["parlamentar"]) or {}
                nome = p.get("nome_parlamentar") or p.get("nome_completo") or f"parlamentar {v['parlamentar']}"
                pid = f"{pre}{ibge}-{v['parlamentar']}"
                dec.votos.append(Voto(nome=nome, voto=v["voto"], rotulo=ROTULO.get(v["voto"], v["voto"]),
                                      pessoa=pid))
                pe = pessoas.setdefault(pid, Pessoa(pid, nome, casa, nome_casa, lugar=ibge, uf=uf))
                pe.votos.append((dec.id, ROTULO.get(v["voto"], v["voto"]), False))
            dec.conferencia = (("Cada vereador" if casa == "municipal" else "Cada deputado estadual")
                               + " que votou tinha mandato e estava presente na sessão, "
                               "e os votos somados batem com o total registrado.")
        elif dec.tipo == "secreta":
            dec.placar = {k: t.get(k) for k in ("sim", "nao", "abstencao") if t.get(k) is not None}
            dec.conferencia = "Votação secreta: a câmara publica só o total, e é só o total que mostramos."
        else:
            dec.conferencia = "Votação simbólica: a câmara registrou só o resultado, sem voto individual."
        decisoes.append(dec)
    return decisoes, pessoas, bar


def pauta_camara(acervo, hoje: str) -> list[dict]:
    """Itens da pauta do plenário de hoje em diante, na última versão gravada.
    Sessão encerrada ou cancelada sai; item retirado sai."""
    temas = {k: [t["tema"] for t in d["registro"].get("temas") or [] if t.get("tema")]
             for k, d in acervo.registros("cd_temas").items()}
    out = []
    for d in acervo.registros("cd_pauta").values():
        r = d["registro"]
        if (r.get("inicio") or "")[:10] < hoje:
            continue
        if (r.get("situacao_sessao") or "") in ("Encerrada", "Cancelada", "Encerrada (Termo)"):
            continue
        if "retirad" in (r.get("situacao_item") or "").lower():
            continue
        out.append({**r, "temas": temas.get(int(r["proposicao"]), []) if r.get("proposicao") else [],
                    "fonte": d.get("fonte")})
    out.sort(key=lambda r: (r.get("inicio") or "", int(r.get("ordem") or 0)))
    return out
