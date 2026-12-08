#!/usr/bin/env python3
"""Deputados em exercício da ALMG (MG) pela API de dados abertos, e sondagem dos demais índices.

Só biblioteca padrão.

    python3 coleta/indices/assembleias/mg.py --minutos 20

O robots.txt de dadosabertos.almg.gov.br barrou a leitura automática dos dados (registrado, não contornado). Só as
páginas de ajuda abriram: por isso só o cadastro vira índice, no formato de coleta/cadastros/atualizar.py:
{"list": [{"id", "nome", "partido"}]}. Para autoria, presença e votos, o coletor sonda os recursos documentados nas
ajudas (ws/deputados, ws/proposicoes, ws/plenario): respeita o robots.txt para o nosso agente, guarda a resposta no
cache e registra só a estrutura (chaves e tamanhos, nunca valores) em dados/indices/assembleias/al-mg-relatorio.json.
Nenhum número sai de recurso cujo formato não foi lido.

  deputados   api/v2/deputados/em_exercicio?formato=json                    verificado em 11/11 (77)
  autoria     ws/deputados/proposicoes/sumario?ini=&fim=  (quantitativo por deputado)  catálogo -> sondagem
              ws/proposicoes/pesquisa/direcionada?ini=&fim=&p=&tp=            catálogo -> sondagem
  presença    ws/plenario/reunioes/pesquisa?ini=&fim=  (a ajuda não cita presença)     catálogo -> sondagem
  votos       não documentado em nenhuma ajuda                                não achado
  relatoria   não documentado                                                 não achado
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.paginas import *  # noqa: E402,F403  (cliente, texto, cadastro e saída comuns)

CASA, UF, NOME_CASA = "al-mg", "MG", "Assembleia Legislativa do Estado de Minas Gerais"
HOST = "dadosabertos.almg.gov.br"
URL_DEPUTADOS = f"https://{HOST}/api/v2/deputados/em_exercicio?formato=json"
INDICES = ("deputados", "sondagem")


def sondas(desde, ate):
    ini, fim = desde.replace("-", ""), ate.replace("-", "")
    caminhos = [
        ("autoria_sumario", f"/api/v2/deputados/proposicoes/sumario?ini={ini}&fim={fim}&formato=json"),
        ("autoria_sumario_ws", f"/ws/deputados/proposicoes/sumario?ini={ini}&fim={fim}&formato=json"),
        ("proposicoes_pesquisa", f"/api/v2/proposicoes/pesquisa/direcionada?ini={ini}&fim={fim}&tp=20&p=1&formato=json"),
        ("proposicoes_pesquisa_ws", f"/ws/proposicoes/pesquisa/direcionada?ini={ini}&fim={fim}&tp=20&p=1&formato=json"),
        ("plenario_reunioes", f"/api/v2/plenario/reunioes/pesquisa?ini={ini}&fim={fim}&tp=20&p=1&formato=json"),
        ("plenario_reunioes_ws", f"/ws/plenario/reunioes/pesquisa?ini={ini}&fim={fim}&tp=20&p=1&formato=json"),
        ("plenario_tipos_ws", "/ws/plenario/reunioes/tipos?formato=json"),
    ]
    return [(n, f"https://{HOST}{c}") for n, c in caminhos]


def estrutura(x, prof=0):
    """Esqueleto de um JSON: chaves, tipos e tamanhos, sem nenhum valor (nada de dado pessoal no relatório)."""
    if prof > 4:
        return "..."
    if isinstance(x, dict):
        return {k: estrutura(v, prof + 1) for k, v in list(x.items())[:40]}
    if isinstance(x, list):
        return [f"lista[{len(x)}]", estrutura(x[0], prof + 1)] if x else "lista[0]"
    return type(x).__name__


def parse_deputados(corpo):
    j = json.loads(corpo)
    lista = j.get("list") if isinstance(j, dict) else None
    if not isinstance(lista, list) or not lista or not all("id" in d and "nome" in d for d in lista):
        raise ErroFonte("em_exercicio sem {'list': [{'id','nome'}]}: formato mudou")
    return [{"id": str(d["id"]), "nome": d["nome"], "partido": d.get("partido")} for d in lista]


def coletar(args, cli=None):
    rel = {"casa": CASA, "inicio": agora()}
    prazo = Prazo(args.minutos)
    cache = Path(args.cache) if args.cache else RAIZ / "dados" / "indices" / "assembleias" / "cache" / "mg"
    cli = cli or Cliente(HOST, cache, prazo)
    try:
        cli.iniciar()
    except (Bloqueio, ErroFonte) as e:
        rel["bloqueios"] = {"robots": f"{agora()}: {e}"}
        return None, rel
    rel["robots"] = cli.robots_estado
    deps = no_prazo(rel, "deputados", lambda: parse_deputados(cli.get(URL_DEPUTADOS, "application/json", max_idade_h=20)))
    if not deps:
        return None, rel
    rel["deputados"] = {"em_exercicio": len(deps)}
    if "sondagem" in set(args.so.split(",")):
        rel["sondagem"] = {}
        for nome, url in sondas(args.desde, args.ate):
            r = {"url": url, "robots_permite": cli.pode(url)}
            if r["robots_permite"]:
                try:
                    corpo = cli.get(url, "application/json", max_idade_h=24)
                    r["bytes"] = len(corpo)
                    try:
                        r["estrutura"] = estrutura(json.loads(corpo))
                    except ValueError:
                        r["estrutura"] = f"não é JSON: começa com {corpo[:40]!r}"
                except PrazoEsgotado as e:
                    rel.setdefault("incompleto", {})["sondagem"] = str(e)
                    break
                except ErroFonte as e:
                    r["erro"] = str(e)[:300]
            rel["sondagem"][nome] = r
    rel.update({"requisicoes": cli.requisicoes, "do_cache": cli.do_cache, "fim": agora()})
    pessoas = {d["id"]: {} for d in deps}
    idx = montar_indice(CASA, NOME_CASA, args.desde, args.ate, {"deputados": URL_DEPUTADOS}, {},
                        [], pessoas, None,
                        {"nao_coletado": {"autoria": "formato não lido (CATÁLOGO); ver sondagem no relatório",
                                          "presenca": "a ajuda do ws/plenario não descreve presença; ver sondagem",
                                          "votos": "NÃO ACHADO na documentação de dados abertos",
                                          "relatoria": "NÃO ACHADO na documentação de dados abertos"},
                         "cadastro_fonte": deps, "relatorio": rel})
    return idx, rel


def main(argv=None):
    args = argumentos(__doc__.splitlines()[0], INDICES).parse_args(argv)
    idx, rel = coletar(args)
    gravar_json(RAIZ / "dados" / "indices" / "assembleias" / f"{CASA}-relatorio.json", rel)
    if idx is None:
        print(json.dumps(rel, ensure_ascii=False, indent=1))
        return 2
    gravar_json(Path(args.saida) if args.saida else RAIZ / "dados" / "indices" / f"{CASA}.json", idx)
    print(json.dumps({k: rel.get(k) for k in ("deputados", "bloqueios", "erros", "incompleto")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
