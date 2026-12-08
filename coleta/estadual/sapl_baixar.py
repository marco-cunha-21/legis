#!/usr/bin/env python3
"""Baixa a lista de parlamentares da legislatura atual de um SAPL de assembleia, para coleta/estadual/deputados.py.

Etapas: legislaturas, legislatura atual, /legislatura/<id>/parlamentares/. Se essa rota falhar, mandatos da
legislatura e lista paginada de parlamentares. Um pedido por vez, com intervalo de max(1 s, Crawl-delay). Sem
robots.txt (404) não há regra; robots.txt que responde 401, 403 ou 429, ou que não pode ser lido, encerra a coleta
sem nenhum outro pedido. Campos pessoais (telefone, e-mail, endereço, CPF...) saem antes de gravar.

    python3 coleta/estadual/sapl_baixar.py AC https://sapl.al.ac.leg.br raw/sapl
"""
import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request
import urllib.robotparser

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from legis.rede import agente  # noqa: E402

UA = agente()

PRIV = {"telefone", "telefone_celular", "email", "endereco_web", "locais_atuacao",
        "endereco_residencial", "cep_residencial", "telefone_residencial", "fax", "cpf", "rg",
        "titulo_eleitor", "data_nascimento", "numero_gab_parlamentar"}


def scrub(x):
    if isinstance(x, dict):
        return {k: scrub(v) for k, v in x.items() if k not in PRIV}
    if isinstance(x, list):
        return [scrub(v) for v in x]
    return x


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("uf", help="sigla da UF, usada no nome dos arquivos")
    ap.add_argument("base", help="endereço do SAPL, por exemplo https://sapl.al.ac.leg.br")
    ap.add_argument("saida", help="pasta onde ficam <uf>_*.json e <uf>.log")
    a = ap.parse_args(argv)
    uf, base, outdir = a.uf, a.base.rstrip("/"), a.saida
    os.makedirs(outdir, exist_ok=True)
    log = open(os.path.join(outdir, f"{uf}.log"), "a")

    def L(*x):
        print(datetime.datetime.now().isoformat(timespec="seconds"), *x, file=log, flush=True)

    rp = urllib.robotparser.RobotFileParser()
    req = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": UA})
    try:
        txt = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        rp.parse(txt.splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429) or e.code >= 500:
            L("robots respondeu", e.code, "- coleta encerrada")
            return 1
        rp.allow_all = True              # sem robots.txt: nenhuma regra (RFC 9309)
    except Exception as e:  # noqa: BLE001  (rede ou formato: sem saber as regras, não pede nada)
        L("robots ilegível", repr(e), "- coleta encerrada")
        return 1
    delay = 1.0
    cd = rp.crawl_delay(UA)
    if cd:
        delay = max(delay, float(cd))
    L("delay", delay)
    last = [time.time()]                 # o pedido do robots.txt conta: o primeiro pedido espera o intervalo

    def get(path):
        url = path if path.startswith("http") else base + path
        url = url.replace("http://", "https://", 1) if url.startswith("http://") else url
        if not rp.can_fetch(UA, url):
            L("robots proibe", url)
            return None
        wait = last[0] + delay - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"}), timeout=60)
            data = json.loads(r.read().decode("utf-8"))
            L("ok", url)
            return data
        except urllib.error.HTTPError as e:
            L("http", e.code, url)
            return {"_http_error": e.code}
        except Exception as e:  # noqa: BLE001
            L("erro", repr(e), url)
            return {"_error": repr(e)}
        finally:
            last[0] = time.time()

    def save(name, data):
        json.dump(scrub(data), open(os.path.join(outdir, f"{uf}_{name}.json"), "w"), ensure_ascii=False, indent=1)

    today = datetime.date.today().isoformat()
    leg = get("/api/parlamentares/legislatura/?page_size=100")
    save("legislaturas", leg)
    cur = None
    if leg and "results" in leg:
        for item in leg["results"]:
            if (item.get("data_inicio") or "") <= today <= (item.get("data_fim") or "9999"):
                cur = item
    L("legislatura atual", cur and cur.get("id"), cur and cur.get("numero"))
    if cur:
        p = get(f"/api/parlamentares/legislatura/{cur['id']}/parlamentares/?page_size=100")
        save("leg_parlamentares", p)
        ok = p and not any(k.startswith("_") for k in p)
        if not ok:
            m = get(f"/api/parlamentares/mandato/?legislatura={cur['id']}&page_size=100")
            save("mandatos", m)
            allp, page = [], 1
            while True:
                d = get(f"/api/parlamentares/parlamentar/?page={page}&page_size=100")
                if not d or "results" not in d:
                    break
                allp += d["results"]
                if not d.get("pagination", {}).get("next_page"):
                    break
                page += 1
            save("parlamentares", allp)
    L("fim")
    return 0


if __name__ == "__main__":
    sys.exit(main())
