#!/usr/bin/env python3
"""Recoleta das câmaras com votações incompletas (teto de páginas atingido ou servidor que ignora id__in).

Uso:
  recoleta.py <pasta resultados/>               lista as câmaras afetadas e estima o tempo (não faz pedido de rede)
  recoleta.py <pasta resultados/> --comando     imprime o comando de recoleta (coletar.py com os hosts e REFAZER=1)
  recoleta.py <pasta resultados/> --rodar       roda o coletar.py para esses hosts (vários dias; ver a estimativa)

Afetada = o resultado anterior parou no teto de 60 páginas de votos (limite_paginas), teve erro numa página de votos
(votos_incompleto) ou perdeu votações nominais vistas porque o servidor ignorou id__in (sem_registro).

Estimativa por câmara (sem cache; com o cache das páginas já lidas é menor), um pedido por vez por host, no
intervalo do robots.txt (Crawl-delay, 60 s em todas as afetadas):
  páginas de votos      = teto(votos_total_api / 100)
  votações estimadas    = votos_total_api / (votos por votação na coleta anterior)
  registros, itens da pauta, sessões, matérias = 4 x teto(votações / 100) com id__in aplicado; com id__in ignorado,
                          o pior caso: um pedido de detalhe por votação em cada um dos 4 (o coletor usa a lista inteira
                          quando ela custa menos, então o real tende a ser menor)
  mais 12 pedidos fixos (robots, tipos, contagem de simbólicas, parlamentares fora da lista).
Câmaras em paralelo (WORKERS, uma linha de execução por host): o tempo total é o da câmara mais demorada, se
WORKERS >= número de câmaras.
"""
import argparse
import glob, json, math, os, sys

AQUI = os.path.dirname(os.path.abspath(__file__))


def afetadas(res_dir):
    out = []
    for f in sorted(glob.glob(os.path.join(res_dir, "*.json"))):
        r = json.load(open(f, encoding="utf-8"))
        mot = [m for m, ok in (("limite_paginas", r.get("limite_paginas")), ("votos_incompleto", r.get("votos_incompleto")),
                               ("registros_nao_devolvidos", bool(r.get("sem_registro")))) if ok]
        if mot:
            out.append((r, mot))
    return out


def estimar(r):
    tot = r.get("votos_total_api") or len(r.get("votos") or []) or 0
    pub = len(r.get("votos") or [])
    nv = max(1, r.get("n_votacoes_nominais") or 0)
    vpv = (pub / nv) if pub else 10
    nvot = math.ceil(tot / vpv) if vpv else 0
    ign = bool(r.get("sem_registro")) or any("id__in ignorado" in n for n in r.get("notas") or [])
    req = math.ceil(tot / 100) + (4 * nvot if ign else 4 * math.ceil(nvot / 100)) + 12
    delay = r.get("crawl_delay") or 60
    return {"host": r["host"], "ibge": r["ibge"], "votos_total_api": tot, "votacoes_estimadas": nvot,
            "id_in_ignorado": ign, "pedidos": req, "horas": round(req * delay / 3600, 1)}


def main(argv):
    if not argv:
        sys.exit(__doc__)
    res_dir = argv[0]
    fs = afetadas(res_dir)
    est = sorted((dict(estimar(r), motivos=m) for r, m in fs), key=lambda e: -e["horas"])
    hosts = [e["host"] for e in est]
    if "--comando" in argv or "--rodar" in argv:
        cmd = ["env", "REFAZER=1", "CAP=0", "MAX_PAG_VOTOS=0", f"WORKERS={len(hosts)}", "CACHE_MAX_DIAS=6",
               sys.executable, os.path.join(AQUI, "coletar.py"), *hosts]
        if "--rodar" in argv:
            os.execvp(cmd[0], cmd)
        print(" ".join(cmd))
        return
    soma = sum(e["pedidos"] for e in est)
    print(json.dumps({"camaras": len(est),
                      "por_motivo": {m: sum(1 for e in est if m in e["motivos"]) for m in ("limite_paginas", "votos_incompleto", "registros_nao_devolvidos")},
                      "pedidos_total": soma, "horas_camara_mais_demorada": est[0]["horas"] if est else 0,
                      "dias_camara_mais_demorada": round(est[0]["horas"] / 24, 1) if est else 0,
                      "horas_se_um_host_por_vez": round(sum(e["horas"] for e in est), 1),
                      "horas_mais_demorada_com_id_in_aplicado": max([e["horas"] for e in est if not e["id_in_ignorado"]], default=0),
                      "com_id_in_ignorado": [(e["host"], e["horas"]) for e in est if e["id_in_ignorado"]],
                      "mais_demoradas": est[:10]}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("resultados", help="pasta resultados/ da coleta de votos")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--comando", action="store_true", help="imprime o comando de recoleta")
    g.add_argument("--rodar", action="store_true", help="roda a recoleta para as câmaras afetadas")
    a = ap.parse_args()
    main([a.resultados] + (["--comando"] if a.comando else []) + (["--rodar"] if a.rodar else []))
