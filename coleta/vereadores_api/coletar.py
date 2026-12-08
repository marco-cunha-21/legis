"""Coleta vereadores em exercicio via API SAPL.
Regra: presente em >=1 das K=5 sessoes plenarias mais recentes da camara com
data_inicio entre 2025-02-01 e HOJE. Um host por thread; paralelo entre hosts."""
import argparse, json, os, sys, time, threading, traceback, datetime as dt
from concurrent.futures import ThreadPoolExecutor, as_completed
import sapl_vereadores

BASE = sapl_vereadores.BASE
import os, pathlib
MUNI = os.environ.get("MUNICIPAL_JSON", str(pathlib.Path(__file__).resolve().parents[2] / "dados" / "portal" / "municipal.json"))
RES = os.path.join(BASE, "resultados")
K = 5
DESDE = "2025-02-01"


def data_de_hoje(env=os.environ, agora=None):
    """Fim da janela da coleta: o dia da execução no horário de Brasília (as câmaras datam a sessão no dia local; 01:00 UTC
    ainda é a véspera lá). VEREADORES_HOJE (ou HOJE, o nome que mandatos_sapl.py também lê) força a data, em AAAA-MM-DD,
    para teste ou para refazer uma coleta. Até 12/11/2026 era a data fixa "2026-11-10"."""
    forcada = env.get("VEREADORES_HOJE") or env.get("HOJE")
    if forcada:
        return dt.date.fromisoformat(forcada).isoformat()      # data inválida para a coleta, em vez de seguir com ela
    agora = agora or dt.datetime.now(dt.timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return agora.astimezone(ZoneInfo("America/Sao_Paulo")).date().isoformat()
    except Exception:   # sem base de fusos: Brasília é UTC-3 o ano todo desde 2019
        return (agora.astimezone(dt.timezone.utc) - dt.timedelta(hours=3)).date().isoformat()


HOJE = data_de_hoje()
FETCH_SESS = 10          # pede 10 para desempatar datas iguais no corte
WORKERS = int(os.environ.get("WORKERS", "40"))
LOG = None             # BASE/run.log, aberto por main(); importar o módulo não cria arquivo
plock = threading.Lock()


def log(*a):
    if LOG is not None:
        LOG.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a) + "\n")


def abrir_log():
    """Cria a pasta de resultados e abre o log da coleta; chamada por main()."""
    global LOG
    os.makedirs(RES, exist_ok=True)
    if LOG is None:
        LOG = open(os.path.join(BASE, "run.log"), "a", buffering=1)


def as_results(b):
    """SAPL novo: {'pagination','results'}; SAPL antigo: lista simples."""
    if isinstance(b, list):
        return b, {"_lista": True}
    if isinstance(b, dict) and "results" in b:
        return b["results"], (b.get("pagination") or {})
    return None, None


def paginate(H, path, max_pages=8):
    """Segue pagination.next_page do SAPL. Retorna (results, urls, ok, total, lista_simples)."""
    out, urls = [], []
    st, b, u = H.get_json(path)
    urls.append(u)
    res, pag = as_results(b) if st == 200 else (None, None)
    if res is None:
        return None, urls, f"http_{st}", None, False
    if pag.get("_lista"):
        return res, urls, "ok", len(res), True
    out += res
    total = pag.get("total_entries")
    page = 1
    while pag.get("next_page") and page < max_pages:
        page = pag["next_page"]
        sep = "&" if "?" in path else "?"
        st, b, u = H.get_json(f"{path}{sep}page={page}")
        urls.append(u)
        res, pag = as_results(b) if st == 200 else (None, None)
        if res is None:
            return out, urls, f"pagina_{page}_http_{st}", total, False
        out += res
    ok = "ok" if (total is None or len(out) >= total) else "incompleto"
    return out, urls, ok, total, False


def skey(s):
    return (s.get("data_inicio") or "", s.get("hora_inicio") or "", s.get("id") or 0)


def pick_sessions(sess):
    good = [s for s in sess if isinstance(s.get("data_inicio"), str) and DESDE <= s["data_inicio"][:10] <= HOJE]
    good.sort(key=skey, reverse=True)
    return good[:K]


def fkid(v):
    """FK pode vir como int (SAPL novo) ou como texto (SAPL antigo)."""
    return v if isinstance(v, int) else None


