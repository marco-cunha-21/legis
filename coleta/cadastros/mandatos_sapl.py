#!/usr/bin/env python3
"""Mandatos da legislatura atual nas câmaras com SAPL: quem entrou e quem saiu da cadeira, quando e por quê.

Uso: mandatos_sapl.py <vereadores.json> <saida.json> [host ...]
Pasta de trabalho (cache): MANDATOS_DIR (padrão dados/mandatos-municipais).

Por câmara: a legislatura que contém a data de hoje (/api/parlamentares/legislatura/), os mandatos dela
(/api/parlamentares/mandato/?legislatura=), o significado dos tipos de afastamento e de fim de mandato
(/api/parlamentares/tipoafastamento/) e o nome de quem não está na lista de vereadores em exercício.

Só campos estruturados vão para a saída: datas, titular sim/não, tipo de afastamento, causa do fim. O campo
livre "observacao" do SAPL não sai (texto sem padrão, pode citar fatos sobre a pessoa que o Legis não verifica);
quem quiser lê na página oficial do mandato, cujo link vai junto.

Conferência por câmara (o cadastro de mandatos é preenchido à mão por cada câmara e pode estar desatualizado):
mandatos vigentes hoje × vereadores em exercício pela regra de presença (vereadores.json). Divergência não é
corrigida; a câmara sai marcada "confere": false e a página diz isso.
"""
import argparse
import collections, datetime as dt, json, os, sys, threading
from concurrent.futures import ThreadPoolExecutor, as_completed

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("VOTOS_MUNICIPAIS_DIR", os.environ.get("MANDATOS_DIR", os.path.join(RAIZ, "dados", "mandatos-municipais")))
sys.path.insert(0, os.path.join(RAIZ, "coleta", "votos_municipais"))
import sapl_votos  # noqa: E402

HOJE = os.environ.get("HOJE") or dt.date.today().isoformat()
WORKERS = int(os.environ.get("WORKERS", "30"))


def paginas(H, path):
    out, url = [], path + ("&" if "?" in path else "?") + "page_size=100"
    for p in range(1, 30):
        st, body, _ = H.get_json(url + (f"&page={p}" if p > 1 else ""))
        if st != 200 or not isinstance(body, dict):
            return out, st
        out += body.get("results") or []
        pg = body.get("pagination") or {}
        if not pg.get("next_page"):
            return out, 200
    return out, 200


def coletar(cam, em_exercicio):
    host, ibge = cam["host"], str(cam["ibge"])
    H = sapl_votos.Host(host)
    r = {"ibge": ibge, "host": host}
    try:
        legs, st = paginas(H, "/api/parlamentares/legislatura/")
        atual = [l for l in legs if (l.get("data_inicio") or "") <= HOJE <= (l.get("data_fim") or "")]
        if not atual:
            r["status"] = "sem_legislatura_atual" if st == 200 else f"http_{st}"
            return r
        L = atual[0]
        r["legislatura"] = {"id": L["id"], "numero": L.get("numero"), "inicio": L["data_inicio"], "fim": L["data_fim"]}
        tipos, _ = paginas(H, "/api/parlamentares/tipoafastamento/")
        T = {t["id"]: {"desc": t.get("descricao"), "ind": t.get("indicador")} for t in tipos}
        mands, st = paginas(H, f"/api/parlamentares/mandato/?legislatura={L['id']}")
        if st != 200:
            r["status"] = f"http_{st}"
            return r
        nomes = dict(em_exercicio)
        out = []
        for m in mands:
            if m.get("legislatura") not in (L["id"], None):
                continue   # filtro ignorado pelo servidor: descarta o que não é da legislatura
            pid = m.get("parlamentar")
            if pid not in nomes:
                st2, b, _ = H.get_json(f"/api/parlamentares/parlamentar/{pid}/")
                nomes[pid] = (b or {}).get("nome_parlamentar") if st2 == 200 else None
            ta, tc = m.get("tipo_afastamento"), m.get("tipo_causa_fim_mandato")
            out.append({"p": pid, "n": nomes.get(pid), "titular": m.get("titular"), "inicio": m.get("data_inicio_mandato"),
                        "fim": m.get("data_fim_mandato"), "afastamento": (T.get(ta) or {}).get("desc") if ta else None,
                        "afastamento_tipo": (T.get(ta) or {}).get("ind") if ta else None,
                        "causa_fim": (T.get(tc) or {}).get("desc") if tc else None,
                        "u": f"https://{host}/parlamentar/mandato/{m['id']}"})
        r["mandatos"] = out
        vig = {m["p"] for m in out if (m["inicio"] or "") <= HOJE <= (m["fim"] or "9999") and not m["afastamento"]}
        ex = set(em_exercicio)
        r["vigentes_hoje"] = len(vig)
        r["em_exercicio_presenca"] = len(ex)
        r["confere"] = bool(out) and vig == ex
        r["so_no_mandato"] = sorted(vig - ex)
        r["so_na_presenca"] = sorted(ex - vig)
        r["status"] = "ok" if out else "sem_mandatos"
    except sapl_votos.HostBlocked as e:
        r["status"] = "inacessivel"; r["motivo"] = e.reason if hasattr(e, "reason") else str(e)
    except Exception as e:  # registra e segue: uma câmara não derruba a coleta
        r["status"] = "erro"; r["motivo"] = f"{type(e).__name__}: {e}"[:200]
    return r


