#!/usr/bin/env python3
"""Presença em plenário da ALBA (BA) pela página "Frequência da sessão", no formato dos índices de pessoa.

Só biblioteca padrão. Retomável (cache por URL). Roda pela rotina de coleta/indices/assembleias/rodar.sh.

    python3 coleta/indices/assembleias/ba.py --minutos 60 [--desde 2023-02-01] [--mapa dados/indices/assembleias/al-ba-mapa.json]

Fontes (www.al.ba.gov.br, HTML; lidas da página em 12/11/2026, sem cópia do arquivo):
  presença  /atividade-legislativa/sessoes-plenarias?&page=N&size=20 (N começa em 0)
            -> /atividade-legislativa/frequencia-sessao/<id>                    verificado
            uma linha por deputado, com a presença escrita "Sim", "Não" ou "Licenciado".
            A própria página avisa que, desde 01/08/2025, as sessões passaram para
            albalegis.nopapercloud.com.br (SPL), que não abriu na leitura. O coletor só sonda esse host (robots e
            página de sessões) e registra o resultado; não grava presença dele.
  autoria   /atividade-legislativa/proposicoes: a lista não mostra autor (só filtro por deputado) e cobre o
            sistema até 19/01/2021                                              catálogo, sem coletor
  votos     não achado (as notas taquigráficas citam "votação nominal" sem lista por deputado na amostra)
  relatoria não achado
A fonte publica só o nome: nada casa sem o mapa conferido por uma pessoa (--mapa); a proposta de mapa vai para
al-ba-mapa-proposto.json.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.paginas import *  # noqa: E402,F403  (cliente, texto, cadastro e saída comuns)

CASA, UF, NOME_CASA = "al-ba", "BA", "Assembleia Legislativa do Estado da Bahia"
HOST = "www.al.ba.gov.br"
BASE = f"https://{HOST}"
URL_SESSOES = f"{BASE}/atividade-legislativa/sessoes-plenarias?&page={{p}}&size=20"
HOST_SPL = "albalegis.nopapercloud.com.br"
INDICES = ("presenca", "sondagem")
DELIBERATIVAS = {"ORDINARIA", "EXTRAORDINARIA"}
STATUS = {"SIM": "presente", "NAO": "falta", "LICENCIADO": "fora", "LICENCIADA": "fora"}
MAX_PAGINAS = 400


def parse_lista(html_):
    out = []
    for cel_html in re.findall(r"(?is)<tr\b.*?</tr>", html_):
        f = re.search(r'href="([^"]*/frequencia-sessao/(\d+))"', cel_html)
        cel = [texto(c) for c in re.findall(r"(?is)<td\b[^>]*>(.*?)</td>", cel_html)]
        if len(cel) < 3:
            continue
        out.append({"numero": re.sub(r"\D", "", cel[0]) or None, "tipo": normalizar_nome(cel[1]),
                    "data": data_br(cel[2]), "frequencia": f"{BASE}/atividade-legislativa/frequencia-sessao/{f.group(2)}" if f else None})
    return out


def parse_frequencia(html_):
    """Tabela DEPUTADO | PRESENÇA -> ([{nome, status}], [valores desconhecidos], linha da sessão)."""
    t = texto(html_)
    ses = re.search(r"\d+\s*ª\s*Sess[aã]o\s+\w+\s*-\s*\d{2}/\d{2}/\d{4}", t)
    regs, estranhos = [], []
    for cel in linhas_tabela(html_):
        if len(cel) < 2 or not cel[0] or normalizar_nome(cel[0]) == "DEPUTADO":
            continue
        st = normalizar_nome(cel[1])
        if st in STATUS:
            regs.append({"nome": cel[0], "status": STATUS[st]})
        elif st:
            estranhos.append(cel[1])
    return regs, sorted(set(estranhos)), ses.group(0) if ses else None


def coletar_presenca(cli, desde, ate, rel):
    sessoes = []
    for p in range(MAX_PAGINAS):
        lista = parse_lista(pagina_seguinte(cli, URL_SESSOES.format(p=p), p + 1, fresco=p < 2))
        if not lista:
            break
        sessoes += [s for s in lista if s["data"] and desde <= s["data"] <= ate]
        if all(s["data"] and s["data"] < desde for s in lista):
            break
    por_nome, sem_lista, quarentena, prova, com_lista = {}, 0, [], None, 0
    for s in sessoes:
        if s["tipo"] not in DELIBERATIVAS:
            continue
        if not s["frequencia"]:
            sem_lista += 1
            continue
        regs, estranhos, linha = parse_frequencia(decodificar(cli.get(s["frequencia"], "text/html")))
        if estranhos or (linha and data_br(linha) != s["data"]):
            quarentena.append({"url": s["frequencia"], "estranhos": estranhos, "linha": linha, "data_lista": s["data"]})
            continue
        if not regs:
            sem_lista += 1
            continue
        com_lista += 1
        prova = prova or s["frequencia"]
        for r in regs:
            if r["status"] == "fora":
                continue                     # licenciado: fora do exercício nesta sessão
            b = por_nome.setdefault(r["nome"], {}).setdefault("presenca", {"sessoes": 0, "presente": 0, "falta": 0})
            b["sessoes"] += 1
            b[r["status"]] += 1
            b.setdefault("prova", s["frequencia"])
    datas = sorted(s["data"] for s in sessoes)
    rel["presenca"] = {"sessoes_na_janela": len(sessoes), "com_lista": com_lista, "sem_lista": sem_lista,
                       "quarentena": quarentena[:50], "primeira": datas[0] if datas else None,
                       "ultima": datas[-1] if datas else None}
    return por_nome, prova, sem_lista


def sondar_spl(prazo, cache, rel):
    """Só registra se o SPL é alcançável e o que o robots dele diz para o nosso agente. Não coleta."""
    c = Cliente(HOST_SPL, Path(cache) / "spl", prazo)
    r = {"host": HOST_SPL}
    try:
        c.iniciar()
        r["robots"] = c.robots_estado
        for u in (f"https://{HOST_SPL}/spl/sessoes.aspx", f"https://{HOST_SPL}/sessoes.aspx"):
            r[u] = {"robots_permite": c.pode(u)}
            if r[u]["robots_permite"]:
                try:
                    corpo = c.get(u, "text/html", fresco=True)
                    r[u].update({"bytes": len(corpo), "titulo": texto((re.search(rb"(?is)<title>(.*?)</title>", corpo) or [b"", b""])[1].decode("utf-8", "replace"))})
                except ErroFonte as e:
                    r[u]["erro"] = str(e)[:200]
    except (Bloqueio, ErroFonte) as e:
        r["erro"] = f"{agora()}: {e}"[:300]
    rel["sondagem_spl"] = r


def coletar(args, cli=None):
    rel = {"casa": CASA, "inicio": agora()}
    prazo = Prazo(args.minutos)
    cache = Path(args.cache) if args.cache else RAIZ / "dados" / "indices" / "assembleias" / "cache" / "ba"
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
        if r and r[0]:
            por_nome, prova, sem_lista = r
            fontes["presenca"] = prova
            regras["presenca"] = ("sessões ordinárias e extraordinárias com página 'Frequência da sessão'; PRESENÇA 'Sim' = "
                                  "presente, 'Não' = falta (a página não diz se há justificativa), 'Licenciado' fica fora "
                                  "daquela sessão. Cobertura: só até a migração para o SPL (01/08/2025).")
            extras["sessoes_sem_lista"] = sem_lista
    if "sondagem" in so:
        no_prazo(rel, "sondagem_spl", sondar_spl, prazo, cache, rel)
    mapa = carregar_mapa(args.mapa)
    pessoas, sem = distribuir(por_nome, mapa)
    proposta = propor_mapa(list(por_nome), carregar_cadastro(UF, args.cadastro))
    rel.update({"requisicoes": cli.requisicoes, "do_cache": cli.do_cache, "fim": agora(),
                "casamento": {"nomes_na_fonte": len(por_nome), "casados_pelo_mapa": len(por_nome) - len(sem),
                              "proposta_unica": sum(1 for v in proposta.values() if v["id"])}})
    extras.update({"nao_coletado": {"autoria": "lista sem autor; sistema novo não lido", "votos": "NÃO ACHADO",
                                    "relatoria": "NÃO ACHADO",
                                    "presenca_desde_2025-08": f"migrou para {HOST_SPL} (não aberto na coleta)"},
                   "casamento": "a fonte publica só o nome; casado apenas pelo mapa conferido (--mapa)",
                   "relatorio": rel})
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
    print(json.dumps({k: rel.get(k) for k in ("presenca", "sondagem_spl", "casamento", "bloqueios", "erros", "incompleto")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
