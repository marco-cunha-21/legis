#!/usr/bin/env python3
"""Atualiza a fidelidade por ano dentro do federal.json do portal.

Uso: portal/gerador/fidelidade.py --federal dados/portal/federal.json --fid dados/congresso/fidelidade

Lê os arquivos <ano>.json de coleta/fidelidade_camara.py e reescreve, para
cada deputado, `anos[ano] = [partido, votos, com_orient_partido,
alinhados_partido, com_orient_governo, alinhados_governo]`.

Cada voto é comparado com a orientação do partido que a Câmara registra no
próprio voto (o do dia do voto). Quem votou por mais de um partido no ano
ganha também `pp[ano] = [[sigla, votos, com_orient_partido, alinhados_partido,
com_orient_governo, alinhados_governo, primeiro_dia, ultimo_dia], ...]`, uma
linha por partido em ordem de data, cada uma com o próprio denominador. A linha `anos[ano]` continua
sendo a soma das linhas, e o rótulo dela é o partido em que o deputado deu mais
votos no ano (empate: ordem alfabética); a ficha não mostra esse rótulo com
percentual quando há `pp`.

Com --perfil (perfil/camara.json) e --ceap (ceap.json), quem tem ficha de deputado da legislatura atual em perfil e
nenhum voto em plenário (quem ficou fora do exercício a legislatura inteira)
entra também, com `anos` vazio e `sem_voto` = true, para a ficha existir e dizer por quê. O nome vem do arquivo da cota
(nome publicado pela Câmara); sem nome em nenhum dos dois, a pessoa não entra.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

REGRAS = ("votação nominal de plenário; cada voto é comparado com a orientação do partido em que o deputado estava no dia "
          "do voto (o partido registrado no voto), vinda da própria bancada, de bancada conjunta escrita por "
          "extenso (\"PL/PSL\", \"Fdr PT-PCdoB-PV\") ou de bloco escrito inteiro (\"Bl MdbPsdRepPode\") quando toda "
          "parte é partido com voto no ano; bloco com nome cortado vale para os partidos que a Câmara registra como membros do "
          "bloco no dia da votação (lista oficial de blocos parlamentares, com data de adesão e de desligamento de cada "
          "partido; o dia da entrada ou da saída fica de fora, e o nome só é ligado a um bloco quando um único bloco em vigor "
          "contém todos os partidos escritos antes do corte) e, para partido de federação, só quando ele está escrito antes do "
          "corte; nada é casado por semelhança de nome; sigla abreviada da bancada "
          "(\"Republican\", \"Solidaried\", \"Podemos\") casa com a do partido; Liberado não conta; Art. 17 não conta; "
          "orientação Obstrução e voto Não de quem está presente conta como desalinhado, e quem obstrui saindo do "
          "plenário não está no arquivo de votos")
REGRA_LINHAS = ("; quem votou por mais de um partido no ano tem uma linha por partido, cada uma com os votos dados por ele e "
                "o próprio denominador, e o total do ano é a soma das linhas")
REGRA_ROTULO = ("; o rótulo do ano, quando aparece uma sigla só, é o partido em que o deputado deu mais votos; no empate, "
                "vale o partido do último voto do ano")


def partido_do_ano(partidos: dict[str, int], por_partido: dict | None = None) -> str:
    """Partido com mais votos no ano; no empate, o do último voto do ano; empate também na data
    (ou sem as datas): ordem alfabética."""
    if not partidos:
        return "?"
    ult = {k: (v[6] or "") for k, v in (por_partido or {}).items() if isinstance(v, list) and len(v) > 6}
    chave = lambda kv: (kv[1], ult.get(kv[0], ""))  # noqa: E731
    topo = max(chave(kv) for kv in partidos.items())
    return min(k for k, v in partidos.items() if chave((k, v)) == topo)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--federal", required=True)
    ap.add_argument("--fid", required=True)
    ap.add_argument("--perfil", help="perfil/camara.json: inclui quem tem ficha e nenhum voto (sem_voto)")
    ap.add_argument("--ceap", help="ceap.json: nome e UF de quem entra por --perfil")
    a = ap.parse_args(argv)
    fed = json.loads(Path(a.federal).read_text(encoding="utf-8"))
    por_id = {d["id"]: d for d in fed["deputados"]}
    resumo, novos, ausentes, com_linhas = {}, 0, [], False
    for d in por_id.values():
        d["anos"] = {}
        d.pop("pp", None)
    for arq in sorted(Path(a.fid).glob("[12][0-9][0-9][0-9].json")):
        r = json.loads(arq.read_text(encoding="utf-8"))
        y = str(r["ano"])
        if r.get("ausente"):
            ausentes.append(y)
            resumo[y] = {"ausente": True, "motivo": r.get("motivo")}
            continue
        resumo[y] = {k: r.get(k) for k in ("votacoes_plenario", "votacoes_nominais", "votos_validos",
                                           "cobertura_partido", "cobertura_governo")}
        for k in ("desalinhados_por_partido", "obstrucao_nao_por_partido", "cobertura_por_partido"):
            if k in r:
                resumo[y][k] = r[k]
        for x in r["deputados"]:
            d = por_id.get(x["id"])
            if d is None:
                novos += 1
                d = por_id[x["id"]] = {"id": x["id"], "n": x["nome"], "uf": x["uf"], "anos": {},
                                       "f": f"https://www.camara.leg.br/internet/deputado/bandep/{x['id']}.jpg",
                                       "u": f"https://www.camara.leg.br/deputados/{x['id']}"}
            d["anos"][y] = [partido_do_ano(x["partidos"], x.get("por_partido")), x["votos"], x["com_orientacao_partido"],
                            x["alinhados_partido"], x["com_orientacao_governo"], x["alinhados_governo"]]
            pp = x.get("por_partido")
            if pp is not None:
                com_linhas = True
                if len(pp) > 1:
                    d.setdefault("pp", {})[y] = [[sig, *v[:5], v[5], v[6]] for sig, v in
                                                 sorted(pp.items(), key=lambda kv: (kv[1][5] or "", kv[1][6] or "", kv[0]))]
    for d in por_id.values():
        if d["anos"]:
            ult = max(d["anos"])
            d["ultimo_ano"], d["p"] = int(ult), d["anos"][ult][0]
    for d in por_id.values():
        d.pop("sem_voto", None)
    sem_voto = []
    if a.perfil:
        pf = json.loads(Path(a.perfil).read_text(encoding="utf-8")).get("pessoas") or {}
        cp = (json.loads(Path(a.ceap).read_text(encoding="utf-8")).get("por_deputado") or {}) if a.ceap else {}
        for i in sorted(pf):
            d = por_id.get(i)
            if d is not None and d["anos"]:
                continue
            c = cp.get(i) or {}
            ult = max((c.get("anos") or {"": {}}).items())[1] if c.get("anos") else {}
            nome, uf = (d or {}).get("n") or c.get("nome"), (d or {}).get("uf") or ult.get("uf") or c.get("uf")
            if not nome or not uf:
                continue
            d = por_id[i] = d or {"id": i, "f": f"https://www.camara.leg.br/internet/deputado/bandep/{i}.jpg",
                                  "u": f"https://www.camara.leg.br/deputados/{i}"}
            d.update({"n": nome, "uf": uf, "anos": {}, "sem_voto": True})
            part = ((pf[i].get("carreira") or {}).get("partidos") or [])
            if part and not d.get("p"):
                d["p"] = part[-1][1]           # partido do histórico oficial (perfil); partido_atual.py pode trocar
            sem_voto.append(i)
    fed["deputados"] = sorted((d for d in por_id.values() if d["anos"] or d.get("sem_voto")), key=lambda d: d["n"] or "")
    fed["fidelidade_anos"], fed["regras_fidelidade"] = resumo, REGRAS + (REGRA_LINHAS if com_linhas else "") + REGRA_ROTULO
    fed["gerado_em"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds")
    Path(a.federal).write_text(json.dumps(fed, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(len(fed["deputados"]), "deputados;", novos, "novos; anos ausentes:", ausentes or "nenhum",
          "; com ficha e sem voto:", sem_voto or "nenhum")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