def contar(chosen, pres, fonte):
    """Funcao pura: dadas as K sessoes escolhidas e os registros de presenca,
    devolve {parlamentar: {ult, n, fonte, sids}} e presentes por sessao."""
    idset = {s["id"] for s in chosen}
    sdate = {s["id"]: s["data_inicio"][:10] for s in chosen}
    npres = {sid: 0 for sid in idset}
    quem, avisos = {}, []
    for x in pres:
        sid, pid = x.get("sessao_plenaria"), fkid(x.get("parlamentar"))
        if sid not in idset or pid is None:
            if sid in idset and x.get("parlamentar") is not None:
                avisos.append("presenca com parlamentar sem id numerico")
            continue
        npres[sid] += 1
        d = sdate[sid]
        q = quem.setdefault(pid, {"ult": d, "n": 0, "fonte": x.get("_fonte", fonte), "sids": []})
        q["n"] += 1
        q["sids"].append(sid)
        if d > q["ult"]:
            q["ult"] = d
            q["fonte"] = x.get("_fonte", fonte)
    return quem, npres, sorted(set(avisos))


def coletar(m, extra_sessions=None, H=None):
    host, ibge = m["host"], m["ibge"]
    H = H or sapl_vereadores.Host(host)
    r = {"ibge": ibge, "host": host, "m": m["m"], "uf": m["uf"], "pop": m.get("pop"),
         "viva": m.get("viva"), "K": K, "status": None, "notas": [], "urls": {}}
    try:
        H.load_robots()
        r["crawl_delay"] = H.delay
        # ---------- sessoes
        p = (f"/api/sessao/sessaoplenaria/?data_inicio__gte={DESDE}&data_inicio__lte={HOJE}"
             f"&o=-data_inicio&page_size={FETCH_SESS}")
        st, b, u = H.get_json(p)
        r["urls"]["sessoes"] = u
        sess, pag = as_results(b) if st == 200 else (None, None)
        if sess is None:
            r["status"] = "inacessivel"
            r["motivo"] = f"sessoes_http_{st}"
            return r
        if pag.get("_lista"):
            r["api_antiga"] = True
            r["notas"].append(f"API devolve lista simples ({len(sess)} sessoes); filtro e ordem aplicados localmente")
        else:
            total = pag.get("total_entries")
            r["sessoes_total_api"] = total
            dates = [s.get("data_inicio") or "" for s in sess]
            filtro_ok = all(d[:10] >= DESDE for d in dates if d)
            ordem_ok = dates == sorted(dates, reverse=True)
            if not (filtro_ok and ordem_ok) and total:
                r["notas"].append(f"filtro_ok={filtro_ok} ordem_ok={ordem_ok}: varredura alternativa")
                allr = []
                for ano in ("2025", "2026"):
                    rs, urls, okp, tot, _ = paginate(H, f"/api/sessao/sessaoplenaria/?data_inicio__year={ano}&page_size=100", max_pages=5)
                    r["urls"].setdefault("sessoes_alt", []).extend(urls)
                    if rs:
                        allr += rs
                    if okp != "ok":
                        r["notas"].append(f"varredura {ano}: {okp}")
                if allr and all((s.get("data_inicio") or "")[:4] in ("2025", "2026") for s in allr):
                    sess = allr
                else:
                    r["status"] = "inacessivel"
                    r["motivo"] = "filtro_de_data_nao_aplicado"
                    return r
        if extra_sessions:
            sess = list(sess) + extra_sessions
        chosen = pick_sessions(sess)
        if not chosen:
            r["status"] = "sem_sessao_recente"
            r["sessoes_usadas"] = []
            r["n_vereadores"] = 0
            return r
        ids = [s["id"] for s in chosen]
        idset = set(ids)
        r["sessoes_usadas"] = [{"id": s["id"], "data": s["data_inicio"][:10], "tipo": s.get("tipo"),
                                "nome": s.get("__str__")} for s in chosen]
        # ---------- presenca
        pp = f"/api/sessao/sessaoplenariapresenca/?sessao_plenaria__in={','.join(map(str, ids))}&page_size=100"
        pres, urls, okp, tot, lista = paginate(H, pp, max_pages=6)
        fonte = urls[0]
        r["urls"]["presenca"] = urls
        if pres is not None and okp == "ok" and all(x.get("sessao_plenaria") in idset for x in pres):
            pass
        elif pres is not None and lista:
            # SAPL antigo: filtro ignorado, mas a lista e o conjunto completo -> filtra localmente
            r["notas"].append(f"presenca: filtro ignorado pelo servidor, lista completa ({len(pres)}) filtrada localmente")
        else:
            r["notas"].append(f"presenca __in nao confiavel ({okp}); por sessao")
            pres = []
            r["presenca_por_sessao"] = True
            for sid in ids:
                rs, urls, okp, tot, _ = paginate(H, f"/api/sessao/sessaoplenariapresenca/?sessao_plenaria={sid}&page_size=100", max_pages=3)
                r["urls"]["presenca"] += urls
                if rs is None or okp != "ok" or not all(x.get("sessao_plenaria") == sid for x in rs):
                    r["status"] = "inacessivel"
                    r["motivo"] = f"presenca_{okp}"
                    return r
                for x in rs:
                    x["_fonte"] = urls[0]
                pres += rs
        if pres and not any(isinstance(x.get("sessao_plenaria"), int) for x in pres):
            r["status"] = "inacessivel"
            r["motivo"] = "presenca_sem_ids_numericos(api_antiga)"
            r["exemplo_presenca"] = pres[0]
            return r
        quem, npres, avisos = contar(chosen, pres, fonte)
        r["notas"] += avisos
        for s in r["sessoes_usadas"]:
            s["presentes"] = npres[s["id"]]
        if not quem:
            r["status"] = "sem_presenca_registrada"
            r["n_vereadores"] = 0
            return r
        # ---------- identificacao (nome, foto, partido)
        legs = sorted({fkid(s.get("legislatura")) for s in chosen} - {None})
        if not legs:
            rs, urls, okp, tot, _ = paginate(H, "/api/parlamentares/legislatura/?page_size=100", max_pages=2)
            r["urls"]["legislaturas"] = urls
            for lg in rs or []:
                di, df = lg.get("data_inicio") or "", lg.get("data_fim") or "9999"
                if isinstance(lg.get("id"), int) and di <= HOJE <= df:
                    legs.append(lg["id"])
        info = {}
        for lg in legs:
            rs, urls, okp, tot, _ = paginate(H, f"/api/parlamentares/legislatura/{lg}/parlamentares/?page_size=100", max_pages=8)
            r["urls"].setdefault("legislatura", []).extend(urls)
            if rs and not any("nome_parlamentar" in x for x in rs):
                # (so Natal: resposta gravada sem nome/foto por erro de classificacao meu;
                #  usa a paginacao padrao, URLs diferentes, sem rebuscar a mesma URL)
                r["notas"].append("legislatura: cache sem campos; paginacao padrao")
                rs, urls, okp, tot, _ = paginate(H, f"/api/parlamentares/legislatura/{lg}/parlamentares/", max_pages=10)
                r["urls"]["legislatura"].extend(urls)
            for x in rs or []:
                if isinstance(x.get("id"), int) and "nome_parlamentar" in x:
                    info.setdefault(x["id"], dict(x, _via="legislatura"))
            if okp != "ok":
                r["notas"].append(f"legislatura {lg}: {okp}")
        falta = sorted(pid for pid in quem if pid not in info)
        if falta:
            pp = f"/api/parlamentares/parlamentar/?id__in={','.join(map(str, falta))}&page_size=100"
            rs, urls, okp, tot, lista = paginate(H, pp, max_pages=3)
            r["urls"]["parlamentar_lista"] = urls
            fs = set(falta)
            if rs is not None and (okp == "ok" or lista):
                if not all(x.get("id") in fs for x in rs):
                    r["notas"].append("parlamentar: filtro id__in ignorado; filtrado localmente")
                for x in rs:
                    if x.get("id") in fs:
                        info.setdefault(x["id"], dict(x, _via="parlamentar"))
        falta = sorted(pid for pid in quem if pid not in info)
        for pid in falta[:40]:
            st, b, u = H.get_json(f"/api/parlamentares/parlamentar/{pid}/")
            if st == 200 and isinstance(b, dict):
                info[pid] = dict(b, _via="detalhe")
            else:
                r["notas"].append(f"parlamentar {pid}: http_{st}")
        vs = []
        for pid, q in quem.items():
            x = info.get(pid, {})
            part = x.get("partido") if x.get("_via") == "legislatura" else None
            if not isinstance(part, str) or not part.strip() or "filia" in part.lower() or "sem partido" in part.lower():
                part = None
            vs.append({"c": ibge, "id": pid, "n": (x.get("nome_parlamentar") or "").strip() or None,
                       "p": part.strip() if part else None, "f": x.get("fotografia") or None,
                       "u": f"https://{host}/parlamentar/{pid}", "ult": q["ult"], "n_pres": q["n"],
                       "fonte": q["fonte"], "via": x.get("_via"), "sids": q["sids"]})
        r["vereadores"] = sorted(vs, key=lambda v: (v["n"] or ""))
        r["n_vereadores"] = len(vs)
        r["status"] = "ok"
        return r
    except sapl_vereadores.HostBlocked as e:
        r["status"] = "inacessivel"
        r["motivo"] = e.reason
        return r
    except Exception as e:
        r["status"] = "inacessivel"
        r["motivo"] = "erro_interno:" + type(e).__name__
        r["traceback"] = traceback.format_exc()[-1500:]
        return r
    finally:
        r["requisicoes_novas"] = H.nreq


