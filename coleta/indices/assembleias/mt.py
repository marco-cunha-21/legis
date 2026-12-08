#!/usr/bin/env python3
"""Autoria e relatoria na ALMT (Mato Grosso), no formato dos índices de pessoa.

    python3 coleta/indices/assembleias/mt.py --minutos 120            # lê páginas de proposição (retomável)
    python3 coleta/indices/assembleias/mt.py --sem-rede               # refaz o índice só com o cache

Fonte (lida da página em 12/11/2026, sem cópia do arquivo): página pública de cada proposição,
https://www.al.mt.gov.br/proposicao/cpdoc/<id>/visualizar. Ela traz a linha de identificação com o autor
("Projeto de lei nº 1/2026 Dep. <nome> - Protocolo nº 1/2026 - Processo nº 1/2026") e o bloco
"Tramitação", uma linha por evento, com o órgão e o relator ("06/02/2026 - Comissão de Trabalho, Administração e
Serviço Público [Parecer]", "dd/mm/aaaa - Relator: Dep. <nome>").

Por que por id e não pela lista: o robots.txt da ALMT proíbe para todos os robôs "/proposicao?" (a lista paginada e
os filtros) e permite "/proposicao/" e "/proposicao/cpdoc/<id>/visualizar". O coletor lê a primeira página da lista
(sem parâmetro) para ter um id de partida. Essa página não vem em ordem de data (mostra os "nº 1/2026" de cada tipo),
então o coletor sobe a partir do maior id conhecido até achar 300 ids seguidos inexistentes, e depois desce, id a id,
um pedido por vez. É lento de propósito: da ordem de milhares de ids por ano; cada execução respeita --minutos e
continua de onde parou.
A API da casa (api.al.mt.gov.br) tem esses dados estruturados, mas exige OAuth com credencial dada pela ALMT: pedir.

Casamento: autor e relator vêm como "Dep. <nome>". O coletor procura no HTML um link para
/parlamento/deputados/<n> com esse nome (id oficial = segunda chave, casa com o `u` do cadastro). O HTML da página
não foi amostrado (a leitura devolveu só o texto); sem esse link, a contagem vai para `sem_cadastro` e o par nome -> id do
cadastro, quando único, vai em `candidatos_cadastro`.

Educação: robots lido antes e respeitado, Crawl-delay, um pedido por vez (padrão: 1 a cada 3 s), User-Agent
do projeto (legis/rede.py), TLS verificado, bloqueio encerra a coleta.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.documentos import *  # noqa: E402,F403  (cliente, PDF, cadastro e casamento comuns)

CASA = "al-mt"
UF = "MT"
NOME_CASA = "Assembleia Legislativa do Estado de Mato Grosso"
LISTA = "https://www.al.mt.gov.br/proposicao/"
PAGINA = "https://www.al.mt.gov.br/proposicao/cpdoc/{id}/visualizar"
PARAR_APOS_ANTIGOS = 400      # ids seguidos lidos com primeira data antes da janela
PARAR_APOS_404 = 1500         # ids seguidos inexistentes
SUBIR_ATE_404 = 300           # acima do maior id visto: sobe até tantos ids seguidos inexistentes
_IDENT = re.compile(r"^(?P<tipo>[A-ZÀ-Úa-zà-ú][A-Za-zÀ-ú ]+?)\s+n[º°o.]*\s*(?P<num>\d+)\s*/\s*(?P<ano>\d{4})\s+"
                    r"(?P<resto>.+)$")
_EVENTO = re.compile(r"^(\d{2})/(\d{2})/(\d{4})\s*-\s*(.+)$")
_ORGAO = re.compile(r"^(Comiss[ãa]o\b.+?|Mesa Diretora|Plen[áa]rio)(?:\s*\[Parecer\])?$", re.I)


def ids_da_lista(html_txt):
    return sorted({int(x) for x in re.findall(r"/proposicao/cpdoc/(\d+)/visualizar", html_txt)})


def links_deputados(html_txt):
    """nome normalizado -> id do perfil, dos links <a href=".../parlamento/deputados/<n>...">nome</a>."""
    out = {}
    for n, txt in re.findall(r'(?is)<a\b[^>]*?href="[^"]*/parlamento/deputados/(\d+)[^"]*"'
                            r'(?:[^>"\']|"[^"]*"|\'[^\']*\')*>(.*?)</a>', html_txt):
        nome = norm(limpar_nome(sem_tags(txt)))
        if nome:
            out[nome] = n
    return out


def separar_autores(resto):
    """'Dep. A - Protocolo nº ...' -> (['A'], None); 'Mensagem nº 6/2026 - ...' -> ([], 'Mensagem nº 6/2026')."""
    autoria = re.split(r"\s+-\s+(?:Protocolo|Processo)\b", resto)[0].strip()
    if not re.match(r"Dep(?:utad[oa])?\.?\s", autoria, re.I):
        return [], autoria or None
    partes = re.split(r",\s*|\s+e\s+(?=Dep)", autoria)
    return [limpar_nome(p) for p in partes if limpar_nome(p)], None


def ler_proposicao(html_txt):
    linhas = html_para_linhas(html_txt)
    ident = None
    for ln in linhas:
        m = _IDENT.match(ln)
        if m and re.search(r"Protocolo|Processo|Dep\.|Mensagem|Lideran", m.group("resto")):
            ident = m
            break
    if not ident:
        return None
    autores, outro = separar_autores(ident.group("resto"))
    try:
        i = next(k for k, ln in enumerate(linhas) if norm(ln) == "tramitacao")
        tram = linhas[i + 1:]
    except StopIteration:
        tram = []
    eventos, relatorias, orgao = [], [], None
    for ln in tram:
        m = _EVENTO.match(ln)
        if not m:
            continue
        data, texto = f"{m.group(3)}-{m.group(2)}-{m.group(1)}", m.group(4).strip()
        eventos.append(data)
        o = _ORGAO.match(texto)
        if o:
            orgao = re.sub(r"\s*\[?Parecer\]?$", "", o.group(1)).strip()
            continue
        r = re.match(r"Relator(?:a)?\s*:\s*(.+)$", texto, re.I)
        if r:
            relatorias.append({"data": data, "relator": limpar_nome(r.group(1)), "orgao": orgao})
    return {"tipo": ident.group("tipo").strip(), "numero": int(ident.group("num")), "ano": int(ident.group("ano")),
            "autores": autores, "autor_nao_deputado": outro, "primeira_data": min(eventos) if eventos else None,
            "relatorias": relatorias, "deputados_link": links_deputados(html_txt)}


def _sigla(tipo):
    t = norm(tipo)
    tabela = {"projeto de lei": "PL", "projeto de lei complementar": "PLC", "proposta de emenda a constituicao": "PEC",
              "projeto de resolucao": "PR", "projeto de decreto legislativo": "PDL", "indicacao": "IND",
              "requerimento": "REQ", "veto": "VETO"}
    return tabela.get(t) or ("MOC" if t.startswith("mocao") else tipo)


def montar(lidos, cadastro, desde, ate, estado):
    por_u = {}
    for c in cadastro:
        m = re.search(r"/parlamento/deputados/(\d+)", c.get("u") or "")
        if m:
            por_u[m.group(1)] = c["pid"]
    nomes = {}
    for c in cadastro:
        nomes.setdefault(norm(limpar_nome(c["nome"])), []).append(c["pid"])
    pessoas, sem_cad, candidatos = {}, {}, {}

    def alvo(nome, links):
        n = norm(nome)
        pid = por_u.get(links.get(n, ""))
        if pid:
            return pessoas.setdefault(pid, {})
        if len(nomes.get(n, [])) == 1:
            candidatos[nome] = nomes[n][0]
        return sem_cad.setdefault(nome, {})

    na_janela = 0
    for cid, p in sorted(lidos.items(), key=lambda kv: int(kv[0])):
        if not p:
            continue
        prova = PAGINA.format(id=cid)
        data = p["primeira_data"]
        if data and desde.isoformat() <= data <= ate.isoformat():
            na_janela += 1
            for i, nome in enumerate(p["autores"]):
                b = alvo(nome, p["deputados_link"]).setdefault("autoria", {"total": 0, "primeiro_autor": 0,
                                                                            "por_tipo": {}, "ids": []})
                b["total"] += 1
                b["primeiro_autor"] += 1 if i == 0 else 0
                s = _sigla(p["tipo"])
                b["por_tipo"][s] = b["por_tipo"].get(s, 0) + 1
                b["ids"].append(prova)
        for r in p["relatorias"]:
            if not (desde.isoformat() <= r["data"] <= ate.isoformat()):
                continue
            b = alvo(r["relator"], p["deputados_link"]).setdefault("relatoria", {"total": 0, "por_orgao": {},
                                                                                 "ids": []})
            b["total"] += 1
            o = r["orgao"] or "órgão não identificado"
            b["por_orgao"][o] = b["por_orgao"].get(o, 0) + 1
            b["ids"].append(prova)
    return {
        "casa": CASA, "nome_casa": NOME_CASA, "gerado_em": agora_utc(),
        "janela": {"desde": desde.isoformat(), "ate": ate.isoformat()},
        "fontes": {"autoria": PAGINA.format(id="<id>"), "relatoria": PAGINA.format(id="<id>")},
        "regras": {
            "autoria": ("proposição cuja primeira data de tramitação cai na janela; autor = cada 'Dep. <nome>' da "
                        "linha de identificação, na ordem; primeiro_autor = o primeiro; Mensagem, Lideranças e "
                        "outros autores que não são deputado não entram"),
            "relatoria": ("cada linha 'Relator: Dep. <nome>' da tramitação com data na janela; órgão = a última "
                          "linha 'Comissão ...' antes dela"),
        },
        "nao_publicado": ["votos"],
        "nao_publicado_motivo": {"votos": "a ALMT vota simbolicamente quase tudo; o voto por deputado não aparece "
                                          "nas páginas lidas nem na documentação da API (recurso proposicao-votada)"},
        "nao_coletado": ["presenca"],
        "nao_coletado_motivo": {"presenca": "não achada em página aberta; a API com OAuth tem 'sessão plenária'"},
        "pessoas": pessoas, "sem_cadastro": sem_cad, "candidatos_cadastro": candidatos,
        "coleta": dict(estado, ids_lidos=sum(1 for v in lidos.values() if v is not None),
                       proposicoes_na_janela=na_janela),
    }


def main(argv=None):
    p = argumentos_comuns(argparse.ArgumentParser(description=__doc__.split("\n")[0]), CASA)
    p.add_argument("--id-min", type=int, default=None, help="não descer abaixo deste id")
    a = p.parse_args(argv)
    desde, ate = dt.date.fromisoformat(a.desde), dt.date.fromisoformat(a.ate)
    cli = Cliente(a.cache, a.minutos, a.espera)
    est_arq, lid_arq = Path(a.cache) / "estado.json", Path(a.cache) / "lidos.json"
    st = json.loads(est_arq.read_text()) if est_arq.exists() else {"teto": None, "proximo": None, "fim": False}
    lidos = json.loads(lid_arq.read_text()) if lid_arq.exists() else {}
    estado = {"completa": False, "bloqueio": None}

    def ler(cid, renovar=False):
        try:
            arq = cli.baixar(PAGINA.format(id=cid), ".html", renovar=renovar)
        except NaoAchado:
            lidos[str(cid)] = None
            return None
        r = ler_proposicao(arq.read_text("utf-8", "replace"))
        lidos[str(cid)] = r
        return r

    if not a.sem_rede:
        try:
            topo = max(ids_da_lista(cli.baixar(LISTA, ".html", renovar=True).read_text("utf-8", "replace")) or [0])
            if st["teto"] is None:
                st.update(teto=topo, proximo=topo)
            # sobe a partir do maior id conhecido: a lista não está em ordem de data, e há ids novos a cada dia
            cid, vazios = max(topo, st["teto"]) + 1, 0
            while vazios < SUBIR_ATE_404:
                r = lidos[str(cid)] if lidos.get(str(cid)) is not None else ler(cid, renovar=True)
                vazios = vazios + 1 if r is None else 0
                if r is not None:
                    st["teto"] = max(st["teto"], cid)
                cid += 1
            gravar_json(lid_arq, lidos)
            gravar_json(est_arq, st)
            antigos = seguidos_404 = 0
            cid = st["proximo"]
            while not st["fim"] and cid > (a.id_min or 0):
                r = lidos.get(str(cid)) if str(cid) in lidos else ler(cid)
                if r is None:
                    seguidos_404 += 1
                else:
                    seguidos_404 = 0
                    antigos = antigos + 1 if (r["primeira_data"] or "9999") < desde.isoformat() else 0
                if antigos >= PARAR_APOS_ANTIGOS or seguidos_404 >= PARAR_APOS_404:
                    st["fim"] = True
                cid -= 1
                st["proximo"] = cid
                if cid % 50 == 0:
                    gravar_json(lid_arq, lidos)
                    gravar_json(est_arq, st)
            estado["completa"] = st["fim"] or cid <= (a.id_min or 0)
        except PrazoEsgotado:
            cli.log(f"prazo esgotado no id {st['proximo']}: rode de novo para continuar")
        except Bloqueio as e:
            estado["bloqueio"] = f"{e} ({agora_utc()})"
            cli.log(f"BLOQUEADO: {e}")
        gravar_json(lid_arq, lidos)
        gravar_json(est_arq, st)
    estado["pedidos"] = cli.pedidos
    estado["proximo_id"] = st["proximo"]
    # o índice sai sempre do HTML em disco (relido), não do resumo guardado: conserto de parser vale para tudo
    relidos = {}
    for cid in lidos:
        arq = cli.arquivo(PAGINA.format(id=cid), ".html")
        relidos[cid] = ler_proposicao(arq.read_text("utf-8", "replace")) if arq.exists() else None
    indice = montar(relidos, carregar_cadastro(UF, a.cadastro), desde, ate, estado)
    gravar_json(a.saida, indice)
    print(json.dumps(indice["coleta"], ensure_ascii=False))
    return 0 if not estado["bloqueio"] else 2


if __name__ == "__main__":
    sys.exit(main())