def eventos(r):
    """Entradas e saídas no meio da legislatura (o que muda a cadeira), em ordem de data."""
    L = r.get("legislatura") or {}
    ev = []
    for m in r.get("mandatos") or []:
        if m["inicio"] and m["inicio"] > L.get("inicio", ""):
            ev.append({"d": m["inicio"], "tipo": "entrou", "p": m["p"], "n": m["n"], "titular": m["titular"], "u": m["u"]})
        if m["fim"] and m["fim"] < L.get("fim", "9999") and m["fim"] <= HOJE:
            ev.append({"d": m["fim"], "tipo": "saiu", "p": m["p"], "n": m["n"], "causa": m["causa_fim"] or m["afastamento"], "u": m["u"]})
        elif m["afastamento"] and m["afastamento_tipo"] == "A":
            ev.append({"d": None, "tipo": "afastado", "p": m["p"], "n": m["n"], "causa": m["afastamento"], "u": m["u"]})
    return sorted(ev, key=lambda e: (e["d"] or "", e["tipo"]))


def main(argv):
    ver, saida, sel = argv[0], argv[1], set(argv[2:])
    V = json.load(open(ver, encoding="utf-8"))
    cams = [c for c in V["camaras"] if c.get("status") == "ok" and (not sel or c["host"] in sel)]
    ex = collections.defaultdict(dict)
    for v in V["vereadores"]:
        ex[str(v["c"])][int(v["id"])] = v["n"]
    res, lock = [], threading.Lock()
    with ThreadPoolExecutor(WORKERS) as pool:
        futs = [pool.submit(coletar, c, ex[str(c["ibge"])]) for c in cams]
        for f in as_completed(futs):
            r = f.result()
            r["eventos"] = eventos(r)
            with lock:
                res.append(r)
                if len(res) % 50 == 0:
                    print(len(res), "câmaras", flush=True)
    res.sort(key=lambda r: r["ibge"])
    st = collections.Counter(r["status"] for r in res)
    ok = [r for r in res if r["status"] == "ok"]
    out = {"gerado_em": HOJE, "fonte": "API REST do SAPL de cada câmara (/api/parlamentares/mandato)",
           "regra": "legislatura que contém a data de coleta; vigente = início ≤ hoje ≤ fim e sem afastamento registrado no mandato; "
                    "confere = vigentes hoje são exatamente os vereadores em exercício pela regra de presença",
           "contagens": {"camaras": len(res), "por_status": dict(st), "confere": sum(r["confere"] for r in ok),
                         "com_eventos": sum(1 for r in ok if r["eventos"])},
           "camaras": res}
    os.makedirs(os.path.dirname(os.path.abspath(saida)), exist_ok=True)
    json.dump(out, open(saida, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(out["contagens"], ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("vereadores", help="vereadores.json da coleta de vereadores")
    ap.add_argument("saida", help="arquivo JSON dos mandatos")
    ap.add_argument("hosts", nargs="*", help="só estes hosts (padrão: todos)")
    a = ap.parse_args()
    main([a.vereadores, a.saida, *a.hosts])
