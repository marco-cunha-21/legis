#!/usr/bin/env python3
"""Teste de controle do filtro de data para resultados já coletados, sem coletar de novo.

Franca devolve 53.198 votos com data_hora__gte=2025-02-01 e também com 2030-01-01: o servidor ignora o filtro, e o
total que a API dá é o da história inteira do sistema. coletar.py faz esse teste desde 12/11/2026; este script o faz
para resultados anteriores, sem coletar de novo: um pedido por host (votoparlamentar com data no futuro, page_size=1), só nos
hosts em que nem o controle nem a leitura conferiram o filtro (montar.filtro_data == "nao_verificado").

Uso:
  controle_data.py <pasta resultados/> --saida <arquivo.json> [--esperar-cache <pasta cache de outra coleta>] [--hosts h1 h2 ...]

--esperar-cache: pasta de cache de uma coleta em curso nos mesmos hosts (só lida): o pedido espera o Crawl-delay
contado do último pedido dela (_last_request), para não haver dois pedidos no intervalo do robots.txt.
O cache deste script fica em VOTOS_MUNICIPAIS_DIR (defina uma pasta própria; não use a de uma coleta em curso).
A saída ({"hosts": {host: controle}}) é lida por montar.py (CONTROLE_FILTRO_DATA ou <pasta>/controle-filtro-data.json).
"""
import argparse, datetime as dt, glob, json, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def pendentes(res_dir, montar, hosts=None):
    out = []
    for f in sorted(glob.glob(os.path.join(res_dir, "*.json"))):
        r = json.load(open(f, encoding="utf-8"))
        if hosts and r["host"] not in hosts:
            continue
        if r.get("status") == "inacessivel" or not r.get("votos_total_api"):
            continue
        if montar.filtro_data(r)[0] == "nao_verificado":
            out.append(r)
    return out


def esperar(host, delay, pasta):
    if not pasta:
        return
    try:
        last = float(open(os.path.join(pasta, host, "_last_request")).read())
    except Exception:
        return
    w = last + delay - time.time()
    if w > 0:
        time.sleep(w)


def testar(r, coletar, sapl_votos, pasta_espera):
    H = sapl_votos.Host(r["host"])
    try:
        H.load_robots()
        esperar(r["host"], H.delay, pasta_espera)
        rr = {"urls": {}, "notas": []}
        c = coletar.controle_filtro_data(H, rr, "/api/sessao/votoparlamentar/", r.get("votos_total_api"), "votos")
    except sapl_votos.HostBlocked as e:
        c = {"resultado": "nao_verificado", "motivo": e.reason, "total_janela": r.get("votos_total_api")}
    c["testado_em"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    c["coleta_testada"] = r.get("coletado_em")
    return r["host"], c


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("resultados")
    ap.add_argument("--saida", required=True)
    ap.add_argument("--esperar-cache")
    ap.add_argument("--hosts", nargs="*")
    ap.add_argument("--listar", action="store_true", help="só lista os hosts a testar, sem pedido de rede")
    a = ap.parse_args(argv)
    import coletar, montar, sapl_votos
    montar.carregar_controles(a.saida)   # host já testado (nesta saída) não é pedido de novo
    rs = pendentes(a.resultados, montar, set(a.hosts or []))
    if a.listar:
        print(json.dumps([r["host"] for r in rs], indent=1))
        return
    out = {"regra": f"votoparlamentar/?data_hora__gte=<data no futuro>&page_size=1; 0 = filtro aplicado, mesmo total da "
                    f"janela = ignorado", "hosts": {}}
    if os.path.exists(a.saida):
        out = json.load(open(a.saida, encoding="utf-8"))
    lock = threading.Lock()
    with ThreadPoolExecutor(min(len(rs), 40) or 1) as ex:   # um pedido por host; hosts em paralelo
        for host, c in ex.map(lambda r: testar(r, coletar, sapl_votos, a.esperar_cache), rs):
            with lock:
                out["hosts"][host] = c
                tmp = a.saida + ".tmp"
                json.dump(out, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                os.replace(tmp, a.saida)
            print(host, c.get("resultado"), c.get("total_janela"), c.get("total_futuro"), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
