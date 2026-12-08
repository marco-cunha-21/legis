#!/usr/bin/env python3
"""Quem ocupa cada cadeira hoje: foto do momento + o que mudou desde a última vez.

Uso: atualizar.py [--pasta dados/cadastros]

Fontes (oficiais, sem login):
  - Câmara dos Deputados em exercício: dadosabertos.camara.leg.br/api/v2/deputados
  - Senado em exercício: legis.senado.leg.br/dadosabertos/senador/lista/atual
  - Assembleia de MG em exercício: dadosabertos.almg.gov.br/api/v2/deputados/em_exercicio
  - ALEPE (alepe()) e ALRN (alrn()), pela API própria de cada casa
Grava <casa>.json (só nome, partido, UF, id, foto e página oficial; e-mail e
telefone ficam de fora) e acrescenta em mudancas.jsonl cada entrada, saída ou
troca de partido em relação à foto anterior, com a data da coleta. Uma fonte
que falha não apaga a foto anterior: a falha vai para o log e a casa fica com a
última foto boa. Mudança grande demais (mais de 30% da casa de uma vez) não é
gravada como mudança: fica como alerta para conferência, porque costuma ser
defeito da fonte e não renovação (a exceção esperada é o dia da posse).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import time
import unicodedata
import urllib.parse
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis import rede  # noqa: E402
from legis.causa_pessoal import causa_publica  # noqa: E402

AGENTE = rede.agente()


def pegar(url: str, accept="application/json"):
    return json.loads(rede.abrir(url, aceita=accept))


def pegar_texto(url: str) -> str:
    """Página HTML oficial (para foto e perfil que a API não publica)."""
    return rede.abrir(url, aceita="text/html").decode("utf-8", "replace")


def camara():
    out, pag = [], 1
    while True:
        j = pegar(f"https://dadosabertos.camara.leg.br/api/v2/deputados?itens=100&pagina={pag}&ordem=ASC&ordenarPor=nome")
        for d in j["dados"]:
            out.append({"id": str(d["id"]), "nome": d["nome"], "partido": d["siglaPartido"], "uf": d["siglaUf"],
                        "foto": d.get("urlFoto"), "u": f"https://www.camara.leg.br/deputados/{d['id']}"})
        if not any(l.get("rel") == "next" for l in j.get("links", [])):
            return out
        pag += 1
        time.sleep(1)


def _lista(x):
    return x if isinstance(x, list) else [x] if x else []


def senado():
    """Inclui quem é titular e quem é suplente em exercício, os suplentes de cada mandato e os períodos de
    exercício com a causa de afastamento publicada (licença, cargo no Executivo, renúncia, morte...). Causa de saúde
    ou de família e licença particular saem como "Licença" ou "Afastamento" (legis/causa_pessoal.py)."""
    j = pegar("https://legis.senado.leg.br/dadosabertos/senador/lista/atual")
    out = []
    for p in j["ListaParlamentarEmExercicio"]["Parlamentares"]["Parlamentar"]:
        i, m = p["IdentificacaoParlamentar"], p.get("Mandato") or {}
        tit = m.get("Titular") or {}
        out.append({"id": i["CodigoParlamentar"], "nome": i["NomeParlamentar"], "partido": i.get("SiglaPartidoParlamentar"),
                    "uf": i.get("UfParlamentar"), "foto": (i.get("UrlFotoParlamentar") or "").replace("http://", "https://") or None,
                    "u": (i.get("UrlPaginaParlamentar") or "").replace("http://", "https://") or None,
                    "participacao": m.get("DescricaoParticipacao"),
                    "titular": {"id": tit.get("CodigoParlamentar"), "nome": tit.get("NomeParlamentar")} if tit else None,
                    "suplentes": [{"ordem": x.get("DescricaoParticipacao"), "id": x.get("CodigoParlamentar"), "nome": x.get("NomeParlamentar")}
                                  for x in _lista((m.get("Suplentes") or {}).get("Suplente"))],
                    "mandato": {"inicio": (m.get("PrimeiraLegislaturaDoMandato") or {}).get("DataInicio"),
                                "fim": (m.get("SegundaLegislaturaDoMandato") or m.get("PrimeiraLegislaturaDoMandato") or {}).get("DataFim")},
                    "exercicios": [{"inicio": x.get("DataInicio"), "fim": x.get("DataFim"), "causa": causa_publica(x.get("DescricaoCausaAfastamento"))}
                                   for x in _lista((m.get("Exercicios") or {}).get("Exercicio"))],
                    "_mandato": m.get("CodigoMandato")})
    # Suplente em exercício: por que o titular saiu (renúncia, morte, licença, cargo no Executivo), como o Senado publica
    for x in out:
        cod = x.pop("_mandato")
        if not x["titular"] or not x["titular"]["id"]:
            continue
        try:
            time.sleep(1)
            j = pegar(f"https://legis.senado.leg.br/dadosabertos/senador/{x['titular']['id']}/mandatos")
            ms = _lista((((j.get("MandatoParlamentar") or {}).get("Parlamentar") or {}).get("Mandatos") or {}).get("Mandato"))
            ex = [e for mm in ms if mm.get("CodigoMandato") == cod for e in _lista((mm.get("Exercicios") or {}).get("Exercicio")) if e.get("DataFim")]
            ult = max(ex, key=lambda e: e["DataFim"]) if ex else None
            x["titular"]["saida"] = {"data": ult["DataFim"], "causa": causa_publica(ult.get("DescricaoCausaAfastamento"))} if ult else None
        except Exception as e:  # noqa: BLE001  (sem o motivo, fica o nome do titular)
            x["titular"]["saida"] = {"erro": str(e)[:120]}
    return out


def status_camara(id_):
    """Situação publicada de um deputado (Exercício, Licença, Fim de Mandato...) e se é titular ou suplente."""
    u = pegar(f"https://dadosabertos.camara.leg.br/api/v2/deputados/{id_}")["dados"]["ultimoStatus"]
    return {"situacao": u.get("situacao"), "condicao": u.get("condicaoEleitoral"), "descricao": u.get("descricaoStatus"), "data": u.get("data")}


DETALHE = {"camara": status_camara}

# Posse de nova legislatura: troca grande é esperada e é gravada (como "posse"), não vira alerta.
POSSES = {k: ["2027-02-01", "2031-02-01"] for k in ("camara", "senado", "al-mg", "al-ac", "al-am", "al-pi", "al-ro", "al-pb", "al-pe", "al-rn")}


# Janela da posse: do dia anterior até 60 dias depois. Era 10 dias; mas casa que atualiza a lista oficial com atraso
# (há assembleias que levam semanas) caía fora da janela, a troca grande virava alerta e o Legis continuava mostrando a
# legislatura anterior até alguém conferir à mão (12/11/2026).
JANELA_POSSE_DIAS = 60


def perto_da_posse(chave: str, hoje: dt.date) -> bool:
    return any(-1 <= (hoje - dt.date.fromisoformat(d)).days <= JANELA_POSSE_DIAS for d in POSSES.get(chave, []))


def almg():
    j = pegar("https://dadosabertos.almg.gov.br/api/v2/deputados/em_exercicio?formato=json")
    return [{"id": str(d["id"]), "nome": d["nome"], "partido": d.get("partido"), "uf": "MG", "foto": None,
             "u": f"https://dadosabertos.almg.gov.br/api/v2/deputados/{d['id']}?formato=json"} for d in j["list"]]


FIM_LEGISLATURA = "2027-01-31"   # fim da legislatura estadual configurada abaixo (posse da próxima: 01/02/2027)


def legislatura_vigente(host: str, hoje: dt.date) -> int:
    """Id da legislatura do SAPL cujas datas cobrem hoje. Sem nenhuma, erro: a casa ainda não cadastrou a nova
    legislatura, e a foto anterior fica (com a falha registrada) em vez de o Legis seguir lendo a lista antiga."""
    j = pegar(f"https://{host}/api/parlamentares/legislatura/?page_size=100&o=-numero")
    for x in j.get("results", []):
        ini, fim = x.get("data_inicio"), x.get("data_fim")
        if ini and fim and dt.date.fromisoformat(ini) <= hoje <= dt.date.fromisoformat(fim):
            return int(x["id"])
    raise ValueError(f"nenhuma legislatura do SAPL de {host} cobre {hoje.isoformat()}; a casa ainda não cadastrou a nova")


def _mandato_vigente(m: dict, hoje: str, legislatura: int) -> bool:
    """Mandato oficial do SAPL que cobre `hoje`: início <= hoje <= fim (sem fim = aberto), na legislatura pedida.
    Servidor que ignora o filtro de legislatura devolve mandatos antigos: o campo `legislatura` do registro decide."""
    if m.get("legislatura") not in (legislatura, None):
        return False
    ini, fim = (m.get("data_inicio_mandato") or "")[:10], (m.get("data_fim_mandato") or "")[:10]
    return (not ini or ini <= hoje) and (not fim or hoje <= fim)


def sapl_assembleia(host, legislatura, uf, fim=FIM_LEGISLATURA, hoje=None, por_mandato=False):
    """Assembleia no SAPL: parlamentares da legislatura com ativo=True; 'titular' diz se é suplente.
    Um pedido por casa (page_size=100), bem abaixo do intervalo de 60 s do robots.txt.
    Passado o fim da legislatura configurada, descobre a vigente pelas datas do próprio SAPL (um pedido a mais, com a
    pausa de 60 s do Crawl-delay): sem isso, depois da posse o Legis continuaria lendo a lista da legislatura velha.

    por_mandato=True (PB): o campo `ativo` do SAPL é preenchido à mão e erra nos dois sentidos (deputados em exercício
    com ativo=False, e suplente com mandato encerrado e ativo=True). A lista passa a ser quem tem mandato oficial vigente hoje
    (/api/parlamentares/mandato/?legislatura=, um pedido a mais, 60 s depois), ligado ao parlamentar pelo id; titular ou
    suplente vem do próprio mandato (campo `titular`). Mandato vigente sem parlamentar na lista da legislatura é erro
    da fonte (a coleta falha e a foto anterior fica), nunca é completado por nome."""
    def f():
        d = hoje() if callable(hoje) else dt.date.today()
        leg = legislatura
        if d > dt.date.fromisoformat(fim):
            leg = legislatura_vigente(host, d)
            time.sleep(60)
        j = pegar(f"https://{host}/api/parlamentares/legislatura/{leg}/parlamentares/?page_size=100")
        if (j.get("pagination") or {}).get("total_pages", 1) > 1:
            raise ValueError("mais de uma página; lista incompleta")
        titular_de = None
        if por_mandato:
            time.sleep(60)
            mj = pegar(f"https://{host}/api/parlamentares/mandato/?legislatura={leg}&page_size=100")
            if (mj.get("pagination") or {}).get("total_pages", 1) > 1:
                raise ValueError("mandatos em mais de uma página; lista incompleta")
            titular_de = {}
            for m in mj["results"]:
                if _mandato_vigente(m, d.isoformat(), leg):
                    titular_de[m["parlamentar"]] = bool(m.get("titular")) or titular_de.get(m["parlamentar"], False)
            sem_perfil = sorted(set(titular_de) - {x["id"] for x in j["results"]})
            if sem_perfil:
                raise ValueError(f"mandato vigente sem parlamentar na lista da legislatura (ids {sem_perfil}); não completado")
        def condicao(x):
            if titular_de is not None:
                return "Titular" if titular_de[x["id"]] else "Suplente"
            return "Titular" if x.get("titular") == "Sim" else "Suplente"
        return [{"id": str(x["id"]), "nome": x["nome_parlamentar"], "partido": x.get("partido"), "uf": uf,
                 "foto": (x.get("fotografia") or "").replace("http://", "https://") or None,
                 "u": f"https://{host}/parlamentar/{x['id']}",
                 "participacao": condicao(x)}
                for x in j["results"] if (x["id"] in titular_de if titular_de is not None else x.get("ativo"))]
    return f


def _chave_nome(s: str) -> str:
    """Nome comparável: sem 'Deputado(a)', sem acento, sem pontuação, minúsculo."""
    s = re.sub(r"^\s*deputad[oa]\s+", "", s or "", flags=re.I)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.lower()).split())


def _texto_html(html: str) -> str:
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    import html as _h
    return re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", html))).strip()


# --- Pernambuco (ALEPE) ---------------------------------------------------------------------------------------
# A API de dados abertos dá só nome e partido (sem id, foto ou condição). A página /parlamentares/ dá, no mesmo
# cartão, o perfil e a foto. As duas têm de bater 100% (nome e partido) ou a coleta falha e fica a foto anterior.
# A tooltip da página traz e-mail: não é lida. A ALEPE não publica titular/suplente de forma estruturada; o único
# sinal é a biografia do perfil (texto livre), lida só com perfis=True e só quando diz com todas as letras que o
# deputado assumiu o mandato após a saída de outro. Fora disso, participacao fica None ("não publicado"), nunca
# "Titular" por suposição.
ALEPE_API = "https://dadosabertos.alepe.pe.gov.br/api/v1/parlamentares/"
ALEPE_LISTA = "https://www.alepe.pe.gov.br/parlamentares/"
_ALEPE_CARTAO = re.compile(
    r"<a href='(/parlamentar/[^']+)'[^>]*>(.*?)</a>", re.S)
_SUPLENTE_BIO = re.compile(
    r"assumiu o mandato[^.]{0,120}?\bap[oó]s\b[^.]{0,80}?\b(falecimento|morte|ren[uú]ncia|licen[cç]a|afastamento|cassa[cç][aã]o)",
    re.I)


def _alepe_cartoes(html: str) -> list[dict]:
    a = html.find('id="parlamentares-modo-fotos"')
    if a < 0:
        raise ValueError("página da ALEPE sem o bloco parlamentares-modo-fotos")
    seg = html[a:html.find("</ul>", a)]
    out = []
    for href, dentro in _ALEPE_CARTAO.findall(seg):
        nome = re.search(r'parlamentares-nome">([^<]+)<', dentro)
        partido = re.search(r'parlamentares-partido">([^<]*)<', dentro)
        foto = re.search(r'<img[^>]*?\ssrc="([^"]+)"', dentro)
        if not nome:
            continue
        out.append({"slug": href.rstrip("/").split("/")[-1], "nome": nome.group(1).strip(),
                    "partido": (partido.group(1).strip() if partido else None) or None,
                    "foto": urllib.parse.urljoin(ALEPE_LISTA, foto.group(1)) if foto else None})
    return out


def _alepe_participacao(perfil_html: str):
    """('Suplente', trecho) quando a biografia diz que assumiu após a saída de outro; senão (None, None)."""
    t = _texto_html(perfil_html)
    m = _SUPLENTE_BIO.search(t)
    if not m:
        return None, None
    ini = t.rfind(".", 0, m.start()) + 1
    fim = t.find(".", m.end())
    return "Suplente", t[ini:fim + 1 if fim > 0 else None].strip()[:240]


def _alepe_montar(api: list, html: str, perfis: dict | None = None) -> list[dict]:
    cart = _alepe_cartoes(html)
    A = sorted((x["nomeParlamentar"].strip(), (x.get("partido") or "").strip()) for x in api)
    C = sorted((c["nome"], c["partido"] or "") for c in cart)
    if A != C:
        raise ValueError(f"API ({len(A)}) e página ({len(C)}) da ALEPE não batem: só API {sorted(set(A) - set(C))[:3]}, "
                         f"só página {sorted(set(C) - set(A))[:3]}")
    out = []
    for c in cart:
        r = {"id": c["slug"], "nome": c["nome"], "partido": c["partido"], "uf": "PE", "foto": c["foto"],
             "u": f"https://www.alepe.pe.gov.br/parlamentar/{c['slug']}/", "participacao": None}
        if perfis is not None and c["slug"] in perfis:
            part, trecho = _alepe_participacao(perfis[c["slug"]])
            if part:
                r["participacao"], r["participacao_prova"] = part, trecho
        out.append(r)
    return out


def alepe(perfis: bool = False):
    """49 cadeiras. perfis=True lê também os 49 perfis (3 s entre pedidos) para achar suplente na biografia."""
    api = pegar(ALEPE_API)
    time.sleep(2)
    html = pegar_texto(ALEPE_LISTA)
    pp = None
    if perfis:
        pp = {}
        for c in _alepe_cartoes(html):
            # O site derruba conexões de vez em quando (reset): uma nova tentativa; se falhar de novo, aquele perfil
            # fica sem leitura e a participacao dele fica None. A lista não depende do perfil.
            for tentativa in (0, 1):
                time.sleep(3 if tentativa == 0 else 10)
                try:
                    pp[c["slug"]] = pegar_texto(f"https://www.alepe.pe.gov.br/parlamentar/{c['slug']}/")
                    break
                except OSError:
                    continue
    return _alepe_montar(api, html, pp)


# --- Rio Grande do Norte (ALRN) -------------------------------------------------------------------------------
# A API do portal da transparência dá id, nome e filiações datadas, mas cada registro traz também um bloco
# `pessoa` com CPF e data de nascimento: esse bloco nunca é lido nem gravado. Foto e perfil vêm da página
# /deputados do site, que liga os dois ao nome no mesmo cartão. Nenhuma das duas fontes publica titular/suplente:
# participacao fica None.
ALRN_API = "https://api-transparencialegislativa.al.rn.leg.br/elegis-api-transp-legislativa/parlamentar"
ALRN_LISTA = "https://www.al.rn.leg.br/deputados"
_ALRN_CARTAO = re.compile(
    r'<a href="(https://www\.al\.rn\.leg\.br/deputado/(\d+)/[^"]+)"[^>]*class="card-deputies[^"]*"[^>]*>(.*?)</a>', re.S)


def _alrn_cartoes(html: str) -> list[dict]:
    out = []
    for u, _id, dentro in _ALRN_CARTAO.findall(html):
        nome = re.search(r'name-deputies">([^<]+)<', dentro)
        partido = re.search(r'party-deputies">([^<]*)<', dentro)
        foto = re.search(r"url\('([^']+)'\)", dentro)
        if nome:
            out.append({"u": u, "nome": nome.group(1).strip(), "partido": partido.group(1).strip() if partido else None,
                        "foto": foto.group(1) if foto else None})
    return out


def _alrn_partido(filiacoes: list) -> str | None:
    vig = [f for f in filiacoes or [] if not (f.get("vigencia") or {}).get("fim") and not (f.get("exclusao") or {}).get("data")]
    if len(vig) != 1:
        return None          # zero ou mais de uma filiação vigente: não escolho
    return (vig[0].get("partido") or {}).get("nome")


def _alrn_montar(api: dict, html: str) -> list[dict]:
    dados = api["dados"]
    if api.get("total") != len(dados):
        raise ValueError(f"API da ALRN devolveu {len(dados)} de {api.get('total')}; lista incompleta")
    cart = {}
    for c in _alrn_cartoes(html):
        cart.setdefault(_chave_nome(c["nome"]), []).append(c)
    if sum(len(v) for v in cart.values()) != len(dados):
        raise ValueError(f"página /deputados tem {sum(len(v) for v in cart.values())} cartões para {len(dados)} na API")
    out = []
    for x in dados:          # x["pessoa"] (CPF, nascimento) não é lido
        k = _chave_nome(x["nomeParlamentar"])
        cs = cart.get(k) or []
        if len(cs) != 1:
            raise ValueError(f"{x['nomeParlamentar']}: {len(cs)} cartões com esse nome na página")
        c = cs[0]
        r = {"id": str(x["id"]), "nome": c["nome"], "partido": _alrn_partido(x.get("filiacoes")), "uf": "RN",
             "foto": c["foto"], "u": c["u"], "participacao": None}
        sig = re.search(r"\(([^()]+)\)\s*$", c["partido"] or "")
        if sig and r["partido"] and _chave_nome(sig.group(1)) != _chave_nome(r["partido"]):
            r["partido_pagina"] = sig.group(1)       # a divergência fica no dado, sem escolher um lado
        out.append(r)
    return out


def alrn():
    """24 cadeiras: API (id, partido vigente) + página /deputados (nome de exibição, foto, perfil)."""
    api = pegar(ALRN_API)
    time.sleep(2)
    return _alrn_montar(api, pegar_texto(ALRN_LISTA))


POR_MANDATO = {"al-pb"}   # casas cuja lista vem do mandato oficial e não do `ativo` (ver sapl_assembleia)
CASAS = {"camara": (camara, 513, "Câmara dos Deputados"), "senado": (senado, 81, "Senado Federal"),
         "al-mg": (almg, 77, "Assembleia Legislativa de Minas Gerais"),
         # Assembleias no SAPL cuja lista de ativos bate com as cadeiras (docs/fontes.md); a PB é lida por mandato oficial
         "al-ac": (sapl_assembleia("sapl.al.ac.leg.br", 17, "AC"), 24, "Assembleia Legislativa do Acre"),
         "al-am": (sapl_assembleia("sapl.al.am.leg.br", 20, "AM"), 24, "Assembleia Legislativa do Amazonas"),
         "al-pi": (sapl_assembleia("sapl.al.pi.leg.br", 20, "PI"), 30, "Assembleia Legislativa do Piauí"),
         "al-ro": (sapl_assembleia("sapl.al.ro.leg.br", 11, "RO"), 24, "Assembleia Legislativa de Rondônia"),
         "al-pb": (sapl_assembleia("sapl3.al.pb.leg.br", 20, "PB", por_mandato=True), 36, "Assembleia Legislativa da Paraíba"),
         # Assembleias com API própria (coleta/assembleias_api.py): lista conferida
         # contra a página pública da casa (PE 49/49, RN 24/24 em 12/11/2026)
         "al-pe": (lambda: alepe(perfis=True), 49, "Assembleia Legislativa de Pernambuco"),
         "al-rn": (alrn, 24, "Assembleia Legislativa do Rio Grande do Norte")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pasta", default=str(Path(__file__).resolve().parents[2] / "dados" / "cadastros"))
    a = ap.parse_args(argv)
    pasta = Path(a.pasta); pasta.mkdir(parents=True, exist_ok=True)
    hoje = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    log = open(pasta / "mudancas.jsonl", "a", encoding="utf-8")
    resumo = {}
    for chave, (f, cadeiras, nome) in CASAS.items():
        arq = pasta / f"{chave}.json"
        antes = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else None
        try:
            agora = f()
        except Exception as e:  # noqa: BLE001  (rede: fica a foto anterior)
            resumo[chave] = {"erro": f"{type(e).__name__}: {e}"}
            log.write(json.dumps({"em": hoje, "casa": chave, "tipo": "falha_fonte", "detalhe": str(e)[:200]}, ensure_ascii=False) + "\n")
            continue
        # Fonte que devolve lista incompleta ou inchada não substitui a foto boa
        # Casa lida por mandato oficial (PB): a lista traz também os suplentes com mandato vigente, e quem fecha com as
        # cadeiras são os titulares (o SAPL da PB tem 36 mandatos de titular vigentes para 36 cadeiras)
        n_conta = sum(1 for x in agora if x.get("participacao") == "Titular") if chave in POR_MANDATO else len(agora)
        if not (0.9 * cadeiras <= n_conta <= 1.02 * cadeiras):
            resumo[chave] = {"alerta": f"fonte devolveu {n_conta} para {cadeiras} cadeiras; não gravado"}
            log.write(json.dumps({"em": hoje, "casa": chave, "tipo": "alerta_tamanho", "n": len(agora)}, ensure_ascii=False) + "\n")
            continue
        A = {x["id"]: x for x in (antes or {}).get("membros", [])}
        B = {x["id"]: x for x in agora}
        mud = [{"tipo": "entrou", **B[i]} for i in B.keys() - A.keys()] + [{"tipo": "saiu", **A[i]} for i in A.keys() - B.keys()]
        # Partido que a fonte deixou de informar (None) não é troca: mantém o anterior e não grava mudança (em
        # 12/11/2026, filiação ambígua na ALRN viraria "trocou de PT para ?" e depois "de ? para PL").
        for i in B.keys() & A.keys():
            if B[i].get("partido") is None and A[i].get("partido"):
                B[i]["partido"] = A[i]["partido"]; B[i]["partido_nao_informado_em"] = hoje[:10]
        trocas = [(i, A[i].get("partido"), B[i].get("partido")) for i in B.keys() & A.keys()
                  if A[i].get("partido") != B[i].get("partido") and A[i].get("partido") and B[i].get("partido")]
        # Três ou mais membros indo da mesma sigla para a mesma sigla no mesmo dia: o partido mudou de nome ou
        # foi incorporado; não é troca individual de partido.
        pares = {}
        for i, a0, b0 in trocas:
            pares.setdefault((a0, b0), []).append(i)
        for (a0, b0), ids in pares.items():
            tipo = "partido_mudou_sigla" if len(ids) >= 3 else "trocou_partido"
            mud += [{"tipo": tipo, **B[i], "partido_antes": a0} for i in ids]
        # Quem entrou ou saiu: a situação publicada diz por quê (licença, suplente, fim de mandato...)
        if antes and chave in DETALHE and len(mud) <= 30:
            for m in mud:
                if m["tipo"] in ("entrou", "saiu"):
                    try:
                        m["status"] = DETALHE[chave](m["id"])
                    except Exception as e:  # noqa: BLE001
                        m["status"] = {"erro": str(e)[:120]}
        posse = perto_da_posse(chave, dt.date.today())
        if antes and posse:
            for m in mud:
                m["na_posse"] = True
        pessoais = [m for m in mud if m["tipo"] != "partido_mudou_sigla"]
        if antes and len(pessoais) > 0.3 * cadeiras and not posse:
            resumo[chave] = {"alerta": f"{len(mud)} mudanças de uma vez; não gravado, conferir a fonte", "n": len(agora)}
            log.write(json.dumps({"em": hoje, "casa": chave, "tipo": "alerta_mudanca_grande", "n": len(mud)}, ensure_ascii=False) + "\n")
            continue
        for m in (mud if antes else []):          # primeira coleta não é mudança
            log.write(json.dumps({"em": hoje, "casa": chave, **m}, ensure_ascii=False) + "\n")
        extra = {"criterio": "mandato_oficial_vigente"} if chave in POR_MANDATO else {}
        arq.write_text(json.dumps({"casa": nome, "cadeiras_legais": cadeiras, "coletado_em": hoje, "n": len(agora), **extra,
                                   "membros": sorted(agora, key=lambda x: x["nome"])}, ensure_ascii=False, indent=1), encoding="utf-8")
        resumo[chave] = {"n": len(agora), "cadeiras": cadeiras, "mudancas": len(mud) if antes else "primeira coleta"}
    log.close()
    print(json.dumps(resumo, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
