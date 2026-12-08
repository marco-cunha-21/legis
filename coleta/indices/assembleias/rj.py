#!/usr/bin/env python3
"""Presença mensal em plenário e autoria de projetos de lei da ALERJ (RJ), no formato dos índices de pessoa.

Só biblioteca padrão. Retomável (cache por URL). Roda pela rotina de coleta/indices/assembleias/rodar.sh.

    python3 coleta/indices/assembleias/rj.py --minutos 120 [--desde 2023-02-01] [--so presenca,autoria]
                                       [--mapa dados/indices/assembleias/al-rj-mapa.json]

Fontes (alerjln1.alerj.rj.gov.br, Lotus Domino, HTML; lidas da página em 12/11/2026, sem cópia do arquivo):
  presença  ordemdia.nsf/presint?OpenForm (índice) -> um documento por mês ("Presenças no mês de Outubro")
            verificado: outubro/2026, 70 deputados, "TOTAL DE SESSÕES DELIBERATIVAS - 13", 8 com faltas,
            colunas DEPUTADO | FALTAS | DIAS (dias das faltas, ex. "22,29").
  autoria   scpro2327.nsf/Internet/LeiInt?OpenForm (projetos de lei 2023-2027, 15 por página) e a página de cada
            projeto ("Autor(es): Deputado <NOME>")                      verificado (primeira página)
            A paginação (&Start=) não foi verificada: o coletor confere se a página 2 avança; se não avançar,
            não grava autoria (lista parcial enganaria).
  votos     não achado como dado oficial próprio ("Discursos e Votações" em www3: o robots.txt barrou a leitura).
  relatoria não achado (a página do projeto não traz relator).
A fonte publica só o nome (sem partido nem id): nada casa sem o mapa conferido por uma pessoa (--mapa); a proposta
vai para dados/indices/assembleias/al-rj-mapa-proposto.json.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.paginas import *  # noqa: E402,F403  (cliente, texto, cadastro e saída comuns)

CASA, UF, NOME_CASA = "al-rj", "RJ", "Assembleia Legislativa do Estado do Rio de Janeiro"
HOST = "alerjln1.alerj.rj.gov.br"
BASE = f"https://{HOST}"
URL_PRESENCA_INDICE = (f"{BASE}/ordemdia.nsf/presint?OpenForm", f"{BASE}/ordemdia.nsf/presint?OpenForm&ExpandView")
URL_PL_LISTA = f"{BASE}/scpro2327.nsf/Internet/LeiInt?OpenForm&Start={{ini}}&Count=15"
INDICES = ("presenca", "autoria")
MESES = {m: i for i, m in enumerate(["JANEIRO", "FEVEREIRO", "MARCO", "ABRIL", "MAIO", "JUNHO", "JULHO", "AGOSTO",
                                     "SETEMBRO", "OUTUBRO", "NOVEMBRO", "DEZEMBRO"], 1)}
MAX_PAGINAS = 2000


def data_us(s):
    """O Domino da ALERJ mostra datas como MM/DD/AAAA (10/15/2026 = 15 de outubro)."""
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", s or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------ presença
def parse_indice_presenca(html_):
    """[{url, mes, titulo, data_publicacao}] dos links 'Presenças no mês de X'."""
    out = []
    for m in re.finditer(r'(?is)<a\b[^>]*href="([^"]*ordemdia\.nsf/[0-9a-f]{32}/[0-9a-f]{32}\?OpenDocument)"[^>]*>(.*?)</a>', html_):
        tit = texto(m.group(2))
        mm = re.search(r"m[eê]s de\s+([A-Za-zçÇ]+)", tit)
        if not mm:
            continue
        depois = texto(html_[max(0, m.start() - 600):m.start()])
        datas = re.findall(r"\d{2}/\d{2}/\d{4}", depois)
        out.append({"url": urllib.parse.urljoin(BASE + "/", _html.unescape(m.group(1))).replace("http://", "https://"),
                    "mes": MESES.get(normalizar_nome(mm.group(1))), "titulo": tit,
                    "data_publicacao": data_us(datas[-1]) if datas else None})
    return out


def ano_do_mes(mes, data_publicacao):
    """O documento do mês sai no mês seguinte: dezembro publicado em janeiro é do ano anterior."""
    if not data_publicacao or not mes:
        return None
    a, m = int(data_publicacao[:4]), int(data_publicacao[5:7])
    return a - 1 if mes > m else a


def parse_mes(html_):
    """Documento mensal -> {mes, total_sessoes, deputados[{nome, faltas, dias[]}], problemas[]}."""
    t = texto(html_)
    mm = re.search(r"M[eê]s de\s*:?\s*([A-Za-zçÇ]+)", t)
    tot = re.search(r"TOTAL DE SESS[ÕO]ES DELIBERATIVAS\s*-\s*(\d+)", t)
    deps, problemas = [], []
    for cel in linhas_tabela(html_):
        for i in range(0, len(cel) - 2, 3):
            nome, faltas, dias = cel[i], cel[i + 1], cel[i + 2]
            if not nome or normalizar_nome(nome) in ("DEPUTADO", "DEPUTADA") or not re.search(r"[A-Za-z]", nome):
                continue
            if faltas and not faltas.isdigit():
                continue
            lista_dias = [int(x) for x in re.findall(r"\d+", dias)]
            n = int(faltas) if faltas else 0          # célula vazia = nenhuma falta registrada no mês
            if n != len(lista_dias):
                problemas.append(f"{nome}: FALTAS {n} != {len(lista_dias)} dias listados")
            deps.append({"nome": nome, "faltas": n, "dias": lista_dias})
    total = int(tot.group(1)) if tot else None
    if total is None:
        problemas.append("total de sessões deliberativas não achado")
    if not deps:
        problemas.append("nenhum deputado lido")
    for d in deps:
        if total is not None and d["faltas"] > total:
            problemas.append(f"{d['nome']}: faltas {d['faltas']} > sessões {total}")
    if len({normalizar_nome(d["nome"]) for d in deps}) != len(deps):
        problemas.append("nome repetido")
    return {"mes": MESES.get(normalizar_nome(mm.group(1))) if mm else None, "total_sessoes": total,
            "deputados": deps, "problemas": problemas}


def coletar_presenca(cli, desde, ate, rel):
    vistos = {}
    for u in URL_PRESENCA_INDICE:
        try:
            for e in parse_indice_presenca(decodificar(cli.get(u, "text/html", fresco=True))):
                vistos.setdefault(e["url"], e)
        except Bloqueio:
            raise
        except ErroFonte as e:
            rel.setdefault("erros", {})[u] = str(e)[:200]
    por_nome, meses, quarentena, prova = {}, [], [], None
    for e in vistos.values():
        ano = ano_do_mes(e["mes"], e["data_publicacao"])
        if not ano:
            quarentena.append({"url": e["url"], "problema": "mês ou ano não determinado"})
            continue
        ref = f"{ano}-{e['mes']:02d}"
        if not (desde[:7] <= ref <= ate[:7]):
            continue
        m = parse_mes(decodificar(cli.get(e["url"], "text/html")))
        if m["mes"] != e["mes"]:
            m["problemas"].append(f"mês do documento {m['mes']} != mês do índice {e['mes']}")
        if m["problemas"]:
            quarentena.append({"url": e["url"], "mes": ref, "problemas": m["problemas"][:10]})
            continue
        meses.append(ref)
        prova = prova or e["url"]
        for d in m["deputados"]:
            b = por_nome.setdefault(d["nome"], {}).setdefault("presenca", {"sessoes": 0, "presente": 0, "falta": 0, "meses": 0})
            b["sessoes"] += m["total_sessoes"]
            b["falta"] += d["faltas"]
            b["presente"] += m["total_sessoes"] - d["faltas"]
            b["meses"] += 1
            b.setdefault("prova", e["url"])
    rel["presenca"] = {"meses_no_indice": len(vistos), "meses_lidos": sorted(meses), "quarentena": quarentena}
    return por_nome, prova


# ------------------------------------------------------------------------------------------------ autoria
def parse_lista_pl(html_):
    out = []
    for cel_html in re.findall(r"(?is)<tr\b.*?</tr>", html_):
        link = re.search(r'href="([^"]*scpro2327\.nsf/[0-9a-f]{32}/[0-9a-f]{32}\?OpenDocument)"', cel_html)
        cel = [texto(c) for c in re.findall(r"(?is)<td\b[^>]*>(.*?)</td>", cel_html)]
        num = next((c for c in cel if re.fullmatch(r"\d{11}", c)), None)
        if not link or not num:
            continue
        out.append({"numero": num, "url": urllib.parse.urljoin(BASE + "/", _html.unescape(link.group(1))).replace("http://", "https://"),
                    "data": next((data_us(c) for c in cel if data_us(c)), None)})
    return out


def parse_pl(html_):
    """Página do projeto -> autores (cada 'Deputado(a) X' do campo Autor(es), na ordem)."""
    t = texto(html_)
    m = re.search(r"Autor\(es\)\s*:\s*(.+?)(?=\s+(?:Datas?\s*:|EMENTA|Ementa|Comiss|Entrada|Despacho)|$)", t)
    if not m:
        return None
    partes = re.split(r"\s*(?:,|;|\be\b)\s*(?=Deputad[oa])", m.group(1))
    return [re.sub(r"^Deputad[oa]s?\s+", "", p).strip() for p in partes if re.match(r"Deputad[oa]", p.strip())]


def coletar_autoria(cli, desde, ate, rel):
    projetos, ant = [], None
    for pagina in range(MAX_PAGINAS):
        lista = parse_lista_pl(pagina_seguinte(cli, URL_PL_LISTA.format(ini=1 + 15 * pagina), pagina + 1, fresco=pagina < 3))
        if not lista:
            break
        if ant is not None and lista[0]["numero"] == ant[0]["numero"]:
            raise ErroFonte("a lista de projetos não avança com &Start= (paginação não aceita): autoria não gravada")
        ant = lista
        projetos += [p for p in lista if p["data"] and desde <= p["data"] <= ate]
        if all(p["data"] and p["data"] < desde for p in lista):
            break
    por_nome, sem_autor = {}, 0
    for p in projetos:
        aut = parse_pl(decodificar(cli.get(p["url"], "text/html")))
        if not aut:
            sem_autor += 1
            continue
        for i, a in enumerate(aut):
            b = por_nome.setdefault(a, {}).setdefault("autoria", {"total": 0, "primeiro_autor": 0, "por_tipo": {}, "ids": []})
            b["total"] += 1
            b["primeiro_autor"] += 1 if i == 0 else 0
            b["por_tipo"]["PL"] = b["por_tipo"].get("PL", 0) + 1
            b["ids"].append(p["numero"])
    rel["autoria"] = {"projetos_na_janela": len(projetos), "sem_autor_deputado": sem_autor}
    return por_nome


def coletar(args, cli=None):
    rel = {"casa": CASA, "inicio": agora()}
    prazo = Prazo(args.minutos)
    cache = Path(args.cache) if args.cache else RAIZ / "dados" / "indices" / "assembleias" / "cache" / "rj"
    cli = cli or Cliente(HOST, cache, prazo)
    so = set(args.so.split(","))
    try:
        cli.iniciar()
    except (Bloqueio, ErroFonte) as e:
        rel["bloqueios"] = {"robots": f"{agora()}: {e}"}
        return None, rel, {}
    rel["robots"] = cli.robots_estado
    por_nome, fontes, regras = {}, {}, {}
    if "presenca" in so:
        r = no_prazo(rel, "presenca", coletar_presenca, cli, args.desde, args.ate, rel)
        if r and r[0]:
            for k, v in r[0].items():
                somar(por_nome.setdefault(k, {}), v)
            fontes["presenca"] = r[1]
            regras["presenca"] = ("soma dos documentos mensais 'Presenças no mês de X': sessões = TOTAL DE SESSÕES "
                                  "DELIBERATIVAS do mês, falta = coluna FALTAS, presente = sessões − faltas (derivado). "
                                  "A ALERJ não separa falta justificada, e quem assumiu ou se licenciou no meio do mês "
                                  "aparece com o total do mês (a fonte não dá o denominador individual).")
    if "autoria" in so:
        pn = no_prazo(rel, "autoria", coletar_autoria, cli, args.desde, args.ate, rel)
        if pn:
            for k, v in pn.items():
                somar(por_nome.setdefault(k, {}), v)
            fontes["autoria"] = URL_PL_LISTA.format(ini=1)
            regras["autoria"] = ("projetos de lei (base scpro2327, legislatura 2023-2027) com data na janela; autor = cada "
                                 "'Deputado(a) X' do campo Autor(es); primeiro_autor = o primeiro. Só PL: indicações, "
                                 "requerimentos e outros tipos ficam em outras bases não lidas.")
    mapa = carregar_mapa(args.mapa)
    pessoas, sem = distribuir(por_nome, mapa)
    proposta = propor_mapa(list(por_nome), carregar_cadastro(UF, args.cadastro))
    rel.update({"requisicoes": cli.requisicoes, "do_cache": cli.do_cache, "fim": agora(),
                "casamento": {"nomes_na_fonte": len(por_nome), "casados_pelo_mapa": len(por_nome) - len(sem),
                              "proposta_unica": sum(1 for v in proposta.values() if v["id"])}})
    idx = montar_indice(CASA, NOME_CASA, args.desde, args.ate, fontes, regras, [], pessoas, sem,
                        {"nao_coletado": {"votos": "NÃO ACHADO como dado oficial próprio", "relatoria": "NÃO ACHADO"},
                         "casamento": "a fonte publica só o nome; casado apenas pelo mapa conferido (--mapa)",
                         "relatorio": rel})
    return idx, rel, proposta


def main(argv=None):
    args = argumentos(__doc__.splitlines()[0], INDICES).parse_args(argv)
    idx, rel, proposta = coletar(args)
    fora = RAIZ / "dados" / "indices" / "assembleias"
    gravar_json(fora / f"{CASA}-relatorio.json", rel)
    if idx is None:
        print(json.dumps(rel, ensure_ascii=False, indent=1))
        return 2
    gravar_json(fora / f"{CASA}-mapa-proposto.json", proposta)
    gravar_json(Path(args.saida) if args.saida else RAIZ / "dados" / "indices" / f"{CASA}.json", idx)
    print(json.dumps({k: rel.get(k) for k in ("presenca", "autoria", "casamento", "bloqueios", "erros", "incompleto")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
