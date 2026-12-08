#!/usr/bin/env python3
"""Presença em plenário, autoria e relatoria da ALESC (SC) pelo portal e-Legis, no formato dos índices de pessoa.

Só biblioteca padrão. Retomável: cada página de sessão e de proposição fica no cache; a lista é relida a cada
execução até passar da janela. Roda pela rotina de coleta/indices/assembleias/rodar.sh.

    python3 coleta/indices/assembleias/sc.py --minutos 120 [--desde 2023-02-01] [--so presenca,autoria,relatoria]
                                       [--mapa dados/indices/assembleias/al-sc-mapa.json]

Fontes (portalelegis.alesc.sc.gov.br, HTML; lidas da página em 12/11/2026, sem cópia do arquivo):
  presença   /sessoes-plenarias?page=N  ->  /sessoes-plenarias/<código>/presenca        verificado
             107ª Sessão Ordinária, 11/11/2026: 40 nomes, 27 "Presente", 13 "Ausência justificada"
  autoria    /proposicoes/processo-legislativo?page=N  ->  /proposicoes/<código> ("Autoria")   verificado
             um PL de 2026: "Entrada" com a data, "Autoria" com o nome do deputado
  relatoria  /proposicoes/<código>/comissoes-tramitar ("Relatoria | Parlamentar | Distribuído | Concluído") verificado
             o mesmo PL: comissão, nome do relator, data de distribuição -> data de conclusão
  votos      ata da sessão em PDF (voto por deputado em texto corrido)               verificado em 11/11, sem coletor
A fonte publica só o nome do deputado (sem partido nem id). Nome sozinho não casa: tudo vai para `sem_cadastro`, e
o coletor grava a proposta de casamento em dados/indices/assembleias/al-sc-mapa-proposto.json para uma pessoa
conferir. Com --mapa (conferido), os blocos passam para `pessoas`.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.paginas import *  # noqa: E402,F403  (cliente, texto, cadastro e saída comuns)

CASA, UF, NOME_CASA = "al-sc", "SC", "Assembleia Legislativa do Estado de Santa Catarina"
HOST = "portalelegis.alesc.sc.gov.br"
BASE = f"https://{HOST}"
INDICES = ("presenca", "autoria", "relatoria")
DELIBERATIVAS = {"ORDINARIA", "EXTRAORDINARIA"}
STATUS = {"PRESENTE": "presente", "AUSENCIA JUSTIFICADA": "justificada", "AUSENTE": "falta",
          "FALTA": "falta", "FALTA JUSTIFICADA": "justificada"}
RELATORIA_TIPOS = {"PL", "PLC", "PEC", "PDL", "PRS", "MSV"}
MAX_PAGINAS = 4000


def _chave(s):
    return normalizar_nome(s)


def _entradas(html_, padrao):
    """Divide uma lista em entradas pelo código do link. Devolve [(código, texto da entrada)] na ordem da página."""
    pos = [(m.group(1), m.start(), m.end()) for m in re.finditer(padrao, html_)]
    out, vistos, ini = [], {}, 0
    for i, (cod, a, b) in enumerate(pos):
        if cod in vistos:
            continue
        ult = max(e for c, _, e in pos if c == cod)
        vistos[cod] = True
        out.append((cod, texto(html_[ini:ult])))
        ini = ult
    return out


# ------------------------------------------------------------------------------------------------ presença
def parse_lista_sessoes(html_):
    out = []
    for cod, t in _entradas(html_, r'/sessoes-plenarias/([A-Za-z0-9]{4,8})/(?:expediente|ordem-do-dia|comunicado|presenca|ata|pronunciamentos)'):
        ms = list(re.finditer(r"(\d+)\s*ª\s*Sess[aã]o\s+(Ordin[aá]ria|Extraordin[aá]ria|Especial|Solene)", t))
        m = ms[-1] if ms else None
        datas = re.findall(r"\d{2}/\d{2}/\d{4}", t)
        out.append({"codigo": cod, "numero": m.group(1) if m else None,
                    "tipo": normalizar_nome(m.group(2)) if m else None,
                    "data": data_br(datas[-1]) if datas else None, "realizada": "Realizada" in t})
    return out


def parse_presenca(html_):
    """Tabela de duas colunas (nome, situação). Devolve ([{nome, status}], [situações desconhecidas])."""
    regs, estranhos = [], []
    for cel in linhas_tabela(html_):
        if len(cel) < 2 or not cel[0] or not cel[1]:
            continue
        st = normalizar_nome(cel[1])
        if st in STATUS:
            regs.append({"nome": cel[0], "status": STATUS[st]})
        elif re.search(r"PRESEN|AUSEN|FALTA|LICEN|MISS", st):
            estranhos.append(cel[1])
    return regs, sorted(set(estranhos))


def coletar_presenca(cli, desde, ate, rel):
    por_nome, sem_lista, quarentena, prova, com_lista = {}, [], [], None, 0
    sessoes = []
    for pagina in range(1, MAX_PAGINAS):
        lista = parse_lista_sessoes(pagina_seguinte(cli, f"{BASE}/sessoes-plenarias?page={pagina}", pagina, fresco=pagina <= 3))
        if not lista:
            break
        sessoes += [s for s in lista if s["data"] and desde <= s["data"] <= ate]
        if all(s["data"] and s["data"] < desde for s in lista):
            break
    rel["presenca_lista"] = {"sessoes_na_janela": len(sessoes)}
    for s in sessoes:
        if s["tipo"] not in DELIBERATIVAS or not s["realizada"]:
            continue
        url = f"{BASE}/sessoes-plenarias/{s['codigo']}/presenca"
        regs, estranhos = parse_presenca(decodificar(cli.get(url, "text/html")))
        if estranhos:
            quarentena.append({"sessao": url, "situacoes_desconhecidas": estranhos})
            continue
        if not regs:
            sem_lista.append(url)
            continue
        prova = prova or url
        com_lista += 1
        for r in regs:
            b = por_nome.setdefault(r["nome"], {}).setdefault("presenca", {"sessoes": 0, "presente": 0, "falta": 0,
                                                                            "justificada": 0})
            b["sessoes"] += 1
            b[r["status"]] += 1
            b.setdefault("prova", url)
    rel["presenca"] = {"sessoes_com_lista": com_lista, "sessoes_sem_lista": len(sem_lista),
                       "quarentena": quarentena[:50]}
    return por_nome, len(sem_lista), prova


# ------------------------------------------------------------------------------------------------ autoria / relatoria
def parse_lista_proposicoes(html_):
    out = []
    for cod, t in _entradas(html_, r'/proposicoes/([A-Za-z0-9]{4,8})(?:/documentos)?"'):
        num = re.findall(r"\b([A-Z]{2,5})\.?/(\d{3,5})/(\d{4})\b", t)
        datas = re.findall(r"\d{2}/\d{2}/\d{4}", t)
        out.append({"codigo": cod, "tipo": num[-1][0] if num else None,
                    "numero": f"{num[-1][0]}/{num[-1][1]}/{num[-1][2]}" if num else None,
                    "entrada": data_br(datas[-1]) if datas else None})
    return out


def parse_detalhe(html_):
    """Página da proposição -> {entrada, autores[]} a partir da tabela de rótulos ('Entrada', 'Autoria')."""
    campos = {}
    for cel in linhas_tabela(html_):
        if len(cel) >= 2 and cel[0]:
            campos.setdefault(normalizar_nome(cel[0]), cel[1])
    aut = campos.get("AUTORIA", "")
    partes = [p.strip() for p in re.split(r"\s*(?:,|;|\be\b)\s*(?=Deputad[oa])", aut) if p.strip()]
    return {"entrada": data_br(campos.get("ENTRADA", "")), "autoria_texto": aut,
            "autores": [re.sub(r"^Deputad[oa]s?\s+", "", p).strip() for p in partes if re.match(r"Deputad[oa]", p)]}


def parse_relatorias(html_):
    """comissoes-tramitar -> [{comissao, relator, distribuido, concluido}]."""
    out = []
    pedacos = re.split(r"(?i)(?=<table\b)", html_)
    for i in range(1, len(pedacos)):
        antes = texto(pedacos[i - 1][-3000:])
        com = re.findall(r"(Comiss[aã]o\s+(?:de|da|do)\s+[A-ZÀ-Ýa-zà-ý ,]+?)(?=\s+Relatoria|\s*$)", antes)
        tabela = pedacos[i].split("</table>")[0]
        for cel in linhas_tabela(tabela + "</table>"):
            datas = [data_br(c) for c in cel[1:] if data_br(c)]
            if cel and cel[0] and datas and not re.search(r"(?i)parlamentar|relatoria", cel[0]):
                out.append({"comissao": com[-1].strip() if com else None, "relator": cel[0],
                            "distribuido": datas[0], "concluido": datas[1] if len(datas) > 1 else None})
    return out


def coletar_proposicoes(cli, desde, ate, so, rel):
    props = []
    for pagina in range(1, MAX_PAGINAS):
        lista = parse_lista_proposicoes(pagina_seguinte(cli, f"{BASE}/proposicoes/processo-legislativo?page={pagina}",
                                                        pagina, fresco=pagina <= 3))
        if not lista:
            break
        props += [p for p in lista if p["entrada"] and desde <= p["entrada"] <= ate]
        if all(p["entrada"] and p["entrada"] < desde for p in lista):
            break
    rel["proposicoes_na_janela"] = len(props)
    por_nome, feitas = {}, 0
    for p in props:
        url = f"{BASE}/proposicoes/{p['codigo']}"
        if "autoria" in so:
            d = parse_detalhe(decodificar(cli.get(url, "text/html")))
            for i, a in enumerate(d["autores"]):
                b = por_nome.setdefault(a, {}).setdefault("autoria", {"total": 0, "primeiro_autor": 0, "por_tipo": {}, "ids": []})
                b["total"] += 1
                b["primeiro_autor"] += 1 if i == 0 else 0
                b["por_tipo"][p["tipo"] or "?"] = b["por_tipo"].get(p["tipo"] or "?", 0) + 1
                b["ids"].append(p["numero"] or p["codigo"])
        if "relatoria" in so and (p["tipo"] or "") in RELATORIA_TIPOS:
            for r in parse_relatorias(decodificar(cli.get(url + "/comissoes-tramitar", "text/html"))):
                if not (desde <= (r["distribuido"] or "") <= ate):
                    continue
                b = por_nome.setdefault(r["relator"], {}).setdefault("relatoria", {"total": 0, "por_orgao": {}, "ids": []})
                b["total"] += 1
                org = r["comissao"] or "?"
                b["por_orgao"][org] = b["por_orgao"].get(org, 0) + 1
                b["ids"].append(p["numero"] or p["codigo"])
        feitas += 1
    rel["proposicoes_lidas"] = feitas
    return por_nome


def coletar(args, cli=None):
    rel = {"casa": CASA, "inicio": agora()}
    prazo = Prazo(args.minutos)
    cache = Path(args.cache) if args.cache else RAIZ / "dados" / "indices" / "assembleias" / "cache" / "sc"
    cli = cli or Cliente(HOST, cache, prazo)
    so = set(args.so.split(","))
    try:
        cli.iniciar()
    except (Bloqueio, ErroFonte) as e:
        rel["bloqueios"] = {"robots": f"{agora()}: {e}"}
        return None, rel, {}
    rel["robots"] = cli.robots_estado
    por_nome, fontes, regras, extras = {}, {}, {}, {}
    if "presenca" in so:
        r = no_prazo(rel, "presenca", coletar_presenca, cli, args.desde, args.ate, rel)
        if r:
            pn, n_sem, prova = r
            for k, v in pn.items():
                somar(por_nome.setdefault(k, {}), v)
            fontes["presenca"] = prova or f"{BASE}/sessoes-plenarias"
            regras["presenca"] = ("sessões ordinárias e extraordinárias realizadas com lista publicada na aba Presença; "
                                  "'Presente' = presente, 'Ausência justificada' = justificada, 'Ausente' = falta. "
                                  "Especiais e solenes ficam fora.")
            extras["sessoes_sem_lista"] = n_sem
    if so & {"autoria", "relatoria"}:
        pn = no_prazo(rel, "proposicoes", coletar_proposicoes, cli, args.desde, args.ate, so, rel)
        if pn:
            for k, v in pn.items():
                somar(por_nome.setdefault(k, {}), v)
            if "autoria" in so:
                fontes["autoria"] = f"{BASE}/proposicoes/processo-legislativo"
                regras["autoria"] = ("proposições com 'Entrada' na janela; autor = cada 'Deputado(a) X' do campo Autoria, "
                                     "primeiro_autor = o primeiro listado. Tipo pela sigla do número (PL, PLC, PEC...).")
            if "relatoria" in so:
                fontes["relatoria"] = f"{BASE}/proposicoes/processo-legislativo"
                regras["relatoria"] = ("relatoria distribuída na janela (data 'Distribuído') na aba Comissões a tramitar, "
                                       f"para os tipos {sorted(RELATORIA_TIPOS)}.")
    mapa = carregar_mapa(args.mapa)
    pessoas, sem = distribuir(por_nome, mapa)
    proposta = propor_mapa(list(por_nome), carregar_cadastro(UF, args.cadastro))
    rel.update({"requisicoes": cli.requisicoes, "do_cache": cli.do_cache, "fim": agora(),
                "casamento": {"nomes_na_fonte": len(por_nome), "casados_pelo_mapa": len(por_nome) - len(sem),
                              "proposta_unica": sum(1 for v in proposta.values() if v["id"])}})
    extras["casamento"] = ("a fonte publica só o nome; casado apenas pelo mapa conferido (--mapa). Proposta para "
                           "conferência em dados/indices/assembleias/al-sc-mapa-proposto.json")
    extras["relatorio"] = rel
    idx = montar_indice(CASA, NOME_CASA, args.desde, args.ate, fontes, regras, [], pessoas, sem, extras)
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
    print(json.dumps({k: rel.get(k) for k in ("presenca", "proposicoes_lidas", "casamento", "bloqueios", "erros", "incompleto")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