def main(argv=None):
    ap = argparse.ArgumentParser(description="Coleta vereadores em exercício via API do SAPL.")
    ap.add_argument("alvo", nargs="*", help='"viva" (padrão: câmaras com SAPL em uso), "resto" ou uma lista de hosts')
    alvo_args = ap.parse_args(argv).alvo
    abrir_log()
    d = json.load(open(MUNI))
    ms = [m for m in d["municipios"] if m.get("sapl") and m.get("host")]
    fase = alvo_args[0] if alvo_args else "viva"
    if fase == "viva":
        alvo = [m for m in ms if m.get("viva")]
    elif fase == "resto":
        alvo = [m for m in ms if not m.get("viva")]
    else:
        alvo = [m for m in ms if m["host"] in alvo_args]
    alvo.sort(key=lambda m: -(m.get("pop") or 0))
    excl = set(filter(None, os.environ.get("EXCLUDE", "").split(",")))
    refresh = float(os.environ.get("REFRESH_DIAS", "0") or 0)

    def velho(h):   # resultado ausente, ou mais velho que REFRESH_DIAS (atualização semanal)
        p = os.path.join(RES, h + ".json")
        return not os.path.exists(p) or (refresh and time.time() - os.path.getmtime(p) > refresh * 86400)
    todo = [m for m in alvo if velho(m["host"]) and m["host"] not in excl]
    log(f"fase={fase} alvo={len(alvo)} pendentes={len(todo)} workers={WORKERS}")
    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(coletar, m): m for m in todo}
        for f in as_completed(futs):
            m = futs[f]
            r = f.result()
            r["coletado_em"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            # erro transitorio de rede/interno: nao grava como final, para nova tentativa
            final = os.path.join(RES, m["host"] + ".json")
            tmp = final + ".tmp"
            json.dump(r, open(tmp, "w"), ensure_ascii=False)
            os.replace(tmp, final)
            done += 1
            log(f"[{done}/{len(todo)}] {m['host']} {r['status']} {r.get('motivo','')} n={r.get('n_vereadores')} req={r.get('requisicoes_novas')} {int(time.time()-t0)}s")
            with plock:
                write_progress(fase, alvo, t0)
    log("fim fase", fase)


def write_progress(fase, alvo, t0):
    import collections
    st = collections.Counter()
    nv = 0
    mot = collections.Counter()
    for m in alvo:
        p = os.path.join(RES, m["host"] + ".json")
        if os.path.exists(p):
            r = json.load(open(p))
            st[r["status"]] += 1
            nv += r.get("n_vereadores") or 0
            if r["status"] == "inacessivel":
                mot[r.get("motivo")] += 1
    pr = {"fase": fase, "atualizado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
          "alvo": len(alvo), "concluidos": sum(st.values()), "por_status": st,
          "inacessiveis_por_motivo": mot, "vereadores": nv, "segundos": int(time.time() - t0)}
    tmp = os.path.join(BASE, "progresso.json.tmp")
    json.dump(pr, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(BASE, "progresso.json"))


if __name__ == "__main__":
    main()
